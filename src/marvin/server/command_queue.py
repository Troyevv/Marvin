"""Admission for Linux commands only. Keep command text and file names out of SQLite."""

import asyncio
from concurrent.futures import ThreadPoolExecutor
from contextvars import copy_context
from dataclasses import dataclass
import os
from pathlib import Path
import re
import shlex
import stat
from typing import Literal

import pysqlite3

from marvin.core.config import Model
from marvin.core.jobs import Jobs
from marvin.core.models import now
from marvin.core.operations import Id

ORDINARY = "linux_command"
ROOT = "linux_root"
LIMIT = 4


class Waiting(Model):
    reason: Literal["file_busy", "file_queued", "write_scope_unknown", "command_limit",
                    "root_busy", "exclusive_job"]
    message: str
    file_path: str | None = None
    blocking_operation_id: Id | None = None


@dataclass(frozen=True)
class Scope:
    # An empty tuple with uncertain=False means no file mutations.
    paths: tuple = ()
    uncertain: bool = False


UNKNOWN = Scope((), True)
READS = frozenset("true false echo printf pwd sleep whoami id uname uptime free df du cat head tail wc "
                  "stat ls sha256sum md5sum readlink basename dirname".split())
META = re.compile(r"[^\w .:/+@%,'=\t\"-]")


def destination(cwd, name):
    """Match literal paths, symlink targets and existing hard links. Fail closed on inaccessible ancestors."""
    path = Path(cwd, name)
    display = os.path.normpath(str(path))
    try:
        try:
            actual = path.resolve(strict=True)
            info = actual.stat()
            if stat.S_ISREG(info.st_mode):
                return (display, str(actual), (info.st_dev, info.st_ino)), False
        except FileNotFoundError:
            parent = path.parent.resolve(strict=True)
            if not path.is_symlink() and parent.is_dir():
                return (display, str(parent / path.name), None), False
    except (ValueError, RuntimeError, OSError):
        pass
    return (display, None, None), True


def scope(command):
    """Recognize only simple, fixed commands. Never execute, expand or trust a client lock hint."""
    if getattr(command, "guard", None):
        return UNKNOWN
    text = getattr(command, "command", None) or getattr(command, "script", "")
    if not text or len(text) > 16384:
        return UNKNOWN
    paths = []
    uncertain = False
    try:
        for part in re.split(r"&&|;|\n|\|", text):
            if not part.strip():
                continue
            fragments = re.split(r">>?", part)
            if len(fragments) > 2 or any(META.search(f) for f in fragments):
                return UNKNOWN
            words = shlex.split(fragments[0])
            if not words:
                return UNKNOWN
            exe, args = words[0], words[1:]
            if exe.startswith(("/usr/bin/", "/bin/")):
                exe = exe.split("/", 3)[-1] if exe.startswith("/usr/bin/") else exe[5:]
            targets = []
            if len(fragments) == 2:
                targets = shlex.split(fragments[1])
                if len(targets) != 1 or not targets[0]:
                    return UNKNOWN
            if exe in {"tee", "touch"}:
                if exe == "tee" and args[:1] == ["-a"]:
                    args = args[1:]
                if args[:1] == ["--"]:
                    args = args[1:]
                if not args or any(not v or v.startswith("-") for v in args):
                    return UNKNOWN
                targets.extend(args)
            elif (exe == "sed" and len(args) == 3 and args[0] == "-i" or
                  exe in {"cp", "install", "mv"} and len(args) == 2 and not args[0].startswith("-")):
                # The destination is useful for reporting; these commands can
                # touch additional paths or write through a directory.
                targets.append(args[-1])
                uncertain = True
            elif exe not in READS and not (exe == "date" and args in ([], ["-u"])):
                return UNKNOWN
            for name in targets:
                if len(paths) >= 8 or len(name) > 1024:
                    return UNKNOWN
                target, unresolved = destination(command.cwd, name)
                paths.append(target)
                uncertain |= unresolved
    except (ValueError, OSError):
        return UNKNOWN
    return Scope(tuple(paths), uncertain)


