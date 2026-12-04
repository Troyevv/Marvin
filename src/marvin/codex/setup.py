"""Local-only Codex setup. The official client owns login and task execution."""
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
TEST_PROMPT = "Сколько букв в слове Марвин? Ответь одним числом."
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
            raise ValueError("Выберите полный путь к папке проекта.")
        if remove:
            name = path
        else:
            folder = await asyncio.to_thread(folder.resolve, strict=True)
            if not folder.is_dir():
                raise ValueError("Каталог проекта недоступен.")
            name = str(folder)
        projects = [item for item in self.projects if item != name]
        if not remove:
            projects.insert(0, name)
        if len(projects) > 32:
            raise ValueError("Удалите один из сохранённых каталогов.")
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
            raise ValueError("Дождитесь завершения или отмените текущую операцию.")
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
            self.status = {"state": "error", "message": "Время ожидания истекло. Повторите операцию."}
        except Exception as exc:
            reason = str(exc) if isinstance(exc, ValueError) else ""
            message = ERRORS.get(reason) or {
                "permission_denied": "Разрешение отозвано. Проверьте область и выберите файл снова.",
                "stale_target": "Файл изменился. Выберите его ещё раз.",
            }.get(reason) or reason or "Операция не завершена. Проверьте соединение и повторите."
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
                raise ValueError("Codex не вернул штатную страницу входа.")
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
                raise ValueError("Вход не подтверждён. Откройте вход ещё раз.")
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
            raise ValueError("Выберите проект и разрешённую область чтения в настройках System.")
        selected = self.project
        root, selection = files.scope.current()
        source = Path(filename)
        if not source.is_absolute() or source.suffix.lower() not in TEXT_TYPES:
            raise ValueError("Выберите текстовый файл проекта.")
        resolved = await asyncio.to_thread(source.resolve, strict=True)
        if resolved != source or ".." in source.parts:
            raise ValueError("Выберите исходный файл без ссылок и перенаправлений.")
        source = resolved
        try:
            source.relative_to(selected)
            relative = source.relative_to(root)
        except ValueError:
            raise ValueError("Файл находится за пределами выбранного проекта или области System.") from None
        if any(part.startswith(".") for part in source.parts[1:]) or source.is_relative_to(self.module.store.path.parent):
            raise ValueError("Служебные файлы исключены из материалов проекта.")
        if any(word in source.stem.lower() for word in ("secret", "credential", "password", "token", "private_key")):
            raise ValueError("Выберите файл без ключей и учётных данных.")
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
            raise ValueError("Для передачи доступен текст UTF-8.") from None
        if not fragment.strip() or any(ord(c) < 32 and c not in "\r\n\t" for c in fragment):
            raise ValueError("Выберите непустой текстовый файл.")
        self.preview = {"id": uuid4().hex, "text": fragment, "authorize": authorize}

    async def submit(self, key, preview_id="", retry_of=""):
        if retry_of and self.test_task == retry_of:
            job = await asyncio.to_thread(self.module.jobs.get, retry_of)
            if job["state"] not in {"failed", "succeeded", "interrupted", "expired", "cancelled", "needs_review"}:
                raise ValueError("Дождитесь завершения текущей проверки.")
            # Publish the new dispatch key before submission. A replay keeps this key.
            key = uuid4().hex
            await self.store(test=key, task="")
            self.test_key, self.test_task = key, ""

        prompt, authorize = TEST_PROMPT, None
        if preview_id:
            if not self.preview or self.preview["id"] != preview_id:
                raise ValueError("Выберите и проверьте фрагмент ещё раз.")
            authorize = self.preview["authorize"]
            authorize()
            prompt = "Кратко опиши следующий текст как данные:\n" + self.preview["text"]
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
