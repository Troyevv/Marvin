import base64
import json
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from pydantic import ValidationError

from marvin import release_notes as notes
from marvin.core import ipc, language
from marvin.edgpt.flight_state import jump_unit
from marvin.edgpt.outfitting import display_module
from marvin.edgpt.player_labels import material, mission_name
from marvin.ui.formatting import display_number
from marvin.ui.language import qt_tr
from marvin.updates.history import History, display_rows, page_rows


class Languages(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.addCleanup(language.activate, language.current())
        self.profile = Path(self.enterContext(tempfile.TemporaryDirectory()))

    def test_new_existing_interrupted_and_unsupported(self):
        for tag, code in (("ru_RU", "ru"), ("ru-KZ", "ru"), ("en_US", "en"), ("fr_FR", "en"), ("", "en")):
            with patch.object(language.locale, "getlocale", return_value=(tag, None)), \
                    patch.object(language, "os", SimpleNamespace(name="posix")):
                self.assertEqual(language.system_language(), code)
        with patch.object(language, "system_language", return_value="en"):
            (self.profile / "runtime.lock").touch()
            self.assertEqual(language.resolve(self.profile), "en")
            self.assertFalse((self.profile / language.FILE).exists())
            self.assertEqual(language.resolve(self.profile, initialize=True), "en")
            self.assertEqual(language.resolve(self.profile), "en")
        with patch.object(language, "system_language", return_value="ru"):
            self.assertEqual(language.resolve(self.profile), "en")
        pref = self.profile / language.FILE
        pref.unlink()
        (self.profile / "core.sqlite").touch()
        with patch.object(language, "system_language", return_value="en"):
            self.assertEqual(language.resolve(self.profile, initialize=True), "ru")
        for invalid in (b"?", b'{"language":"de"}', b'{"language":[]}', b"x"*4096):
            pref.write_bytes(invalid)
            with self.assertLogs(language.log, "WARNING"):
                self.assertEqual(language.resolve(self.profile, initialize=True), "ru")
            self.assertEqual(pref.read_bytes(), invalid)

    async def test_only_panel_can_save_and_failure_keeps_both_languages_unchanged(self):
        from marvin.runtime import Management
        panel = Mock(panel_token="a"*64)
        service = SimpleNamespace(windows=panel, profile=self.profile)
        language.save(self.profile, "ru")
        language.activate("ru")
        action = ipc.LanguageChoice(op="ui_language", panel_token=panel.panel_token, code="en")
        with self.assertRaises(ValidationError):
            ipc.LanguageChoice(op="ui_language", code="en")
        with self.assertRaisesRegex(ValueError, "permission_denied"):
            await Management.dispatch(service, action.model_copy(update={"panel_token": "b"*64}))
        with patch("marvin.core.config.atomic_write", side_effect=PermissionError), self.assertRaises(PermissionError):
            await Management.dispatch(service, action)
        self.assertEqual((language.current(), language.resolve(self.profile)), ("ru", "ru"))
        self.assertEqual(await Management.dispatch(service, action), {"code": "en"})
        self.assertEqual((language.current(), language.resolve(self.profile)), ("en", "en"))

    def test_mixed_journal_and_language_round_trip(self):
        row = {"Item": "int_hyperdrive_size5_class5", "Slot": "FrameShiftDrive",
               "Item_Localised": "Рамочно-сместительный двигатель"}
        raw = json.dumps(row)
        for code in ("ru", "en", "ru"):
            language.activate(code)
            english = code == "en"
            self.assertEqual(display_module(row)["title"], "Frame Shift Drive" if english else row["Item_Localised"])
            self.assertEqual(display_module(row)["symbol"], row["Item"])
            self.assertEqual(json.dumps(row), raw)
            self.assertEqual(material("iron"), "Iron" if english else "Железо")
            self.assertEqual(qt_tr("LanguageChoice", "Language"), "Language" if english else "Язык")
            self.assertEqual(display_number(-12345.75), "−12,345.75" if english else "−12 345,75")
            self.assertEqual([jump_unit(n) for n in (1, 2, 5, 21)],
                             ["jump", "jumps", "jumps", "jumps"] if english else ["прыжок", "прыжка", "прыжков", "прыжок"])
            if english:
                self.assertEqual(display_module(dict(row, Item="opaque"))["title"], "Unknown module")
                self.assertEqual(mission_name({"LocalisedName": "Курьер", "Name": "Mission_Courier"}), "Data delivery")
                self.assertEqual(language.descriptor("Система"), "System")

    def test_server_card_follows_local_language_without_refetch(self):
        from marvin.desktop.catalogue import Catalogue
        card = dict(name="marvin_server_system_summary", title="Сводка системы", description="Source")
        custom = dict(name="marvin_server_wf_shop", title="Покупки", description="Custom")
        client = Catalogue(self.profile)
        client.snapshot = SimpleNamespace(items=[card, custom], device=None, devices=[])
        for code in ("ru", "en", "ru"):
            language.activate(code)
            first, second = client.view()["items"]
            self.assertEqual(first["title"], "System summary" if code == "en" else "Сводка системы")
            self.assertEqual(client.view(query="CPU" if code == "en" else "память")["count"], 1)
            self.assertEqual(first["source_description"], "Source")
            self.assertEqual(second, custom)
            self.assertEqual(card["title"], "Сводка системы")

    def test_cached_update_status_follows_profile_without_another_check(self):
        from marvin.updates.service import Updates
        language.activate("ru")
        updates = Updates(SimpleNamespace(profile=self.profile), 0)
        updates.view.update(checked="14.12.2026 19:26")
        updates.progress("verify", language.Notice("updates.service", "Checking saved package."))
        original = updates.view.copy()
        language.activate("en")
        view = updates.snapshot(False, False, [], {})
        self.assertEqual(view["checked"], "2026-12-14 19:26")
        self.assertEqual(view["message"], "Checking saved package.")
        self.assertEqual(updates.view, original)
        language.activate("ru")
        self.assertEqual(updates.snapshot(False, False, [], {}), original)

    def test_verified_release_only_and_legacy_link(self):
        language.activate("en")
        entry = json.loads((Path(__file__).parents[1] / "changes/core/ui-language.json").read_bytes())
        doc = notes.assemble("marvin", "v1.0.0", "a"*40, [entry], {})
        doc["manifest"] = "b"*64
        resource = notes.english_resource(doc)
        data = notes.encode(resource)
        key = Ed25519PrivateKey.generate()
        store = History(self.profile, base64.b64encode(key.public_key().public_bytes_raw()))
        store.directory.mkdir()
        path = store.directory / "v1.0.0.en.json"
        path.write_bytes(data)
        path.with_suffix(".sig").write_bytes(base64.b64encode(key.sign(data)))
        with patch.object(notes, "local_translations", return_value={}):
            loaded = store.translations(doc)
            self.assertEqual(loaded, resource["translations"])
            self.assertEqual(store.translations(dict(doc, revision="0"*40)), {})
            self.assertEqual(store.translations(dict(doc, manifest="1"*64)), {})
            path.write_bytes(data + b" ")
            self.assertEqual(store.translations(doc), {})
        rows = display_rows(page_rows([("v1.0.0", [entry, dict(entry, title="Другой текст")], "")]))
        self.assertEqual(rows[0]["title"], "Choose your Marvin language")
        self.assertTrue(rows[1]["original"])
        self.assertNotIn("Другой текст", str(rows))
