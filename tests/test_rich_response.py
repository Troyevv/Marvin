import json
import tempfile
import unittest
from pathlib import Path
from pydantic import TypeAdapter, ValidationError
from marvin.core.history import History
from marvin.core.rich_response import RichResponse, Update, update_message
from marvin.core.storage import Store, Outbox
from marvin.ui.formatting import display_number, response_blocks, response_text

CHANGES = TypeAdapter(Update)
EXAMPLE = Path(__file__).parents[1] / "docs/integration/rich-example.json"


class RichResponseTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name)
        self.store = Store(self.path, "core")
        self.addCleanup(lambda: self.store.close())
        self.now = 10.0
        self.create = dict(
            op="create",
            title="Приёмка",
            source="Тест",
            response=dict(version=1, blocks=[]),
        )
        self.item = {"type": "heading", "text": "<img src='https://example.invalid/i'>"}
        self.append = dict(op="append", blocks=[self.item])

    def send(self, revision, change, authorize=lambda: None):
        return update_message(
            self.store,
            "a",
            revision,
            CHANGES.validate_python(change),
            authorize,
            lambda: self.now,
        )

    def test_only_tagged_game_visuals_get_extra_transport_space(self):
        from marvin.codex.app_server import check_output, MAX_TEXT
        text = "a" * MAX_TEXT
        wire = text + "\n```marvin\n{}\n```"
        check_output(wire, True)
        for value, game in ((wire, False), (text + "a", True), ("a" + wire, True),
                            (wire + "a" * 16400, True)):
            with self.assertRaisesRegex(ValueError, "codex_output"):
                check_output(value, game)

    def test_game_answer_deltas_and_rich_fallback(self):
        from marvin.desktop.assistant import sol_parts
        from marvin.ui.formatting import response_blocks
        summary = "## Маршрут\n\n- **Прыжки**: 2\n- Запас *есть*"
        data = '{"version":1,"blocks":[{"type":"progress","label":"Запас","value":70}]}'
        wire = summary + "\n```marvin\n" + data + "\n```"
        for end in range(len(summary), len(wire) + 1):
            visible, rich = sol_parts(wire[:end])
            self.assertEqual(visible.strip(), summary)
            self.assertIsNone(rich)
        text, rich = sol_parts(wire, final=True)
        self.assertEqual(text, summary)
        self.assertEqual(rich["blocks"][0]["value"], 70)
        for invalid in (wire[:-3], wire.replace('70', '110'), wire.replace('progress', 'script'),
                        wire.replace('"version":1', '"version":1,"html":"<img src=x>"')):
            self.assertEqual(sol_parts(invalid, final=True), (summary, None))
        prose = summary + "\n\n<img src='file:///sample'><script>bad()</script>\n\n```js\nalert(1)\n```"
        self.assertEqual(sol_parts(prose, final=True), (prose, None))
        blocks = response_blocks({}, prose)
        self.assertEqual([b["type"] for b in blocks], ["heading", "text", "text", "code"])
        self.assertIn("<strong>", blocks[1]["html"])
        self.assertNotIn("<img", blocks[2]["html"])
        self.assertNotIn("<script", blocks[2]["html"])

    def test_russian_numbers_across_table_kpis_chart_and_copy(self):
        self.assertEqual(display_number(-12345.75), "−12 345,75")
        self.assertEqual(display_number(-0.0), "0")
        self.assertEqual(display_number(None), "—")
        self.assertEqual(display_number("001.05"), "001.05")
        report = {
            "version": 1,
            "blocks": [{"type": "table", "columns": ["p95"], "rows": [[-12345.75]]}],
        }
        table = response_blocks(report, "")[0]
        self.assertEqual(table["rows"][1][0], "−12 345,75")
        self.assertIn("−12 345,75", table["tsv"])
        self.assertEqual(response_text({"rich_response": report}), table["tsv"])

    def test_resume_and_conflicting_replay(self):
        self.send(1, self.create)
        self.send(2, self.append)
        self.store.close()
        self.store = Store(self.path, "core")
        self.assertEqual(self.send(1, self.create).revision, 2)
        self.assertEqual(self.send(2, self.append).revision, 2)
        with self.assertRaisesRegex(ValueError, "conflict"):
            self.send(2, dict(op="cancel"))
        with self.assertRaisesRegex(ValueError, "conflict"):
            self.send(4, dict(op="finish"))
        self.assertEqual(
            self.send(
                3, dict(op="replace", index=0, block=dict(type="divider"))
            ).revision,
            3,
        )
        self.assertEqual(self.send(4, dict(op="finish")).stream_state, "complete")
        self.assertEqual(self.send(4, dict(op="finish")).revision, 4)
        with self.assertRaisesRegex(ValueError, "conflict"):
            self.send(5, self.append)
        message = History(self.store).message("a")
        self.assertEqual(message["rich_response"]["blocks"], [dict(type="divider")])
        self.assertEqual(
            self.store.run(
                lambda db: db.execute("SELECT COUNT(*) FROM audit").fetchone()[0]
            ),
            1,
        )

    def test_timeout_atomic_refusal_and_delivery(self):
        self.send(1, self.create)
        count = 0

        def revoked():
            nonlocal count
            count += 1
            if count == 2:
                raise ValueError("permission_denied")

        with self.assertRaisesRegex(ValueError, "permission_denied"):
            self.send(2, self.append, revoked)
        self.assertEqual(self.send(1, self.create).revision, 1)
        History(self.store).delivery("a", "displayed")
        self.assertEqual(self.send(2, self.append).delivery, "displayed")
        self.now += 121
        self.assertEqual(self.send(2, self.append).stream_state, "timeout")
        with self.assertRaisesRegex(ValueError, "conflict"):
            self.send(3, dict(op="finish"))

    def test_mixed_format_safety_and_old_delivery(self):
        self.assertEqual(response_blocks({}, "## Legacy")[0]["html"], "Legacy")
        old = '{"title":"v0","content_markdown":"Old"}'
        Outbox(self.store).accept("old", old, lambda: None)
        self.assertEqual(History(self.store).message("old")["content_markdown"], "Old")
        rich = json.loads(EXAMPLE.read_text("utf8"))
        rich["rich_response"] = RichResponse.model_validate(
            rich["rich_response"]
        ).model_dump()
        self.assertIn("p95", response_text(rich))
        blocks = response_blocks(
            dict(
                version=1,
                blocks=[
                    self.item,
                    dict(type="code", language="xml", text=self.item["text"]),
                ],
            ),
            "",
        )
        self.assertNotIn("<img", blocks[0]["html"])
        self.assertNotIn("<img", blocks[1]["highlight"])
        self.assertIn("&lt;img", blocks[1]["highlight"])
        with self.assertRaises(ValidationError):
            RichResponse.model_validate(dict(version=True, blocks=[]))
        for item in (
            dict(type="image", url="https://example.invalid"),
            dict(type="code", text="a" * 4097),
            dict(type="table", columns=["a"], rows=[[1, 2]]),
            dict(
                type="chart",
                kind="line",
                title="x",
                labels=["a"],
                series=[dict(name="x", values=[1, 2])],
            ),
            dict(type="progress", label="x", value=float("nan")),
            dict(type="divider", command="open"),
        ):
            with self.subTest(item=item["type"]), self.assertRaises(ValidationError):
                RichResponse.model_validate(dict(version=1, blocks=[item]))
        with self.assertRaises(ValidationError):
            RichResponse.model_validate(
                dict(version=1, blocks=[dict(type="code", text="д" * 4000)] * 3)
            )
