"""Guards for app-wide UI conventions that are easy to miss when adding a page."""
import json
import re
import tempfile
import unittest
from pathlib import Path

from app.tbc import database

TEMPLATES = Path(__file__).resolve().parents[1] / "app" / "tbc" / "templates"
FORM = re.compile(r"<form\b.*?</form>", re.S)
DESTRUCTIVE_ACTION = re.compile(r'action="[^"]*(?:delete|revoke|reset-pairing|totp-disable)"')


class DestructiveFormTests(unittest.TestCase):
    def test_every_destructive_form_triggers_the_confirmation_dialog(self):
        checked = 0
        for template in TEMPLATES.rglob("*.html"):
            for form in FORM.findall(template.read_text(encoding="utf-8")):
                if not DESTRUCTIVE_ACTION.search(form):
                    continue
                checked += 1
                asks = re.search(r"danger-button|danger-icon-button|data-confirm(?=[ >])", form)
                self.assertTrue(asks, f"{template.name}: {form[:140]}")
        self.assertGreater(checked, 15)


class TimelineEventKindTests(unittest.TestCase):
    def test_every_kind_has_a_translation_and_a_color(self):
        static = TEMPLATES.parent / "static"
        script = (static / "event-kinds.js").read_text(encoding="utf-8")
        kinds = re.findall(r"^    (\w+):", script.split("const ICONS = {")[1].split("};")[0], re.M)
        self.assertEqual(kinds, ["person", "vehicle", "animal", "motion", "other"])
        english = json.loads((static / "i18n" / "en.json").read_text(encoding="utf-8"))
        styles = (static / "ui.css").read_text(encoding="utf-8")
        for kind in kinds:
            # Both are looked up by a name built at runtime, which the i18n test cannot see.
            self.assertIn(f"timeline.kind_{kind}", english)
            self.assertIn(f"--kind-{kind}:", styles)


class DateToFilterTests(unittest.TestCase):
    def test_plain_date_includes_the_whole_day_and_timestamps_stay_exact(self):
        with tempfile.TemporaryDirectory() as folder:
            db_path = str(Path(folder) / "tbc.sqlite3")
            database.initialize(db_path, folder)
            with database.connect(db_path) as db:
                db.execute("INSERT INTO cameras (id, name, host, username, password) VALUES (1, 'A', 'h', 'u', '')")
                db.executemany(
                    "INSERT INTO recordings (camera_id, detection_key, event_label, status, started_at)"
                    " VALUES (1, 'motion', 'Motion', 'ready', ?)",
                    [("2026-01-04T23:59:59",), ("2026-01-05T08:00:00",), ("2026-01-05T23:59:59",), ("2026-01-06T00:00:00",)],
                )
            self.assertEqual(database.count_recordings(db_path, date_to="2026-01-05"), 3)
            self.assertEqual(database.count_recordings(db_path, date_from="2026-01-05", date_to="2026-01-05"), 2)
            self.assertEqual(database.count_recordings(db_path, date_to="2026-01-05T08:00:00"), 2)
            self.assertEqual(database.count_recordings(db_path, date_to="not-a-date"), 4)
