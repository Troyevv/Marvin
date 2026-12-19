"""Read only selected Windows libraries. Persist process identities, never paths."""

import hashlib
import json
import os
import re
from collections import defaultdict
from datetime import timedelta
from pathlib import Path
from uuid import uuid4

import psutil

from .models import Bucket, Evidence, GameStats, Session, Stats, fact, utc
from .sync import record, replace_members


def active_account():
    if os.name != "nt":
        return None
    import winreg

    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Software\Valve\Steam\ActiveProcess") as key:
            user = winreg.QueryValueEx(key, "ActiveUser")[0]
            pid = winreg.QueryValueEx(key, "pid")[0]
        if user and psutil.Process(pid).name().lower() == "steam.exe":
            return str(76561197960265728 + user)
    except (OSError, psutil.Error):
        pass
    return None


def installations(folders, titles=None):
    games = {}
    for folder in folders:
        root = Path(folder)
        if not root.is_absolute() or str(root).startswith("\\\\"):
            raise ValueError("invalid_library")
        root = root.resolve(strict=True)
        apps = (root / "steamapps").resolve(strict=True)
        if apps.parent != root:
            raise ValueError("invalid_library")
        for manifest in apps.iterdir():
            match = re.fullmatch(r"appmanifest_(\d+)\.acf", manifest.name)
            if not match:
                continue
            if manifest.resolve().parent != apps or manifest.stat().st_size > 1024 * 1024:
                raise ValueError("invalid_manifest")
            text = manifest.read_text("utf-8-sig")
            fields = dict(re.findall(r'^\s*"(appid|installdir|StateFlags|name)"\s+"([^"]+)"', text, re.M | re.I))
            fields = {k.lower(): v for k, v in fields.items()}
            if fields["appid"] != match[1] or not text.rstrip().endswith("}"):
                raise ValueError("partial_manifest")
            flags = fields.get("stateflags", "")
            if not re.fullmatch(r"[0-9]{1,10}", flags) or int(flags) > 0xFFFFFFFF:
                raise ValueError("invalid_manifest")
            if int(flags) & 4:
                base = apps / "common"
                folder = fields["installdir"]
                if Path(folder).name != folder or folder in {".", ".."}:
                    raise ValueError("invalid_directory")
                game = (base / folder).resolve(strict=True)
                if game.parent != base or game in games:
                    raise ValueError("ambiguous_directory")
                app = int(match[1])
                games[game] = app
                if titles is not None:
                    titles[app] = " ".join(fields.get("name", "").split())[:220] or f"AppID {app}"
    return games


def scan(profile, titles=None):
    if active_account() != profile.steam_id:
        raise ValueError("account_unconfirmed")
    try:
        paths = installations(profile.folders, titles)
    except OSError:
        raise ValueError("library_unavailable") from None
    except (KeyError, UnicodeError):
        raise ValueError("invalid_manifest") from None
    live = defaultdict(list)
    boot = round(psutil.boot_time())
    for proc in psutil.process_iter():
        try:
            name = proc.name().lower()
            if "launcher" in name or name in {
                "steam.exe",
                "gameoverlayui.exe",
                "steamwebhelper.exe",
                "unitycrashhandler64.exe",
            }:
                continue
            exe = proc.exe()
            if not exe:
                continue
            path = Path(exe).resolve()
            app = next((paths[d] for d in path.parents if d in paths), None)
            if not app or not any(p.name().lower() == "steam.exe" for p in proc.parents()):
                continue
            identity = f"{boot}:{proc.pid}:{proc.create_time()}"
            live[app].append(hashlib.sha256(identity.encode()).hexdigest())
        except (psutil.Error, OSError):
            continue
    if active_account() != profile.steam_id:
        raise ValueError("account_changed")
    return set(paths.values()), live


