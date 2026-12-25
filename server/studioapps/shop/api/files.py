"""/api/v1/files: what buyers download, and files in a product's information."""

from __future__ import annotations

import mimetypes
import sqlite3
from typing import Annotated, Any

from fastapi import APIRouter, Request, Response
from fastapi.responses import RedirectResponse
from pydantic import Field
from starlette.concurrency import run_in_threadpool

from .. import audit, storage, when
from ..db import now, transaction
from ..deps import Db, OwnerKey, OwnerReadKey, ReadKey, WriteKey, place_of
from ..errors import ProblemError, not_found
from ..ids import new_id
from ..schemas import Strict
from .settings import put_group

router = APIRouter(tags=["Files"])


class UploadIn(Strict):
    filename: Annotated[str, Field(min_length=1, max_length=200, pattern=r"^[^/\\\x00-\x1f]+$")]
    size: Annotated[int, Field(ge=1, le=storage.MAX_LOCAL)]
    content_type: Annotated[str, Field(max_length=100)] = ""


class FileIn(Strict):
    title: Annotated[str, Field(min_length=1, max_length=200)]


def _one(conn: sqlite3.Connection, file_id: str) -> sqlite3.Row:
    row: sqlite3.Row | None = conn.execute("SELECT * FROM files WHERE id = ?", (file_id,)).fetchone()
    if row is None:
        raise not_found("File", file_id)
    return row


def view(row: sqlite3.Row) -> dict[str, Any]:
    return {k: row[k] for k in ("id", "title", "filename", "content_type", "size", "created_at")}


@router.get("/files", summary="Files")
def list_files(conn: Db, _: ReadKey) -> dict[str, Any]:
    rows = conn.execute("SELECT * FROM files WHERE ready = 1 AND item_id IS NULL ORDER BY title").fetchall()
    return {"data": [view(r) for r in rows]}


@router.post("/files/uploads", status_code=201, summary="Start an upload")
def start_upload(body: UploadIn, request: Request, conn: Db, _: WriteKey) -> dict[str, Any]:
    """Send the file to `url` with PUT, then finish with POST /files/uploads/{id}/complete."""
    kind = body.content_type.split(";")[0].strip().lower() or mimetypes.guess_type(body.filename)[0] or ""
    file_id = new_id("file")
    at = storage.new_key(conn, place_of(request), file_id)
    with transaction(conn):
        conn.execute("DELETE FROM files WHERE ready = 0 AND created_at < ?", (when.utc_in(days=-2),))
        conn.execute(
            "INSERT INTO files (id, title, filename, content_type, size, storage, key, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (
                file_id,
                body.filename,
                body.filename,
                kind or "application/octet-stream",
                body.size,
                at.storage,
                at.key,
                now(),
            ),
        )
    s3 = storage.active(conn)
    if at.storage == "s3" and s3:
        return {"id": file_id, "url": storage.presign(s3, "PUT", at.key, storage.UPLOAD_SECONDS), "direct": True}
    return {"id": file_id, "url": f"/files/uploads/{file_id}/content", "direct": False}


@router.put("/files/uploads/{file_id}/content", status_code=204, summary="Send a file kept on this server")
async def send_upload(file_id: str, request: Request, conn: Db, _: WriteKey) -> Response:
    row = await run_in_threadpool(_one, conn, file_id)
    if row["storage"] != "local" or row["ready"]:
        raise ProblemError(409, "not-here", "That upload isn't waiting for a file here")
    path = storage.local_path(place_of(request), row["key"])
    path.parent.mkdir(parents=True, exist_ok=True)
    partial, size = path.with_name(path.name + ".partial"), 0
    try:
        with partial.open("wb") as out:
            async for chunk in request.stream():
                size += len(chunk)
                if size > row["size"]:
                    raise ProblemError(413, "too-big", "The file is bigger than it said it would be")
                await run_in_threadpool(out.write, chunk)
        partial.replace(path)
    finally:
        partial.unlink(missing_ok=True)
    return Response(status_code=204)


