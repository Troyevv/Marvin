"""Only the current personal device receives validated, inert display data."""

import json
import sqlite3
from types import SimpleNamespace
import unittest
from uuid import uuid4

from jsonschema import Draft202012Validator

from marvin.server import household, phone_inbox


class PhoneInbox(unittest.TestCase):
    def setUp(self):
        self.db = sqlite3.connect(":memory:")
        self.addCleanup(self.db.close)
        self.db.execute("CREATE TABLE local_preferences(name TEXT PRIMARY KEY, value TEXT)")
        self.profile = str(uuid4())
        self.phone = SimpleNamespace(kind="phone", device_id=str(uuid4()), digest="a" * 64)
        self.family = household.Household(profiles={self.profile: "Family"},
            assignments={self.phone.device_id: household.Assignment(credential=self.phone.digest,
                                                                    owner=self.profile)})
        self.owner = phone_inbox.scope(self.db, self.family, self.phone)
        self.args = dict(profile_id=self.profile, message_id="reply-1")

    def send(self, name="marvin_show_message", **fields):
        call = dict(name=name, arguments={**self.args, **fields})
        phone_inbox.prepare(call, self.owner)
        return call

    def test_only_personal_assignment(self):
        self.assertEqual(self.owner, dict(profile_id=self.profile, assignment="initial"))
        for kind in ("tv", "windows"):
            self.phone.kind = kind
            self.assertIsNone(phone_inbox.scope(self.db, self.family, self.phone))
        self.phone.kind = "tablet"
        self.assertEqual(phone_inbox.scope(self.db, self.family, self.phone), self.owner)
        with self.assertRaisesRegex(ValueError, "permission_denied"):
            self.send("marvin_get_message_status", profile_id=str(uuid4()))
        from marvin.server import editions
        editions.detach(self.db, self.phone.device_id, self.profile)
        self.assertNotEqual(phone_inbox.scope(self.db, self.family, self.phone), self.owner)
        self.family.assignments[self.phone.device_id].owner = "shared"
        self.assertIsNone(phone_inbox.scope(self.db, self.family, self.phone))
        self.owner = None
        with self.assertRaisesRegex(ValueError, "permission_denied"):
            self.send("marvin_get_message_status")

    def test_rich_response_limits_and_retry_digest(self):
        for name, model in phone_inbox.TOOLS.items():
            schema = model.model_json_schema()
            Draft202012Validator.check_schema(schema)
            sample = phone_inbox.example(name, self.family, self.phone)
            Draft202012Validator(schema).validate(sample)
            model.model_validate(sample)
        fields = dict(title="Test", source="ChatGPT", content_markdown="**Ready**")
        first = self.send(**fields)
        self.assertEqual(first["inbox"], self.owner)
        self.assertEqual(self.send(**fields, rich_response=None)["payload_digest"], first["payload_digest"])
        self.assertNotEqual(self.send(**dict(fields, title="Different"))["payload_digest"], first["payload_digest"])
        for invalid in [dict(content_markdown=""), dict(title="x"*81), dict(related_task_id="42"),
                        dict(notification={}), dict(rich_response=dict(version=1, blocks=[dict(type="html")])),
                        dict(rich_response=dict(version=1, blocks=[dict(type="table", columns=["A"], rows=[[]])]))]:
            with self.assertRaisesRegex(ValueError, "invalid_argument"):
                self.send(**{**fields, **invalid})
        self.assertNotIn("payload_digest", self.send("marvin_get_message_status"))

    def test_stream_and_status_are_separate(self):
        op = dict(op="create", title="News", source="Dot", response=dict(version=1, blocks=[]))
        result = self.send("marvin_update_message", revision=1, update=op)
        self.assertIn("payload_digest", result)
        self.assertNotIn("title", json.dumps(self.send("marvin_get_stream_status")))
        with self.assertRaisesRegex(ValueError, "invalid_argument"):
            self.send("marvin_update_message", revision=257, update=op)
        with self.assertRaisesRegex(ValueError, "invalid_argument"):
            self.send("marvin_get_stream_status", update=op)
