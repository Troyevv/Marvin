"""Private, bounded name directory. Only a filtered page crosses the panel IPC."""
from __future__ import annotations

import json
import re
from threading import RLock
import time

KINDS = {"ships":"fleet", "stations":"stations", "module":"stations", "ware":"economy"}
LIMIT = 12


class Directory:
    def __init__(self):
        self.lock = RLock()
        self.pages = {}
        self.meta = {}
        self.updated = 0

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
            section = data.pop("directory", None)
            self.meta = data
            self.updated = time.monotonic()
            if not section:
                return
            kind, start = section["kind"], section["start"]
            if kind not in KINDS or type(start) is not int or not 0 <= start <= 8192 or start % 24:
                return
            total = min(8192, int(section["total"]))
            if not start or kind not in self.pages:
                self.pages[kind] = [total, {}] if kind not in self.pages else [total, self.pages[kind][1]]
            pages = self.pages[kind][1]
            rows = []
            for item in section["items"][:24]:
                if not re.fullmatch(r"[a-zA-Z0-9_-]{1,64}" if kind == "ware" else r"[1-9][0-9]{0,19}", item["key"]):
                    continue
                row = {key: str(item.get(key) or "")[:128] for key in
                       ("name", "code", "sector", "fleet", "key", "station", "ordinal")}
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
