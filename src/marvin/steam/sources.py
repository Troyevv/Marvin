"""Bounded GETs and normalizers. No Windows, UI or Store dependencies."""

import asyncio
import json
import logging
import re
import threading
import time
from email.utils import parsedate_to_datetime
from functools import cache
from html import unescape
from urllib.parse import urlsplit

import httpx

from . import artwork, fx
from .models import CURRENCIES, Evidence, Money, News, Tag, fact, utc


# HTTPX logs full query strings at INFO. Drop only personal Steam request logs.
class _PrivateSteamLog(logging.Filter):
    def filter(self, record):
        return not any(
            isinstance(v, httpx.URL) and v.host == "api.steampowered.com" and "steamid" in v.params
            for v in record.args or ()
        )


logging.getLogger("httpx").addFilter(_PrivateSteamLog())

WEB = "https://api.steampowered.com/"
STORE = "https://store.steampowered.com/api/appdetails"
API = {
    "library": "IPlayerService/GetOwnedGames/v1/",
    "wishlist": "IWishlistService/GetWishlist/v1/",
    "news": "ISteamNews/GetNewsForApp/v2/",
    "schema": "ISteamUserStats/GetSchemaForGame/v2/",
    "progress": "ISteamUserStats/GetPlayerAchievements/v1/",
}


class Unavailable(Exception):
    def __init__(self, state, reason, retry=0, *, scope=None):
        self.state, self.reason, self.retry = state, reason, retry
        self.scope = scope or ("host" if state in ("offline", "rate_limited") else "source")


def retry_at(value, now):
    if not value:
        return 0
    try:
        if value.isdecimal():
            return now + int(value)
        return parsedate_to_datetime(value).timestamp()
    except (ValueError, TypeError, OverflowError):
        return 0


_tls_lock = threading.Lock()


@cache
def _cached_tls_context():
    # Trust configuration is process-wide, not account data. Preserve HTTPX's
    # certificate/environment policy, but do not reload it for every game.
    return httpx.create_ssl_context()


def tls_context():
    # Serialize the cold cache lookup as well as construction across worker threads.
    with _tls_lock:
        return _cached_tls_context()


tls_context.cache_clear = _cached_tls_context.cache_clear


def http_client():
    return httpx.AsyncClient(verify=tls_context(), follow_redirects=False, timeout=10)


async def fetch(source, profile, app, secret, now, *, before_start=None):
    if source == "fx":
        # The undated feed can already contain tomorrow's rate in Kazakhstan.
        day = fx.local_day(now)
        url, params = fx.RSS, {"fdate": day.strftime("%d.%m.%Y")}
    elif source == "store":
        url, params = STORE, dict(appids=app, cc=profile.country.lower(), l=profile.language)
    else:
        url = WEB + API[source]
        params = {}
        if source in ("library", "wishlist", "progress"):
            params["steamid"] = profile.steam_id
        if app:
            params["appid"] = app
        if source == "library":
            params.update(include_appinfo=1, include_played_free_games=1)
        if source == "news":
            params.update(count=100)
        if source in ("schema", "progress"):
            params["l"] = profile.language
    headers = {}
    if source in ("library", "schema", "progress"):
        if not secret:
            raise Unavailable("invalid_credentials", "missing_key")
        headers["x-webapi-key"] = secret
    # Cancellation closes the response and client before the owner's host slot exits.
    # Each request still has a fresh cookie/credential context; no new shared cache.
    # TLS/certificate discovery can block on Windows. It does not start HTTP I/O.
    client = await asyncio.to_thread(http_client)
    async with client:
        if before_start is not None:
            await before_start()
        async with client.stream("GET", url, params=params, headers=headers) as r:
            if r.status_code == 429:
                raise Unavailable("rate_limited", "http_429", retry_at(r.headers.get("Retry-After"), time.time()))
            if r.status_code in (401, 403):
                if headers:
                    raise Unavailable("invalid_credentials", "key_rejected", scope="account")
                raise Unavailable("privacy_limited" if source == "wishlist" else "unverified", "access_denied")
            if 400 <= r.status_code < 500:
                raise Unavailable("unverified", "resource_unavailable", scope="resource" if app else "source")
            if r.status_code != 200:
                raise Unavailable("offline", "http_error", retry_at(r.headers.get("Retry-After"), time.time()))
            body = bytearray()
            async for chunk in r.aiter_bytes(65536):
                if len(body) + len(chunk) > (256 * 1024 if source == "fx" else 8 * 1024**2):
                    raise Unavailable("unverified", "too_large")
                body.extend(chunk)
    if source == "fx":
        return await asyncio.to_thread(fx.parse_nbk, bytes(body), day)
    return await asyncio.to_thread(json.loads, body)