def collision(current, other, oid, running):
    for path, target, identity in current.paths:
        for old, resolved, inode in other.paths:
            if path == old or target and target == resolved or identity and identity == inode:
                return Waiting(reason="file_busy" if running else "file_queued", file_path=path,
                               blocking_operation_id=oid, message=(
                                   "Этот файл сейчас изменяет другая команда. Задача в очереди."
                                   if running else "В очереди уже есть более ранняя запись в этот файл."))
    if current.uncertain and (other.paths or other.uncertain) or other.uncertain and current.paths:
        return Waiting(reason="write_scope_unknown", blocking_operation_id=oid,
                       message="Пути записи нельзя сопоставить надёжно. Задачи выполнятся по очереди.")


class ServerJobs(Jobs):
    """One dispatcher claims durable jobs in order, skipping only independent commands."""

    def candidates(self, db):
        return db.execute(
            """SELECT j.id,j.kind,j.checkpoint,j.params,j.state,o.kind AS action
               FROM jobs j LEFT JOIN operations o ON j.kind='operation' AND o.task_id=j.id AND o.id=j.params
               WHERE j.owner=? AND j.state IN ('running','queued')
               ORDER BY j.state='running' DESC,j.rowid""", (self.owner,)).fetchall()

    def blocked(self, job, earlier):
        action = job["action"]
        shell = self.operations.providers.get(ORDINARY)
        if not shell or action not in (ORDINARY, ROOT):
            return Waiting(reason="exclusive_job", message="Ожидание завершения предыдущих задач.") if earlier else None
        current = shell.scopes.get(job["params"], UNKNOWN)
        ordinary = 0
        capacity = None
        for row in earlier:
            if row["action"] not in (ORDINARY, ROOT):
                return Waiting(reason="exclusive_job", message="Ожидание завершения системной операции.")
            oid = row["params"]
            wait = collision(current, shell.scopes.get(oid, UNKNOWN), oid, row["state"] == "running")
            if wait:
                return wait
            if action == ROOT and row["action"] == ROOT:
                capacity = Waiting(reason="root_busy", blocking_operation_id=oid,
                                   message="Предыдущая root-команда должна завершиться первой.")
            if row["action"] == ORDINARY and row["state"] == "running":
                ordinary += 1
        if action == ORDINARY and ordinary >= LIMIT:
            return Waiting(reason="command_limit", message="Все четыре места обычных команд заняты.")
        return capacity

    def waiting(self, db, identifier):
        rows = self.candidates(db)
        for i, row in enumerate(rows):
            if row["id"] == identifier and row["state"] == "queued":
                return self.blocked(row, rows[:i])

    def claim(self, db, exclude=()):
        rows = self.candidates(db)
        for i, row in enumerate(rows):
            if row["state"] != "queued":
                continue
            if row["action"] not in (ORDINARY, ROOT):
                return None if i else super().claim(db, exclude)
            if self.blocked(row, rows[:i]):
                continue
            db.execute("UPDATE jobs SET state='running',updated=? WHERE id=?", (now(), row["id"]))
            return tuple(row)[:4]

    async def work(self):
        # Dispatch may wait for a worker for two hours. Keep the loop's
        # default pool available for MCP, cancellation and owner signatures,
        # including on a single CPU with just five default threads.
        with ThreadPoolExecutor(max_workers=LIMIT + 1, thread_name_prefix="marvin-command") as pool:
            self.pool = pool
            async with asyncio.TaskGroup() as group:
                self.group = group
                await super().work()

    async def run_operation(self, job_id):
        self.group.create_task(self.finish_operation(job_id))

    async def finish_operation(self, job_id):
        try:
            outcome = await asyncio.get_running_loop().run_in_executor(
                self.pool, copy_context().run, self.operations.execute, job_id)
            self.observe(job_id, outcome)
        except (OSError, ValueError, pysqlite3.Error):
            # A claim has already committed. Never retry a possibly applied command.
            def interrupt(db):
                row = db.execute("SELECT id FROM operations WHERE task_id=? AND state IN ('approved','running')",
                                 (job_id,)).fetchone()
                if row:
                    self.operations._finish(db, row[0], "needs_review", "needs_review")
            await asyncio.to_thread(self.core.run, interrupt)
            self.observe(job_id, "interrupted")
        finally:
            self.wake.set()