@router.post("/files/uploads/{file_id}/complete", summary="Finish an upload")
def complete_upload(file_id: str, request: Request, conn: Db, who: WriteKey) -> dict[str, Any]:
    row = _one(conn, file_id)
    size = storage.size_of(conn, place_of(request), storage.Stored(row["storage"], row["key"]))
    if size is None or size != row["size"]:
        raise ProblemError(409, "not-uploaded", "The file didn't arrive whole", "Try uploading it again.")
    with transaction(conn):
        conn.execute("UPDATE files SET ready = 1 WHERE id = ?", (file_id,))
        audit.record(conn, who, "file", file_id, "uploaded", {"filename": row["filename"]})
    return view(_one(conn, file_id))


@router.patch("/files/{file_id}", summary="Rename a file")
def rename(file_id: str, body: FileIn, conn: Db, _: WriteKey) -> dict[str, Any]:
    with transaction(conn):
        _one(conn, file_id)
        conn.execute("UPDATE files SET title = ? WHERE id = ?", (body.title, file_id))
    return view(_one(conn, file_id))


@router.delete("/files/{file_id}", status_code=204, summary="Delete a file")
def delete(file_id: str, request: Request, conn: Db, who: WriteKey) -> Response:
    row = _one(conn, file_id)
    sold = conn.execute("SELECT p.name FROM product_files f JOIN products p ON p.id = f.product_id WHERE f.file_id = ? AND p.status != 'archived'", (file_id,)).fetchone()  # fmt: skip
    if sold:
        raise ProblemError(409, "in-use", f"Buyers of {sold['name']} get this file", "Take it off the product first.")
    with transaction(conn):
        conn.execute("DELETE FROM files WHERE id = ?", (file_id,))
        audit.record(conn, who, "file", file_id, "deleted", {"title": row["title"]})
    storage.delete(conn, place_of(request), storage.Stored(row["storage"], row["key"]))
    return Response(status_code=204)


@router.get("/files/{file_id}/download", summary="Download a file (staff)")
def download(file_id: str, request: Request, conn: Db, _: ReadKey) -> Response:
    from ..store import path_base

    base = path_base(request.app.state.settings, place_of(request))
    return RedirectResponse(storage.link(conn, _one(conn, file_id), base), 303, headers={"Cache-Control": "no-store"})


# ---------------------------------------------------------------------------
# Where files are kept (owners)


class S3In(Strict):
    endpoint: str = ""
    bucket: str = ""
    region: str = "auto"
    access_key: str = ""
    secret_key: str | None = None
    """Leave out to keep the current one."""


def _merged(conn: sqlite3.Connection, body: S3In) -> storage.S3Settings:
    data = body.model_dump()
    if body.secret_key is None:
        data["secret_key"] = storage.own_settings(conn).secret_key
    try:
        return storage.S3Settings(**data)
    except ValueError as exc:
        raise ProblemError(
            422,
            "validation",
            "Those settings aren't right",
            "The endpoint looks like https://….r2.cloudflarestorage.com",
        ) from exc


def _shown(conn: sqlite3.Connection) -> dict[str, Any]:
    s = storage.own_settings(conn)
    return {
        **s.model_dump(exclude={"secret_key"}), "secret_set": bool(s.secret_key), "configured": s.configured,
        "by_server": storage.server_settings().configured and not s.configured,
    }  # fmt: skip


@router.get("/settings/files", summary="Where files are kept")
def read_s3(conn: Db, _: OwnerReadKey) -> dict[str, Any]:
    return _shown(conn)


@router.put("/settings/files", summary="Change where files are kept")
def put_s3(body: S3In, conn: Db, who: OwnerKey) -> dict[str, Any]:
    with transaction(conn):
        put_group(conn, "s3", _merged(conn, body))
        audit.record(conn, who, "settings", "files", "changed")
    return _shown(conn)


@router.post("/settings/files/test", summary="Check the file storage works")
def test_s3(body: S3In, conn: Db, _: OwnerKey) -> dict[str, Any]:
    s3 = _merged(conn, body)
    if not s3.configured:
        return {"ok": False, "message": "Fill in every box first."}
    problem = storage.test(s3)
    return {"ok": not problem, "message": problem or "It works."}
