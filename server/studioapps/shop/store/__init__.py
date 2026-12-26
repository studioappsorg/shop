"""The shop's pages: what people buying see, at /store/.

Pages are made on the server (Jinja, escaped by default), so they're quick on a phone, and buying
works without JavaScript. When someone comes from a connected website, the pages are drawn inside
that site's own navigation bar and footer, in its colours and fonts (`sites.look`, which Pages sends
each time it publishes), so the shop looks like part of it.

Every page opens with a `Ctx`: the business and its database. Behind StudioHub the gateway names the
business. On its own, /store/ is the install's first account, and any others are at
/a/<account id>/store/.
"""

from __future__ import annotations

import html
import json
import re
import sqlite3
from collections.abc import Iterator
from datetime import datetime
from pathlib import Path
from typing import Annotated, Any
from urllib.parse import urlsplit

from fastapi import APIRouter, Depends, FastAPI, Request
from fastapi.responses import FileResponse, HTMLResponse, RedirectResponse, Response
from jinja2 import Environment, PackageLoader
from markdown_it import MarkdownIt
from markupsafe import Markup

from .. import address, clock, emails, money, pictures, products, tenancy, when
from ..api.settings import Store, general, store
from ..config import Place, Settings
from ..db import connect, now, transaction
from ..errors import ProblemError
from ..orders import At

CART = "shop_cart"
SITE = "shop_site"
MODE = "shop_mode"
HERE = Path(__file__).parent

routes = APIRouter(include_in_schema=False)
_markdown = MarkdownIt("commonmark", {"html": False, "linkify": False}).enable("table").enable("strikethrough")
env = Environment(loader=PackageLoader("studioapps.shop.store"), autoescape=True, trim_blocks=True, lstrip_blocks=True)


env.globals["on"] = emails.on_colour


def render_markdown(text: str) -> Markup:
    """Markdown as HTML. Raw HTML in it is shown as text, and unsafe links are dropped."""
    return Markup(_markdown.render(text or ""))


def home_url(settings: Settings, where: Place, own: bool = True) -> str:
    """The shop's public address, with no / at the end: its own name once that's live (address.py),
    unless `own` is False (payment webhooks, which stay at the hub's address)."""
    if not settings.hub:
        first = tenancy.places(settings)
        if first and first[0].account_id == where.account_id:
            return f"{settings.app_url}store"
    elif own and where.database_path.exists():
        conn = connect(where.database_path)
        try:
            host = address.live_host(conn)
        except sqlite3.OperationalError:  # before the account's database is made
            host = ""
        finally:
            conn.close()
        if host:
            return f"https://{host}"
    return where.public_base


def path_base(settings: Settings, where: Place) -> str:
    """The shop's path on this host, for the staff's side."""
    if not settings.hub:
        first = tenancy.places(settings)
        if not (first and first[0].account_id == where.account_id):
            return f"{settings.prefix}/a/{where.account_id}/store"
    return f"{settings.prefix}/store"


class Moved(Exception):
    """A page of the shop's opened at the hub's address once it has a name of its own."""

    def __init__(self, url: str) -> None:
        super().__init__(url)
        self.url = url