def number(value, low=0, high=4294967295):
    if type(value) != int or not low <= value <= high:
        raise ValueError("invalid_number")
    return value


def clean(value, limit=300):
    if not isinstance(value, str):
        raise ValueError("invalid_text")
    text = re.sub(r"<[^>]*>|\[/?[A-Za-z][^\]]*\]|\{STEAM_CLAN_LOC_IMAGE\}/\S+", " ", unescape(value))
    return " ".join(text.replace("\x00", "").split())[:limit]


def membership(source, raw):
    response = raw["response"]
    owned = source == "library"
    if not isinstance(response, dict):
        raise ValueError("invalid_response")
    if owned and "game_count" not in response:
        raise Unavailable("privacy_limited", "library_not_visible")
    if not owned and ("items" not in response or (response["items"] == [] and response.get("count") != 0)):
        raise Unavailable("unverified", "ambiguous_empty_response")
    items = response.get("games" if owned else "items", [])
    count = number(response["game_count"] if owned else response.get("count", len(items)))
    if (
        not isinstance(items, list)
        or len(items) != count
        or response.get("more")
        or response.get("next_cursor")
    ):
        raise ValueError("partial_response")
    result = {}
    for item in items:
        app = number(item["appid"], 1)
        if app in result:
            raise ValueError("duplicate")
        if owned:
            result[app] = dict(
                title=clean(item.get("name", "")) or None,
                minutes=number(item["playtime_forever"]) if "playtime_forever" in item else None,
                last=number(item.get("rtime_last_played", 0)) or None,
            )
        else:
            result[app] = dict(added=number(item.get("date_added", 0)) or None)
    return result


