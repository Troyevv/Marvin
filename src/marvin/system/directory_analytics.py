"""Bounded hints from the ordinary directory producer. No cached size is a public result."""

from dataclasses import dataclass, field
from collections import OrderedDict
import heapq
import os
from threading import RLock


# Preserve several independent directory trees, including files whose collective
# size matters more than any individual name. A huge or evicted tree can still
# yield a subtotal; completeness is established independently at read time.
MAX_SCOPES = 4
MAX_DIRECTORIES = 96
MAX_MEMBERS = 4096
MAX_DIRECTORY_MEMBERS = 512
MAX_BRANCHES = 4


@dataclass(frozen=True, slots=True)
class FolderEvidence:
    path: str
    fid: str | None
    members: tuple[tuple[str, str, bool, int], ...]  # basename, ID, directory flag, observed length
    complete: bool


@dataclass(frozen=True, slots=True)
class BranchEvidence:
    path: str
    folders: tuple[FolderEvidence, ...]


@dataclass(slots=True)
class _Folder:
    ticket: int
    fid: str | None
    sequence: int = -1
    eof: bool = False
    omitted: bool = False
    weight: int = 0
    members: dict[str, tuple[str, bool, int]] = field(default_factory=dict)
    large_files: list[tuple[int, str, str]] = field(default_factory=list)


@dataclass(slots=True)
class _Scope:
    epoch: int
    folders: dict[str, _Folder] = field(default_factory=dict)
    members: int = 0
    newest_ticket: int = -1
    retired: dict[str, int] = field(default_factory=dict)
    minimum_ticket: int = -1


