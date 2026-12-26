"""Owner-only grouping of existing devices without replacing their credentials."""

import re
import time
from types import SimpleNamespace
import unittest
from uuid import uuid4

import httpx

from marvin.server import household
from marvin.server.household_owner import panel
from marvin.server.n8n.owner import FAMILY
import test_link


class Profiles(unittest.IsolatedAsyncioTestCase):
    asyncSetUp = test_link.Devices.asyncSetUp
    route = test_link.Devices.route

    async def test_authenticated_owner_and_mobile(self):
        from unittest.mock import patch
        from marvin.server.mobile import Mobile, TRUST
        from marvin.server.n8n.owner import COOKIE, Owner

        reg = SimpleNamespace(ops=SimpleNamespace(core=self.core.registry.core))
        shell = SimpleNamespace(core=self.core, ops=SimpleNamespace(registration=reg))
        owner = Owner(None, "https://owner.test", None, b"x"*48, shell)
        owner.sessions["local"] = (time.monotonic() + 60, {})
        browser = await self.enterAsyncContext(httpx.AsyncClient(
            base_url=owner.origin, transport=httpx.ASGITransport(app=owner),
            headers={"Origin": owner.origin}, cookies={COOKIE: "local"}))

        async def backend(path, cookie, data):
            self.assertEqual(cookie, "local")
            return await browser.get(path) if data is None else await browser.post(path, data=data)

        with patch("ssl.create_default_context"):
            mobile = Mobile("192.168.9.9/24", b"x"*48, "ca")
        mobile.sessions["phone"] = time.monotonic() + 60, "local", "csrf"
        mobile.backend = backend
        phone = await self.enterAsyncContext(httpx.AsyncClient(
            base_url=mobile.origin, transport=httpx.ASGITransport(app=mobile, client=("192.168.9.6", 1234)),
            headers={"Origin": mobile.origin}, cookies={TRUST: "phone"}))
        response = await phone.get(FAMILY)
        self.assertEqual(response.status_code, 200)
        nonce = re.search('name="challenge" value="([^"]+)"', response.text)[1]
        fields = dict(challenge=nonce, action="create", target="", value="Дом")
        for client in (browser, phone):
            rejected = await client.post(FAMILY, data=fields, headers={"Origin": "https://foreign.test"})
            self.assertEqual(rejected.status_code, 403)
        saved = await phone.post(FAMILY, data=fields)
        self.assertEqual(saved.status_code, 303)
        self.assertEqual(saved.headers["location"], mobile.origin + FAMILY)
        self.assertIn("Дом", (await browser.get(FAMILY)).text)
        self.assertEqual((await browser.post(FAMILY, data=fields)).status_code, 403)

    async def test_family(self):
        await self.app.status()
        devices = self.app.gateway.devices
        originals = list(self.rows)
        challenges = {}
        owner = SimpleNamespace(session=lambda token: challenges if token == "owner" else None,
                                shell=SimpleNamespace(core=self.core), origin="https://test")

        def render():
            return panel(owner, "owner", None, FAMILY).body.decode()

        def submit(action, target="", value="", *, status=303):
            nonce = re.search('name="challenge" value="([^"]+)"', render())[1]
            data = dict(challenge=nonce, action=action, target=target, value=value)
            result = panel(owner, "owner", data, FAMILY)
            self.assertEqual(result.status_code, status)
            with self.assertRaises(ValueError):
                panel(owner, "owner", data, FAMILY)
            return result.body.decode()

        with self.assertRaises(ValueError):
            panel(owner, "stranger", None, FAMILY)
        self.assertIn("Без профиля", render())
        submit("create", value="Север")
        submit("create", value="Юг")
        submit("create", value="<script>", status=200)
        submit("create", value="север", status=200)
        first, second = devices.store.run(household.read).profiles
        a, b = [row.device_id for row in self.rows[:2]]
        submit("assign", a, first)
        submit("assign", b, second)
        submit("rename", first, "Дом")
        self.assertIn("Дом", render())
        profiles = await self.route("list_profiles")
        self.assertEqual(profiles.structuredContent["profiles"], [
            dict(profile_id=first, name="Дом"), dict(profile_id=second, name="Юг")])
        self.assertTrue((await self.route("get_profile")).isError)
        details = (await self.route("get_profile", profile_id=first)).structuredContent
        self.assertEqual(details["name"], "Дом")
        self.assertEqual({row["device_id"]: row["profile_name"] for row in details["devices"]},
                         {self.core.device_id: None, a: "Дом"})
        self.assertIn("перенесите", submit("remove", first, status=200))
        self.assertEqual(self.rows, originals)

        async def listed(**args):
            response = await self.route("list_devices", **args)
            self.assertFalse(response.isError, response.structuredContent)
            self.assertNotIn(self.rows[0].digest, response.model_dump_json())
            return {row["device_id"]: row for row in response.structuredContent["devices"]}

        self.assertEqual({key: row["profile_name"] for key, row in (await listed()).items()},
                         {self.core.device_id: None, a: "Дом", b: "Юг"})
        submit("rename", first, "Новый дом")
        self.assertEqual((await listed(profile_id=first))[a]["profile_name"], "Новый дом")
        self.assertEqual(set(await listed(profile_id=first)), {self.core.device_id, a})
        self.assertEqual(set(await listed(profile_id=second)), {self.core.device_id, b})
        self.assertTrue((await self.route("list_devices", profile_id=str(uuid4()))).isError)
        submit("assign", b, "shared")
        self.assertTrue((await listed(profile_id=first))[b]["shared"])
        self.assertIsNone((await listed(profile_id=first))[b]["profile_name"])
        submit("assign", a, second)
        submit("remove", first)
        self.assertNotIn(first, devices.store.run(household.read).profiles)
        self.assertEqual((await listed())[a]["profile_id"], second)
        self.assertEqual((await listed())[a]["profile_name"], "Юг")

        nonce = re.search('name="challenge" value="([^"]+)"', render())[1]
        self.rows[0] = self.rows[0].model_copy(update={"digest": "a"*64})
        with self.assertRaises(ValueError):
            panel(owner, "owner", dict(challenge=nonce, action="assign", target=a, value="shared"), FAMILY)
        self.assertIsNone((await listed())[a]["profile_id"])
        self.assertIsNone((await listed())[a]["profile_name"])
        self.assertNotIn(a, await listed(profile_id=second))
        with self.assertRaisesRegex(ValueError, "stale_revision"):
            devices.store.run(household.change, 0, {}, "create", "", "Новое")
