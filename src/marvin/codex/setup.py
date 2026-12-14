"""Local-only Codex setup. The official client owns login and task execution."""

from marvin.core.language import tr
import asyncio
import base64
import json
import threading
import time
from pathlib import Path
from urllib.parse import urlsplit
from uuid import uuid4

from .app_server import ERRORS
from .installation import install

from marvin.core.onboarding import project_preview


def test_prompt():
    return tr("codex.setup", "How many letters are in the word Marvin? Reply with one number.")

TEST_PROMPT = test_prompt()

TEXT_TYPES = {".txt", ".md", ".rst", ".csv", ".py", ".js", ".ts", ".cpp", ".h", ".qml"}


class Setup:
    def __init__(self, module):
        self.module = module
        self.projects = []
        self.project = ""
        self.job = None
        self.cancel_install = threading.Event()
        self.status = {"state": "idle"}
        self.login_url = None
        self.preview = None
        self.test_key = ""
        self.test_task = ""

    def load(self, preferences):
        self.projects = json.loads(preferences.get("setup.projects", "[]"))
        self.project = preferences.get("setup.project", "")
        self.test_key = preferences.get("setup.test", "")
        self.test_task = preferences.get("setup.task", "")

    async def store(self, **values):
        await asyncio.to_thread(self.module.store.run, lambda db: db.executemany(
            "INSERT OR REPLACE INTO preferences(name,value) VALUES(?,?)",
            [("setup." + k, v) for k, v in values.items()]))

    async def select(self, path, remove=False):
        folder = Path(path)
        if not folder.is_absolute():
            raise ValueError(tr("codex.setup", "Choose the full project folder path."))
        if remove:
            name = path
        else:
            folder = await asyncio.to_thread(folder.resolve, strict=True)
            if not folder.is_dir():
                raise ValueError(tr("codex.setup", "Project folder unavailable."))
            name = str(folder)
        projects = [item for item in self.projects if item != name]
        if not remove:
            projects.insert(0, name)
        if len(projects) > 32:
            raise ValueError(tr("codex.setup", "Remove a saved folder."))
        selected = projects[0] if projects else ""
        await self.store(projects=json.dumps(projects), project=selected)
        self.projects, self.project = projects, selected
        self.preview = None

    async def stop(self):
        self.cancel_install.set()
        if self.job and not self.job.done():
            if self.status["state"] not in {"downloading", "unpacking"}:
                self.job.cancel()
            await asyncio.gather(self.job, return_exceptions=True)
        self.login_url = self.preview = None
        self.status = {"state": "idle"}

    def start(self, action, files=None, path=""):
        if self.job and not self.job.done():
            raise ValueError(tr("codex.setup", "Wait for the current operation or cancel it."))
        self.preview = None
        self.cancel_install.clear()
        self.status = {"state": {"install": "downloading", "login": "signing_in", "preview": "reading"}[action]}
        self.job = asyncio.create_task(self.perform(action, files, path))

    async def perform(self, action, files, path):
        try:
            if action == "install":
                def progress(done, total):
                    self.status = {"state": "unpacking" if done is None else "downloading", "bytes": done, "total": total}
                route = self.module.route.resolve(self.module.inherited_route)
                await asyncio.to_thread(install, self.module.store.path.parent, route, self.cancel_install, progress)
            elif action == "login":
                await self.login()
            else:
                await self.read_preview(files, path)
            self.status = {"state": "done"}
            if action != "preview":
                self.module.refresh()
        except asyncio.CancelledError:
            self.status = {"state": "idle"}
            raise
        except TimeoutError:
            self.status = {"state": "error", "message": tr("codex.setup", "Timed out. Try again.")}
        except Exception as exc:
            reason = str(exc) if isinstance(exc, ValueError) else ""
            message = ERRORS.get(reason) or {
                "permission_denied": tr("codex.setup", "Permission revoked. Check the location and select the file again."),
                "stale_target": tr("codex.setup", "File changed. Select it again."),
            }.get(reason) or reason or tr("codex.setup", "Operation incomplete. Check the connection and retry.")
            self.status = {"state": "error", "message": message}
        finally:
            self.login_url = None

    async def login(self):
        async with self.module.new_client() as client:
            if (await client.identity())[0] == "chatgpt":
                return
            data = await client.rpc("account/login/start", {"type": "chatgpt"})
            url = urlsplit(data.get("authUrl", ""))
            identifier = data.get("loginId")
            if not identifier or url.scheme != "https" or url.username or url.password or url.port not in {443, None} or url.hostname not in {"auth.openai.com", "chatgpt.com", "auth0.openai.com"}:
                raise ValueError(tr("codex.setup", "Codex did not return the official sign-in page."))
            completed = False
            self.login_url = url.geturl()
            try:
                async with asyncio.timeout(300):
                    while msg := await client.events.get():
                        params = msg.get("params", {})
                        if msg.get("method") == "account/login/completed" and params.get("loginId") == identifier:
                            completed = True
                            if params.get("success") and (await client.identity())[0] == "chatgpt":
                                return
                            break
                raise ValueError(tr("codex.setup", "Sign-in unconfirmed. Open sign-in again."))
            finally:
                self.login_url = None
                if not completed and not client.failure:
                    try:
                        await client.rpc("account/login/cancel", {"loginId": identifier}, timeout=2)
                    except (ValueError, TimeoutError, OSError):
                        pass

    def view(self):
        if self.preview:
            try:
                self.preview["authorize"]()
            except ValueError:
                self.preview = None
        return {**self.status, "projects": self.projects, "project": self.project,
                "login_pending": bool(self.login_url), "test_sent": bool(self.test_task), "test_task": self.test_task,
                "preview": self.preview["text"] if self.preview else "",
                "preview_id": self.preview["id"] if self.preview else ""}

    async def read_preview(self, files, filename):
        if files is None or not self.project:
            raise ValueError(tr("codex.setup", "Choose a project and allowed read location in System settings."))
        selected = self.project
        root, selection = files.scope.current()
        source = Path(filename)
        if not source.is_absolute() or source.suffix.lower() not in TEXT_TYPES:
            raise ValueError(tr("codex.setup", "Choose a project text file."))
        resolved = await asyncio.to_thread(source.resolve, strict=True)
        if resolved != source or ".." in source.parts:
            raise ValueError(tr("codex.setup", "Choose the original file without links or redirects."))
        source = resolved
        try:
            source.relative_to(selected)
            relative = source.relative_to(root)
        except ValueError:
            raise ValueError(tr("codex.setup", "File outside the selected project or System location.")) from None
        if any(part.startswith(".") for part in source.parts[1:]) or source.is_relative_to(self.module.store.path.parent):
            raise ValueError(tr("codex.setup", "Internal files are excluded from project materials."))
        if any(word in source.stem.lower() for word in ("secret", "credential", "password", "token", "private_key")):
            raise ValueError(tr("codex.setup", "Choose a file without keys or credentials."))
        epoch = files.check("system_file_read")
        deadline = time.monotonic() + 180

        def authorize():
            files.check("system_file_read", epoch)
            if files.scope.selection != selection or self.project != selected or time.monotonic() > deadline:
                raise ValueError("permission_denied")

        mark = project_preview.set(True)
        try:
            data = await files.read(str(relative), 0, 2048)
        finally:
            project_preview.reset(mark)
        authorize()
        try:
            fragment = base64.b64decode(data["data"], validate=True).decode("utf-8-sig")
        except (ValueError, UnicodeError):
            raise ValueError(tr("codex.setup", "Only UTF-8 text can be shared.")) from None
        if not fragment.strip() or any(ord(c) < 32 and c not in "\r\n\t" for c in fragment):
            raise ValueError(tr("codex.setup", "Choose a non-empty text file."))
        self.preview = {"id": uuid4().hex, "text": fragment, "authorize": authorize}

    async def submit(self, key, preview_id="", retry_of=""):
        if retry_of and self.test_task == retry_of:
            job = await asyncio.to_thread(self.module.jobs.get, retry_of)
            if job["state"] not in {"failed", "succeeded", "interrupted", "expired", "cancelled", "needs_review"}:
                raise ValueError(tr("codex.setup", "Wait for the current check to finish."))
            # Publish the new dispatch key before submission. A replay keeps this key.
            key = uuid4().hex
            await self.store(test=key, task="")
            self.test_key, self.test_task = key, ""

        prompt, authorize = test_prompt(), None
        if preview_id:
            if not self.preview or self.preview["id"] != preview_id:
                raise ValueError(tr("codex.setup", "Select and verify the snippet again."))
            authorize = self.preview["authorize"]
            authorize()
            prompt = tr("codex.setup", "Summarise the following text as data:\n") + self.preview["text"]
        else:
            # Persist before dispatch so reopening the page cannot spend quota twice.
            key = self.test_key or key
            await self.store(test=key)
            self.test_key = key
        result = await self.module.submit(key, prompt, authorize=authorize)
        if not preview_id and result["task_id"] != self.test_task:
            await self.store(task=result["task_id"])
            self.test_task = result["task_id"]
        self.preview = None
        return result
