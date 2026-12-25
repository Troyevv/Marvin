from marvin.core.contract import Manifest, Permission
from marvin.core.observations import OUTBOX_SCHEMA, EventKind, Facts

from .models import AppId, Evidence, Money, NewsType, Price

LIBRARY, ACTIVITY, WISHLIST, NEWS = GRANTS = tuple(
    f"steam_{key}_read" for key in ("library", "activity", "wishlist", "news")
)


class Release(Facts):
    app_id: AppId
    prior_state: str
    new_state: str
    evidence: Evidence


class Discount(Facts):
    app_id: AppId
    country: str
    currency: str
    price: Price
    episode_id: str
    evidence: Evidence


class Drop(Facts):
    app_id: AppId
    country: str
    currency: str
    previous: Money
    current: Money
    previous_observed_at: str
    episode_id: str
    evidence: Evidence


class Publication(Facts):
    news_id: str
    app_ids: list[AppId]
    news_type: NewsType
    title: str
    url: str
    evidence: Evidence


class Research(Facts):
    country: str
    task: str


KINDS = (
    EventKind("steam.research_requested", "games", WISHLIST, ("point",), Research, True),
    EventKind("steam.discount_started", "games", WISHLIST, ("entered",), Discount, True),
    EventKind("steam.price_dropped", "games", WISHLIST, ("point",), Drop, True),
    EventKind("steam.wishlist_released", "games", WISHLIST, ("point",), Release, True),
    EventKind("steam.official_news_published", "games", NEWS, ("point",), Publication, True),
)

SCHEMA = (
    0x4D5607,
    (
        (
            """CREATE TABLE sync(scope TEXT,source TEXT,app INTEGER,region TEXT,state TEXT,reason TEXT,
        observed REAL,attempt REAL,due REAL,failures INTEGER,revision INTEGER,
        PRIMARY KEY(scope,source,app,region))""",
            """CREATE TABLE membership(scope TEXT,source TEXT,app INTEGER,body TEXT,since REAL,
        PRIMARY KEY(scope,source,app))""",
            """CREATE TABLE metadata(scope TEXT,app INTEGER,region TEXT,body TEXT,price TEXT,baseline TEXT,
        observed REAL,PRIMARY KEY(scope,app,region))""",
            """CREATE TABLE achievement(scope TEXT,app INTEGER,source TEXT,body TEXT,observed REAL,
        PRIMARY KEY(scope,app,source))""",
            """CREATE TABLE prices(scope TEXT,app INTEGER,country TEXT,currency TEXT,at REAL,last_seen REAL,
        body TEXT,episode TEXT,checks TEXT,PRIMARY KEY(scope,app,country,currency,at))""",
            """CREATE TABLE news(scope TEXT,app INTEGER,gid TEXT,published REAL,body TEXT,seen INTEGER DEFAULT 0,
        PRIMARY KEY(scope,app,gid))""",
            """CREATE TABLE sessions(scope TEXT,device TEXT,id TEXT PRIMARY KEY,app INTEGER,state TEXT,
        started REAL,last REAL,processes TEXT,spans TEXT)""",
            "CREATE INDEX session_history ON sessions(scope,device,last)",
            """CREATE TABLE coverage(scope TEXT,device TEXT,start REAL,end REAL,PRIMARY KEY(scope,device,start))""",
            "CREATE TABLE fx(effective REAL PRIMARY KEY,nominal INTEGER,value TEXT,checked REAL)",
            "CREATE TABLE budget(host TEXT PRIMARY KEY,day INTEGER,count INTEGER,due REAL)",
            OUTBOX_SCHEMA,
            "CREATE TABLE event_scope(position INTEGER PRIMARY KEY AUTOINCREMENT,scope TEXT,source_id TEXT UNIQUE,grant_id TEXT)",
        ),
        (
            "CREATE INDEX prices_retention ON prices(last_seen)",
            "CREATE TABLE maintenance(name TEXT PRIMARY KEY,due REAL NOT NULL)",
        ),
    ),
)

DESCRIPTOR = Manifest(
    "steam",
    1,
    ("library", "activity", "wishlist", "news"),
    schema=SCHEMA,
    default_enabled=False,
    provider="marvin.steam.module",
    event_kinds=KINDS,
    permissions=tuple(
        Permission(g, title, "read")
        for g, title in zip(
            GRANTS,
            (
                "Библиотека и достижения Steam",
                "Наблюдаемые игровые сессии Steam",
                "Желаемое, цены и оценка бюджета Steam",
                "Официальные новости Steam",
            ),
        )
    ),
    ui=("Steam", "Steam", "Библиотека, желаемое, активность и новости", "STEAM", "media-games"),
)