class Ctx:
    def __init__(
        self, request: Request, main: sqlite3.Connection, conn: sqlite3.Connection, where: Place, base: str
    ) -> None:
        self.request, self.main, self.conn, self.where, self.base = request, main, conn, where, base
        self.settings: Settings = request.app.state.settings
        self.business: str = tenancy.get(main, where.account_id)["name"] or "Shop"
        self.look: Store = store(conn)
        self.currency = general(conn).currency
        self.site: sqlite3.Row | None = None
        """The connected website this visit belongs to: the one that sent them here, for the visit."""
        self.sent_from = origin_of(request.query_params.get("site", ""))
        self.from_site(self.sent_from or origin_of(request.cookies.get(SITE, "")))

    @property
    def url(self) -> str:
        return home_url(self.settings, self.where)

    @property
    def at(self) -> At:
        return At(self.conn, self.business, self.url, self.where.app_url)

    @property
    def cart_id(self) -> str:
        return self.request.cookies.get(CART, "")

    @property
    def cart_count(self) -> int:
        n: int = self.conn.execute(
            "SELECT COALESCE(SUM(i.quantity), 0) FROM cart_items i JOIN carts c ON c.id = i.cart_id"
            " WHERE c.id = ? AND c.order_id IS NULL",
            (self.cart_id,),
        ).fetchone()[0]
        return n

    def from_site(self, origin: str) -> None:
        """Draw the pages as this website."""
        if origin:
            self.site = self.conn.execute("SELECT * FROM sites WHERE origin = ?", (origin,)).fetchone()

    def day(self, value: str | None) -> str:
        if not value:
            return ""
        d = datetime.fromisoformat(value)
        if d.tzinfo is not None:
            d = d.astimezone(clock.zone(self.conn))
        return f"{d.day} {d:%b %Y}"

    def money(self, amount: int, code: bool = False) -> str:
        return money.words(amount, self.currency, code)

    def markdown(self, text: str) -> Markup:
        return render_markdown(products.with_pictures(text, self.base))

    @property
    def shell(self) -> dict[str, Any]:
        """What goes round a page: the website's own top and bottom, or the shop's."""
        look = json.loads(self.site["look"]) if self.site is not None else {}
        if look.get("before") is not None:
            return {
                "own": False, "css": Markup(look["css"]), "before": Markup(look["before"]), "after": Markup(look["after"]),
                "attrs": Markup(look.get("attrs") or ""), "icon": look.get("icon") or "", "home": look.get("home") or "",
            }  # fmt: skip
        return {
            "own": True, "logo": pictures.one(self.conn, self.look.logo, self.base),
            "logo_dark": pictures.one(self.conn, self.look.logo_dark, self.base),
        }  # fmt: skip

    def page(self, template: str, status: int = 200, **data: Any) -> HTMLResponse:
        said = self.request.query_params.get("mode", "")  # the website's visitor had chosen light or dark
        said = said if said in ("light", "dark") else ""
        body = env.get_template(template).render(
            ctx=self, base=self.base, look=self.look, business=self.business, shell=self.shell, money=self.money,
            markdown=self.markdown, mode=said or self.request.cookies.get(MODE, ""), **data,
        )  # fmt: skip
        origin = self.site["origin"] if self.site is not None else ""
        response = HTMLResponse(body, status, headers=headers(origin))
        if said:
            response.set_cookie(MODE, said, max_age=30 * 86400, path=self.base or "/", samesite="lax", secure=self.settings.secure_cookies)  # fmt: skip
        if self.sent_from and self.sent_from == origin:
            response.set_cookie(SITE, origin, path=self.base or "/", httponly=True, samesite="lax",
                                secure=self.settings.secure_cookies)  # fmt: skip
        return response

    def go(self, path: str) -> RedirectResponse:
        return RedirectResponse(self.base + path, 303)


def headers(site: str = "") -> dict[str, str]:
    there = f" {site}" if site else ""
    return {
        "Cache-Control": "no-store",
        # Links here are as good as keys, so no other site is told the page's address.
        "Referrer-Policy": "same-origin",
        "X-Robots-Tag": "noindex" if site else "all",
        "Content-Security-Policy": (
            f"default-src 'self'; img-src 'self' https: data: blob:{there}; style-src 'self' 'unsafe-inline'; font-src 'self' data:{there};"
            " script-src 'self'; object-src 'none'; base-uri 'none'; frame-ancestors 'self';"
            f" form-action 'self'{there} https://checkout.stripe.com https://www.paypal.com https://www.sandbox.paypal.com"
        ),
    }


