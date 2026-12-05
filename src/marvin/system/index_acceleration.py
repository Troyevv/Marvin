"""Bridge from one explicitly authorized NTFS enumeration to the user's existing index."""

from dataclasses import dataclass, field
from contextlib import closing
from collections import OrderedDict
from functools import lru_cache
import os
import threading
import time

import pysqlite3 as sql

from .file_scope import filesystem_errors, volume_guid
from . import index_helper


@lru_cache(maxsize=32)
def _fixed_ntfs(root, guid):
    import win32api
    import win32file

    with filesystem_errors():
        return win32file.GetDriveType(str(root)) == 3 and win32api.GetVolumeInformation(str(root))[-1].upper() == "NTFS"


@dataclass
class Run:
    token: str
    epoch: int
    target: tuple
    guid: str
    requested: float = field(default_factory=time.monotonic)
    cancelled: threading.Event = field(default_factory=threading.Event)
    state: str = "awaiting_uac"
    timing: dict = field(default_factory=dict)
    candidates: list = field(default_factory=list)
    group_heads: dict = field(default_factory=dict)
    group_weights: dict = field(default_factory=dict)
    folders: list = field(default_factory=list)
    pending: dict = field(default_factory=dict)
    empty: dict = field(default_factory=dict)
    listing_tickets: dict = field(default_factory=dict)
    listings: OrderedDict = field(default_factory=OrderedDict)
    listed_names: int = 0
    journal: str | None = None
    final_usn: int | None = None
    thread: threading.Thread | None = None


def select_tickets(db, token):
    """Bind empty-directory certificates to shallow work already pending at launch."""
    state = db.execute("SELECT paused,mechanism,journal FROM roots WHERE scope=?", (token,)).fetchone()
    if state is None or state[0]:
        raise ValueError("scope_not_active")
    if state[1] != "usn" or state[2] is None:
        return None, {}
    tickets = db.execute("""SELECT p.path,n.fid,p.rowid,p.serial FROM pending AS p
        JOIN nodes AS n ON n.scope=p.scope AND n.path=p.path AND n.directory=1
        WHERE p.scope=? AND p.deep=0
          AND NOT EXISTS(SELECT 1 FROM nodes c WHERE c.scope=p.scope AND c.parent=p.path)
          AND NOT EXISTS(SELECT 1 FROM inaccessible i WHERE i.scope=p.scope AND i.path=p.path)
        ORDER BY p.rowid LIMIT 32768""", (token,))
    return state[2], {p: (fid, rowid, serial) for p, fid, rowid, serial in tickets}


def retire_verified(db, token, journal, empty):
    # Only the ordinary index worker retires tickets. A requeued, dirtied, moved,
    # inaccessible or populated directory always keeps its normal reconciliation.
    db.executemany("""DELETE FROM pending WHERE scope=?1 AND path=?2 AND rowid=?4 AND serial=?5 AND deep=0
        AND EXISTS(SELECT 1 FROM roots WHERE scope=?1 AND paused=0 AND mechanism='usn'
                   AND journal=?6 AND position<=?7)
        AND EXISTS(SELECT 1 FROM nodes WHERE scope=?1 AND path=?2 AND directory=1 AND fid=?3)
        AND NOT EXISTS(SELECT 1 FROM nodes WHERE scope=?1 AND parent=?2)
        AND NOT EXISTS(SELECT 1 FROM inaccessible WHERE scope=?1 AND path=?2)""",
        [(token, p, fid, rowid, serial, journal, cut) for p, (fid, rowid, serial, cut) in empty])


