import asyncio
import time

from marvin.server.link import Devices
from marvin.server.n8n.owner import ADMIN
from test_shell import ShellFixture, RUN, GET
from test_root import RootFixture, PREPARE


class UnifiedTests(ShellFixture):
    unified = True

    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.core.set_policy("server_read", "always")
        self.app.gateway.devices = Devices(self.app, lambda: [])

    async def catalogue(self):
        reply = await self.admin.call_tool("marvin_list_device_tools", {"device_id": self.core.device_id})
        self.assertFalse(reply.isError, reply.structuredContent)
        return reply.structuredContent

    async def test_permanent_private_gateway_and_revocation(self):
        async with self.peer() as self.admin:
            before = await self.catalogue()
            self.assertNotIn(RUN, before["tools"])
            await self.form("always")
            await self.form("logout")
            current = await self.catalogue()
            self.assertNotEqual(before["catalogue_revision"], current["catalogue_revision"])
            self.assertIn(RUN, current["tools"])
            self.assertNotIn(GET, current["tools"])
            self.assertIn("marvin_server_get_shell_operation", current["tools"])
            self.assertFalse(self.core.registry.access.live["server_operations"].value)
            self.assertTrue(self.core.registry.access.permanent["server_command"].value)
            target = dict(device_id=self.core.device_id, tool_name=RUN, expected_revision=current["catalogue_revision"],
                          arguments=self.command("printf unified"))
            async with self.peer() as second:
                reply = await second.call_tool("marvin_call_device_tool", target)
                self.assertFalse(reply.isError, reply.structuredContent)
                receipt = reply.structuredContent["data"]
                self.assertEqual((await self.wait(receipt))["stdout"], "unified")
            self.core.set_policy("server_command", "denied")
            self.assertNotIn(RUN, (await self.catalogue())["tools"])
            self.assertTrue((await self.admin.call_tool(RUN, self.command("true"))).isError)
            self.core.set_policy("server_command", "always")
            self.assertNotEqual(current["catalogue_revision"], (await self.catalogue())["catalogue_revision"])
            old = await self.admin.call_tool("marvin_call_device_tool", target)
            self.assertEqual(old.structuredContent["code"], "stale_revision")

    async def test_once_atomic_and_replay(self):
        async with self.peer() as self.admin:
            await self.form("once", 15)
            replies = await asyncio.gather(*(self.admin.call_tool(RUN, self.command("printf single", key))
                                             for key in ("first", "second")))
            self.assertEqual(sum(not reply.isError for reply in replies), 1)
            winner = next(i for i, reply in enumerate(replies) if not reply.isError)
            receipt = replies[winner].structuredContent["data"]
            result = await self.wait(receipt)
            self.assertEqual(result["stdout"], "single")
            again = await self.call(RUN, **self.command("printf single", ("first", "second")[winner]))
            self.assertEqual(receipt["operation_id"], again["operation_id"])
            self.assertFalse(self.core.registry.access.permanent["server_command"].value)
            self.assertTrue((await self.admin.call_tool(RUN, self.command("true", "third"))).isError)
            await self.form("close")
            self.assertNotIn(RUN, (await self.catalogue())["tools"])

    async def test_temporary_no_extra_policy_and_expiry(self):
        async with self.peer() as self.admin:
            await self.form("open", 15)
            self.assertFalse(self.core.registry.access.live["server_operations"].value)
            self.assertEqual((await self.wait(await self.call(RUN, **self.command("true"))))["exit_code"], 0)
            self.shell.deadline = time.monotonic() - 1
            self.assertNotIn(RUN, (await self.catalogue())["tools"])
            self.assertFalse(self.core.registry.access.live["server_command"].value)
            self.assertIn("marvin_server_get_info", (await self.catalogue())["tools"])

    async def test_permanent_revoke_stops_running(self):
        async with self.peer() as self.admin:
            await self.form("always")
            receipt = await self.call(RUN, **self.command("sleep 25", timeout=30))
            await self.wait(receipt, running=True)
            self.core.set_policy("server_command", "denied")
            async with asyncio.timeout(5):
                while self.core.jobs.get(receipt["job_id"])["state"] == "running":
                    await asyncio.sleep(.05)
            self.assertNotIn(RUN, (await self.catalogue())["tools"])
            self.assertEqual((await self.browser.get(ADMIN)).status_code, 200)


