"""Finding a town, for questions that ask for a place (where someone was born, say).

The list is GeoNames' towns of 500 people or more (geonames.org, CC BY 4.0), kept inside Shop so it
works with no other service. Each town comes with its region, country, position and time zone, so
"Perth WA, AU" and "Perth, Scotland, GB" can't be mixed up.

It's unpacked once into a small database of its own in the app's folder, `places.db`.
"""

from __future__ import annotations

import gzip
import json
import sqlite3
import threading
import unicodedata
from functools import cache
from importlib import resources
from pathlib import Path
from typing import Any

from .config import Settings

_DATA = resources.files("studioapps.shop.data")
VERSION = 1
_lock = threading.Lock()
_ready: set[str] = set()


def plain(text: str) -> str:
    """For comparing: lower case, no accents, single spaces."""
    bare = "".join(c for c in unicodedata.normalize("NFKD", text) if not unicodedata.combining(c))
    return " ".join(bare.lower().replace("-", " ").replace("'", "").replace(".", "").split())


@cache
def countries() -> dict[str, str]:
    found: dict[str, str] = json.loads(_DATA.joinpath("countries.json").read_text(encoding="utf-8"))
    return found


def _build(path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fresh = path.with_suffix(".new")
    fresh.unlink(missing_ok=True)
    conn = sqlite3.connect(fresh)
    conn.executescript(
        "PRAGMA journal_mode = OFF; PRAGMA synchronous = OFF;"
        "CREATE TABLE places (id INTEGER PRIMARY KEY, name TEXT, region TEXT, short TEXT, country TEXT,"
        " latitude REAL, longitude REAL, time_zone TEXT, people INTEGER);"
        "CREATE TABLE names (name TEXT, id INTEGER, people INTEGER);"
    )
    rows, names = [], []
    with gzip.open(_DATA.joinpath("places.tsv.gz").open("rb"), "rt", encoding="utf-8") as lines:
        for n, line in enumerate(lines, 1):
            name, region, short, country, lat, lon, zone, people, also = line.rstrip("\n").split("\t")
            rows.append((n, name, region, short, country, float(lat), float(lon), zone, int(people)))
            for each in {plain(name), *(plain(a) for a in also.split("|") if a)}:
                names.append((each, n, int(people)))
    conn.executemany("INSERT INTO places VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)", rows)
    conn.executemany("INSERT INTO names VALUES (?, ?, ?)", names)
    conn.execute("CREATE INDEX by_name ON names (name)")
    conn.execute(f"PRAGMA user_version = {VERSION}")
    conn.commit()
    conn.close()
    fresh.replace(path)


def _open(settings: Settings) -> sqlite3.Connection:
    path = settings.app_dir / "places.db"
    if str(path) not in _ready:
        with _lock:
            if str(path) not in _ready:
                current = 0
                if path.exists():
                    conn = sqlite3.connect(path)
                    current = conn.execute("PRAGMA user_version").fetchone()[0]
                    conn.close()
                if current != VERSION:
                    _build(path)
                _ready.add(str(path))
    conn = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
    conn.row_factory = sqlite3.Row
    return conn


def warm(settings: Settings) -> None:
    """Unpack the towns before the first buyer needs them (a few seconds, once per version)."""
    _open(settings).close()


def label(place: dict[str, Any]) -> str:
    """Perth WA, AU. Trenton NJ, US. Perth, Scotland, GB."""
    if place.get("short"):
        return f"{place['name']} {place['short']}, {place['country']}"
    return ", ".join(x for x in (place["name"], place.get("region"), place["country"]) if x)


def _view(row: sqlite3.Row) -> dict[str, Any]:
    place = {
        "name": row["name"], "region": row["region"], "short": row["short"], "country": row["country"],
        "latitude": row["latitude"], "longitude": row["longitude"], "time_zone": row["time_zone"],
    }  # fmt: skip
    return {**place, "label": label(place)}


def _fits(row: sqlite3.Row, wanted: list[str]) -> bool:
    """Every word after the town's name is its region or country, written any usual way."""
    said = f" {plain(row['region'])} {row['short'].lower()} {row['country'].lower()} "
    said += f"{plain(countries().get(row['country'], ''))} "
    said += {"US": "usa america ", "GB": "uk england britain ", "NZ": "nz "}.get(row["country"], "")
    return all(f" {word}" in said for word in wanted)


def find(settings: Settings, text: str, limit: int = 8) -> list[dict[str, Any]]:
    """Towns for what's been typed so far, the biggest first: "perth", "perth wa", "Perth, Scotland"."""
    words = plain(text.replace(",", " ")).split()
    if not words or len("".join(words)) < 2:
        return []
    conn = _open(settings)
    try:
        found: list[dict[str, Any]] = []
        seen: set[int] = set()
        # The whole of it as a name, then leaving more and more of its end as the region or country.
        for n in range(len(words), 0, -1):
            name, rest = " ".join(words[:n]), words[n:]
            for exact in (True, False):
                if not exact and rest:
                    continue
                rows = conn.execute(
                    "SELECT p.* FROM names n JOIN places p ON p.id = n.id WHERE "
                    + ("n.name = ?" if exact else "n.name > ? AND n.name < ?")
                    + " ORDER BY n.people DESC LIMIT 300",
                    (name,) if exact else (name, name + "\U0010ffff"),
                )
                for row in rows:
                    if row["id"] not in seen and _fits(row, rest):
                        seen.add(row["id"])
                        found.append(_view(row))
                        if len(found) >= limit:
                            return found
        return found
    finally:
        conn.close()


def settle(settings: Settings, text: str) -> dict[str, Any] | list[dict[str, Any]] | None:
    """What was typed, with no choosing from the list: the town if there's no doubt which, the ones
    it could be if there is, or None if it isn't there."""
    found = find(settings, text, 8)
    wanted = plain(text.replace(",", " "))
    sure = [p for p in found if plain(p["label"].replace(",", " ")) == wanted]
    if len(sure) == 1:
        return sure[0]
    named = [p for p in found if wanted.startswith(plain(p["name"]))]
    if len(named) == 1:
        return named[0]
    return named or None
