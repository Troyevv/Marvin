"""Only observed playback goes to disk. UTC milliseconds, half-open intervals."""

from collections import defaultdict
from datetime import datetime, timedelta
from hashlib import sha256
from uuid import uuid4


class Observer:
    def __init__(self):
        self.last = None
        self.track = None
        self.play = None
        self.repeated = False
        self.saved_cover = None

    def observe(self, store, track, playing, position, stamp, game=None, rate=1., repeat=False):
        identity = track["title"], track["artist"], track["album"]
        if self.track != identity:
            self.track, self.last, self.play = identity, None, None
            self.repeated = False
            self.saved_cover = None
        if not playing or not identity[0] or position is None or not rate or rate <= 0:
            self.last = None
            return False
        previous = self.last
        if previous and stamp <= previous[0]:
            return False
        self.last = stamp, position, game, rate
        if not previous:
            return False
        start, before, prior_game, prior_rate = previous
        elapsed = stamp - start
        progress = (position - before) / rate
        if elapsed > 15000 or rate != prior_rate:
            return False
        duration = track.get("duration")
        if (repeat and duration and before > duration * .9 and position < duration * .1
                and abs((duration-before+position)/rate - elapsed) < 400):
            self.play, self.repeated = None, True
            return False
        if progress <= 0 or abs(progress - elapsed) > min(750, 100 + elapsed * .15):
            return False
        if not self.play:
            self.play = uuid4().hex
        end = start + min(elapsed, round(progress))
        if end <= start:
            return False
        title = game[0] if game and game == prior_game else ""

        def save(db):
            if not db.execute("SELECT collecting FROM settings").fetchone()[0]:
                return False
            if track.get("jpeg") and track.get('cover') != self.saved_cover:
                db.execute("INSERT OR IGNORE INTO artwork VALUES (?,?)", (track["cover"], track["jpeg"]))
            db.execute("INSERT OR IGNORE INTO plays VALUES (?,?,?,?,?,?)",
                       (self.play, *identity, track.get("cover", ""), self.repeated))
            if track.get("cover") and track["cover"] != self.saved_cover:
                db.execute("UPDATE plays SET cover=? WHERE id=? AND cover=''", (track["cover"], self.play))
            row = db.execute("SELECT start,end,game FROM spans WHERE play=? ORDER BY start DESC LIMIT 1",
                             (self.play,)).fetchone()
            if row and row[1] == start and row[2] == title:
                db.execute("UPDATE spans SET end=? WHERE play=? AND start=?", (end, self.play, row[0]))
            else:
                db.execute("INSERT OR IGNORE INTO spans VALUES (?,?,?,?)", (self.play, start, end, title))
            return True

        stored = store.run(save)
        if stored:
            self.saved_cover = track.get("cover")
        return stored


def clear(db):
    for table in ("spans", "plays", "artwork"):
        db.execute(f"DELETE FROM {table}")


def bounds(period, anchor):
    date = datetime.fromisoformat(anchor) if anchor else datetime.now()
    day = date.replace(hour=0, minute=0, second=0, microsecond=0)
    if period == "all":
        return 0, 2**53-1
    if period == "week":
        first = day - timedelta(days=day.weekday())
        last = first + timedelta(days=7)
    elif period == "month":
        first = day.replace(day=1)
        last = (first + timedelta(days=32)).replace(day=1)
    elif period == "year":
        first = day.replace(month=1, day=1)
        last = first.replace(year=first.year+1)
    else:
        first, last = day, day + timedelta(days=1)
    return int(first.timestamp()*1000), int(last.timestamp()*1000)


def key(*parts):
    return sha256(repr(parts).encode()).hexdigest()[:32]


class Total:
    """Input ordered by start. Attribute overlap at most once within each group."""

    def __init__(self, **details):
        self.end = self.ms = 0
        self.plays = set()
        self.details = details

    def add(self, play, start, end, cover):
        fresh = max(start, self.end)
        self.ms += max(0, end-fresh)
        self.end = max(end, self.end)
        self.plays.add(play)
        if cover:
            self.details["cover"] = cover
        return fresh

    def row(self):
        return dict(self.details, ms=self.ms, count=len(self.plays))


def rank(groups):
    return sorted((v.row() for v in groups.values()), key=lambda r: (-r["ms"], r["name"].casefold(), r["id"]))


def report(store, period="month", anchor="", section="tracks", filters=None, offset=0):
    lo, hi = bounds(period, anchor)
    groups = {name: {} for name in ("artists", "albums", "tracks", "games", "history")}
    total = Total()
    hours, weekdays, months = [0]*24, [0]*7, [0]*12
    days, weeks = defaultdict(int), defaultdict(int)
    filters = filters or {}
    with store.reader() as db:
        db.execute("BEGIN")
        years = set()
        for start, end in db.execute("SELECT start,end FROM spans"):
            years.update((datetime.fromtimestamp(start/1000).year, datetime.fromtimestamp((end-1)/1000).year))
        rows = db.execute("""SELECT start,end,game,id,title,artist,album,cover,repeated
            FROM spans JOIN plays ON plays.id=spans.play WHERE end>? AND start<? ORDER BY start,id""", (lo, hi))
        for start, end, game, play, title, artist, album, cover, repeated in rows:
            start, end = max(lo, start), min(hi, end)
            ids = dict(artists=key(artist), albums=key(artist, album), tracks=key(artist, album, title),
                       games=key(game), history=play)
            if any(ids[k] != v for k, v in filters.items()):
                continue
            for kind, name in (("artists", artist), ("albums", album), ("tracks", title),
                               ("games", game), ("history", title)):
                if not name:
                    continue
                group = groups[kind]
                item = ids[kind]
                if item not in group:
                    detail = dict(id=item, name=name, artist=artist if kind in {"tracks","albums","history"} else "")
                    if kind == "history":
                        detail.update(start=start, repeated=bool(repeated), track=ids["tracks"])
                    group[item] = Total(**detail)
                group[item].add(play, start, end, cover)
            cursor = total.add(play, start, end, cover)
            while cursor < end:
                local = datetime.fromtimestamp(cursor/1000)
                next_hour = cursor + 3600000 - ((local.minute*60+local.second)*1000 + cursor%1000)
                stop = min(end, next_hour)
                ms = stop - cursor
                day = local.date()
                days[day.isoformat()] += ms
                weeks[(day-timedelta(days=day.weekday())).isoformat()] += ms
                hours[local.hour] += ms
                weekdays[local.weekday()] += ms
                months[local.month-1] += ms
                cursor = stop
    history = sorted((v.row() for v in groups.pop("history").values()), key=lambda r: (-r["start"], r["id"]))
    lists = {kind: rank(values) for kind, values in groups.items()}
    lists["history"] = history
    page = lists[section]
    records = [dict(period=p, date=d, ms=values[d]) for p, values in (("day", days), ("week", weeks))
               if values for d in [max(values, key=values.get)]]
    return dict(total.row(), unique=len(lists["tracks"]), hours=hours, weekdays=weekdays, months=months,
                years=sorted(years, reverse=True), records=records, section=section,
                rows=page[offset:offset+25], size=len(page), offset=offset,
                **{name: items[:5] for name, items in lists.items()})
