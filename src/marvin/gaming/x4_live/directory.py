"""One rotating ownership index for the local picker and authorized Gateway pages."""
from __future__ import annotations

import json
import re
from threading import RLock
import time
from uuid import uuid4

from ..protocol.x4 import OwnershipPage, PropertyEntry

KINDS = {"ships":"fleet", "stations":"stations", "module":"stations", "ware":"economy"}
LIMIT = 12


def fleets(rows):
    # The X4 property tree uses root ships, not fleet names or fleet-unit flags alone.
    parents = {r["commander"] for r in rows.values() if r["commander"]}
    leaders = {k:k for k,r in rows.items() if not r["commander"] and (r["lead"] or k in parents)}
    counts = dict.fromkeys(leaders, 0)
    names = {k:rows[k]["fleet"] for k in leaders}
    unresolved = {}
    resolved = True
    # Memoize the terminal ship (or lack of one) even for cycles and broken paths.
    for key, row in rows.items():
        path = set()
        node = key
        while node in rows and node not in leaders and node not in path:
            path.add(node)
            node = rows[node]["commander"]
        lead = leaders.get(node)
        leaders.update(dict.fromkeys(path, lead))
        if lead:
            counts[lead] += 1
            if row["fleet"] and not names[lead]:
                names[lead] = row["fleet"]
        elif node in path or row["fleet"]:
            resolved = False
            if row["fleet"]:
                unresolved.setdefault(row["fleet"], key)
    # A name alone is a discovery hint, never a command target or verified membership.
    known = set(names.values())
    hints = {key:name for name,key in unresolved.items() if name not in known}
    return leaders, counts, hints, names, resolved