class UnifiedRoot(RootFixture):
    unified = True

    async def test_phone_signature_and_revoke(self):
        from types import SimpleNamespace
        from uuid import uuid4
        from cryptography.hazmat.primitives import hashes
        from cryptography.hazmat.primitives.asymmetric import ec
        from marvin.server import household, phone_review
        from marvin.core.phone_access import Decision
        from marvin.server.link import Session

        self.core.set_policy("server_read","always")
        private,pin = self.phone
        phone = SimpleNamespace(device_id=str(uuid4()),kind="phone",digest="a"*64,link_digest="b"*64,label="Phone")
        devices = self.app.gateway.devices = Devices(self.app,lambda:[phone])
        db = devices.store
        credentials = {phone.device_id:phone.digest}
        db.run(household.change,0,credentials,"create","","Test")
        profile, = db.run(household.read).profiles
        db.run(household.change,1,credentials,"assign",phone.device_id,profile)
        live = devices.sessions[phone.device_id] = Session(phone,str(uuid4()),phone.label,2,active=True)
        live.phone_point = (self.folder/pin).read_text()
        family = db.run(household.read)
        def cards():
            return phone_review.poll(devices,live,None,family)["cards"]
        def answer(choice):
            view = cards()[devices.server]
            sig = private.sign(view["choices"][choice].encode(),ec.ECDSA(hashes.SHA256()))
            return Decision(target=devices.server,ticket=view["ticket"],choice=choice,signature=sig.hex())
        async def submit(decision):
            frame = SimpleNamespace(phone_point=live.phone_point,phone_decision=decision,
                                    measurement_generation=family.generation)
            await phone_review.submit(devices,live,frame)
            return live.phone_result["ok"]
        self.assertFalse(cards())
        from unittest.mock import patch
        import ssl
        import httpx
        from marvin.server.mobile import Mobile, TRUST
        from marvin.server.n8n.owner import COOKIE

        (self.folder/pin).unlink()
        with patch.object(ssl, "create_default_context"):
            app = Mobile("192.168.9.9/24", self.owner.salt + self.owner.verifier, "ca", self.folder)
        local = httpx.ASGITransport(app=app, client=("192.168.9.50", 50001))
        async def backend(path, cookie, data=None):
            self.assertEqual(cookie, self.browser.cookies[COOKIE])
            if data is None:
                return await self.browser.get(path)
            response = await self.browser.post(path, data=data)
            self.assertEqual(response.status_code, 303)
            return response

        app.sessions["phone"] = time.monotonic() + 60, self.browser.cookies[COOKIE], "csrf"
        self.enterContext(patch.object(app, "backend", backend))
        browser = await self.enterAsyncContext(httpx.AsyncClient(
            base_url=app.origin, transport=local, headers={"Origin": app.origin}, cookies={TRUST: "phone"}))
        self.assertIn(pin[:12], (await browser.get(ADMIN)).text)
        async def register(secret):
            return await browser.post(ADMIN, data=dict(csrf="csrf",phone=pin,password=secret))
        self.assertEqual((await register("wrong")).status_code,403)
        self.assertFalse(cards())
        self.assertFalse((self.folder/pin).exists())
        self.assertEqual((await register("test")).status_code,303)
        self.assertEqual((self.folder/pin).read_text(),live.phone_point)
        async with self.peer() as self.admin:
            op = await self.call(PREPARE,**self.script("printf reviewed", key="phone-once"))
            allow = answer("once")
            self.assertTrue(await submit(allow))
            self.assertFalse(await submit(allow))
            self.assertEqual((await self.wait(op))["stdout"],"reviewed")
            await self.form("close")
            root = answer("root")
            self.assertTrue(await submit(root))
            self.assertTrue(self.shell.root_active())
            self.assertFalse(await submit(root))
            self.assertTrue(await submit(answer("stop")))
            self.assertFalse(self.shell.root_active())
            self.assertTrue(await submit(answer("open")))
            self.assertGreater(self.shell.deadline-time.monotonic(),7190)
            removed = await browser.post(ADMIN,data=dict(csrf="csrf",remove=pin))
            self.assertEqual(removed.status_code,303)
            self.assertFalse((self.folder/pin).exists())
            self.assertFalse(cards())
            self.assertIsNone(self.shell.session)

    async def test_permanent_never_signs_for_owner(self):
        async with self.peer() as self.admin:
            await self.form("close")
            await self.form("always")
            op = await self.call(PREPARE, **self.script())
            self.assertEqual(op["state"], "awaiting_approval")
            self.assertFalse((self.folder / "count").exists())
            proof = await self.review(op)
            await self.post(proof)
            self.assertEqual((await self.wait(op))["exit_code"], 0)
            await self.post(proof, 403)
            self.assertEqual((self.folder / "count").read_text(), "once\n")

    async def signed_session(self, *, renew=False):
        import re
        from base64 import b64decode, urlsafe_b64decode
        from cryptography.hazmat.primitives import hashes
        from cryptography.hazmat.primitives.asymmetric import ec, utils
        from marvin.server.root_worker import RootGrant

        page = await self.browser.get(ADMIN)
        field = "renew" if renew else "session"
        packet = re.search(f'name="{field}" value="([^"]+)"', page.text)[1]
        grant = RootGrant.model_validate_json(urlsafe_b64decode(packet))
        trusted = await self.trusted.post("/review", data={field: packet})
        self.assertEqual(trusted.status_code, 200, trusted.text)
        self.assertIn("Подписать продление" if renew else "Подписать доступ с root на 2 часа", trusted.text)
        message = b64decode(re.search('data-message="([^"]+)"', trusted.text)[1])
        self.assertEqual(message, grant.message())
        private, kid = self.pc
        r, s = utils.decode_dss_signature(private.sign(message, ec.ECDSA(hashes.SHA256())))
        fields = dict(re.findall('name="([a-z_]+)" value="([^"]+)"', trusted.text))
        return dict(fields, choice="approve", key_id=kid, signature=f"{r:064x}{s:064x}")

    async def test_renew_while_running_preserves_queue_and_rejects_replay(self):
        async with self.peer() as self.admin:
            await self.post(await self.signed_session())
            original = self.shell.root_access[0].grant
            first = await self.call(PREPARE, **self.script("touch started; sleep 2", "run"))
            async with asyncio.timeout(5):
                while not (self.folder / "started").exists():
                    await asyncio.sleep(.02)
            queued = await self.call(PREPARE, **self.script())
            self.assertEqual(queued["approve_by"], original.expires)
            await asyncio.sleep(1.05)
            fields = await self.signed_session(renew=True)
            stale = await self.signed_session(renew=True)
            await self.post(fields)
            renewed = self.shell.root_access[0].grant
            self.assertEqual(original.session, renewed.session)
            self.assertGreater(renewed.expires, original.expires)
            self.assertLessEqual(renewed.expires, time.time() + 7200)
            await self.post(fields, 403)
            await self.post(stale, 403)
            self.assertEqual((await self.wait(first))["exit_code"], 0)
            self.assertEqual((await self.wait(queued))["state"], "succeeded")
            later = await self.call(PREPARE, **self.script(key="later"))
            self.assertEqual(later["approve_by"], renewed.expires)
            self.assertEqual((await self.wait(later))["state"], "succeeded")
            self.assertEqual((self.folder / "count").read_text(), "once\nonce\n")

    async def test_renew_cannot_reopen_after_revoke_or_expiry(self):
        for revoke in (True, False):
            await self.post(await self.signed_session())
            fields = await self.signed_session(renew=True)
            if revoke:
                await self.form("stop_root")
            else:
                self.shell.root_deadline = time.monotonic() - 1
            await self.post(fields, 403)
            self.assertFalse(self.shell.root_active())

    async def test_signed_session_from_closed_replay_and_revoke(self):
        await self.form("close")
        async with self.peer() as self.admin:
            invalid = await self.signed_session()
            await self.post(invalid | {"signature": "0"*128}, 403)
            self.assertIsNone(self.shell.session)
            fields = await self.signed_session()
            await self.post(fields)
            await self.post(fields, 403)
            self.assertTrue(self.shell.root_active())
            self.assertAlmostEqual(self.shell.root_deadline - time.monotonic(), 7200, delta=5)
            self.assertFalse(self.shell.access.permanent["server_command"].value)
            self.assertIn("Остановить только root", (await self.browser.get(ADMIN)).text)
            self.assertEqual((await self.wait(await self.call(RUN, **self.command("printf live"))))["stdout"], "live")
            for key in ("first", "second"):
                args = self.script(key=key)
                op = await self.call(PREPARE, **args)
                self.assertTrue(op["job_id"])
                self.assertEqual((await self.wait(op))["state"], "succeeded")
                self.assertEqual((await self.call(PREPARE, **args))["operation_id"], op["operation_id"])
            self.assertEqual((self.folder / "count").read_text(), "once\nonce\n")
            await self.form("stop_root")
            self.assertFalse(self.shell.root_active())
            after = await self.call(PREPARE, **self.script(key="after"))
            self.assertEqual(after["state"], "awaiting_approval")
            await self.form("close")
            await self.post(fields, 403)

    async def test_root_expiry_does_not_remove_permanent_ordinary_grant(self):
        await self.form("close")
        await self.form("always")
        async with self.peer() as self.admin:
            fields = await self.signed_session()
            await self.post(fields)
            self.shell.root_deadline = time.monotonic() - 1
            self.shell.expire()
            self.assertFalse(self.shell.root_access)
            self.assertEqual(self.shell.mode, "always")
            op = await self.call(PREPARE, **self.script())
            self.assertEqual(op["state"], "awaiting_approval")
            await self.form("close")

    async def test_root_session_requires_current_owner_key_and_revision(self):
        stale = await self.signed_session()
        await self.form("close")
        await self.form("always")
        await self.post(stale, 403)
        await self.post(await self.signed_session())
        (self.folder / self.pc[1]).unlink()
        async with self.peer() as self.admin:
            op = await self.call(PREPARE, **self.script())
            self.assertEqual((await self.wait(op))["status"], "approval_invalid")
            self.assertFalse((self.folder / "count").exists())
            self.assertFalse(self.shell.root_active())
            await self.form("logout")
            self.assertFalse(self.shell.root_active())

    async def test_signed_session_includes_pending_plan_and_stops_running_script(self):
        async with self.peer() as self.admin:
            pending = await self.call(PREPARE, **self.script())
            await self.post(await self.signed_session())
            self.assertEqual((await self.wait(pending))["exit_code"], 0)
            running = await self.call(PREPARE, **self.script("touch started; sleep 20", "run", 25))
            async with asyncio.timeout(5):
                while not (self.folder / "started").exists():
                    await asyncio.sleep(.02)
            await self.form("stop_root")
            self.assertEqual((await self.wait(running))["state"], "cancelled")
            self.assertFalse(self.shell.root_active())

    async def test_mobile_login_after_core_restart(self):
        import ssl
        from unittest.mock import patch
        import httpx
        from marvin.server import mobile
        from marvin.server.n8n.owner import SESSION, COOKIE, ROOT

        with patch.object(ssl, "create_default_context"):
            app = mobile.Mobile("192.168.9.9/24", self.owner.salt + self.owner.verifier, "ca", self.folder)
        client = httpx.AsyncClient
        def backend(**kwargs):
            return client(transport=httpx.ASGITransport(app=self.owner))

        local = httpx.ASGITransport(app=app, client=("192.168.9.8", 41350))
        with (patch.object(httpx, "AsyncClient", backend), patch.object(mobile, "LOCAL", self.owner.origin),
              patch.object(mobile, "SIGN", self.shell.review_origin)):
            async with client(base_url=app.origin, transport=local, headers={"Origin": app.origin}) as phone:
                for path in (SESSION, ADMIN + "/" + "f"*32):
                    app.sessions["old"] = time.monotonic() + 60, self.browser.cookies[COOKIE], "csrf"
                    phone.cookies.set(mobile.TRUST, "old", domain=app.host.split(":")[0])
                    self.owner.sessions.clear()
                    expired = await phone.get(path)
                    self.assertIn("Вход владельца", expired.text)
                    self.assertNotIn("old", app.sessions)
                    self.assertNotIn(mobile.TRUST, phone.cookies)
                    self.assertEqual((await phone.post(path, data={"secret": "test"})).status_code, 303)
                    if path == SESSION:
                        offer = await phone.get(path)
                        self.assertIn("Подписать доступ с root", offer.text)
                        self.assertIn(self.pc[1], offer.text)
                    else:
                        self.assertEqual((await phone.get(path)).status_code, 403)
                        self.assertIn(mobile.TRUST, phone.cookies)
                self.owner.sessions.clear()
                denied = await phone.post(ROOT, data={"session_id": "f"*32})
                self.assertEqual(denied.status_code, 403)
                self.assertNotIn(mobile.TRUST, phone.cookies)
                self.assertFalse(self.shell.root_active())
                self.assertTrue((self.folder / self.pc[1]).exists())

    async def test_desktop_and_mobile_share_session_state(self):
        from unittest.mock import patch
        import re
        import ssl
        import httpx
        from marvin.server.mobile import Mobile, TRUST
        from marvin.server.n8n.owner import SESSION, COOKIE, RENEW

        with patch.object(ssl, "create_default_context"):
            app = Mobile("192.168.9.9/24", b"x"*48, "ca", self.folder)
        local = httpx.ASGITransport(app=app, client=("192.168.9.50", 50001))
        async def backend(path, cookie, data=None):
            self.assertEqual(cookie, self.browser.cookies[COOKIE])
            if data is None:
                return await self.browser.get(path)
            return await self.browser.post(path, data=data)

        app.sessions["phone"] = time.monotonic() + 60, self.browser.cookies[COOKIE], "csrf"
        with patch.object(app, "backend", backend):
            async with httpx.AsyncClient(base_url=app.origin, transport=local, headers={"Origin": app.origin},
                                         cookies={TRUST: "phone"}) as phone:
                home = await phone.get(ADMIN)
                self.assertIn("Перейти к подписи", home.text)
                self.assertNotIn("data-remaining=", home.text)
                self.assertIn("Доверенные браузеры", home.text)
                self.assertIn('data-pin="' + self.pc[1] + '"', home.text)
                self.assertNotIn('name="session_id"', home.text)
                self.assertNotIn('src="https://', home.text)
                self.assertIn("img-src data:", home.headers["Content-Security-Policy"])
                page = await phone.get(SESSION)
                self.assertEqual(page.status_code, 200)
                self.assertIn("Подписать доступ с root на 2 часа", page.text)
                self.assertIn("session_id", page.text)
                await self.post(await self.signed_session())
                page = await phone.get(SESSION)
                self.assertIn("Остановить только root", page.text)
                self.assertIn('data-remaining="', page.text)
                self.assertIn(RENEW, page.text)
                self.assertIn('role="timer"', page.text)
                self.assertNotIn('name="session_id"', page.text)
                renewal = await phone.get(RENEW)
                self.assertIn("Подписать продление", renewal.text)
                self.assertIn("Подпишите до", renewal.text)
                self.assertNotIn("img-src data:", renewal.headers["Content-Security-Policy"])
                token = re.search('name="csrf" value="([^"]+)"', page.text)[1]
                self.assertEqual((await phone.post(SESSION, data=dict(csrf=token, revoke="root"))).status_code, 303)
                self.assertFalse(self.shell.root_active())
                self.assertIn("Сессия уже завершена", (await phone.get(RENEW)).text)

    async def test_mobile_session_from_pending_link(self):
        import re
        import ssl
        from base64 import b64decode
        from unittest.mock import patch
        import httpx
        from cryptography.hazmat.primitives import hashes
        from cryptography.hazmat.primitives.asymmetric import ec, utils
        from marvin.server.mobile import Mobile, TRUST
        from marvin.server.n8n.owner import ROOT, SESSION, COOKIE
        with patch.object(ssl, "create_default_context"):
            app = Mobile("192.168.9.9/24", b"x"*48, "ca", self.folder)
        app.sessions["phone"] = time.monotonic() + 60, self.browser.cookies[COOKIE], "csrf"
        async def backend(path, cookie, data=None):
            self.assertEqual(cookie, self.browser.cookies[COOKIE])
            if data is None:
                return await self.browser.get(path)
            reply = await self.browser.post(path, data=data, headers={"Origin": self.shell.review_origin})
            self.assertEqual(reply.status_code, 303)
            return reply
        async with self.peer() as self.admin:
            op = await self.call(PREPARE, **self.script())
            transport = httpx.ASGITransport(app=app, client=("192.168.9.8", 41350))
            with patch.object(app, "backend", backend), patch("marvin.server.shell.root_connection",
                                                              side_effect=ValueError("source_unavailable")):
                async with httpx.AsyncClient(base_url=app.origin, transport=transport, headers={"Origin": app.origin},
                                             cookies={TRUST: "phone"}) as phone:
                    page = await phone.get(ADMIN + "/" + op["operation_id"])
                    self.assertIn(SESSION, page.text)
                    offer = await phone.get(SESSION)
                    self.assertIn(op["operation_id"], offer.text)
                    message = b64decode(re.search('data-message="([^"]+)"', offer.text)[1])
                    private, kid = self.phone
                    r, s = utils.decode_dss_signature(private.sign(message, ec.ECDSA(hashes.SHA256())))
                    fields = dict(re.findall('name="(challenge|session_id)" value="([^"]+)"', offer.text))
                    fields.update(choice="approve", key_id=kid, signature=f"{r:064x}{s:064x}")
                    self.assertEqual((await phone.post(ROOT, data=fields)).status_code, 303)
                    self.assertIn("Остановить только root", (await phone.get(SESSION)).text)
                    self.assertEqual((await self.wait(op))["state"], "succeeded")
                    self.assertEqual((self.folder / "count").read_text(), "once\n")

    async def test_one_worker_session_and_invalid_signature(self):
        from unittest.mock import patch
        async with self.peer() as self.admin:
            first = await self.call(PREPARE, **self.script())
            with patch("marvin.server.shell.root_connection", side_effect=ValueError("source_unavailable")):
                fields = await self.signed_session()
                await self.post(fields | {"signature": "0"*128}, 403)
                self.assertFalse(self.shell.root_active())
                self.assertFalse((self.folder / "count").exists())
                await self.post(await self.signed_session())
                self.assertTrue(self.shell.root_active())
                self.assertEqual((await self.wait(first))["state"], "succeeded")
            self.assertEqual((self.folder / "count").read_text(), "once\n")

    async def test_one_worker_session_while_running(self):
        from unittest.mock import patch
        async with self.peer() as self.admin:
            first = await self.call(PREPARE, **self.script("echo start > busy; sleep 2"))
            await self.post(await self.review(first))
            async with asyncio.timeout(5):
                while not (self.folder / "busy").exists():
                    await asyncio.sleep(.01)
            with patch("marvin.server.shell.root_connection", side_effect=ValueError("source_unavailable")):
                await self.post(await self.signed_session())
            self.assertTrue(self.shell.root_active())
            self.assertEqual((await self.wait(first))["exit_code"], 0)

    async def test_sign_after_once(self):
        await self.form("close")
        await self.form("once")
        async with self.peer() as self.admin:
            first = await self.call(RUN, **self.command("true"))
            self.assertEqual((await self.wait(first))["exit_code"], 0)
            await self.post(await self.signed_session())
            self.assertTrue(self.shell.root_active())
            self.assertEqual(self.shell.mode, "open")
            self.assertEqual((await self.wait(await self.call(RUN, **self.command("true", "next"))))["exit_code"], 0)

    async def hold_queue(self, root=True):
        args = ("touch started; sleep 40", "run", 50)
        first = (await self.call(PREPARE, **self.script(*args)) if root else
                 await self.call(RUN, **self.command("touch count; touch started; sleep 40", "run", 50)))
        async with asyncio.timeout(5):
            while not (self.folder / "started").exists():
                await asyncio.sleep(.02)
        return first

    async def test_delegated_queue_after_five_minutes(self):
        from unittest.mock import patch
        from test_shell import CANCEL
        async with self.peer() as self.admin:
            await self.post(await self.signed_session())
            first = await self.hold_queue()
            second = await self.call(PREPARE, **self.script())
            self.assertEqual(second["waiting"]["reason"], "root_busy")
            until = self.shell.root_access[0].grant.expires
            clock = time.time
            with patch.object(time, "time", new=lambda: clock() + 310):
                replay = await self.call(PREPARE, **self.script())
                self.assertEqual(replay["operation_id"], second["operation_id"])
                later = await self.call(RUN, **self.command("echo later >> count", "later"))
                self.assertEqual(later["waiting"]["reason"], "file_queued")
                await self.call(CANCEL, operation_id=first["operation_id"])
                await self.wait(first)
                done = await self.wait(second)
                self.assertEqual(done["state"], "succeeded", done)
                self.assertEqual((await self.wait(later))["exit_code"], 0)
                self.assertEqual((self.folder / "count").read_text(), "once\nlater\n")
                self.assertEqual(second["approve_by"], until)
                self.assertEqual(replay["approve_by"], until)

    async def test_pending_promoted_to_session_waits_for_file(self):
        from unittest.mock import patch
        from test_shell import CANCEL
        async with self.peer() as self.admin:
            first = await self.hold_queue(root=False)
            second = await self.call(PREPARE, **self.script())
            await self.post(await self.signed_session())
            queued = await self.call(GET, operation_id=second["operation_id"])
            self.assertEqual(queued["waiting"]["reason"], "file_busy")
            self.assertEqual(queued["plan_sha256"], second["plan_sha256"])
            clock = time.time
            with patch.object(time, "time", new=lambda: clock() + 310):
                await self.call(CANCEL, operation_id=first["operation_id"])
                await self.wait(first)
                done = await self.wait(second)
                self.assertEqual(done["state"], "succeeded", done)
                self.assertEqual((self.folder / "count").read_text(), "once\n")
                self.assertEqual(queued["approve_by"], self.shell.root_access[0].grant.expires)

    async def stop_queued_session(self, expire):
        async with self.peer() as self.admin:
            await self.post(await self.signed_session())
            first = await self.hold_queue()
            second = await self.call(PREPARE, **self.script())
            if expire:
                self.shell.root_deadline = time.monotonic() - 1
                self.shell.expire()
            else:
                await self.form("stop_root")
            self.assertEqual((await self.wait(second))["state"], "cancelled")
            await self.wait(first)
            await self.post(await self.signed_session())
            replay = await self.call(PREPARE, **self.script())
            self.assertEqual(replay["state"], "cancelled")
            self.assertFalse((self.folder / "count").exists())

    async def test_queued_root_revoke(self):
        await self.stop_queued_session(False)

    async def test_queued_root_session_expiry(self):
        await self.stop_queued_session(True)

    async def test_one_time_approval_still_expires_in_queue(self):
        from unittest.mock import patch
        from test_shell import CANCEL
        async with self.peer() as self.admin:
            first = await self.hold_queue(root=False)
            second = await self.approved(self.script())
            await self.post(await self.signed_session())
            clock = time.time
            with patch.object(time, "time", new=lambda: clock() + 310):
                await self.call(CANCEL, operation_id=first["operation_id"])
                await self.wait(first)
                done = await self.wait(second)
                self.assertEqual((done["state"], done["error"]), ("expired", "expired_plan"))
                self.assertEqual((self.folder / "count").read_text(), "")

    async def test_command_near_end_inherits_existing_deadline(self):
        from unittest.mock import patch
        async with self.peer() as self.admin:
            await self.post(await self.signed_session())
            grant = self.shell.root_access[0].grant
            with patch.object(time, "time", return_value=grant.expires - 30):
                item = await self.call(PREPARE, **self.script())
                self.assertEqual(item["approve_by"], grant.expires)
                self.assertEqual((await self.wait(item))["state"], "succeeded")

    async def test_delegated_guard_uses_dispatch_challenge(self):
        from unittest.mock import patch
        from marvin.server import root_recovery as recovery
        from test_guard import CONFIRM, GuardTests
        self.pending = self.folder / "pending"
        self.flag = self.folder / "service"
        self.flag.write_text("before\n")
        with patch.object(recovery, "DIRECTORY", self.pending), patch.object(recovery, "system"):
            async with self.peer() as self.admin:
                await self.post(await self.signed_session())
                op = await self.call(PREPARE, **GuardTests.plan(self))
                challenge = await GuardTests.challenge(self, op)
                self.assertTrue(self.pending.exists())
                self.assertEqual(self.flag.read_text(), "after\n")
                await self.call(CONFIRM, **challenge)
                self.assertEqual((await self.wait(op))["state"], "succeeded")
                self.assertFalse(self.pending.exists())

    async def test_four_commands_plus_one_root(self):
        from concurrent.futures import ThreadPoolExecutor
        from test_shell import CANCEL
        # Five threads stand in for systemd workers. Leave just one shared
        # thread for MCP status, cancellation and queue admission.
        asyncio.get_running_loop().set_default_executor(ThreadPoolExecutor(max_workers=6))
        async with self.peer() as self.admin:
            await self.post(await self.signed_session())
            regular = [await self.call(RUN, **self.command(f"echo start > active{i}; sleep 20", str(i), 25))
                       for i in range(4)]
            root = await self.call(PREPARE, **self.script("echo root > privileged; sleep 20", "root1", 25))
            async with asyncio.timeout(6):
                while not (self.folder / "privileged").exists() or len(list(self.folder.glob("active?"))) < 4:
                    await asyncio.sleep(.02)
            extra = await self.call(RUN, **self.command("true", "fifth"))
            self.assertEqual(extra["waiting"]["reason"], "command_limit")
            later = await self.call(PREPARE, **self.script("true", "root2"))
            self.assertEqual(later["waiting"]["reason"], "root_busy")
            for item in [*regular, root]:
                await self.call(CANCEL, operation_id=item["operation_id"])
            for item in (extra, later):
                self.assertEqual((await self.wait(item))["exit_code"], 0)

    async def test_file_wait_and_bypass(self):
        async with self.peer() as self.admin:
            await self.post(await self.signed_session())
            path = self.folder / "shared"
            path.touch()
            alias = self.folder / "alias"
            alias.symlink_to(path)
            first = await self.call(RUN, **self.command("echo first >> shared; sleep 2"))
            async with asyncio.timeout(4):
                while not path.read_text():
                    await asyncio.sleep(.01)
            args = self.script("echo second >> alias", "next")
            second = await self.call(PREPARE, **args)
            self.assertEqual(second["job_state"], "queued")
            self.assertEqual(second["waiting"]["reason"], "file_busy")
            self.assertEqual(second["waiting"]["file_path"], str(alias))
            self.assertEqual(second["waiting"]["blocking_operation_id"], first["operation_id"])
            self.assertEqual((await self.call(PREPARE, **args))["operation_id"], second["operation_id"])
            third = await self.call(RUN, **self.command("echo third >> ./shared", "third"))
            other = await self.call(RUN, **self.command("echo independent > other", "other"))
            self.assertEqual((await self.wait(other))["exit_code"], 0)
            self.assertEqual(path.read_text(), "first\n")
            for item in (first, second, third):
                self.assertEqual((await self.wait(item))["exit_code"], 0)
            self.assertEqual(path.read_text(), "first\nsecond\nthird\n")

    async def test_unknown_scope_and_cancel(self):
        from test_shell import CANCEL
        async with self.peer() as self.admin:
            first = await self.call(RUN, **self.command('p=target; echo start > "$p"; sleep 3'))
            await self.wait(first, running=True)
            second = await self.call(RUN, **self.command("echo overwrite > target", "wait"))
            self.assertEqual(second["waiting"]["reason"], "write_scope_unknown")
            await self.call(CANCEL, operation_id=second["operation_id"])
            self.assertEqual((await self.wait(second))["state"], "cancelled")
            self.assertEqual((await self.wait(first))["exit_code"], 0)
            self.assertEqual((self.folder / "target").read_text(), "start\n")
