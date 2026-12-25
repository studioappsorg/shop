"""/api/v1/dashboard: how the shop's going and what's waiting, for the side panel."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Request

from .. import mailout, summary
from ..deps import Db, ReadKey

router = APIRouter(tags=["Dashboard"])


@router.get("/dashboard", summary="This month, and what needs doing")
def dashboard(request: Request, conn: Db, who: ReadKey) -> dict[str, Any]:
    figures = summary.figures(conn)
    if not who.is_owner:
        figures.pop("taken_month")
    return {
        "figures": figures,
        "attention": summary.attention(conn, who.is_owner),
        "steps": summary.steps(conn, mailout.ready(request.app.state.settings, conn)),
    }
