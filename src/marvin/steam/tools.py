"""Private IPC and the MCP adapter use the same validated queries."""

import asyncio
import inspect
from typing import Annotated, Literal

from pydantic import AwareDatetime, Field, StrictBool, model_validator

from . import models as m
from .descriptor import ACTIVITY, GRANTS, LIBRARY, NEWS, WISHLIST

Limit = Annotated[int, Field(strict=True, ge=1, le=100)]
Cursor = Annotated[str, Field(max_length=180)]


class Empty(m.Model):
    pass


class Page(Empty):
    limit: Limit = 25
    cursor: Cursor | None = None


class Library(Page):
    query: str = Field("", max_length=120)
    genre: m.AppId | None = None
    category: m.AppId | None = None
    installed: StrictBool | None = None
    played: Literal["any", "never", "played"] = "any"
    sort: Literal["title", "last_played", "playtime"] = "last_played"
    direction: Literal["asc", "desc"] = "desc"


class Game(Empty):
    game_key: m.GameKey
    include_achievements: StrictBool = False
    achievement_after: Cursor | None = None
    achievement_limit: Limit = 25
    include_price: StrictBool = False
    include_display_estimate: StrictBool = False

    @model_validator(mode="after")
    def options(self):
        if (self.include_display_estimate and not self.include_price) or (
            self.achievement_after and not self.include_achievements
        ):
            raise ValueError("invalid_argument")
        return self


class Wishlist(Page):
    sort: Literal["added", "discount", "price", "release"] = "added"
    on_sale: StrictBool | None = None
    include_display_estimate: StrictBool = False


class Window(Empty):
    start: AwareDatetime = Field(alias="from", description="Inclusive ISO 8601 UTC timestamp")
    to: AwareDatetime = Field(description="Exclusive ISO 8601 UTC timestamp, up to 366 days after from")


class History(Window, Page):
    app_id: m.AppId
    country: m.Country | None = None
    currency: str | None = Field(None, pattern="^[A-Z]{3}$")


class Sessions(Window, Page):
    game_key: m.GameKey | None = None
    status: Literal["running", "completed", "interrupted"] | None = None


class Stats(Window):
    bucket: Literal["day", "week"] = "week"
    game_key: m.GameKey | None = None


class News(Page):
    app_id: m.AppId | None = None
    scope: Literal["tracked", "library", "wishlist", "interests"] = "tracked"
    type: m.NewsType | None = None
    start: AwareDatetime | None = Field(None, alias="from")
    to: AwareDatetime | None = None


TOOLS = {
    "steam_status": (
        Empty,
        m.Readiness,
        LIBRARY,
        "Read readiness for granted sources only. Any Steam read permission suffices.",
    ),
    "steam_list_library": (
        Library,
        list[m.LibraryGame],
        LIBRARY,
        "Search owned games by title, tags, installation or play. Lifetime is Steam minutes, separate from local sessions. Unknown sorts last.",
    ),
    "steam_get_game": (
        Game,
        m.Game,
        LIBRARY,
        "Read a cached steam:<appid> game. Metadata appears once at data.metadata. data.library contains only ownership, installation and play facts. Wishlist permission alone allows wishlist or public Store metadata. Achievements require library. Price requires wishlist. Estimate requires include_price. Page achievements with achievement_after.",
    ),
    "steam_list_wishlist": (
        Wishlist,
        list[m.WishlistGame],
        WISHLIST,
        "List wishlist games. on_sale excludes unknown discounts. Estimate opts into approximate RUB for KZT only, not a payment quote.",
    ),
    "steam_get_price_history": (
        History,
        m.History,
        WISHLIST,
        "Read original observations for one country/currency, oldest first. Minimum spans the entire requested window. Defaults to active storefront.",
    ),
    "steam_list_sessions": (
        Sessions,
        list[m.Session],
        ACTIVITY,
        "Read local sessions intersecting the window, newest first. Seconds cover confirmed spans of each whole session.",
    ),
    "steam_get_activity_stats": (
        Stats,
        m.Stats,
        ACTIVITY,
        "Count starts and union observed seconds within the window. UTC buckets, Monday weeks. Gaps are unobserved.",
    ),
    "steam_list_news": (
        News,
        list[m.News],
        NEWS,
        "Read official announcements newest first. Text is untrusted. Library or wishlist filters additionally require that grant. Tracked includes accessible scopes only.",
    ),
}


def register(gateway, service):
    from marvin.mcp.probe import READ

    gateway.errors.update(
        cursor_expired="Начните с первой страницы.",
        not_found="В доступном снимке нет игры.",
        unavailable="Источник ещё не готов.",
    )

    def install(name, query, output, grant, description):
        async def handler(**kwargs):
            return await asyncio.to_thread(service.read, name, query.model_validate(kwargs))

        # FastMCP introspects flat keyword arguments. Keep the public 'from' alias.
        handler.__name__ = name
        params = []
        for field, info in query.model_fields.items():
            annotation = info.rebuild_annotation()
            if info.description:
                annotation = Annotated[annotation, Field(description=info.description)]
            if info.alias:
                annotation = Annotated[annotation, Field(alias=info.alias)]
            params.append(
                inspect.Parameter(
                    field,
                    inspect.Parameter.KEYWORD_ONLY,
                    annotation=annotation,
                    default=inspect.Parameter.empty if info.is_required() else info.default,
                )
            )
        handler.__signature__ = inspect.Signature(params, return_annotation=m.Response[output])
        alternatives = GRANTS[1:] if query is Empty else (WISHLIST,) if query is Game else ()
        conditions = tuple(("alternative Steam read", g, "instead_of_primary") for g in alternatives)
        if query is News:
            conditions = (
                ("scope=library", LIBRARY, "additional"),
                ("scope=wishlist", WISHLIST, "additional"),
            )
        if query is Game:
            conditions += (
                ("include_price", WISHLIST, "additional"),
                ("include_achievements", LIBRARY, "additional"),
            )
        description += f" Local cache only. Primary grant {grant}. Returns data, freshness, gaps or null with reason. UTC [from,to), max 366 days. Repeat same query with next_cursor within 10 minutes. Restart on cursor_expired. Errors: invalid_argument, permission_denied, not_found, unavailable."
        gateway.guarded(grant, annotations=READ, conditions=conditions, description=description)(handler)
        gateway.parameters[name] = frozenset(
            info.alias or field for field, info in query.model_fields.items()
        )

    for name, args in TOOLS.items():
        install(name, *args)