class DirectoryAnalytics:
    def __init__(self):
        self._lock = RLock()
        self._scopes = OrderedDict()

    def discard(self, token):
        with self._lock:
            self._scopes.pop(token, None)

    def discard_folder(self, token, epoch, folder, ticket=None):
        """Lose this namespace on denial or a superseded ticket, retaining independent trees."""
        if len(folder) > 2048:
            return
        with self._lock:
            scope = self._scope(token, epoch)
            if not scope:
                return
            fence = max(scope.newest_ticket, ticket if ticket is not None else -1)
            if folder == "." or len(scope.retired) >= 1024:
                self._scopes[token] = _Scope(epoch, newest_ticket=fence, minimum_ticket=fence)
                return
            prefix = folder + os.sep
            for path in tuple(scope.folders):
                if path == folder or path.startswith(prefix):
                    scope.members -= len(scope.folders.pop(path).members)
            scope.retired[folder] = max(scope.retired.get(folder, -1), fence)
            parent, _ = os.path.split(folder)
            ancestor = scope.folders.get(parent or ".")
            if ancestor:
                ancestor.omitted = True

    def observe(self, token, epoch, ticket, folder, rows, done, *, sequence, folder_fid=None):
        """Ingest an authorized page, even if its SQLite transaction is still waiting."""
        if (not folder or len(folder) > 2048 or os.path.isabs(folder)
                or os.path.splitdrive(folder)[0] or ".." in folder.split(os.sep)):
            return
        with self._lock:
            scope = self._scopes.get(token)
            if scope is not None and scope.epoch > epoch:
                return
            if scope is None or scope.epoch != epoch:
                if scope is None and len(self._scopes) == MAX_SCOPES:
                    self._scopes.popitem(last=False)
                self._scopes[token] = scope = _Scope(epoch)
            self._scopes.move_to_end(token)
            if ticket <= scope.minimum_ticket:
                return
            if scope.retired:
                parent = folder
                while parent:
                    if ticket <= scope.retired.get(parent, -1):
                        return
                    parent = os.path.dirname(parent)
            scope.newest_ticket = max(scope.newest_ticket, ticket)
            entry = scope.folders.get(folder)
            if entry is not None and ticket < entry.ticket:
                return
            if entry is None or ticket != entry.ticket:
                if entry is not None:
                    scope.members -= len(entry.members)
                if folder_fid is None:
                    parent, name = os.path.split(folder)
                    ancestor = scope.folders.get(parent or ".")
                    child = ancestor.members.get(name) if ancestor else None
                    if child and child[1]:
                        folder_fid = child[0]
                scope.folders[folder] = entry = _Folder(ticket, folder_fid)
            if sequence <= entry.sequence or entry.eof:
                return
            if sequence != entry.sequence + 1:
                entry.omitted = True
            entry.sequence = sequence
            for name, fid, directory, size, *_ in rows:
                if (not fid or not name or name in (".", "..") or len(name) > 255 or
                        "/" in name or "\\" in name):
                    entry.omitted = True
                    continue
                previous = entry.members.get(name)
                if previous is not None:
                    # Duplicate kernel names can occur while a directory changes.
                    # Use only one verified contribution; the run cannot prove EOF coverage.
                    entry.omitted = True
                    entry.weight -= previous[2]
                if previous is not None or len(entry.members) < MAX_DIRECTORY_MEMBERS:
                    if previous is None:
                        scope.members += 1
                    entry.members[name] = (fid, directory, size)
                else:
                    entry.omitted = True
                if not directory:
                    entry.weight += size
                    candidate = (size, name, fid)
                    if len(entry.large_files) < 12:
                        heapq.heappush(entry.large_files, candidate)
                    elif candidate > entry.large_files[0]:
                        heapq.heapreplace(entry.large_files, candidate)
            entry.eof = done
            while len(scope.folders) > MAX_DIRECTORIES or scope.members > MAX_MEMBERS:
                # Prefer the most useful completed observations. An open directory
                # that was evicted can return later; sequence > 0 makes it incomplete.
                victim = min((p for p in scope.folders if p != folder),
                             key=lambda p: (not scope.folders[p].eof, scope.folders[p].weight))
                scope.members -= len(scope.folders.pop(victim).members)

    def _scope(self, token, epoch):
        scope = self._scopes.get(token)
        return scope if scope and scope.epoch == epoch else None

    def candidates(self, token, epoch):
        with self._lock:
            scope = self._scope(token, epoch)
            if not scope:
                return []
            highest = heapq.nlargest(32, (
                (size, name if folder == "." else os.path.join(folder, name), fid)
                for folder, entry in scope.folders.items() for size, name, fid in entry.large_files
            ))
            return [dict(path=path, bytes=size, _fid=fid, allocated=None) for size, path, fid in highest]

    def folder_candidates(self, token, epoch):
        with self._lock:
            scope = self._scope(token, epoch)
            if not scope:
                return []
            largest = heapq.nlargest(16, ((entry.weight, path, entry.fid)
                for path, entry in scope.folders.items() if path != "." and entry.fid
                and entry.eof and not entry.omitted and len(entry.members) <= 64
                and not any(member[1] for member in entry.members.values())))
            return [dict(path=path, _fid=fid) for _, path, fid in largest]

    def evidence(self, token, epoch):
        with self._lock:
            scope = self._scope(token, epoch)
            if not scope:
                return ()
            trees = {}
            weights = {}
            for path, entry in scope.folders.items():
                if path == "." or not entry.fid:
                    continue
                branch = path.split(os.sep, 1)[0]
                trees.setdefault(branch, []).append(path)
                weights[branch] = weights.get(branch, 0) + entry.weight
            result = []
            for branch in heapq.nlargest(MAX_BRANCHES, trees, key=weights.get):
                folders = []
                for path in sorted(trees[branch], key=lambda p: -scope.folders[p].weight):
                    entry = scope.folders[path]
                    members = dict(entry.members)
                    # Also retain heavy late arrivals beyond the direct listing cap.
                    for size, name, fid in entry.large_files:
                        members.setdefault(name, (fid, False, size))
                    folders.append(FolderEvidence(path, entry.fid,
                        tuple((name, *row) for name, row in members.items()), entry.eof and not entry.omitted))
                result.append(BranchEvidence(branch, tuple(folders)))
            return tuple(result)