def _which(request: Request, main: sqlite3.Connection, settings: Settings) -> tuple[Place, str]:
    """Whose shop, and the path links start with."""
    named = request.path_params.get("account_id")
    if settings.hub:
        from ..hub import current_account_id

        account_id = current_account_id()
        if named or account_id is None:
            raise ProblemError(404, "not-found", "Page not found")
        base = f"{settings.prefix}/store"
    elif named:
        account_id, base = tenancy.account_id_from(named), f"{settings.prefix}/a/{named}/store"
    else:
        first = tenancy.places(settings)
        if not first:
            raise ProblemError(404, "not-found", "Nothing here yet", "This shop is still being set up.")
        account_id, base = first[0].account_id, f"{settings.prefix}/store"
    tenancy.check_open(main, account_id)
    where = tenancy.place(settings, account_id)
    if settings.hub:
        # On the shop's own name (the hub's app addresses), its / is the shop's /.
        if request.headers.get("x-studio-address"):
            base = ""
        elif request.method in ("GET", "HEAD") and (moved_to := _moved(where, request, base)):
            raise Moved(moved_to)
    return where, base


def _moved(where: Place, request: Request, inside: str) -> str:
    """Where a page opened at the hub's address is now, once the shop has a live name of its own."""
    conn = connect(where.database_path)
    try:
        host = address.live_host(conn)
    finally:
        conn.close()
    if not host:
        return ""
    query = f"?{request.url.query}" if request.url.query else ""
    return f"https://{host}{request.url.path.removeprefix(inside) or '/'}{query}"


def open_ctx(request: Request) -> Iterator[Ctx]:
    settings: Settings = request.app.state.settings
    request.state.store = f"{settings.prefix}/store"
    main = connect(settings.database_path)
    try:
        where, base = _which(request, main, settings)
        request.state.store = base
        conn = connect(where.database_path)
        try:
            yield Ctx(request, main, conn, where, base)
        finally:
            conn.close()
    finally:
        main.close()


C = Annotated[Ctx, Depends(open_ctx)]


def error_page(request: Request, status: int, title: str, detail: str) -> Response:
    page = env.get_template("error.html").render(title=title, detail=detail, base=request.state.store, mode="")
    return HTMLResponse(page, status, headers=headers())


def visitor_ip(request: Request) -> str:
    settings: Settings = request.app.state.settings
    peer = request.client.host if request.client else ""
    if settings.hub and peer in settings.gateway_ips:
        forwarded = request.headers.get("x-forwarded-for", "")
        return forwarded.rsplit(",", 1)[-1].strip() or peer
    return peer


def slow_down(ctx: Ctx, what: str, limit: int, minutes: int) -> None:
    """Refuse a visitor who's asking too often."""
    key, conn = f"{what}:{visitor_ip(ctx.request)}", ctx.conn
    with transaction(conn):
        n = conn.execute(
            "SELECT COUNT(*) FROM throttle WHERE key = ? AND at > ?", (key, when.utc_in(minutes=-minutes))
        ).fetchone()[0]
        if n < limit:
            conn.execute("INSERT INTO throttle (key, at) VALUES (?, ?)", (key, now()))
    if n >= limit:
        raise ProblemError(429, "slow-down", "Too many tries", "Wait a while, then try again.")


_ORIGIN = re.compile(r"^https?://[a-z0-9.-]+(:\d{1,5})?$")


def origin_of(url: str) -> str:
    """https://Example.com/shop/ -> https://example.com ("" if it isn't a web address)."""
    try:
        parts = urlsplit(url.strip())
        found = f"{parts.scheme}://{parts.netloc}".lower()
    except ValueError:
        return ""
    return found if _ORIGIN.match(found) else ""


def install(app: FastAPI, prefix: str) -> None:
    from . import buying, cartapi, pages  # noqa: F401  (they add their pages to `routes`)

    app.include_router(routes, prefix=f"{prefix}/store")
    app.include_router(routes, prefix=f"{prefix}/a/{{account_id}}/store")

    @app.exception_handler(Moved)
    async def _moved_on(request: Request, exc: Moved) -> Response:
        return RedirectResponse(exc.url, 308)


@routes.get("/static/{name}")
def static(name: str) -> Response:
    if name not in ("store.css", "store.js"):
        raise ProblemError(404, "not-found", "Not found")
    return FileResponse(HERE / "static" / name, headers={"Cache-Control": "public, max-age=600"})


def escape(text: str) -> str:
    return html.escape(text, quote=True)
