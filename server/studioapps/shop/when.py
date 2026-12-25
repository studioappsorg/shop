"""Moments, as they're stored (UTC, ISO 8601), and every account in turn for the worker."""

from __future__ import annotations

import sqlite3
from datetime import UTC, datetime, timedelta

from . import clock, tenancy
from .config import Place, Settings
from .db import connect


def iso(moment: datetime) -> str:
    return clock.to_utc_iso(moment)


def utc_in(**delta: float) -> str:
    return iso(datetime.now(UTC) + timedelta(**delta))


def each_account(settings: Settings) -> list[tuple[Place, sqlite3.Row]]:
    """Every active account: (its place, its row in the main database)."""
    main = connect(settings.database_path)
    try:
        return [
            (p, tenancy.get(main, p.account_id))
            for p in tenancy.active_places(main, settings)
            if p.database_path.exists()
        ]
    finally:
        main.close()
