"""Errors as RFC 9457 problem details (studioapps.common.problems), or as a page in the shop's pages."""

from __future__ import annotations

import logging

from fastapi import FastAPI, Request
from fastapi.responses import Response
from studioapps.common.problems import ProblemError, Problems, not_found

__all__ = ["ProblemError", "install", "not_found", "problems"]

problems = Problems("https://getstudioapps.com/problems/shop/", logging.getLogger("shop"))


def _page(request: Request, exc: ProblemError) -> Response | None:
    base = getattr(request.state, "store", None)
    if base is None or "/store/api/" in request.url.path or request.url.path.startswith("/api/"):
        return None  # the answer is for a program: problem JSON
    from .store import error_page

    return error_page(request, exc.status, exc.title, exc.detail or "")


def install(app: FastAPI) -> None:
    problems.install(app, _page)
