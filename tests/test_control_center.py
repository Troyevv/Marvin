"""R1.4 contracts that cross storage, the registry, and the Markdown renderer."""

import json
import tempfile
import unittest
from pathlib import Path

from marvin.core.history import History
from marvin.core.modules import EventBus, Manifest, Module, Registry
from marvin.core.storage import Outbox, Store
from marvin.mcp.access import LocalAccess
from marvin.ui.formatting import markdown_blocks, module_rows


class ControlCenterContracts(unittest.TestCase):
    def test_cleanup_keeps_retry_conflicts_and_queued_messages(self):
        profile = Path(self.enterContext(tempfile.TemporaryDirectory()))
        store = Store(profile, "core")
        self.addCleanup(store.close)
        box, history = Outbox(store), History(store)
        payload = json.dumps(
            {"title": "Ответ", "content_markdown": "Русский текст"}, ensure_ascii=False
        )
        for mid in ("shown", "pending"):
            box.accept(mid, payload, lambda: None)
        history.delivery("shown", "displayed")
        history.delivery("shown", "dismissed")
        self.assertEqual(len(history.page(query="ТЕКСТ")["items"]), 2)
        store.run(lambda db: db.execute("UPDATE audit SET at='2000-01-01'"))
        history.prune()
        self.assertEqual(history.message()["id"], "pending")
        self.assertFalse(history.message("shown"))
        self.assertEqual(
            box.accept("shown", payload, lambda: None).delivery, "dismissed"
        )
        with self.assertRaisesRegex(ValueError, "conflict"):
            box.accept("shown", "{}", lambda: None)
        self.assertEqual(len(history.page()["items"]), 1)

    def test_render_widgets_without_active_content(self):
        blocks = markdown_blocks(
            "# Заголовок\n\n> **Цитата**\n\n| А | Б |\n|---|---|\n| 1 | 2 |\n\n```txt\n<script>\n```\n\n![фото](https://example.com/i.png) <img src=file:///x>\n\n1. [Ссылка](https://example.com)"
        )
        self.assertEqual(
            [b["type"] for b in blocks[:4]], ["heading", "quote", "table", "code"]
        )
        self.assertEqual(blocks[2]["rows"], [["А", "Б"], ["1", "2"]])
        self.assertEqual(blocks[3]["text"], "<script>")
        content = "".join(b.get("html", "") for b in blocks)
        self.assertNotIn("<img", content)
        self.assertNotIn("https://example.com/i.png", content)
        self.assertIn("<ol>", content)
        self.assertIn("<strong>", content)
        self.assertIn('href="https://example.com"', content)


class RegistryPresentation(unittest.IsolatedAsyncioTestCase):
    async def test_added_module_is_switchable_without_page_changes(self):
        profile = Path(self.enterContext(tempfile.TemporaryDirectory()))
        core = Store(profile, "core")
        self.addCleanup(core.close)
        registry = Registry({"core": core}, EventBus(), LocalAccess())
        registry.modules["extra"] = Module(Manifest("extra", 1, ()), {})
        await registry.configure("extra", True)
        view = module_rows([m.health() for m in registry.modules.values()])
        self.assertEqual(
            next(m["state"] for m in view if m["name"] == "extra"), "running"
        )
        await registry.configure("extra", False)
        self.assertEqual(registry.settings()["extra"], 0)
        with self.assertRaisesRegex(ValueError, "unsupported"):
            await registry.configure("core", False)