class IndexAcceleration:
    def __init__(self, index):
        self.index = index
        self.lock = threading.RLock()
        self.run = None

    def eligible(self, token):
        if os.name != "nt":
            return False
        root, _ = self.index.scope.current(token)
        guid = self.index.scope.volumes.get(token)
        if root != root.parent or not root.drive.endswith(":") or not guid:
            return False
        try:
            return _fixed_ntfs(root, guid)
        except (ValueError, OSError):
            return False

    def _current(self, token, epoch):
        r = self.run
        return r if r and (r.token, r.epoch) == (token, epoch) and not r.cancelled.is_set() else None

    def status(self, token, epoch):
        if not self.eligible(token):
            return None
        with self.lock:
            if r := self._current(token, epoch):
                return dict(state=r.state, **r.timing)
        from .index_helper_target import helper_available
        return {"state": "available" if helper_available() else "not_installed"}

    def candidates(self, token, epoch):
        with self.lock:
            if not (r := self._current(token, epoch)):
                return []
            # Largest files plus representation from different top-level folders.
            # All paths/sizes are read again under the current token before publication.
            groups = sorted(r.group_heads, key=r.group_weights.get, reverse=True)[:16]
            heads = [r.group_heads[group] for group in groups]
            records = [*heads, *r.candidates]
            return list({row["path"]: row for row in records}.values())[:32]

    def folder_candidates(self, token, epoch):
        with self.lock:
            r = self._current(token, epoch)
            return [dict(path=path, _fid=fid) for _, path, fid in r.folders] if r else []

    def published(self, token, epoch, paths, *, folder_paths=(), aggregate_seconds=0.0):
        with self.lock:
            r = self._current(token, epoch)
            if not r:
                return
            if aggregate_seconds:
                r.timing["aggregate_seconds"] = r.timing.get("aggregate_seconds", 0.0) + aggregate_seconds
            if folder_paths and "first_folder_seconds" not in r.timing:
                allowed = {p for _, p, _ in r.folders}
                if allowed.intersection(folder_paths):
                    r.timing["first_folder_seconds"] = time.monotonic() - r.requested
                    r.timing.setdefault("first_report_seconds", r.timing["first_folder_seconds"])
            if paths and "first_report_seconds" not in r.timing:
                sent = {c["path"] for c in self.candidates(token, epoch)}
                if sent.intersection(paths):
                    r.timing["first_report_seconds"] = time.monotonic() - r.requested

    def cancel(self, token=None):
        with self.lock:
            r = self.run
            if r and (token is None or r.token == token):
                r.cancelled.set()
                self.run = None
                return r.thread
        return None

    def start(self, token):
        index = self.index
        epoch = index.permit(token)
        if not self.eligible(token) or not index.database_ready.is_set():
            raise ValueError("unsupported_volume")
        # No admin operation is reachable from an index status read or from MCP.
        with index.scope.pinned_listing(".", token) as (root, _):
            device, fid = index.scope.identity_for(token)
            guid = index.scope.volumes[token]
            if volume_guid(root) != guid or str(root).casefold() not in {p.casefold() for p in index.scope.fixed_disks()}:
                raise ValueError("stale_volume")
        from .index_helper_target import helper_available
        if not helper_available():
            raise ValueError("helper_unavailable")
        with closing(sql.connect(index.path.as_uri() + "?mode=ro", uri=True, timeout=1)) as db:
            db.execute("BEGIN")
            journal, tickets = select_tickets(db, token)
            listing_tickets = {}
            if journal is not None:
                rows = db.execute("""SELECT p.path,n.fid,p.rowid,p.serial,p.deep FROM pending p
                    JOIN nodes n ON n.scope=p.scope AND n.path=p.path AND n.directory=1
                    WHERE p.scope=? ORDER BY p.rowid LIMIT 32768""", (token,))
                listing_tickets = {p: (fid, rowid, serial, deep) for p, fid, rowid, serial, deep in rows}
        with index.lock:
            if any(t == token and a in ("pause", "cancel") for t, _, a in index.commands):
                raise ValueError("scope_not_active")
            with closing(sql.connect(index.path.as_uri() + "?mode=ro", uri=True, timeout=1)) as db:
                active = db.execute("SELECT paused FROM roots WHERE scope=?", (token,)).fetchone()
            if not active or active[0]:
                raise ValueError("scope_not_active")
            index.permit(token, epoch)
            with self.lock:
                if self.run and self.run.thread.is_alive():
                    raise ValueError("busy")
                r = Run(token, epoch, (root.drive[0].upper(), device, fid), guid, journal=journal,
                        pending=tickets, listing_tickets=listing_tickets)
                self.run = r
                denied = sorted(map(str, index.scope.protected | index.scope.private_roots))
                r.thread = threading.Thread(target=self._read, args=(r, denied), name="system-ntfs-overview", daemon=True)
                r.thread.start()

    def _read(self, r, denied):
        index = self.index
        def authorize():
            if r.cancelled.is_set():
                raise ValueError("cancelled")
            index.permit(r.token, r.epoch)

        def started():
            with self.lock:
                authorize()
                r.state = "scanning"

        def receive(name, fid, size, allocated, directory, empty=False, children=None, fence=None):
            if directory and not empty and children is None:
                return
            # Only accept paths permitted by the current profile. The native
            # process has already used the originating token to check every leaf.
            try:
                path = index.scope.path(name, r.token)
            except ValueError:
                return
            root, _ = index.scope.current(r.token)
            relative = str(path.relative_to(root))
            group = path.relative_to(root).parts[0] if path.parent != root else "."
            start = time.perf_counter()
            with self.lock:
                if r.cancelled.is_set():
                    raise ValueError("cancelled")
                if empty:
                    if (ticket := r.pending.pop(relative, None)) and ticket[0] == fid and fence and r.journal and fence[0] == r.journal:
                        r.empty[relative] = (*ticket, fence[1])
                elif children is not None:
                    if not children:
                        return
                    # Use the full live directory for selection. Its sum is private:
                    # the report revalidates the current listing before returning a size.
                    total = sum(child[2] for child in children)
                    if len(r.folders) < 16 or total > r.folders[-1][0]:
                        r.folders.append((total, relative, fid))
                        r.folders.sort(reverse=True)
                        del r.folders[16:]
                    if not r.journal or not fence:
                        return
                    baseline = r.listing_tickets.get(relative)
                    if baseline and baseline[0] != fid:
                        return
                    # For future tickets the worker must prove continuity from
                    # the captured pre-listing USN. Bound outstanding records
                    # independently of the number of directories on the volume.
                    if relative in r.listings:
                        return
                    while len(r.listings) >= 4096 or r.listed_names + len(children) > 32768:
                        _, previous = r.listings.popitem(last=False)
                        r.listed_names -= len(previous[2])
                    r.listings[relative] = (baseline, fid, children, *fence)
                    r.listed_names += len(children)
                else:
                    row = dict(path=relative, bytes=size, allocated=allocated, _fid=fid)
                    if len(r.candidates) < 32 or size > r.candidates[-1]["bytes"]:
                        r.candidates.append(row)
                        r.candidates.sort(key=lambda x: -x["bytes"])
                        del r.candidates[32:]
                    if group in r.group_heads or len(r.group_heads) < 4096:
                        r.group_weights[group] = r.group_weights.get(group, 0) + size
                        if group not in r.group_heads or size > r.group_heads[group]["bytes"]:
                            r.group_heads[group] = row
                r.timing["aggregate_seconds"] = r.timing.get("aggregate_seconds", 0) + time.perf_counter() - start

        try:
            with filesystem_errors():
                times = index_helper.read_preview(r.target, denied, authorize, receive, started)
            authorize()
            if r.journal is not None:
                try:
                    from . import ntfs_journal
                    with filesystem_errors():
                        cut = ntfs_journal.tail(index.scope.current(r.token)[0])
                    if str(cut.journal) == r.journal:
                        r.final_usn = cut.position
                except (ValueError, OSError):
                    pass
            with self.lock:
                r.timing.update(times)
                r.state = "finished"
        except Exception as exc:
            with self.lock:
                r.state = "declined" if str(exc) == "uac_declined" else "unavailable"
                r.empty.clear()
                r.listings.clear()
                r.listed_names = 0
                r.group_heads.clear()
                r.group_weights.clear()
                r.folders.clear()
                r.candidates.clear()
        finally:
            index.wake.set()

    def take_listing(self, token, epoch, folder):
        with self.lock:
            r = self._current(token, epoch)
            if r and r.journal and (item := r.listings.pop(folder, None)):
                r.listed_names -= len(item[2])
                return (r.journal, *item, r.final_usn)
        return None

    def invalidate_listings(self, token):
        with self.lock:
            r = self.run
            if r and r.token == token:
                r.journal = None
                r.pending.clear()
                r.empty.clear()
                r.listing_tickets.clear()
                r.listings.clear()
                r.listed_names = 0

    def apply_empty(self, db, token, epoch):
        # A lost hint is harmless: SQLite retains the original ticket. Never
        # interpret a failed run or a missing MFT entry as evidence of absence.
        with self.lock:
            r = self._current(token, epoch)
            if not r or not r.empty:
                return
            selected = [r.empty.popitem() for _ in range(min(32, len(r.empty)))]
            journal = r.journal
        self.index.permit(token, epoch)
        from . import ntfs_journal
        root, _ = self.index.scope.current(token)
        try:
            with filesystem_errors(), ntfs_journal.root_handle(root) as handle:
                actual, floor, end = ntfs_journal.bounds(handle)
            if str(actual) != journal or volume_guid(root) != r.guid:
                return
            pos = db.execute("SELECT position FROM roots WHERE scope=?", (token,)).fetchone()[0]
            if pos is None or pos < floor:
                return
            retire_verified(db, token, journal, [(p, t) for p, t in selected if pos <= t[3] <= end])
            self.index.checked[token] = 0
            return True
        except (ValueError, OSError):
            return