def sample(db, c, device, now, installed, live, continuous):
    db.execute("BEGIN IMMEDIATE")
    scope = c.scope
    last = db.execute("SELECT max(end) FROM coverage WHERE scope=? AND device=?", (scope, device)).fetchone()[
        0
    ]
    if last and now <= last:
        raise ValueError("clock_changed")
    continuous = continuous and last is not None and now - last <= 10
    if continuous:
        db.execute(
            "UPDATE coverage SET end=? WHERE scope=? AND device=? AND end=?", (now, scope, device, last)
        )
    else:
        db.execute("INSERT INTO coverage VALUES (?,?,?,?)", (scope, device, now, now))
    active = dict(live)
    closed = []
    selected = min(live, default=None)
    session = None
    for r in db.execute(
        "SELECT * FROM sessions WHERE scope=? AND device=? AND state='running'", (scope, device)
    ).fetchall():
        app = r["app"]
        if not set(active.get(app, ())).intersection(json.loads(r["processes"])):
            state = "completed" if continuous else "interrupted"
            db.execute("UPDATE sessions SET state=? WHERE id=?", (state, r["id"]))
            closed.append(app)
            continue
        if app == selected:
            session = app, r["id"]
        spans = json.loads(r["spans"])
        if continuous and r["last"] == last:
            spans[-1][1] = now
        else:
            spans.append([now, now])
        db.execute(
            "UPDATE sessions SET last=?,processes=?,spans=? WHERE id=?",
            (now, json.dumps(active.pop(app)), json.dumps(spans), r["id"]),
        )
    for app, processes in active.items():
        identifier = str(uuid4())
        if app == selected:
            session = app, identifier
        db.execute(
            "INSERT INTO sessions VALUES (?,?,?,?,'running',?,?,?,?)",
            (scope, device, identifier, app, now, now, json.dumps(processes), json.dumps([[now, now]])),
        )

    replace_members(db, c, "installed", {app: {} for app in installed}, now)
    record(db, c, "activity", 0, now)
    return closed, session


def merged(spans, start, end):
    result = []
    for a, b in sorted(spans):
        a, b = max(a, start), min(b, end)
        if b <= a:
            continue
        if result and result[-1][1] >= a:
            result[-1][1] = max(result[-1][1], b)
        else:
            result.append([a, b])
    return result


def gaps(spans, start, end):
    result = []
    for a, b in merged(spans, start, end):
        if start < a:
            result.append({"from": utc(start), "to": utc(a)})
        start = b
    if start < end:
        result.append({"from": utc(start), "to": utc(end)})
    return result


def sessions(db, c, device, start, end, game, state=None):
    rows = db.execute(
        """SELECT * FROM sessions WHERE scope=? AND device=? AND last>=? AND started<?
        AND (? IS NULL OR app=?) AND (? IS NULL OR state=?) ORDER BY started DESC,id""",
        (c.scope, device, start, end, game, game, state, state),
    ).fetchall()
    return [(row, json.loads(row["spans"])) for row in rows]


def session(row, spans):
    start, last = row["started"], row["last"]
    holes = gaps(spans, start, last)
    ended = row["state"] == "completed"
    return Session(
        session_id=row["id"],
        game_key=f"steam:{row['app']}",
        device_id=row["device"],
        state=row["state"],
        started_at=fact(utc(start), Evidence(source="windows_process", observed_at=utc(start))),
        ended_at=fact(
            utc(last) if ended else None,
            Evidence(source="windows_process", observed_at=utc(last)),
            "not_observed",
        ),
        last_seen_at=utc(last),
        observed_seconds=int(sum(b - a for a, b in spans)),
        coverage_gaps=holes,
        evidence_quality="partial" if holes or row["state"] == "interrupted" else "confirmed",
    )


def stats(db, c, device, start, end, game, bucket):
    coverage = [
        tuple(row)
        for row in db.execute(
            "SELECT start,end FROM coverage WHERE scope=? AND device=? ORDER BY start", (c.scope, device)
        )
    ]
    if not merged(coverage, start, end):
        return None
    rows = sessions(db, c, device, start, end, game)

    def totals(rows, a, b):
        spans = merged([span for _, items in rows for span in items], a, b)
        return dict(
            session_count=sum(a <= r["started"] < b for r, _ in rows),
            observed_seconds=int(sum(y - x for x, y in spans)),
        )

    groups = defaultdict(list)
    for r, spans in rows:
        groups[r["app"]].append((r, spans))
    games = [GameStats(game_key=f"steam:{k}", **totals(v, start, end)) for k, v in groups.items()]
    buckets = []
    a = start
    while a < end:
        day = utc(a).replace(hour=0, minute=0, second=0, microsecond=0)
        b = min(end, (day + timedelta(days=1 if bucket == "day" else 7 - day.weekday())).timestamp())
        if merged(coverage, a, b):
            buckets.append(Bucket(**{"from": utc(a)}, to=utc(b), **totals(rows, a, b)))
        a = b
    return Stats(
        **totals(rows, start, end),
        scope_from=utc(start),
        scope_to=utc(end),
        coverage_from=utc(coverage[0][0]),
        by_bucket=buckets,
        coverage_gaps=gaps(coverage, start, end),
        top_games=sorted(games, key=lambda x: (-x.observed_seconds, x.game_key))[:10],
    )
