"""Importing this registers every background job with the worker."""

from __future__ import annotations

from . import billing, events, mailout, orders
from .worker import JOBS

__all__ = ["JOBS", "billing", "events", "mailout", "orders"]