class Directory:
    def __init__(self):
        self.lock = RLock()
        self.pages = {}
        self.meta = {}
        self.updated = 0
        self.counts = {}
        self.seen = {}

    def listen(self, pipe):
        with pipe:
            while line := pipe.readline(131073):
                if len(line) > 131072:
                    return
                try:
                    self.accept(json.loads(line))
                except (KeyError, ValueError, TypeError, AttributeError, RecursionError):
                    continue

    def accept(self, data):
        with self.lock:
            if any(self.meta.get(k) != data.get(k) for k in ("session","epoch")):
                self.pages.clear()
                self.counts.clear()
                self.seen.clear()
            section = data.pop("directory", None)
            self.meta = data
            self.updated = time.monotonic()
            if not section:
                return
            kind, start = section["kind"], section["start"]
            if kind not in KINDS or type(start) is not int or not 0 <= start <= 8192 or start % 24:
                return
            total = min(8192, int(section["total"]))
            expected = int(section.get("expected", total))
            if total < 0 or expected < total:
                return
            if (total, expected) != self.counts.get(kind):
                self.pages[kind] = [total, {}]
                self.counts[kind] = total, expected
            self.seen[kind] = self.updated
            pages = self.pages[kind][1]
            rows = []
            for item in section["items"][:24]:
                if not re.fullmatch(r"[a-zA-Z0-9_-]{1,64}" if kind == "ware" else r"[1-9][0-9]{0,19}", item["key"]):
                    continue
                row = {key: str(item.get(key) or "")[:128] for key in
                       ("name", "code", "sector", "fleet", "key", "station", "ordinal")}
                if kind == "ships":
                    for field in ("ship_class", "purpose", "commander"):
                        row[field] = str(item.get(field) or "")[:128]
                    row["lead"] = item.get("lead") is True
                if row["name"]:
                    rows.append(row)
            pages[start] = rows
            for offset in list(pages):
                if offset >= total:
                    del pages[offset]

    def search(self, kind, query, page, readable, session):
        category = "ships" if kind == "fleet" else kind
        if KINDS.get(category) not in readable or not session:
            return {}
        with self.lock:
            if self.meta.get("session") != session or time.monotonic() - self.updated > 5:
                return {}
            total, chunks = self.pages.get(category, (0, {}))
            rows = {r["key"]: r for chunk in chunks.values() for r in chunk}
        words = query.casefold().split()
        def match(row):
            if kind == "fleet" and not row["fleet"]:
                return False
            text = " ".join(row[k] for k in ("name", "code", "sector", "fleet")).casefold()
            return all(w in text for w in words)
        matches = sorted((r for r in rows.values() if match(r)),
                         key=lambda r: (r["fleet"] if kind == "fleet" else "", r["name"], r["code"], r["key"]))
        start = page * LIMIT
        return dict(kind=kind, query=query, page=page, total=total, loaded=len(rows), count=len(matches),
                    more=start+LIMIT < len(matches), items=matches[start:start+LIMIT], session=session)

    def catalog(self, reg, item, point, query, generation):
        filters = query.x4
        category = "stations" if filters.kind == "stations" else "ships"
        if item.target.stream != KINDS[category] or category == "stations" and (
                filters.ship_class or filters.fleet_id or filters.purpose):
            raise ValueError("invalid_argument")
        with self.lock:
            if (self.meta.get("session") != point.session or self.meta.get("epoch") != point.stream_epoch
                    or self.meta.get("failure") or category not in self.pages
                    or time.monotonic() - self.seen[category] > 10):
                raise ValueError("source_unavailable")
            expected = self.counts[category][1]
            rows = {r["key"]: r for page in self.pages[category][1].values() for r in page}

        complete = len(rows) == expected
        leaders, counts, hints, names = {}, {}, {}, {}
        if category == "ships":
            leaders, counts, hints, names, resolved = fleets(rows)
            if filters.kind == "fleets" or filters.fleet_id:
                complete &= resolved
        words = (filters.search or "").casefold().split()

        def matches(key):
            row = rows[key]
            if filters.kind == "fleets" and key not in counts:
                if key not in hints or filters.fleet_id or filters.sector or filters.ship_class or filters.purpose:
                    return False
                return all(word in hints[key].casefold() for word in words)
            if filters.fleet_id and filters.fleet_id != leaders.get(key):
                return False
            for field in ("ship_class", "purpose", "sector"):
                value = getattr(filters, field)
                if value and value.casefold() != row[field].casefold():
                    return False
            if words:
                text = " ".join([row["key"], row["name"], row["code"], row["fleet"], row["sector"],
                                 names.get(leaders.get(key), "")]).casefold()
                return all(word in text for word in words)
            return True

        # Keyset pagination stays usable while ships change sectors during a scan.
        scope = ("x4", query.model_dump_json(exclude={"cursor"}), generation, item.epoch,
                 point.world(), point.stream_epoch)
        reverse = query.direction == "desc"
        keys = sorted((int(k) for k in rows if matches(k)), reverse=reverse)
        matched = len(keys)
        cursor = None
        with reg.lock:
            if query.cursor:
                saved = reg.cursors.get(query.cursor)
                if not saved or saved[0] != scope or time.monotonic() >= saved[2]:
                    raise ValueError("cursor_expired")
                keys = [k for k in keys if (k < saved[1] if reverse else k > saved[1])]
            size = min(query.limit, 20)
            if len(keys) > size:
                cursor = uuid4().hex
                if len(reg.cursors) >= 512:
                    del reg.cursors[next(iter(reg.cursors))]
                reg.cursors[cursor] = (scope, keys[size-1], time.monotonic()+600)

        entries = []
        for number in keys[:size]:
            key = str(number)
            row = rows[key]
            lead = leaders.get(key)
            if filters.kind == "fleets" and key in hints:
                entries.append(PropertyEntry(name=hints[key], fleet_name=hints[key]))
                continue
            entries.append(PropertyEntry(name=row["name"], code=row["code"] or None, sector=row["sector"] or None,
                station_id=key if category == "stations" else None, ship_id=key if category == "ships" else None,
                commander_id=row.get("commander") or None, ship_class=row.get("ship_class") or None,
                purpose=row.get("purpose") or None, fleet_id=lead, fleet_name=row["fleet"] or names.get(lead) or None,
                members=counts.get(key) if filters.kind == "fleets" else None))
        return OwnershipPage(kind=filters.kind, expected=expected, loaded=len(rows), matched=matched,
                             complete=complete, entries=entries), cursor