def store_item(raw, app, country):
    result = raw[str(app)]
    if result["success"] is not True:
        raise Unavailable("unverified", "store_unavailable")
    d = result["data"]
    if number(d["steam_appid"]) != app or not clean(d["name"]):
        raise ValueError("invalid_app")

    def tags(key):
        if key not in d:
            return None
        return [Tag(id=int(t["id"]), label=clean(t["description"])).model_dump() for t in d[key]]

    genres = tags("genres")
    release = d.get("release_date", {})
    soon = release.get("coming_soon")
    state = None
    if soon is True:
        state = "coming_soon"
    elif soon is False and d.get("type") == "game" and genres is not None:
        state = "early_access" if any(t["id"] == 70 for t in genres) else "released"
    cover, large = artwork.assets(d)
    price = d.get("price_overview")
    availability = "coming_soon" if soon is True else "released_unknown_price" if soon is False else None
    offer = None
    if d.get("is_free") is True:
        availability = "free"
    elif price is not None and d.get("type") == "game":
        currency = price["currency"]
        if currency != CURRENCIES[country]:
            raise Unavailable("unverified", "currency_mismatch")

        def money(key):
            value = number(price[key])
            if currency == "JPY":
                if value % 100:
                    raise ValueError("unexpected_scale")
                return Money(minor=value // 100, scale=0, currency=currency)
            return Money(minor=value, scale=2, currency=currency)

        offer = dict(
            current=money("final"),
            reference=money("initial") if price.get("initial") is not None else None,
            discount_pct=number(price["discount_percent"], 0, 100)
            if price.get("discount_percent") is not None
            else None,
        )
        if soon is not True:
            availability = "paid"
    return dict(
        title=clean(d["name"]),
        cover=cover,
        artwork=large,
        genres=genres,
        categories=tags("categories"),
        availability=availability,
        release=state,
        label=clean(release.get("date", "")) or None,
    ), offer


def achievements(raw, app, source, now):
    if source == "schema":
        d = raw["game"]
        if not isinstance(d.get("availableGameStats"), dict):
            raise Unavailable("unverified", "schema_not_reported")
        items = d["availableGameStats"].get("achievements", [])
    else:
        d = raw["playerstats"]
        if d["success"] is not True:
            raise Unavailable(
                "privacy_limited" if "private" in str(d.get("error")).lower() else "unverified",
                "progress_not_visible",
            )
        items = d["achievements"]
    if not isinstance(items, list):
        raise ValueError("invalid_list")
    result = {}
    for item in items:
        key = clean(item["name" if source == "schema" else "apiname"], 150)
        if not key or key in result:
            raise ValueError("invalid_id")
        if source == "schema":
            result[key] = dict(
                name=clean(item.get("displayName", "")) or None,
                description=clean(item.get("description", ""), 600) or None,
                hidden=bool(number(item["hidden"], 0, 1)) if "hidden" in item else None,
            )
        else:
            result[key] = dict(
                unlocked=bool(number(item["achieved"], 0, 1)), at=number(item.get("unlocktime", 0)) or None
            )
    return result


# maxlength makes Steam discard paragraph separators and clip mid-word.
# Keep the original boundaries until after stripping embeds and inline formatting.
_EMBED = re.compile(
    r"\[(img|video|previewyoutube|dynamiclink|previewtwitch|youtube)(?:[ =][^\]]*)?\].*?\[/\1\]",
    re.I | re.S,
)
_INLINE = re.compile(
    r"\[/?(?:b|i|u|s|strike|spoiler|url|color|size|code|noparse)(?:[ =][^\]]*)?\]"
    r"|</?(?:b|i|u|s|em|strong|span|a|code)(?:\s[^>]*)?>",
    re.I,
)
_BLOCK = re.compile(
    r"\[/?(?:\*|p|h[1-6]|br|hr|list|olist|quote|table|tr|th|td|carousel|img|video|dynamiclink|previewyoutube|expand|center|float|storepage|previewtwitch)(?:[ =][^\]]*)?\]"
    r"|</?[a-zA-Z][^>]*>|\{STEAM_CLAN_(?:LOC_)?IMAGE\}\S*|https?://clan\.[\w.]+/images/\S+",
    re.I,
)


def news_text(value, limit=300):
    if not isinstance(value, str):
        raise ValueError("invalid_text")
    plain = _EMBED.sub(" ", unescape(value))
    plain = _BLOCK.sub(" ", _INLINE.sub("", plain))
    plain = " ".join(plain.replace("\x00", "").split())
    if len(plain) <= limit:
        return plain
    return plain[:limit].rpartition(" ")[0].rstrip() + "…"


def publication_type(tags, title):
    if isinstance(tags, list):
        for tag, kind in (("patchnotes", "patch"), ("dlc", "dlc"), ("event", "event"), ("update", "update")):
            if tag in tags:
                return kind
    # Only an explicit, numbered release heading, never a mention in the body.
    if re.match(r"^(?:patch|hotfix|патч|хотфикс)\s+v?\d+(?:\.\d+)*\b", title, re.I):
        return "patch"
    if re.match(r"^(?:update|обновление)\s+v?\d+(?:\.\d+)*\b", title, re.I):
        return "update"
    return "announcement"


def announcements(raw, app, now):
    d = raw["appnews"]
    if number(d["appid"]) != app or not isinstance(d["newsitems"], list):
        raise ValueError("invalid_news")
    if len(d["newsitems"]) < min(number(d["count"]), 100):
        raise ValueError("incomplete_news")
    for item in d["newsitems"]:
        if item["feedname"] != "steam_community_announcements":
            continue
        gid = item["gid"]
        if number(item["appid"]) != app or not re.fullmatch("[0-9]{1,20}", gid):
            raise ValueError("invalid_announcement")
        url = item["url"]
        u = urlsplit(url)
        if (
            u.scheme != "https"
            or u.netloc not in {"steamstore-a.akamaihd.net", "store.steampowered.com"}
            or u.path != f"/news/externalpost/steam_community_announcements/{gid}"
            or u.query
            or u.fragment
        ):
            raise ValueError("unverified_url")
        published = utc(number(item["date"], 1))
        ev = Evidence(source="steam_news", observed_at=utc(now), source_at=published, url=url)
        title = news_text(item["title"])
        yield News(
            news_id="steam-" + gid,
            original_id=gid,
            app_ids=[app],
            title=title,
            excerpt=news_text(item.get("contents", ""), 600) or None,
            publisher=news_text(item.get("author", "")) or None,
            published_at=fact(published, ev),
            type=publication_type(item.get("tags"), title),
            url=url,
            evidence=ev,
        )
