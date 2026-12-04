"""A branch keeps its Dot history and its own verified receivers across a seed export."""

from contextlib import ExitStack, closing
from datetime import UTC, datetime, timedelta
import os
from pathlib import Path
import secrets
import tempfile
import time
import unittest

from marvin.core.config import Route, Settings, load, prepare_profile, read_key, remember_key, save
from marvin.core.storage import Store
from marvin.dev_profiles import export_seed, initialize_from_seed
from marvin.dot.briefing_editions import latest
from marvin.dot.contracts import Report
from marvin.dot.events import Requests, Subscription
from marvin.dot.service import Service
from marvin.mcp.access import LocalAccess


class DotDevProfiles(unittest.TestCase):
    def open_dot(self, stack, profile):
        core, dot = (stack.enter_context(closing(Store(profile, name))) for name in ("core", "dot"))
        access = LocalAccess(profile)
        access.module("dot", True)
        access.restore_policy()
        service = Service(dot, core)
        requests = Requests(
            service, access.require,
            authority=access.grant_identity, generation=access.generation,
        )
        return service, access, (requests, requests.briefings, requests.proactive)

    def test_original_briefing_and_receivers_survive_an_isolated_seed(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        original, seed, other = (root / name for name in ("original", "seed", "other"))
        prepare_profile(original)
        settings = Settings(route=Route(mode="http", host="127.0.0.1", port=18880),
                            tunnel_id="tunnel_fixture", connect_at_start=True)
        save(original, settings)
        if os.name == "nt":
            remember_key(original, settings.tunnel_id, "fixture-only")
        now = datetime.now(UTC)
        report = Report(version=1, briefing_id="saved", generated_at=now,
                        valid_until=now + timedelta(hours=1), timezone="UTC",
                        cards=[dict(category="tasks", title="Fixture", text="Saved in Dot",
                                    provenance="test", observed_at=now)])
        url = "https://receiver.example/events"
        with ExitStack() as stack:
            service, access, channels = self.open_dot(stack, original)
            service.configure({"allowed": ["tasks"]})
            service.publish(report, lambda: None)
            for grant in ("dot_events", "dot_proactive"):
                access.set_policy(grant, "always")
            access.set_policy("dot_notify", "session")
            for channel in channels:
                channel.file.save(Subscription(id=channel.receiver_id(url), url=url, key=secrets.token_bytes(32),
                                               epoch=access.require(channel.permission), expires=time.time()+3600,
                                               grant_id=access.grant_identity(channel.permission),
                                               correlation_key=secrets.token_bytes(32)))
            leases = [channel.file.path.read_bytes() for channel in channels]

        export_seed(original, seed)
        self.assertEqual({item.name for item in seed.iterdir()}, {"dev-seed.json"})
        initialize_from_seed(seed, other)
        copied = load(other)
        self.assertEqual(copied.route.model_dump(), settings.route.model_dump())
        self.assertFalse(copied.connect_at_start)
        self.assertFalse(copied.tunnel_id)
        with ExitStack() as stack:
            service, access, channels = self.open_dot(stack, other)
            self.assertIsNone(latest(service, lambda: None).report)
            with self.assertRaisesRegex(ValueError, "permission_denied"):
                access.require("dot_notify")
            for channel in channels:
                access.require(channel.permission)
                channel.reconcile()
                self.assertIsNone(channel.sub)
                self.assertFalse(channel.file.path.exists())

        with ExitStack() as stack:
            service, access, channels = self.open_dot(stack, original)
            self.assertEqual(latest(service, lambda: None).report, report)
            self.assertEqual(load(original).tunnel_id, settings.tunnel_id)
            self.assertTrue(load(original).connect_at_start)
            if os.name == "nt":
                self.assertEqual(read_key(original, settings.tunnel_id, ""), "fixture-only")
            for channel, saved in zip(channels, leases, strict=True):
                channel.reconcile()
                self.assertEqual(channel.approved_url, url)
                self.assertEqual(channel.phase, "registered")
                self.assertEqual(channel.file.path.read_bytes(), saved)
