
from marvin.core.language import Notice, render, timestamp, tr
import asyncio
import logging
import os
import random
import threading
import time
from datetime import datetime
from json import JSONDecodeError
from binascii import Error as EncodingError
from pydantic import ValidationError

import httpx
from cryptography.exceptions import InvalidSignature

from marvin.core.config import atomic_write, prepare_profile
from marvin.version import application_version
from marvin import release_notes as notes
from .result import diagnostic, error_code, present
from .history import display_rows, History, history_page, page_rows
from . import transaction as tx
from .feed import MANIFEST, UpdateError, client, discover, download, http_reason, signed_release, version_key, digest


class Updates:
    def __init__(self, management, port):
        self.host = management
        self.port = port
        self.enabled = tx.installed() and management.profile == tx.PROFILE and not os.environ.get("MARVIN_DEV_RUN")
        self.stories = {"installed": [], "offer": []}
        self.selection = ("installed", "", "", 0, 0)
        self.offer = None
        self.prepared = None
        self.preferences = {}
        self.metadata = {}
        self.task = None
        self.timer = None
        self.last_check = None
        self.deadline_changed = asyncio.Event()
        self.retry = None
        self.news_rows = []
        self.operation = None
        self.cancel = threading.Event()
        self.view = dict(enabled=self.enabled, current=application_version(), phase="idle", channel="Stable",
                         autostart=False, message="", received=0, total=0, changes=[], target="", consent="", checked="", notified="")
        if self.enabled:
            prepare_profile(tx.WORK)
            self.view["autostart"] = tx.autostart()
            self.path = tx.WORK / "preferences.json"
            self.preferences = {}
            try:
                if self.path.exists():
                    saved = tx.read(self.path)
                    if saved.get("channel", "Stable") not in {"Stable", "Preview"} or not isinstance(saved.get("offers", {}), dict):
                        raise UpdateError(Notice("updates.service", "Unsupported settings"))
                    if not isinstance(saved.get("notifiedVersions", []), list):
                        saved.pop("notifiedVersions")
                    self.preferences = saved
                    if "admin" in saved:
                        saved.pop("admin")
                        tx.write(self.path, saved)
            except (ValueError, AttributeError):
                self.path.replace(self.path.with_suffix(".previous"))
                self.view["message"] = Notice("updates.service", "Channel settings restored. Using Stable.")
            self.view.update(channel=self.preferences.get("channel", "Stable"), notified=self.preferences.get("notified", ""))
            previous = self.preferences.get("historyTarget")
            failed = None
            if (tx.WORK / "result.json").exists():
                try:
                    result = tx.read(tx.WORK / "result.json")
                    # Never infer a transaction outcome from translated display text.
                    operation = result.get("operation") or {}
                    self.view["message"] = {
                        "installed": Notice("updates.transaction", "Update installed"),
                        "restored": Notice("updates.transaction", "Previous version restored"),
                        "deferred": Notice("updates.transaction", "Update deferred"),
                    }.get(operation.get("outcome") if isinstance(operation, dict) else None, result["message"])
                    failed = result.get("failed")
                except (ValueError, KeyError, TypeError):
                    self.view["message"] = Notice("updates.service", "Could not read previous update result")
            if (isinstance(previous, str) and notes.VER.fullmatch(previous) and previous in self.preferences.get("offers", {})
                    and self.preferences["offers"][previous] != failed and notes.VER.fullmatch(self.view["current"])
                    and version_key(previous) > version_key(self.view["current"])
                    and (self.view["channel"] == "Preview" or "-preview." not in previous)):
                self.view.update(knownTarget=previous, checked=self.preferences.get("checked", ""))

    def interval(self):
        return 1800 if self.view["channel"] == "Preview" else 43200

    def progress(self, phase, message, **fields):
        self.view.update(phase=phase, since=time.monotonic(), message=message, **fields)

    def snapshot(self, core, ui, modules, tunnel):
        view = self.view.copy()
        view["message"] = str(render(view["message"]))[:300]
        for key in ("installedNotice", "offerNotice"):
            if key in view:
                view[key] = str(render(view[key]))
        # Previous versions persisted a wall-clock reading in the active display format.
        if isinstance(view.get("checked"), str) and view["checked"]:
            for pattern in ("%d.%m.%Y %H:%M", "%Y-%m-%d %H:%M"):
                try:
                    view["checked"] = timestamp(datetime.strptime(view["checked"], pattern))
                    break
                except ValueError:
                    continue
        for key in ("historyPage", "offerStory", "installedStory", "whatsNew"):
            if key in view and "rows" in view[key]:
                view[key] = dict(view[key], rows=display_rows(view[key]["rows"]))
        if self.operation:
            requests = self.host.requests
            tunnel = dict(tunnel, disabled=self.host.tunnel.user_disconnected)
            subscriptions = []
            if requests and any(m["name"] == "dot" and m["state"] == "running" for m in modules):
                for owner in (requests, requests.briefings, requests.proactive):
                    try:
                        subscriptions.append(owner.describe())
                    except (ValueError, OSError):
                        subscriptions.append({})
            view["result"] = present(self.operation, view["current"], core, ui, self.host.profile == tx.PROFILE,
                                     self.host.jobs.stores, modules, tunnel, subscriptions)
        return view

    def start(self):
        if self.enabled:
            if self.preferences.get("prepared"):
                self.launch(self.restore_prepared())
            self.timer = asyncio.create_task(self.schedule())

    async def schedule(self):
        await self.restore_news()
        await self.restore_history()
        await asyncio.sleep(random.uniform(5, 25))
        while True:
            if self.last_check is not None:
                remaining = self.last_check + (self.retry or self.interval()) - time.monotonic()
                if remaining > 0:
                    self.deadline_changed.clear()
                    try:
                        await asyncio.wait_for(self.deadline_changed.wait(), remaining)
                    except TimeoutError:
                        pass
                    continue
            if not self.task or self.task.done():
                self.launch(self.check())
            await asyncio.shield(self.task)

    def launch(self, coroutine):
        self.task = asyncio.create_task(self.guard(coroutine))

    async def guard(self, operation):
        self.view.pop("diagnostic", None)
        try:
            await operation
        except Exception as exc:
            if isinstance(exc, InterruptedError) and self.cancel.is_set() and self.view["phase"] in {"preflight", "download", "verify"}:
                self.view.update(phase="available", message=Notice("updates.service", "Download cancelled. Current version still running."))
                return
            logging.getLogger(__name__).exception("Update failed (%s)", type(exc).__name__)
            if isinstance(exc, InvalidSignature):
                message = Notice("updates.service", "Update signature verification failed.")
            elif isinstance(exc, (ValidationError, JSONDecodeError, EncodingError)):
                message = Notice("updates.service", "Could not read signed release metadata.")
            elif isinstance(exc, httpx.HTTPStatusError):
                message = Notice("updates.service", "GitHub returned HTTP {0}.", exc.response.status_code)
                if self.view["phase"] == "checking":
                    reason = http_reason(exc.response)
                    if reason == "api_quota":
                        message = Notice("updates.service", "GitHub API quota exhausted. Marvin will retry later.")
                    elif reason == "rate_limited":
                        message = Notice("updates.service", "GitHub API rate limited. Marvin will retry later.")
                delay = exc.response.headers.get("Retry-After", "")
                self.retry = max(900, min(int(delay), 86400)) if delay.isdigit() else 3600
            elif isinstance(exc, httpx.HTTPError):
                message = Notice("updates.service", "Could not reach GitHub. Check connection.")
                self.retry = 1800
            elif isinstance(exc, PermissionError):
                message = Notice("updates.service", "File access denied. Check permissions and close programs using the package.")
            elif isinstance(exc, UpdateError):
                message = exc.args[0] if exc.args and isinstance(exc.args[0], Notice) else str(exc)[:300]
            else:
                message = Notice("updates.service", "Could not prepare update. See local Marvin log.")
            code = error_code(exc)
            if isinstance(exc, InvalidSignature):
                code = "InvalidSignature"
            elif isinstance(exc, httpx.HTTPStatusError):
                code = f"HTTP {exc.response.status_code}"
            phase = self.view["phase"]
            if phase == "download" and isinstance(exc, httpx.HTTPError):
                message = Notice("updates.service", "Download interrupted. {0}", message)
            report = diagnostic(dict(previous=self.view["current"], target=self.view["target"] or self.view.get("knownTarget"),
                                     channel=self.view["channel"], phase=phase, time=time.time(),
                                     outcome="unknown" if phase == "install" else "error", code=code),
                                tr("updates.service", "Save report and check failure cause before retrying."))
            self.view.update(phase="ready" if self.prepared else "error", failedPhase=phase, message=message, diagnostic=report)
        finally:
            self.deadline_changed.set()

    def story_page(self, scope, version, module, page, offset):
        self.selection = scope, version, module, page, offset
        self.view["historyPage"] = history_page(self.stories[scope], *self.selection)

    def set_story(self, scope, rows):
        if rows != self.stories[scope]:
            self.stories[scope] = rows
            highlights = [row for row in rows if row.get("urgent")]
            self.view[scope + "Story"] = dict(rows=(highlights or rows)[:2])
            if self.selection[0] == scope:
                self.story_page(*self.selection)

    def load_story(self, scope, version, http=None, manifest=None):
        current = self.view["current"]
        history = History(tx.WORK / "history", (tx.CURRENT / "update-key.txt").read_bytes())
        revision = (tx.CURRENT / "REVISION.txt").read_text(encoding="ascii").strip() if scope == "installed" else None
        try:
            doc = history.read(version, http, manifest=manifest, revision=revision)
        except (FileNotFoundError, httpx.HTTPStatusError) as error:
            if manifest or isinstance(error, httpx.HTTPStatusError) and error.response.status_code != 404:
                raise
            return [dict(row, legacy=True) for row in history.legacy(version, revision, http)]
        channel = self.view["channel"] if scope == "offer" else ("Preview" if "-preview." in version else "Stable")
        groups = history.interval(doc, current if scope == "offer" else None, channel, http)
        return page_rows(groups, doc.get("dates"), history.translations(doc, http))

    def read_operation(self):
        # The previous release owns the worker. Older workers only wrote a
        # message, so bind their result to the probe receipt and installed hash.
        path = tx.WORK / "result.json"
        if not self.enabled or tx.JOURNAL.exists() or not path.exists():
            return None
        try:
            from uuid import UUID
            result = tx.read(path)
            installed = tx.read(tx.WORK / "installed.json")
            op = result.get("operation")
            from marvin.core.language import catalog
            if op is None and result.get("message") in {
                "Update installed", catalog("ru").pgettext("updates.service", "Update installed"),
                tr("updates.service", "Update installed"),
            }:
                last = UUID(tx.read(tx.WORK / "last.json")["id"]).hex
                receipt = tx.read(tx.WORK / last / "news.json")
                if receipt["sha256"] != installed["sha256"]:
                    return None
                op = dict(id=last, previous=receipt["previous"], target=installed["version"],
                          channel=receipt["channel"], phase="commit", time=path.stat().st_mtime, outcome="installed")
            if not op or UUID(op["id"]).hex != op["id"] or any(
                not isinstance(op.get(field, []), list) or not all(isinstance(item, str) for item in op.get(field, []))
                for field in ("stores", "running")
            ):
                return None
            if (installed["version"] != self.view["current"] or op["outcome"] not in ("installed", "restored", "deferred")
                    or op["outcome"] == "installed" and (result.get("failed") != "" or op["phase"] != "commit"
                                                         or tx.read(tx.WORK / "last.json")["id"] != op["id"])):
                op["outcome"] = "unknown"
            return op
        except (OSError, KeyError, TypeError, AttributeError, ValueError):
            return None

    def read_news(self):
        if not self.enabled or tx.JOURNAL.exists():
            return None
        try:
            last = tx.read(tx.WORK / "last.json")["id"]
            from uuid import UUID
            if UUID(last).hex != last:
                return None
            receipt = tx.read(tx.WORK / last / "news.json")
            installed = tx.read(tx.WORK / "installed.json")
            if (tx.read(tx.WORK / "result.json").get("failed") != ""
                    or installed["sha256"] != receipt["sha256"]
                    or installed["version"] != self.view["current"]):
                return None
            version = installed["version"]
            store = History(tx.WORK / "history", (tx.CURRENT / "update-key.txt").read_bytes())
            revision = (tx.CURRENT / "REVISION.txt").read_text(encoding="ascii").strip()
            try:
                doc = store.read(version, revision=revision)
            except FileNotFoundError:
                rows = [dict(row, legacy=True) for row in store.legacy(version, revision)]
                date = ""
            else:
                channel = receipt.get("channel") or self.view["channel"]
                rows = page_rows(store.interval(doc, receipt["previous"], channel), doc.get("dates"))
                date = doc.get("dates", {}).get(version, "")
            return dict(id=last, version=version, previous=receipt["previous"], date=date,
                        pending=self.preferences.get("newsSeen") != last), rows
        except (OSError, KeyError, ValueError, InvalidSignature):
            return None

    async def restore_news(self):
        op = await asyncio.to_thread(self.read_operation)
        result = await asyncio.to_thread(self.read_news) if not op or op["outcome"] == "installed" else None
        self.operation = op
        if result:
            descriptor, self.news_rows = result
            self.view["whatsNew"] = descriptor
            self.news_page(0)
        elif op:
            self.view["whatsNew"] = dict(id=op["id"], pending=self.preferences.get("newsSeen") != op["id"],
                                         version=self.view["current"], previous=op.get("previous"), rows=[], pages=1)

    def news_page(self, index):
        total = max(1, (len(self.news_rows) + 11) // 12)
        index = max(0, min(index, total - 1))
        self.view["whatsNew"] = dict(self.view["whatsNew"], page=index, pages=total,
                                     rows=self.news_rows[index*12:index*12+12])

    async def restore_history(self):
        for scope, version in (("installed", self.view["current"]), ("offer", self.preferences.get("historyTarget"))):
            if not isinstance(version, str) or not notes.VER.fullmatch(version) or scope == "offer" and (version == self.view["current"] or
                    "-preview." in version and self.view["channel"] == "Stable"):
                continue
            try:
                rows = await asyncio.to_thread(self.load_story, scope, version)
                self.set_story(scope, rows)
                if scope == "offer":
                    self.view["historyTarget"] = version
            except (OSError, ValueError, InvalidSignature):
                continue

    async def read_story(self, scope, version, manifest=None):
        def fetch():
            with client() as http:
                return self.load_story(scope, version, http, manifest)
        try:
            rows = await asyncio.to_thread(fetch)
        except (httpx.HTTPError, OSError, ValueError, InvalidSignature):
            self.view[scope + "Notice"] = Notice("updates.service", "History incomplete. Check connection and retry.")
            return
        self.view[scope + "Notice"] = ""
        self.set_story(scope, rows)
        if scope == "offer":
            self.view["historyTarget"] = self.preferences["historyTarget"] = version

    async def observation(self, publish, *args):
        if not self.enabled or not getattr(self.host, "requests", None):
            return
        try:
            if await asyncio.to_thread(self.host.jobs.core.run, publish, *args):
                self.host.requests.proactive.signal()
        except Exception as exc:
            logging.getLogger(__name__).warning("Update observation unavailable (%s)", type(exc).__name__)

    async def check(self):
        from marvin.core.initiative import update_check

        self.last_check = time.monotonic()
        self.deadline_changed.set()
        staged = self.prepared is not None
        if not staged:
            self.progress("checking", Notice("updates.service", "Checking GitHub releases"), target="", consent="", changes=[], received=0, total=0)
            self.offer = None
        def fetch():
            with client() as http:
                return discover(http, self.view["current"], self.view["channel"], (tx.CURRENT / "update-key.txt").read_bytes(), self.metadata)
        await self.read_story("installed", self.view["current"])
        channel = self.view["channel"]
        try:
            latest = await asyncio.to_thread(fetch)
        except (httpx.HTTPError, ValueError, KeyError, TypeError, InvalidSignature) as exc:
            if not staged:
                status = None
                if isinstance(exc, httpx.HTTPStatusError):
                    reason, status = http_reason(exc.response), exc.response.status_code
                else:
                    reason = "connection" if isinstance(exc, httpx.HTTPError) else "metadata"
                await self.observation(update_check, channel, reason, status)
            raise
        self.view["checked"] = timestamp(datetime.now().astimezone())
        self.retry = None
        if staged:
            if latest and version_key(latest[0].version) > version_key(self.view["target"]):
                self.view["message"] = Notice("updates.service", "{0} also available. Discard the prepared update to select it.", latest[0].version)
            return
        self.view.update(historyTarget="", offerNotice="")
        self.offer = latest
        if not self.offer:
            self.set_story("offer", [])
            self.preferences.pop("historyTarget", None)
            tx.write(self.path, self.preferences)
            self.view.update(phase="current", knownTarget="", message=Notice("updates.service", "No updates available"))
            await self.observation(update_check, channel, "recovered", None)
            return
        release = self.offer[0]
        seen = self.preferences.setdefault("offers", {})
        if release.version in seen and seen[release.version] != release.sha256:
            self.offer = None
            raise UpdateError(Notice("updates.service", "A different package has the same version number"))
        new_offer = release.version not in seen
        if new_offer:
            if len(seen) >= 20:
                del seen[next(iter(seen))]
            seen[release.version] = release.sha256
            tx.write(self.path, self.preferences)
        failed = (tx.WORK / "result.json")
        if failed.exists() and tx.read(failed).get("failed") == release.sha256:
            self.offer = None
            self.view.update(phase="error", knownTarget="", failedPhase="checking", message=Notice("updates.service", "This version failed startup verification earlier"))
            return
        await self.observation(update_check, channel, "recovered", None)
        if new_offer:
            from marvin.core.initiative import Release, stage
            await self.observation(stage, "core.update_available", release.sha256, channel,
                                   Release(version=release.version, channel=channel))
        if self.preferences.get("historyTarget") != release.version:
            self.set_story("offer", [])
        if notes.LEGACY_HINT in release.changes:
            await self.read_story("offer", release.version, notes.checksum(self.offer[1]))
        else:
            store = History(tx.WORK / "history", (tx.CURRENT / "update-key.txt").read_bytes())
            rows = await asyncio.to_thread(store.legacy, release.version, supplied=self.offer[1:])
            self.set_story("offer", [dict(row, legacy=True) for row in rows])
            self.preferences["historyTarget"] = self.view["historyTarget"] = release.version
            self.view["offerNotice"] = Notice("updates.service", "Legacy description format.")
        self.preferences["checked"] = self.view["checked"]
        tx.write(self.path, self.preferences)
        notified = release.version in self.preferences.get("notifiedVersions", []) or self.preferences.get("notified") == release.version
        self.view.update(phase="available", message=Notice("updates.service", "Update available"), target=release.version,
                         notified=release.version if notified else "", knownTarget=release.version,
                         consent=release.sha256, changes=[], total=release.size, received=0)

    def action(self, operation, value):
        if self.view["phase"] == "install":
            raise UpdateError(Notice("updates.service", "Installation already started."))
        if not self.enabled:
            raise UpdateError(Notice("updates.service", "Updates require installed Marvin"))
        if operation in {"news_seen", "news_page"}:
            news = self.view.get("whatsNew", {})
            token, _, index = value.partition("|")
            if token and token == news.get("id"):
                if operation == "news_seen":
                    self.preferences["newsSeen"] = token
                    tx.write(self.path, self.preferences)
                    self.view["whatsNew"] = dict(news, pending=False)
                elif index.isascii() and index.isdigit():
                    self.news_page(int(index))
            return
        if operation == "history":
            parts = value.split("|")
            if len(parts) == 5 and parts[0] in self.stories and all(v.isascii() and v.isdigit() for v in parts[3:]):
                self.story_page(*parts[:3], int(parts[3]), int(parts[4]))
            return
        if operation == "autostart":
            if value not in {"on", "off"}:
                raise UpdateError(Notice("updates.service", "Unknown autostart value"))
            self.view["autostart"] = tx.autostart(value == "on")
            return
        if operation == "cancel":
            if self.prepared and not self.host.closing:
                self.clear_prepared()
                self.view.update(phase="available", message=Notice("updates.service", "Prepared update discarded"))
            else:
                self.cancel.set()
            return
        if operation in {"later", "notified"}:
            if self.view["phase"] not in {"available", "ready", "deferred"} or value and value != self.view["target"]:
                return
            # Keep the same bounded lifetime as the signed offer records.
            notified = [*self.preferences.get("notifiedVersions", []), self.preferences.get("notified"), self.view["target"]]
            self.preferences["notifiedVersions"] = list(dict.fromkeys(v for v in notified if isinstance(v, str) and v))[-20:]
            self.preferences["notified"] = self.view["target"]
            self.view["notified"] = self.view["target"]
            if operation == "later" and self.prepared:
                self.preferences["prepared"]["later"] = True
                self.view.update(readyPrompt=False, message=Notice("updates.service", "Package ready. Restart when convenient."))
                tx.write(self.path, self.preferences)
                return
            tx.write(self.path, self.preferences)
            if operation == "later":
                self.view.update(phase="deferred", message=Notice("updates.service", "Installation deferred"))
            return
        if operation == "restart":
            if not self.prepared or not value or value != self.view["consent"] or self.host.closing:
                raise UpdateError(Notice("updates.service", "Offer changed. Check prepared version."))
            if self.task and not self.task.done():
                raise UpdateError(Notice("updates.service", "Wait for the current check, then restart again."))
            self.launch(self.restart())
            return
        if self.task and not self.task.done():
            if operation == "install" and self.view["phase"] not in {"download", "prepare", "waiting"}:
                raise UpdateError(Notice("updates.service", "Wait for release verification and confirm the update again."))
            return
        if operation == "channel":
            if value not in {"Stable", "Preview"}:
                raise UpdateError(Notice("updates.service", "Unknown channel"))
            self.clear_prepared()
            self.set_story("offer", [])
            self.view.update(offerNotice="", knownTarget="", historyTarget="", checked="", target="", consent="")
            self.preferences.pop("historyTarget", None)
            self.view["channel"] = self.preferences["channel"] = value
            tx.write(self.path, self.preferences)
        if operation in {"check", "channel"}:
            self.launch(self.check())
        elif operation == "install":
            if self.prepared or not self.offer or not self.view["consent"] or value != self.view["consent"]:
                raise UpdateError(Notice("updates.service", "Offer changed. Check for updates again"))
            if self.last_check is None or time.monotonic() - self.last_check >= self.interval():
                self.launch(self.check())
                return
            self.cancel.clear()
            self.launch(self.install())

    async def install(self):
        release, raw, sig = self.offer
        self.progress("preflight", Notice("updates.service", "Checking space for package and backup"), received=0)
        prepare_profile(tx.CACHE)
        for path in tx.CACHE.iterdir():
            if path.is_file() and (path.suffix in {".part", ".nupkg"} or path.name in {MANIFEST, MANIFEST + ".sig"}):
                path.unlink()
        def fetch():
            tx.check_space(tx.WORK, release.size + release.unpacked + tx.size(tx.CURRENT) + 2 * tx.size(tx.PROFILE, profile=True))
            with client() as http:
                if notes.LEGACY_HINT in release.changes:
                    # Cache the complete signed interval before committing to an offline switch.
                    self.load_story("offer", release.version, http, notes.checksum(raw))
                self.progress("download", Notice("updates.service", "Downloading selected version."))
                package = download(http, release, tx.CACHE, lambda n: self.view.update(received=n), self.cancel,
                                   verifying=lambda: self.progress("verify", Notice("updates.service", "Verifying signature, checksum and contents.")))
            if signed_release(raw, sig, (tx.CURRENT / "update-key.txt").read_bytes()) != release:
                raise UpdateError(Notice("updates.service", "Offer changed"))
            tx.validate_package(package, release)
        await asyncio.to_thread(fetch)
        if self.cancel.is_set():
            raise InterruptedError(tr("updates.service", "Download cancelled"))
        atomic_write(tx.CACHE / MANIFEST, raw)
        atomic_write(tx.CACHE / (MANIFEST + ".sig"), sig)
        self.progress("prepare", Notice("updates.service", "Preparing local copy to restore current version."))
        await self.stage(release, later=False)

    def clear_prepared(self):
        self.prepared = None
        self.view["readyPrompt"] = False
        if self.preferences.pop("prepared", None) is not None:
            tx.write(self.path, self.preferences)

    async def stage(self, release, later):
        prepared = await asyncio.to_thread(tx.prepare, release, self.port)
        self.preferences["prepared"] = dict(sha256=release.sha256, base=self.view["current"],
                                            channel=self.view["channel"], later=later)
        tx.write(self.path, self.preferences)
        self.prepared = prepared
        self.view.update(phase="ready", readyPrompt=not later, consent=release.sha256, target=release.version,
                         received=release.size, total=release.size, message=Notice("updates.service", "Package verified and ready to install."))

    async def restore_prepared(self):
        saved = self.preferences["prepared"]
        if (not isinstance(saved, dict) or saved.get("base") != self.view["current"]
                or saved.get("channel") != self.view["channel"] or tx.JOURNAL.exists()):
            self.clear_prepared()
            return
        previous_result = tx.WORK / "result.json"
        if previous_result.exists() and tx.read(previous_result).get("failed") == saved.get("sha256"):
            self.clear_prepared()
            return
        self.progress("verify", Notice("updates.service", "Checking saved package."))
        def load():
            raw = (tx.CACHE / MANIFEST).read_bytes()
            sig = (tx.CACHE / (MANIFEST + ".sig")).read_bytes()
            release = signed_release(raw, sig, (tx.CURRENT / "update-key.txt").read_bytes())
            failed = tx.WORK / "result.json"
            if (saved.get("sha256") != release.sha256 or version_key(release.version) <= version_key(self.view["current"])
                    or self.view["channel"] == "Stable" and release.channel != "Stable"
                    or failed.exists() and tx.read(failed).get("failed") == release.sha256):
                raise UpdateError(Notice("updates.service", "Saved offer no longer available"))
            package = tx.CACHE / release.filename
            if package.stat().st_size != release.size or digest(package) != release.sha256:
                raise UpdateError(Notice("updates.service", "Damaged saved package"))
            tx.validate_package(package, release)
            return release, raw, sig
        try:
            self.offer = await asyncio.to_thread(load)
            self.progress("prepare", Notice("updates.service", "Preparing installation coordinator."), target=self.offer[0].version)
            # Recreate from the current installed binaries and bind to this live PID and port.
            await self.stage(self.offer[0], saved.get("later") is True)
        except Exception:
            self.clear_prepared()
            raise

    async def restart(self):
        # Admission and the final task check share one management loop turn.
        self.host.maintenance = True
        try:
            busy = self.host.update_blocker()
            if busy:
                self.view.update(phase="ready", readyPrompt=False,
                                 message=Notice("updates.service", "Restart deferred: {0}. Retry after completion.", busy))
                return
            txn, state = self.prepared
            state["stores"] = list(self.host.jobs.stores)
            state["modules"] = [name for name, module in self.host.registry.modules.items()
                                if not getattr(module, "registration_error", None)]
            running = {k: v.error for k, v in self.host.registry.modules.items() if v.state == "running"}
            state["running"] = list(running)
            child = tx.begin(txn, state)
            self.view.update(phase="install", readyPrompt=False, message=Notice("updates.service", "Handing over installation"))
            await asyncio.to_thread(tx.wait_for_viewer, txn, child)
            self.host.update_exit = (txn, state["nonce"], running)
            self.host.closing = True
            self.host.server.should_exit = True
        finally:
            if not self.host.closing:
                self.host.maintenance = False

    async def close(self):
        self.cancel.set()
        if self.timer:
            self.timer.cancel()
            await asyncio.gather(self.timer, return_exceptions=True)
        if self.task and not self.task.done():
            await asyncio.gather(self.task, return_exceptions=True)
