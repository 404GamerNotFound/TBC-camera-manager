import gzip
import tempfile
import unittest
from datetime import datetime, timedelta
from pathlib import Path

from starlette.applications import Starlette
from starlette.responses import Response
from starlette.routing import Route
from starlette.testclient import TestClient

from app.tbc import database, maintenance
from app.tbc.asset_compression import AssetCompressionMiddleware


class CleanupAndStorageUsageTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.db = str(Path(self._tmp.name) / "tbc.sqlite3")
        database.initialize(self.db, self._tmp.name)
        with database.connect(self.db) as db:
            db.execute("INSERT INTO cameras (id, name, host, username, password) VALUES (1, 'Yard', 'h', 'u', '')")
            db.execute("INSERT INTO storage_targets (id, name, kind) VALUES (2, 'Second', 's3')")

    def _add(self, *, storage_id, size, age_days=0, status="ready", locked=0):
        started = (datetime.utcnow() - timedelta(days=age_days)).isoformat(timespec="seconds")
        with database.connect(self.db) as db:
            return db.execute(
                "INSERT INTO recordings (camera_id, storage_id, detection_key, event_label, status, size_bytes,"
                " started_at, locked) VALUES (1, ?, 'motion', 'Motion', ?, ?, ?, ?)",
                (storage_id, status, size, started, locked),
            ).lastrowid

    def test_storage_overview_sums_each_target_separately(self):
        self._add(storage_id=1, size=100)
        self._add(storage_id=1, size=50)
        self._add(storage_id=2, size=7)
        self._add(storage_id=2, size=1000, status="failed")
        self._add(storage_id=2, size=1000, locked=1)
        used = {row["id"]: row["used_bytes"] for row in maintenance.storage_overview(self.db)}
        self.assertEqual(used, {1: 150, 2: 7})

    def test_preview_returns_full_rows_with_reason_and_skips_locked(self):
        old = self._add(storage_id=1, size=1, age_days=10)
        self._add(storage_id=1, size=1, age_days=10, locked=1)
        self._add(storage_id=1, size=1)
        with database.connect(self.db) as db:
            db.execute("UPDATE storage_targets SET retention_days = 5 WHERE id = 1")
        preview = maintenance.cleanup_preview(self.db)
        self.assertEqual([row["id"] for row in preview], [old])
        self.assertEqual(preview[0]["camera_name"], "Yard")
        self.assertEqual(preview[0]["event_label"], "Motion")
        self.assertEqual(preview[0]["cleanup_reason"], "older than 5 days")

    def test_preview_loads_more_clips_than_one_query_chunk(self):
        with database.connect(self.db) as db:
            db.executemany(
                "INSERT INTO recordings (camera_id, storage_id, detection_key, event_label, status, started_at)"
                " VALUES (1, 1, 'motion', 'Motion', 'ready', ?)",
                [(f"2020-01-01T00:{i // 60:02d}:{i % 60:02d}",) for i in range(1201)],
            )
            db.execute("UPDATE storage_targets SET retention_days = 5 WHERE id = 1")
        preview = maintenance.cleanup_preview(self.db)
        self.assertEqual(len(preview), 1201)
        started = [row["started_at"] for row in preview]
        self.assertEqual(started, sorted(started))


class AssetCompressionTests(unittest.TestCase):
    BODY = b"body { color: red; }\n" * 200

    def setUp(self):
        async def serve(request):
            return Response(self.BODY, media_type="text/plain")

        app = Starlette(routes=[Route("/{path:path}", serve)])
        self.client = TestClient(AssetCompressionMiddleware(app))

    def _raw(self, path, **headers):
        with self.client.stream("GET", path, headers={"accept-encoding": "gzip", **headers}) as response:
            return response.headers, b"".join(response.iter_raw())

    def test_text_assets_are_compressed(self):
        for path in ("/static/i18n/en.json", "/static/live.js", "/design/standard/static/styles.css"):
            headers, raw = self._raw(path)
            self.assertEqual(headers.get("content-encoding"), "gzip", path)
            self.assertIn("Accept-Encoding", headers.get("vary", ""))
            self.assertEqual(gzip.decompress(raw), self.BODY)

    def test_pages_media_and_api_stay_untouched(self):
        for path in ("/", "/recordings/1/media", "/static/icons/icon.png", "/api/live.json", "/live/camera-1/a.ts"):
            headers, raw = self._raw(path)
            self.assertNotIn("content-encoding", headers, path)
            self.assertEqual(raw, self.BODY)

    def test_range_requests_are_not_compressed(self):
        headers, _ = self._raw("/static/live.js", range="bytes=0-10")
        self.assertNotIn("content-encoding", headers)
