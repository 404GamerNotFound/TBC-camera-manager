"""Tests for the API-token "control" scope and the new write/stream routes.

These exercise the full FastAPI app via TestClient (unlike the rest of the
suite, which tests app.tbc.database/api_common directly) because the guard
functions and route handlers under test live in app.tbc.main itself. main.py
reads its configuration from TBC_* env vars at import time and creates
directories under those paths, so they must be set to a writable temp
directory *before* main.py is imported - this file is deliberately the only
one in the suite that imports app.tbc.main, to avoid import-order coupling
with any other test module.

The TestClient/app lifespan is started once for the whole module (see
setUpModule/tearDownModule) rather than per test, because app.tbc.main's MCP
session manager is entered via a module-level async context manager that
cannot be safely re-entered after being torn down.
"""
from __future__ import annotations

import asyncio
import io
import json
import logging
import os
import re
import shutil
import tempfile
import time
import unittest
import zipfile
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch
from urllib.parse import urlsplit

_TMP_ROOT = tempfile.mkdtemp(prefix="tbc-api-control-test-")
os.environ.setdefault("TBC_DATABASE_PATH", os.path.join(_TMP_ROOT, "tbc.sqlite3"))
os.environ.setdefault("TBC_DASHBOARD_SNAPSHOTS_PATH", os.path.join(_TMP_ROOT, "dashboard-snapshots"))
os.environ.setdefault("TBC_SITE_MAP_PATH", os.path.join(_TMP_ROOT, "site-map"))
os.environ.setdefault("TBC_CAMERA_MODULES_PATH", os.path.join(_TMP_ROOT, "camera-modules"))
os.environ.setdefault("TBC_THEME_MODULES_PATH", os.path.join(_TMP_ROOT, "design-themes"))
os.environ.setdefault("TBC_CLOUD_MODULES_PATH", os.path.join(_TMP_ROOT, "cloud-modules"))
os.environ.setdefault("TBC_DETECTION_MODELS_PATH", os.path.join(_TMP_ROOT, "detection-models"))
os.environ.setdefault("TBC_RECORDINGS_PATH", os.path.join(_TMP_ROOT, "recordings"))
os.environ.setdefault("TBC_LIVE_PATH", os.path.join(_TMP_ROOT, "live"))
os.environ.setdefault("TBC_ADMIN_USERNAME", "admin")
os.environ.setdefault("TBC_ADMIN_PASSWORD", "adminpass123")

from fastapi.testclient import TestClient  # noqa: E402

from app.tbc import database, main  # noqa: E402
from app.tbc.cloud_modules import CloudAccountField, CloudAccountFieldType  # noqa: E402
from app.tbc.plugin_requirements import PluginRequirementsInstallError  # noqa: E402
from app.tbc.routers import api_internal  # noqa: E402
from app.tbc.routers import recordings as recordings_router  # noqa: E402

TOKEN_PATTERN = re.compile(r"tbc_[A-Za-z0-9_-]{20,}")

_client_cm = None
CLIENT: TestClient

_CSRF_TOKEN_RE = re.compile(r'<meta name="csrf-token" content="([^"]*)">')
_csrf_token = {"value": ""}


def _capture_csrf_token(response) -> None:
    response.read()
    match = _CSRF_TOKEN_RE.search(response.text)
    if match and match.group(1):
        _csrf_token["value"] = match.group(1)


def _attach_csrf_token(request) -> None:
    # Mirrors what static/i18n.js does in the browser: read the token
    # app.tbc.main's CSRF middleware minted into the session (exposed via
    # the <meta name="csrf-token"> tag on any rendered page) and send it
    # back as a header on state-changing requests.
    if request.method in ("POST", "PUT", "PATCH", "DELETE") and _csrf_token["value"]:
        request.headers["X-CSRF-Token"] = _csrf_token["value"]


def setUpModule():
    global _client_cm, CLIENT
    _client_cm = TestClient(main.app)
    CLIENT = _client_cm.__enter__()
    CLIENT.event_hooks["request"].append(_attach_csrf_token)
    CLIENT.event_hooks["response"].append(_capture_csrf_token)


def tearDownModule():
    _client_cm.__exit__(None, None, None)
    shutil.rmtree(_TMP_ROOT, ignore_errors=True)


def _reset_database() -> None:
    db_path = main.SETTINGS.database_path
    if os.path.exists(db_path):
        os.remove(db_path)
    database.initialize(db_path, main.SETTINGS.recordings_path)
    database.ensure_admin_user(db_path, main.SETTINGS.admin_username, main.SETTINGS.admin_password)


def _login() -> None:
    CLIENT.post("/login", data={"username": "admin", "password": "adminpass123"})
    CLIENT.post("/settings/api", data={"enabled": "on", "require_api_key": "on"})


def _create_token(name: str, *, can_control: bool) -> str:
    data = {"name": name}
    if can_control:
        data["can_control"] = "on"
    response = CLIENT.post("/settings/api-tokens", data=data)
    return TOKEN_PATTERN.search(response.text).group(0)


def _create_camera() -> int:
    return database.create_camera(
        main.SETTINGS.database_path,
        name="Front",
        host="203.0.113.5",
        onvif_port=8000,
        http_port=80,
        username="admin",
        password="secret",
    )


def _auth(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


class SdCardListingTests(unittest.TestCase):
    def setUp(self):
        _reset_database()
        _login()

    def _module(self, listing):
        return SimpleNamespace(label="Fake", supports=lambda capability: True, list_archive_recordings=listing)

    def test_channels_of_one_device_are_read_one_after_another(self):
        ids = [_create_camera(), _create_camera()]
        running = peak = 0

        async def listing(camera, **kwargs):
            nonlocal running, peak
            running += 1
            peak = max(peak, running)
            await asyncio.sleep(0.05)
            running -= 1
            return []

        with patch.object(api_internal, "get_camera_module", return_value=self._module(listing)):
            with ThreadPoolExecutor(2) as pool:
                results = list(pool.map(lambda item: CLIENT.get("/api/sd-card/recordings", params={"camera_id": item}), ids))
        self.assertEqual([result.status_code for result in results], [200, 200])
        self.assertEqual(peak, 1)

    def test_a_camera_that_never_answers_is_reported(self):
        async def listing(camera, **kwargs):
            await asyncio.sleep(30)

        with (
            patch.object(api_internal, "get_camera_module", return_value=self._module(listing)),
            patch.object(api_internal, "SD_CARD_LIST_TIMEOUT_SECONDS", 0.05),
        ):
            response = CLIENT.get("/api/sd-card/recordings", params={"camera_id": _create_camera()})
        self.assertEqual(response.status_code, 502)
        self.assertIn("no answer from the camera", response.json()["error"])


class CameraPollingTests(unittest.TestCase):
    def _poll(self, cameras, failing=()):
        """Runs one poll cycle against a fake probe; returns (finish order, max parallel)."""
        running: list[int] = []
        finished: list[int] = []
        peak = 0

        async def fake_refresh(camera_id):
            nonlocal peak
            running.append(camera_id)
            peak = max(peak, len(running))
            await asyncio.sleep(0.01)
            running.remove(camera_id)
            if camera_id in failing:
                raise TimeoutError("camera offline")
            finished.append(camera_id)

        with patch.object(main, "_refresh_camera", new=fake_refresh):
            asyncio.run(main._poll_cameras(cameras))
        return finished, peak

    @staticmethod
    def _camera(camera_id, host, enabled=1):
        return {"id": camera_id, "host": host, "enabled": enabled, "module_key": "standard_onvif"}

    def test_devices_are_polled_in_parallel_up_to_the_limit(self):
        finished, total = self._poll([self._camera(i, f"192.0.2.{i}") for i in range(1, 11)])
        self.assertEqual(sorted(finished), list(range(1, 11)))
        self.assertEqual(total, main.POLL_MAX_CONCURRENT_DEVICES)

    def test_cameras_on_the_same_host_are_never_probed_together(self):
        cameras = [self._camera(i, "nvr.local" if i % 2 else "NVR.local ") for i in range(1, 5)]
        finished, total = self._poll([*cameras, self._camera(9, "192.0.2.9")])
        self.assertEqual([camera_id for camera_id in finished if camera_id != 9], [1, 2, 3, 4])
        self.assertEqual(total, 2)

    def test_failing_and_disabled_cameras_do_not_affect_others(self):
        cameras = [self._camera(1, "a"), self._camera(2, "a"), self._camera(3, "b"), self._camera(4, "c", enabled=0)]
        with self.assertLogs(main.LOGGER, level="ERROR"):
            finished, _ = self._poll(cameras, failing={1})
        self.assertEqual(sorted(finished), [2, 3])


class ApiControlScopeTests(unittest.TestCase):
    def setUp(self):
        _reset_database()
        _login()
        self.camera_id = _create_camera()
        self.read_only_token = _create_token("read-only", can_control=False)
        self.control_token = _create_token("control", can_control=True)

    def test_status_reports_control_scope_per_token(self):
        read_only = CLIENT.get("/api/v1/status", headers=_auth(self.read_only_token))
        control = CLIENT.get("/api/v1/status", headers=_auth(self.control_token))
        self.assertFalse(read_only.json()["api_can_control"])
        self.assertTrue(control.json()["api_can_control"])

    def test_documentation_requires_login_and_renders_repository_markdown(self):
        CLIENT.post("/logout")
        unauthorized = CLIENT.get("/docs", follow_redirects=False)
        self.assertEqual(unauthorized.status_code, 303)
        self.assertEqual(unauthorized.headers["location"], "/login")

        _login()
        overview = CLIENT.get("/docs")
        api_reference = CLIENT.get("/docs/api.md")
        missing = CLIENT.get("/docs/missing.md")
        openapi_ui = CLIENT.get("/api/docs")

        self.assertEqual(overview.status_code, 200)
        self.assertIn('<h1 id="tbc-documentation">TBC documentation</h1>', overview.text)
        self.assertIn('href="/docs/user-guide.md"', overview.text)
        self.assertIn('href="/docs" data-i18n="docs.footer_link"', overview.text)
        self.assertEqual(api_reference.status_code, 200)
        self.assertIn('<article class="docs-article markdown-body">', api_reference.text)
        self.assertEqual(missing.status_code, 404)
        self.assertIn('data-i18n="docs.not_found"', missing.text)
        self.assertEqual(openapi_ui.status_code, 200)
        self.assertIn("Swagger UI", openapi_ui.text)

        CLIENT.post("/logout")
        database.create_user(
            main.SETTINGS.database_path,
            username="docs-viewer",
            password="viewerpass123",
            role="viewer",
        )
        CLIENT.post("/login", data={"username": "docs-viewer", "password": "viewerpass123"})
        viewer_overview = CLIENT.get("/docs")
        self.assertEqual(viewer_overview.status_code, 200)
        self.assertIn('href="/docs" data-i18n="docs.footer_link"', viewer_overview.text)
        self.assertNotIn('href="/license"', viewer_overview.text)
        self.assertNotIn("data-debug-toggle", viewer_overview.text)

    def test_read_only_token_cannot_write_recording_settings(self):
        response = CLIENT.post(
            f"/api/v1/cameras/{self.camera_id}/recording",
            headers=_auth(self.read_only_token),
            json={"enabled": True},
        )
        self.assertEqual(response.status_code, 403)

    def test_read_only_token_cannot_write_continuous_recording(self):
        response = CLIENT.post(
            f"/api/v1/cameras/{self.camera_id}/continuous-recording",
            headers=_auth(self.read_only_token),
            json={"enabled": True},
        )
        self.assertEqual(response.status_code, 403)

    def test_read_only_token_cannot_write_detection_settings(self):
        response = CLIENT.post(
            f"/api/v1/cameras/{self.camera_id}/detection",
            headers=_auth(self.read_only_token),
            json={"enabled": True},
        )
        self.assertEqual(response.status_code, 403)

    def test_control_token_can_toggle_recording_enabled(self):
        response = CLIENT.post(
            f"/api/v1/cameras/{self.camera_id}/recording",
            headers=_auth(self.control_token),
            json={"enabled": True, "duration_seconds": 45},
        )
        self.assertEqual(response.status_code, 200)
        camera = database.get_camera(main.SETTINGS.database_path, self.camera_id)
        self.assertTrue(camera["recording_enabled"])
        self.assertEqual(camera["recording_duration_seconds"], 45)

    def test_recording_write_is_a_partial_update(self):
        CLIENT.post(
            f"/api/v1/cameras/{self.camera_id}/recording",
            headers=_auth(self.control_token),
            json={"enabled": True, "duration_seconds": 45},
        )
        CLIENT.post(
            f"/api/v1/cameras/{self.camera_id}/recording",
            headers=_auth(self.control_token),
            json={"pre_seconds": 5},
        )
        camera = database.get_camera(main.SETTINGS.database_path, self.camera_id)
        # duration_seconds from the first call must survive the second,
        # narrower call.
        self.assertEqual(camera["recording_duration_seconds"], 45)
        self.assertEqual(camera["recording_pre_seconds"], 5)

    def test_control_token_can_toggle_continuous_recording(self):
        response = CLIENT.post(
            f"/api/v1/cameras/{self.camera_id}/continuous-recording",
            headers=_auth(self.control_token),
            json={"enabled": True},
        )
        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.json()["continuous_recording_enabled"])

    def test_detection_settings_read_returns_defaults_when_unset(self):
        response = CLIENT.get(
            f"/api/v1/cameras/{self.camera_id}/detection-settings",
            headers=_auth(self.read_only_token),
        )
        self.assertEqual(response.status_code, 200)
        body = response.json()
        self.assertFalse(body["enabled"])
        self.assertEqual(body["camera_id"], self.camera_id)

    def test_control_token_can_write_detection_settings(self):
        response = CLIENT.post(
            f"/api/v1/cameras/{self.camera_id}/detection",
            headers=_auth(self.control_token),
            json={"enabled": True, "confidence_threshold": 0.7},
        )
        self.assertEqual(response.status_code, 200)
        body = response.json()
        self.assertTrue(body["enabled"])
        self.assertEqual(body["confidence_threshold"], 0.7)

    def test_write_routes_record_audit_events_attributed_to_the_token(self):
        CLIENT.post(
            f"/api/v1/cameras/{self.camera_id}/recording",
            headers=_auth(self.control_token),
            json={"enabled": True},
        )
        events = database.list_audit_events(main.SETTINGS.database_path, action="camera.recording_toggled_via_api")
        self.assertEqual(events["total"], 1)
        self.assertEqual(events["events"][0]["username"], "api-token:control")

    def test_unknown_camera_returns_404_for_write_route(self):
        response = CLIENT.post(
            "/api/v1/cameras/999999/recording",
            headers=_auth(self.control_token),
            json={"enabled": True},
        )
        self.assertEqual(response.status_code, 404)


class ApiStreamAuthTests(unittest.TestCase):
    def setUp(self):
        _reset_database()
        _login()
        self.camera_id = _create_camera()
        self.token = _create_token("reader", can_control=False)

    def test_stream_playlist_requires_a_key(self):
        response = CLIENT.get(f"/api/v1/cameras/{self.camera_id}/stream/index.m3u8")
        self.assertEqual(response.status_code, 401)

    def test_stream_playlist_accepts_header_auth(self):
        response = CLIENT.get(
            f"/api/v1/cameras/{self.camera_id}/stream/index.m3u8",
            headers={"Authorization": f"Bearer {self.token}"},
        )
        # Auth passed (not 401); the fake camera has no reachable stream, so
        # the route reports that instead.
        self.assertNotEqual(response.status_code, 401)

    def test_stream_playlist_accepts_query_param_auth(self):
        # ffmpeg/PyAV inside Home Assistant's stream integration fetches HLS
        # segment URLs directly with no way to attach a custom header, so
        # these three routes must also accept ?api_key=... .
        response = CLIENT.get(
            f"/api/v1/cameras/{self.camera_id}/stream/index.m3u8",
            params={"api_key": self.token},
        )
        self.assertNotEqual(response.status_code, 401)

    def test_stream_playlist_for_unknown_camera_is_404(self):
        response = CLIENT.get(
            "/api/v1/cameras/999999/stream/index.m3u8",
            headers={"Authorization": f"Bearer {self.token}"},
        )
        self.assertEqual(response.status_code, 404)

    def test_stream_stop_requires_a_key(self):
        response = CLIENT.post(f"/api/v1/cameras/{self.camera_id}/stream/stop")
        self.assertEqual(response.status_code, 401)

    def test_stream_stop_succeeds_even_when_nothing_is_running(self):
        response = CLIENT.post(
            f"/api/v1/cameras/{self.camera_id}/stream/stop",
            headers={"Authorization": f"Bearer {self.token}"},
        )
        self.assertEqual(response.status_code, 200)

    def test_stream_segment_rejects_non_ts_filenames(self):
        response = CLIENT.get(
            f"/api/v1/cameras/{self.camera_id}/stream/notasegment.txt",
            headers={"Authorization": f"Bearer {self.token}"},
        )
        self.assertEqual(response.status_code, 404)


class _FakeRunningProcess:
    """Stands in for a subprocess.Popen handle LIVE_MANAGER thinks is alive."""

    def poll(self):
        return None


class _FakeCrashedProcess:
    """Stands in for a subprocess.Popen handle whose ffmpeg process already
    exited on its own (unlike LiveManager.stop(), which is never called for a
    stream that crashes by itself - e.g. an undecodable source stream)."""

    def poll(self):
        return 255


class LiveStatusAutoRetryTests(unittest.TestCase):
    """Regression coverage for a live stream that crashed on its own never
    recovering: previously nothing ever called LiveManager.start() again once
    ffmpeg exited, so a camera tile stayed on 'failed'/'Waiting for stream'
    until an admin reopened the live page or clicked refresh. /api/live/status
    (polled every ~3s by the frontend) must now retry it itself, rate-limited
    by LiveManager.should_retry's cooldown.
    """

    def setUp(self):
        _reset_database()
        _login()
        self.camera_id = database.create_camera(
            main.SETTINGS.database_path,
            name="Front",
            host="203.0.113.5",
            onvif_port=8000,
            http_port=80,
            username="admin",
            password="secret",
            manual_stream_uri="rtsp://fake/stream",
        )
        self.live_key = f"camera-{self.camera_id}"

    def tearDown(self):
        main.LIVE_MANAGER._processes.pop(self.live_key, None)
        main.LIVE_MANAGER._last_start_attempt.pop(self.live_key, None)

    def test_crashed_stream_past_cooldown_is_restarted_by_a_status_poll(self):
        main.LIVE_MANAGER._processes[self.live_key] = _FakeCrashedProcess()
        main.LIVE_MANAGER._last_start_attempt[self.live_key] = (
            time.monotonic() - (main.LIVE_MANAGER.RETRY_COOLDOWN_SECONDS + 1)
        )
        with (
            patch("app.tbc.main.stream_uri_for", return_value="rtsp://fake/stream"),
            patch.object(main.LIVE_MANAGER, "start") as start_mock,
        ):
            response = CLIENT.get("/api/live/status")
        self.assertEqual(response.status_code, 200)
        start_mock.assert_called_once()
        self.assertEqual(start_mock.call_args.args[0], self.live_key)

    def test_crashed_stream_within_cooldown_is_left_alone(self):
        main.LIVE_MANAGER._processes[self.live_key] = _FakeCrashedProcess()
        main.LIVE_MANAGER._last_start_attempt[self.live_key] = time.monotonic()
        with (
            patch("app.tbc.main.stream_uri_for", return_value="rtsp://fake/stream"),
            patch.object(main.LIVE_MANAGER, "start") as start_mock,
        ):
            response = CLIENT.get("/api/live/status")
        self.assertEqual(response.status_code, 200)
        start_mock.assert_not_called()


class ApiStreamPlaylistRewriteTests(unittest.TestCase):
    """Regression coverage for the playlist auth-propagation bug: ffmpeg's HLS
    muxer writes bare segment filenames, and a client resolving those as
    relative URLs against the playlist's own URL does NOT carry the
    playlist's ?api_key=... query string forward (RFC 3986 5.3). Home
    Assistant's stream integration fetches segments with no custom headers,
    so every segment request came back 401 and the stream never played
    until the playlist route started rewriting segment references into
    full, self-authenticating URLs.

    Pre-seeds the playlist/segment files LIVE_MANAGER would otherwise
    produce via ffmpeg, so this doesn't depend on a real camera or ffmpeg
    process being available in CI.
    """

    def setUp(self):
        _reset_database()
        _login()
        self.camera_id = _create_camera()
        self.token = _create_token("reader", can_control=False)
        self.live_key = f"api-camera-{self.camera_id}"
        self.out_dir = Path(main.SETTINGS.live_path) / self.live_key
        self.out_dir.mkdir(parents=True, exist_ok=True)
        (self.out_dir / "segment000.ts").write_bytes(b"fake-ts-bytes-0")
        (self.out_dir / "segment001.ts").write_bytes(b"fake-ts-bytes-1")
        (self.out_dir / "index.m3u8").write_text(
            "#EXTM3U\n#EXT-X-VERSION:3\n#EXT-X-TARGETDURATION:2\n#EXT-X-MEDIA-SEQUENCE:0\n"
            "#EXTINF:2.000000,\nsegment000.ts\n#EXTINF:2.000000,\nsegment001.ts\n"
        )
        # Pretending a process is already running for this key makes
        # LiveManager.status()/wait_until_ready() treat the stream as live
        # without touching out_dir. LiveManager.start() itself is mocked out
        # below rather than relied on to short-circuit here: it checks
        # shutil.which("ffmpeg") unconditionally before it ever looks at
        # self._processes, so it would raise "ffmpeg is not installed" on a
        # CI runner without ffmpeg even with a fake process already in
        # place - this test only cares about the playlist route's rewriting
        # logic, not about actually invoking ffmpeg.
        main.LIVE_MANAGER._processes[self.live_key] = _FakeRunningProcess()

    def tearDown(self):
        main.LIVE_MANAGER._processes.pop(self.live_key, None)
        shutil.rmtree(self.out_dir, ignore_errors=True)

    def _get_playlist(self, **headers):
        with (
            patch("app.tbc.main.stream_uri_for", return_value="rtsp://fake/stream"),
            patch("app.tbc.main._camera_supports", return_value=True),
            patch.object(main.LIVE_MANAGER, "start"),
        ):
            return CLIENT.get(f"/api/v1/cameras/{self.camera_id}/stream/index.m3u8", headers=headers)

    def test_segment_references_are_absolute_and_carry_the_api_key(self):
        response = self._get_playlist(Authorization=f"Bearer {self.token}")
        self.assertEqual(response.status_code, 200)
        segment_lines = [line for line in response.text.splitlines() if line and not line.startswith("#")]
        self.assertEqual(len(segment_lines), 2)
        for line in segment_lines:
            self.assertTrue(line.startswith("http://"), line)
            self.assertIn(f"?api_key={self.token}", line)

    def test_rewritten_segment_urls_are_fetchable_exactly_as_returned(self):
        response = self._get_playlist(Authorization=f"Bearer {self.token}")
        segment_lines = [line for line in response.text.splitlines() if line and not line.startswith("#")]
        expected_bytes = {b"fake-ts-bytes-0", b"fake-ts-bytes-1"}
        for line in segment_lines:
            parts = urlsplit(line)
            relative = f"{parts.path}?{parts.query}"
            segment_response = CLIENT.get(relative)
            self.assertEqual(segment_response.status_code, 200)
            self.assertIn(segment_response.content, expected_bytes)

    def test_segment_fetch_without_the_query_param_is_rejected(self):
        # This is exactly the failure mode that broke playback in Home
        # Assistant before the playlist rewrite: a bare relative segment
        # request, with no credentials attached at all.
        response = CLIENT.get(f"/api/v1/cameras/{self.camera_id}/stream/segment000.ts")
        self.assertEqual(response.status_code, 401)


class _FakeXSenseCloudModule:
    key = "xsense-cloud"
    label = "X-Sense"
    account_username_field = "email"
    account_password_field = "password"
    account_fields = (
        CloudAccountField(key="email", label="Email", field_type=CloudAccountFieldType.EMAIL),
        CloudAccountField(key="password", label="Password", field_type=CloudAccountFieldType.PASSWORD),
    )


class CloudDeviceCredentialCarryoverImportTests(unittest.TestCase):
    """POST /cloud-accounts/{id}/devices/import for CloudDevice(needs_account_credentials=True)
    devices - see app.tbc.cloud_modules.base.CloudDevice for why this exists
    (X-Sense-style cloud providers with no manual_stream_uri, but whose
    suggested CameraModule can reuse the cloud account's own credentials).

    Lives in this file (rather than its own) because only one test module in
    the suite may own app.tbc.main's TestClient - see this file's docstring.
    """

    def setUp(self):
        db_path = main.SETTINGS.database_path
        if os.path.exists(db_path):
            os.remove(db_path)
        database.initialize(db_path, main.SETTINGS.recordings_path)
        database.ensure_admin_user(db_path, main.SETTINGS.admin_username, main.SETTINGS.admin_password)
        CLIENT.post("/login", data={"username": "admin", "password": "adminpass123"})

    def test_add_as_camera_reuses_the_cloud_account_s_own_credentials(self):
        with patch("app.tbc.routers.cloud_accounts.get_cloud_module", return_value=_FakeXSenseCloudModule()):
            account_id = database.create_cloud_account(
                main.SETTINGS.database_path,
                module_key="xsense-cloud",
                label="Home",
                config={"email": "user@example.com", "password": "SuperSecretPW123"},
                sensitive_keys=("password",),
            )
            response = CLIENT.post(
                f"/cloud-accounts/{account_id}/devices/import",
                data={"name": "Smart-Kamera", "external_id": "AICFJ3SUJHS4306", "module_key": "rtsp_only"},
                follow_redirects=False,
            )

        self.assertEqual(response.status_code, 303)
        cameras = database.list_cameras(main.SETTINGS.database_path)
        self.assertEqual(len(cameras), 1)
        camera = cameras[0]
        self.assertEqual(camera["name"], "Smart-Kamera")
        self.assertEqual(camera["host"], "AICFJ3SUJHS4306")
        self.assertEqual(camera["username"], "user@example.com")
        self.assertEqual(camera["password"], "SuperSecretPW123")
        self.assertEqual(camera.get("manual_stream_uri") or "", "")

    def test_import_without_manual_stream_uri_or_external_id_is_rejected(self):
        with patch("app.tbc.routers.cloud_accounts.get_cloud_module", return_value=_FakeXSenseCloudModule()):
            account_id = database.create_cloud_account(
                main.SETTINGS.database_path,
                module_key="xsense-cloud",
                label="Home",
                config={"email": "user@example.com", "password": "secret"},
                sensitive_keys=("password",),
            )
            response = CLIENT.post(
                f"/cloud-accounts/{account_id}/devices/import",
                data={"name": "Smart-Kamera", "module_key": "rtsp_only"},
                follow_redirects=False,
            )

        self.assertEqual(response.status_code, 303)
        self.assertEqual(database.list_cameras(main.SETTINGS.database_path), [])

    def test_import_is_rejected_when_module_has_not_declared_credential_fields(self):
        class _ModuleWithoutCredentialFields(_FakeXSenseCloudModule):
            account_username_field = None
            account_password_field = None

        with patch("app.tbc.routers.cloud_accounts.get_cloud_module", return_value=_ModuleWithoutCredentialFields()):
            account_id = database.create_cloud_account(
                main.SETTINGS.database_path,
                module_key="xsense-cloud",
                label="Home",
                config={"email": "user@example.com", "password": "secret"},
                sensitive_keys=("password",),
            )
            response = CLIENT.post(
                f"/cloud-accounts/{account_id}/devices/import",
                data={"name": "Smart-Kamera", "external_id": "AICFJ3SUJHS4306", "module_key": "rtsp_only"},
                follow_redirects=False,
            )

        self.assertEqual(response.status_code, 303)
        self.assertEqual(database.list_cameras(main.SETTINGS.database_path), [])


class NetworkTopologyTests(unittest.TestCase):
    """_network_topology() groups mapped cameras by network account, then by
    the switch/AP they're connected through - a real (account -> uplink ->
    camera) tree for the "Network mappings" page. See database.py's
    network_device_status/network_device_events for how offline cameras
    still resolve a last-known uplink here instead of vanishing from the
    tree.

    Lives in this file (rather than its own) because only one test module in
    the suite may own app.tbc.main's TestClient - see this file's docstring.
    """

    def test_groups_cameras_by_account_then_uplink_sorted_alphabetically(self):
        mapped = [
            {
                "camera": {"id": 1, "name": "Pool"},
                "account": {"id": 1, "label": "Unifi Home"},
                "state": {"uplink_name": "Schuppen PoE", "online": True},
                "last_status": None,
                "events": [],
            },
            {
                "camera": {"id": 2, "name": "Terasse"},
                "account": {"id": 1, "label": "Unifi Home"},
                "state": {"uplink_name": "Schuppen - U7 Long-Range", "online": False},
                "last_status": None,
                "events": [],
            },
            {
                "camera": {"id": 3, "name": "Einfahrt"},
                "account": {"id": 1, "label": "Unifi Home"},
                "state": {"uplink_name": "Schuppen PoE", "online": True},
                "last_status": None,
                "events": [],
            },
        ]

        topology = main._network_topology(mapped)

        self.assertEqual(len(topology), 1)
        account_node = topology[0]
        self.assertEqual(account_node["account_label"], "Unifi Home")
        self.assertEqual(account_node["total_cameras"], 3)
        self.assertEqual(
            [group["uplink_name"] for group in account_node["groups"]],
            ["Schuppen - U7 Long-Range", "Schuppen PoE"],
        )
        schuppen_poe = next(g for g in account_node["groups"] if g["uplink_name"] == "Schuppen PoE")
        self.assertEqual([entry["camera"]["name"] for entry in schuppen_poe["cameras"]], ["Pool", "Einfahrt"])

    def test_cameras_without_any_known_uplink_are_omitted(self):
        mapped = [
            {
                "camera": {"id": 1, "name": "Pool"},
                "account": {"id": 1, "label": "Unifi Home"},
                "state": {"uplink_name": "Schuppen PoE", "online": True},
                "last_status": None,
                "events": [],
            },
            {
                "camera": {"id": 2, "name": "Flur"},
                "account": {"id": 1, "label": "Unifi Home"},
                "state": None,
                "last_status": None,
                "events": [],
            },
        ]

        topology = main._network_topology(mapped)

        self.assertEqual(len(topology), 1)
        self.assertEqual(topology[0]["total_cameras"], 1)

    def test_offline_camera_falls_back_to_last_known_uplink(self):
        mapped = [
            {
                "camera": {"id": 1, "name": "Pool"},
                "account": {"id": 1, "label": "Unifi Home"},
                "state": None,
                "last_status": {"online": False, "uplink_name": "Schuppen PoE", "connection_type": "wired"},
                "events": [{"online": False, "uplink_name": "Schuppen PoE", "created_at": "2026-07-19T06:00:00+00:00"}],
            },
        ]

        topology = main._network_topology(mapped)

        camera_entry = topology[0]["groups"][0]["cameras"][0]
        self.assertFalse(camera_entry["online"])
        self.assertEqual(camera_entry["uplink_name"], "Schuppen PoE")
        self.assertEqual(camera_entry["last_seen"], "2026-07-19T06:00:00+00:00")

    def test_network_mappings_page_renders_the_topology_tree(self):
        db_path = main.SETTINGS.database_path
        if os.path.exists(db_path):
            os.remove(db_path)
        database.initialize(db_path, main.SETTINGS.recordings_path)
        database.ensure_admin_user(db_path, main.SETTINGS.admin_username, main.SETTINGS.admin_password)
        CLIENT.post("/login", data={"username": "admin", "password": "adminpass123"})

        account_id = database.create_network_account(
            db_path, module_key="unifi-network", label="Home", config={"host": "10.0.0.1", "identifier": "admin", "secret": "secret"}
        )
        camera_id = database.create_camera(
            db_path, name="Einfahrt", host="", onvif_port=8000, http_port=80, username="", password=""
        )
        database.set_camera_network_mapping(db_path, camera_id, network_account_id=account_id, mac="ec:71:db:a3:ee:17")
        main.NETWORK_STATE_CACHE[account_id] = [
            {
                "mac_address": "ec:71:db:a3:ee:17",
                "name": "Einfahrt",
                "ip_address": "10.0.0.20",
                "online": True,
                "connection_type": "wired",
                "uplink_name": "Schuppen PoE",
                "signal_dbm": None,
                "last_seen": "2026-07-19T07:31:05+00:00",
            }
        ]
        main._record_network_device_status(account_id, main.NETWORK_STATE_CACHE[account_id])

        response = CLIENT.get("/network-mappings")

        self.assertEqual(response.status_code, 200)
        self.assertIn("Schuppen PoE", response.text)
        self.assertIn("Home", response.text)
        self.assertIn("topology-tree", response.text)
        self.assertIn("topology-camera-log", response.text)

    def test_offline_camera_shows_last_connected_hint_on_the_page(self):
        db_path = main.SETTINGS.database_path
        if os.path.exists(db_path):
            os.remove(db_path)
        database.initialize(db_path, main.SETTINGS.recordings_path)
        database.ensure_admin_user(db_path, main.SETTINGS.admin_username, main.SETTINGS.admin_password)
        CLIENT.post("/login", data={"username": "admin", "password": "adminpass123"})

        account_id = database.create_network_account(
            db_path, module_key="unifi-network", label="Home", config={"host": "10.0.0.1", "identifier": "admin", "secret": "secret"}
        )
        camera_id = database.create_camera(
            db_path, name="Pool", host="", onvif_port=8000, http_port=80, username="", password=""
        )
        database.set_camera_network_mapping(db_path, camera_id, network_account_id=account_id, mac="ec:71:db:80:98:59")
        main.NETWORK_STATE_CACHE[account_id] = [
            {
                "mac_address": "ec:71:db:80:98:59", "name": "Pool", "ip_address": "10.0.0.30", "online": True,
                "connection_type": "wired", "uplink_name": "Schuppen PoE", "signal_dbm": None, "last_seen": None,
            }
        ]
        main._record_network_device_status(account_id, main.NETWORK_STATE_CACHE[account_id])
        # Second probe: the camera dropped out of the controller's client list entirely.
        main.NETWORK_STATE_CACHE[account_id] = []
        main._record_network_device_status(account_id, main.NETWORK_STATE_CACHE[account_id])

        response = CLIENT.get("/network-mappings")

        self.assertEqual(response.status_code, 200)
        self.assertIn("Schuppen PoE", response.text)
        self.assertIn("network_account.last_connected_at", response.text)


class PluginRequirementsFlowTests(unittest.TestCase):
    """POST /camera-modules/import redirects to /plugin-requirements/confirm
    when a plugin declares a pip requirement that isn't installed (see
    app.tbc.plugin_requirements), and POST /plugin-requirements/install (pip
    mocked out) lets the admin install it and retry.

    Lives in this file (rather than its own) because only one test module in
    the suite may own app.tbc.main's TestClient - see this file's docstring.
    Uses the camera-modules import route (not network/cloud) because only
    TBC_CAMERA_MODULES_PATH is pointed at a writable temp dir by this
    module's env setup above.
    """

    def setUp(self):
        db_path = main.SETTINGS.database_path
        if os.path.exists(db_path):
            os.remove(db_path)
        database.initialize(db_path, main.SETTINGS.recordings_path)
        database.ensure_admin_user(db_path, main.SETTINGS.admin_username, main.SETTINGS.admin_password)
        CLIENT.post("/login", data={"username": "admin", "password": "adminpass123"})

    def _camera_plugin_zip(self, *, requirements):
        manifest = {
            "schema_version": 1,
            "key": "acme_requirements_camera",
            "label": "Acme Requirements Camera",
            "version": "1.0.0",
            "description": "",
            "entrypoint": "plugin.py",
            "capabilities": ["live"],
            "requirements": requirements,
        }
        plugin_code = (
            "from tbc_camera_api import CameraModule, CameraSnapshot\n\n"
            "class AcmeModule(CameraModule):\n"
            "    async def probe(self, camera):\n"
            "        return CameraSnapshot(status='ok', message='Acme')\n\n"
            "def create_module():\n"
            "    return AcmeModule()\n"
        )
        output = io.BytesIO()
        with zipfile.ZipFile(output, "w") as bundle:
            bundle.writestr("manifest.json", json.dumps(manifest))
            bundle.writestr("plugin.py", plugin_code)
        return output.getvalue()

    def test_import_with_missing_requirement_redirects_to_confirm_page(self):
        archive = self._camera_plugin_zip(requirements=["definitely-not-a-real-package-xyz==1.0"])

        response = CLIENT.post(
            "/camera-modules/import",
            files={"plugin_file": ("plugin.zip", archive, "application/zip")},
            follow_redirects=False,
        )

        self.assertEqual(response.status_code, 303)
        self.assertIn("/plugin-requirements/confirm", response.headers["location"])
        self.assertIn("definitely-not-a-real-package-xyz", response.headers["location"])

    def test_confirm_page_renders_the_missing_packages_and_label(self):
        response = CLIENT.get(
            "/plugin-requirements/confirm",
            params={
                "requirements": ["definitely-not-a-real-package-xyz==1.0"],
                "retry_url": "/camera-modules",
                "label": "Acme Requirements Camera",
            },
        )

        self.assertEqual(response.status_code, 200)
        self.assertIn("definitely-not-a-real-package-xyz==1.0", response.text)
        self.assertIn("Acme Requirements Camera", response.text)

    def test_confirm_page_rejects_an_external_retry_url(self):
        response = CLIENT.get(
            "/plugin-requirements/confirm",
            params={"requirements": ["pkg==1.0"], "retry_url": "https://evil.example/steal"},
        )

        self.assertEqual(response.status_code, 200)
        self.assertNotIn("https://evil.example", response.text)

    def test_install_now_calls_pip_and_redirects_to_retry_url(self):
        with patch("app.tbc.routers.plugins.install_requirements", new=AsyncMock(return_value="Successfully installed")):
            response = CLIENT.post(
                "/plugin-requirements/install",
                data={"requirements": ["definitely-not-a-real-package-xyz==1.0"], "retry_url": "/camera-modules"},
                follow_redirects=False,
            )

        self.assertEqual(response.status_code, 303)
        self.assertEqual(response.headers["location"], "/camera-modules")

    def test_install_now_refreshes_cameras_already_on_that_module(self):
        # Regression test: a camera already configured on a plugin that was
        # missing a requirement (e.g. Reolink without reolink-aio) used to
        # keep showing a stale "library not installed" probe result on its
        # detail page until the next background poll cycle or a manual
        # "Refresh" click - now it's re-probed immediately once the missing
        # package is actually installed.
        camera_id = database.create_camera(
            main.SETTINGS.database_path,
            name="Front",
            host="203.0.113.5",
            onvif_port=8000,
            http_port=80,
            username="admin",
            password="secret",
            module_key="acme_requirements_camera",
        )
        other_camera_id = database.create_camera(
            main.SETTINGS.database_path,
            name="Back",
            host="203.0.113.6",
            onvif_port=8000,
            http_port=80,
            username="admin",
            password="secret",
            module_key="standard_onvif",
        )

        with (
            patch("app.tbc.routers.plugins.install_requirements", new=AsyncMock(return_value="Successfully installed")),
            patch("app.tbc.routers.plugins._refresh_camera", new=AsyncMock()) as refresh_mock,
        ):
            response = CLIENT.post(
                "/plugin-requirements/install",
                data={
                    "requirements": ["definitely-not-a-real-package-xyz==1.0"],
                    "retry_url": "/camera-modules",
                    "plugin_kind": "camera",
                    "module_key": "acme_requirements_camera",
                },
                follow_redirects=False,
            )

        self.assertEqual(response.status_code, 303)
        refresh_mock.assert_called_once_with(camera_id)
        self.assertNotIn(unittest.mock.call(other_camera_id), refresh_mock.call_args_list)

    def test_install_now_without_module_key_does_not_refresh_any_camera(self):
        database.create_camera(
            main.SETTINGS.database_path,
            name="Front",
            host="203.0.113.5",
            onvif_port=8000,
            http_port=80,
            username="admin",
            password="secret",
            module_key="acme_requirements_camera",
        )

        with (
            patch("app.tbc.routers.plugins.install_requirements", new=AsyncMock(return_value="Successfully installed")),
            patch("app.tbc.routers.plugins._refresh_camera", new=AsyncMock()) as refresh_mock,
        ):
            CLIENT.post(
                "/plugin-requirements/install",
                data={"requirements": ["definitely-not-a-real-package-xyz==1.0"], "retry_url": "/camera-modules"},
                follow_redirects=False,
            )

        refresh_mock.assert_not_called()

    def test_install_now_failure_flashes_and_redirects_back(self):
        with patch(
            "app.tbc.routers.plugins.install_requirements",
            new=AsyncMock(side_effect=PluginRequirementsInstallError("ERROR: no matching distribution")),
        ):
            response = CLIENT.post(
                "/plugin-requirements/install",
                data={"requirements": ["definitely-not-a-real-package-xyz==1.0"], "retry_url": "/camera-modules"},
                follow_redirects=False,
            )

        self.assertEqual(response.status_code, 303)
        self.assertEqual(response.headers["location"], "/camera-modules")

    def test_confirm_page_includes_source_id_hidden_field_when_present(self):
        response = CLIENT.get(
            "/plugin-requirements/confirm",
            params={
                "requirements": ["definitely-not-a-real-package-xyz==1.0"],
                "retry_url": "/updates",
                "label": "Acme Requirements Camera",
                "source_id": 42,
            },
        )

        self.assertEqual(response.status_code, 200)
        self.assertIn('name="source_id" value="42"', response.text)

    def test_confirm_page_omits_source_id_field_when_absent(self):
        # A ZIP-upload origin (no source_id) can't be auto-retried - there's
        # no archive left to re-run install_plugin_archive() against.
        response = CLIENT.get(
            "/plugin-requirements/confirm",
            params={"requirements": ["pkg==1.0"], "retry_url": "/camera-modules"},
        )

        self.assertEqual(response.status_code, 200)
        self.assertNotIn('name="source_id"', response.text)

    def test_install_now_with_source_id_retries_the_sync_instead_of_just_redirecting(self):
        # Regression test: previously, confirming a missing-requirement
        # install from the Updates/plugin-sources GitHub-sync flow just
        # bounced back to a passive listing page that still showed the
        # update as pending, forcing the admin to manually click "Update
        # now" again - each retry burning another unauthenticated GitHub API
        # call. Now the same source is retried automatically.
        source_id = database.create_plugin_source(
            main.SETTINGS.database_path,
            plugin_kind="camera",
            label="Acme Retry Camera",
            repo_url="https://github.com/example/acme-retry",
            ref="main",
            subdirectory="",
        )
        archive = self._camera_plugin_zip(requirements=[])
        with (
            patch("app.tbc.routers.plugins.install_requirements", new=AsyncMock(return_value="Successfully installed")),
            patch("app.tbc.main.resolve_and_fetch_plugin", return_value=(archive, "abc123")) as fetch_mock,
        ):
            response = CLIENT.post(
                "/plugin-requirements/install",
                data={
                    "requirements": ["definitely-not-a-real-package-xyz==1.0"],
                    "retry_url": "/updates",
                    "source_id": source_id,
                },
                follow_redirects=False,
            )

        fetch_mock.assert_called_once()
        self.assertEqual(response.status_code, 303)
        self.assertEqual(response.headers["location"], "/updates")
        source = database.get_plugin_source(main.SETTINGS.database_path, source_id)
        self.assertEqual(source["last_sync_status"], "ok")


class HomeAssistantIngressTests(unittest.TestCase):
    """Home Assistant Ingress sends the dynamic per-installation path prefix
    as an X-Ingress-Path request header (not stripped before forwarding) -
    see app/tbc/ingress.py. Every redirect, the session cookie, rendered
    page links, and JSON API URLs must carry that prefix when it's present,
    and must be byte-for-byte unaffected when it's absent (plain Docker, or
    Home Assistant without Ingress - today's only supported access path).
    """

    INGRESS_PATH = "/api/hassio_ingress/abc123"

    def setUp(self):
        db_path = main.SETTINGS.database_path
        if os.path.exists(db_path):
            os.remove(db_path)
        database.initialize(db_path, main.SETTINGS.recordings_path)
        database.ensure_admin_user(db_path, main.SETTINGS.admin_username, main.SETTINGS.admin_password)
        # Not what this class is testing - avoid the first-login onboarding
        # redirect so these assertions stay focused on Ingress prefixing.
        database.set_onboarding_dismissed(db_path, True)

    def test_redirect_location_is_prefixed_under_ingress(self):
        response = CLIENT.post(
            "/login",
            data={"username": "admin", "password": "adminpass123"},
            headers={"X-Ingress-Path": self.INGRESS_PATH},
            follow_redirects=False,
        )

        self.assertEqual(response.status_code, 303)
        self.assertEqual(response.headers["location"], f"{self.INGRESS_PATH}/cameras")

    def test_redirect_location_is_unprefixed_without_ingress_header(self):
        response = CLIENT.post(
            "/login",
            data={"username": "admin", "password": "adminpass123"},
            follow_redirects=False,
        )

        self.assertEqual(response.status_code, 303)
        self.assertEqual(response.headers["location"], "/cameras")

    def test_session_cookie_path_is_prefixed_under_ingress(self):
        response = CLIENT.post(
            "/login",
            data={"username": "admin", "password": "adminpass123"},
            headers={"X-Ingress-Path": self.INGRESS_PATH},
            follow_redirects=False,
        )

        set_cookie_headers = response.headers.get_list("set-cookie")
        session_cookie = next(header for header in set_cookie_headers if header.startswith("session="))
        self.assertIn(f"Path={self.INGRESS_PATH}/", session_cookie)

    def test_session_cookie_path_is_unprefixed_without_ingress_header(self):
        response = CLIENT.post(
            "/login",
            data={"username": "admin", "password": "adminpass123"},
            follow_redirects=False,
        )

        set_cookie_headers = response.headers.get_list("set-cookie")
        session_cookie = next(header for header in set_cookie_headers if header.startswith("session="))
        # Untouched Starlette SessionMiddleware output uses lowercase "path=".
        self.assertIn("path=/;", session_cookie)

    def test_rendered_page_links_and_js_global_are_prefixed_under_ingress(self):
        CLIENT.post("/login", data={"username": "admin", "password": "adminpass123"})

        response = CLIENT.get("/cameras", headers={"X-Ingress-Path": self.INGRESS_PATH})

        self.assertEqual(response.status_code, 200)
        self.assertIn(f'href="{self.INGRESS_PATH}/cameras"', response.text)
        self.assertIn(f'window.TBC_INGRESS_PREFIX = "{self.INGRESS_PATH}";', response.text)
        # Regression guard: static asset URLs (built from a plain manual path,
        # not Starlette's url_for()/root_path) must come out as a single clean
        # prefixed relative path, e.g. "/api/.../static/i18n.js" - not a
        # mangled "{prefix}{absolute_url}" concatenation - see app/tbc/ingress.py
        # for why url_for()+root_path was abandoned for this.
        self.assertIn(f'src="{self.INGRESS_PATH}/static/i18n.js', response.text)
        self.assertNotIn("http://testserver/static", response.text)

    def test_static_files_are_reachable_under_ingress(self):
        # Regression test for the actual bug this was shipped with: setting
        # ASGI scope["root_path"] made Starlette's Mount routing (used by the
        # /static StaticFiles mount) look for a doubled "static/static/..."
        # path and 404 - see app/tbc/ingress.py's module docstring. Home
        # Assistant Supervisor strips the ingress prefix from the path before
        # forwarding to the container, so the request TBC actually receives
        # is the bare path below, with only the X-Ingress-Path header set.
        response = CLIENT.get("/static/i18n.js", headers={"X-Ingress-Path": self.INGRESS_PATH})

        self.assertEqual(response.status_code, 200)

    def test_rendered_page_links_are_unprefixed_without_ingress_header(self):
        CLIENT.post("/login", data={"username": "admin", "password": "adminpass123"})

        response = CLIENT.get("/cameras")

        self.assertEqual(response.status_code, 200)
        self.assertIn('href="/cameras"', response.text)
        self.assertIn('window.TBC_INGRESS_PREFIX = "";', response.text)

    def test_live_status_api_json_urls_are_prefixed_under_ingress(self):
        CLIENT.post("/login", data={"username": "admin", "password": "adminpass123"})

        response = CLIENT.get("/api/live/status", headers={"X-Ingress-Path": self.INGRESS_PATH})

        self.assertEqual(response.status_code, 200)
        for item in response.json()["items"]:
            self.assertTrue(item["playlist_url"].startswith(self.INGRESS_PATH + "/"))
            self.assertTrue(item["webrtc_offer_url"].startswith(self.INGRESS_PATH + "/"))

    def test_live_wall_api_requests_use_the_ingress_aware_url_helper(self):
        source = (Path(__file__).resolve().parents[1] / "app" / "tbc" / "static" / "live.js").read_text(
            encoding="utf-8"
        )

        # The live page is rendered successfully through Ingress, then polls
        # /api/live/status from the browser. A root-relative fetch reaches Home
        # Assistant's API instead of TBC's unless it goes through tbcUrl().
        self.assertIn('const withIngressPrefix = (path) =>', source)
        self.assertIn('const ingressPrefixFromLocation = () =>', source)
        self.assertIn('window.location.pathname.match(/^\\/api\\/hassio_ingress\\/[^/]+(?=\\/|$)/)?.[0] || ""', source)
        self.assertIn('const prefix = window.TBC_INGRESS_PREFIX || ingressPrefixFromLocation();', source)
        self.assertIn('fetch(withIngressPrefix(url), {', source)
        self.assertIn('if (response.status === 401)', source)
        self.assertIn('window.location.assign(withIngressPrefix("/login"));', source)

    def test_live_wall_keeps_the_server_rendered_state_when_a_browser_poll_fails(self):
        source = (Path(__file__).resolve().parents[1] / "app" / "tbc" / "static" / "live.js").read_text(
            encoding="utf-8"
        )

        # The first wall state comes from the successful server-side page
        # request. A later Android WebView/Ingress polling failure must not
        # replace it with the generic Live-API error banner.
        self.assertIn('const startLiveItem = async (key) => {', source)
        self.assertIn('fetchJson(`/api/live/${encodeURIComponent(key)}/start`, {method: "POST"})', source)
        self.assertIn('const initialItemsElement = document.querySelector("[data-live-initial-items]");', source)
        self.assertIn('renderItems(initialItems);', source)
        self.assertIn('if (pollFailures < 2 || !summary || latestItems.size) return;', source)
        self.assertNotIn('fetchJson("/api/live/start-all", {method: "POST"})', source)


class UnusedLiveStreamTests(unittest.TestCase):
    def setUp(self):
        _reset_database()
        _login()
        self.camera_id = _create_camera()
        database.update_camera_probe(
            main.SETTINGS.database_path, self.camera_id, status="ok", message="ready", stream_uri="rtsp://203.0.113.9/live"
        )
        self.live_key = f"camera-{self.camera_id}"
        main.LIVE_MANAGER._idle_stopped.add(self.live_key)
        self.addCleanup(main.LIVE_MANAGER._idle_stopped.discard, self.live_key)
        self.addCleanup(main.LIVE_MANAGER._last_used.clear)

    def test_open_wall_restarts_a_stream_that_was_stopped_as_unused(self):
        with patch.object(main, "_start_live_item") as start_item:
            CLIENT.get("/api/live/status")
            start_item.assert_not_called()
            CLIENT.get("/api/live/status?watching=1")
            CLIENT.get("/api/live/status?watching=1")
        start_item.assert_called_once()
        self.assertIn(self.live_key, main.LIVE_MANAGER._last_used)

    def test_returning_player_restarts_the_stream(self):
        with patch("app.tbc.routers.live._start_live_item") as start_item, patch.object(
            main.LIVE_MANAGER, "wait_until_ready", return_value=(False, "")
        ):
            CLIENT.get(f"/live/{self.live_key}/index.m3u8")
        start_item.assert_called_once()

    def test_cached_snapshot_never_contacts_the_camera(self):
        with patch.object(main.SNAPSHOT_MANAGER, "refresh_if_due") as refresh:
            response = CLIENT.get(f"/cameras/{self.camera_id}/snapshot.jpg?cached=1")
        self.assertEqual(response.status_code, 404)
        refresh.assert_not_called()


class SubstreamTests(unittest.TestCase):
    MAIN = "rtsp://203.0.113.9/main"
    SUB = "rtsp://user:sub-pass-1@203.0.113.9/sub"

    def setUp(self):
        _reset_database()
        _login()
        self.camera_id = _create_camera()
        self.key = f"camera-{self.camera_id}"
        self._probe(self.SUB)
        manager = main.LIVE_MANAGER
        for state in (
            main._SUBSTREAM_PAUSED_UNTIL, manager._idle_stopped, manager._last_used, manager._last_start_attempt,
            manager._processes, manager._messages,
        ):
            state.clear()
            self.addCleanup(state.clear)
        self.started = []
        self.status = {}

        def start(key, uri):
            manager._last_start_attempt[key] = 0
            self.started.append((key, uri))

        for name, fake in (("start", start), ("status", lambda key: self.status.get(key, "stopped"))):
            patcher = patch.object(manager, name, side_effect=fake)
            patcher.start()
            self.addCleanup(patcher.stop)

    def _probe(self, substream_uri):
        database.update_camera_probe(
            main.SETTINGS.database_path, self.camera_id, status="ok", message="ready",
            stream_uri=self.MAIN, substream_uri=substream_uri,
        )

    def _item(self, query=""):
        return CLIENT.get(f"/api/live/status{query}").json()["items"][0]

    def test_wall_starts_only_the_low_resolution_stream(self):
        page = CLIENT.get("/live")
        self.assertEqual(self.started, [(f"{self.key}-sub", self.SUB)])
        self.assertNotIn("sub-pass-1", page.text)
        item = self._item()
        self.assertEqual((item["key"], item["stream_key"]), (self.key, self.key))
        self.assertEqual(item["tile"]["stream_key"], f"{self.key}-sub")
        self.assertIn(f"/live/{self.key}-sub/index.m3u8", item["tile"]["playlist_url"])

    def test_enlarging_starts_the_main_stream_and_then_releases_the_small_one(self):
        CLIENT.get("/live")
        self._item("?watching=1")
        self.assertEqual(len(self.started), 1)
        self._item(f"?watching=1&full={self.key}")
        self.assertEqual(self.started[1:], [(self.key, self.MAIN)])
        self.status[self.key] = "running"
        main.LIVE_MANAGER._last_used.clear()
        self._item(f"?watching=1&full={self.key}")
        self.assertEqual(list(main.LIVE_MANAGER._last_used), [self.key])

    def test_failed_low_resolution_stream_falls_back_to_the_main_stream(self):
        self.status[f"{self.key}-sub"] = "failed"
        self.assertEqual(self._item()["tile"]["stream_key"], self.key)
        self.assertEqual(self.started, [(self.key, self.MAIN)])
        # Later the low-resolution stream gets another chance.
        self.status.clear()
        main._SUBSTREAM_PAUSED_UNTIL[self.key] = 0
        self.assertEqual(self._item("?watching=1")["tile"]["stream_key"], f"{self.key}-sub")
        self.assertEqual(self.started[-1], (f"{self.key}-sub", self.SUB))

    def test_camera_without_a_low_resolution_stream_uses_the_main_stream(self):
        self._probe(None)
        item = self._item()
        self.assertEqual(item["tile"]["stream_key"], self.key)
        self.assertEqual(item["tile"]["playlist_url"], item["playlist_url"])

    def test_a_failed_check_keeps_the_known_address(self):
        database.update_camera_probe(main.SETTINGS.database_path, self.camera_id, status="error", message="offline")
        camera = database.get_camera(main.SETTINGS.database_path, self.camera_id)
        self.assertEqual(camera["substream_uri"], self.SUB)

    def test_access_check_covers_the_low_resolution_stream(self):
        with patch.object(database, "user_can_access_camera", return_value=False):
            response = CLIENT.get(f"/live/{self.key}-sub/index.m3u8", follow_redirects=False)
        self.assertNotEqual(response.status_code, 200)
        self.assertEqual(self.started, [])

    def _save_connection(self, **fields):
        camera = database.get_camera(main.SETTINGS.database_path, self.camera_id)
        data = {key: camera[key] for key in ("name", "host", "onvif_port", "http_port", "rtsp_port", "username")}
        refreshed = AsyncMock(return_value=SimpleNamespace(message="ready"))
        with patch("app.tbc.routers.cameras._refresh_camera", refreshed):
            CLIENT.post(f"/cameras/{self.camera_id}/connection", data={**data, **fields}, follow_redirects=False)
        return database.get_camera(main.SETTINGS.database_path, self.camera_id)

    def test_entered_address_wins_and_can_be_removed(self):
        entered = "rtsp://203.0.113.9/entered"
        camera = self._save_connection(manual_substream_uri=entered)
        self.assertEqual(camera["manual_substream_uri"], entered)
        self.assertIsNone(camera["substream_uri"])
        self._probe(self.SUB)
        CLIENT.get("/live")
        self.assertEqual(self.started, [(f"{self.key}-sub", entered)])
        self.assertEqual(self._save_connection()["manual_substream_uri"], entered)
        self.assertEqual(self._save_connection(manual_substream_uri="http://x/y")["manual_substream_uri"], entered)
        self.assertIsNone(self._save_connection(clear_manual_substream_uri="on")["manual_substream_uri"])


class LiveDetectionsTests(unittest.TestCase):
    def setUp(self):
        _reset_database()
        _login()
        self.camera_ids = [_create_camera(), _create_camera()]
        with database.connect(main.SETTINGS.database_path) as db:
            for camera_id in self.camera_ids:
                for key, source, active, raw in (
                    ("ai_person", "local_ai", 1, '{"confidence": 0.9, "box": [0, 0, 1, 1]}'),
                    ("ai_vehicle", "local_ai", 0, '{"box": [0, 0, 1, 1]}'),
                    ("ai_animal", "local_ai", 1, "not json"),
                    ("motion", "camera", 1, '{"box": [0, 0, 1, 1]}'),
                ):
                    db.execute(
                        "INSERT INTO camera_detections(camera_id, detection_key, label, category, source, active, raw_value)"
                        " VALUES (?, ?, ?, 'ai', ?, ?, ?)",
                        (camera_id, key, key, source, active, raw),
                    )

    def _get(self):
        ids = ",".join(str(camera_id) for camera_id in self.camera_ids)
        return CLIENT.get(f"/api/live/detections?camera_ids={ids},x")

    def test_returns_active_local_boxes_for_all_requested_cameras(self):
        cameras = self._get().json()["cameras"]
        self.assertEqual(set(cameras), {str(camera_id) for camera_id in self.camera_ids})
        for boxes in cameras.values():
            self.assertEqual([box["key"] for box in boxes], ["ai_person"])

    def test_leaves_out_cameras_the_user_may_not_see(self):
        allowed = self.camera_ids[1]
        with patch.object(
            database, "user_can_access_camera", side_effect=lambda _path, _user, _role, camera_id: camera_id == allowed
        ):
            self.assertEqual(list(self._get().json()["cameras"]), [str(allowed)])


class LiveWallServerStartTests(unittest.TestCase):
    def setUp(self):
        _reset_database()
        _login()
        self.camera_id = database.create_camera(
            main.SETTINGS.database_path,
            name="Wall camera",
            host="203.0.113.9",
            onvif_port=8000,
            http_port=80,
            username="admin",
            password="secret",
            manual_stream_uri="rtsp://203.0.113.9:554/live",
        )
        database.update_camera_probe(
            main.SETTINGS.database_path,
            self.camera_id,
            status="ok",
            message="ready",
            stream_uri="rtsp://203.0.113.9:554/live",
        )

    def test_live_wall_starts_streams_server_side_and_embeds_the_initial_state(self):
        with patch.object(main, "_start_live_item") as start_item, patch.object(
            main.LIVE_MANAGER, "wait_until_ready"
        ) as wait_until_ready:
            response = CLIENT.get("/live")

        self.assertEqual(response.status_code, 200)
        start_item.assert_called_once()
        wait_until_ready.assert_not_called()
        self.assertIn(f"/cameras/{self.camera_id}/snapshot.jpg?cached=1", response.text)
        self.assertIn('data-live-initial-items', response.text)
        # Tile sizes reach the script as data; each tile can be enlarged and opens its own timeline.
        self.assertIn('data-column-span="1"', response.text)
        self.assertIn('data-live-focus', response.text)
        self.assertIn(f'/timeline?camera_id={self.camera_id}"', response.text)


class BirdseyeRouteTests(unittest.TestCase):
    def setUp(self):
        _reset_database()
        _login()
        self.camera_ids = []
        for index in range(2):
            camera_id = database.create_camera(
                main.SETTINGS.database_path,
                name=f"Birdseye camera {index}",
                host=f"203.0.113.{20 + index}",
                onvif_port=8000,
                http_port=80,
                username="admin",
                password="secret",
            )
            database.update_camera_probe(
                main.SETTINGS.database_path,
                camera_id,
                status="ok",
                message="ready",
                stream_uri=f"rtsp://203.0.113.{20 + index}:554/live",
            )
            self.camera_ids.append(camera_id)

    def test_unauthenticated_request_is_redirected_to_login(self):
        CLIENT.post("/logout")

        response = CLIENT.get("/birdseye", follow_redirects=False)

        self.assertEqual(response.status_code, 303)
        self.assertEqual(response.headers["location"], "/login")
        _login()

    def test_viewer_cannot_change_settings(self):
        database.create_user(main.SETTINGS.database_path, username="bs-viewer", password="viewerpass123", role="viewer")
        CLIENT.post("/logout")
        CLIENT.post("/login", data={"username": "bs-viewer", "password": "viewerpass123"})

        response = CLIENT.post(
            "/birdseye/settings",
            data={"columns": "3", "fps": "5", "camera_ids": [str(self.camera_ids[0])]},
            follow_redirects=False,
        )

        self.assertEqual(response.status_code, 303)
        self.assertFalse(database.get_birdseye_settings(main.SETTINGS.database_path)["enabled"])
        _login()

    def test_admin_saves_settings_and_selected_cameras(self):
        response = CLIENT.post(
            "/birdseye/settings",
            data={
                "enabled": "on",
                "columns": "2",
                "fps": "5",
                "camera_ids": [str(camera_id) for camera_id in self.camera_ids],
            },
            follow_redirects=False,
        )

        self.assertEqual(response.status_code, 303)
        self.assertEqual(response.headers["location"], "/birdseye")
        settings = database.get_birdseye_settings(main.SETTINGS.database_path)
        self.assertTrue(settings["enabled"])
        self.assertEqual(settings["columns"], 2)
        self.assertEqual(database.get_birdseye_camera_ids(main.SETTINGS.database_path), self.camera_ids)

    def test_more_than_the_camera_cap_is_truncated(self):
        many_ids = [str(camera_id) for camera_id in self.camera_ids] * 10

        CLIENT.post(
            "/birdseye/settings",
            data={"enabled": "on", "columns": "3", "fps": "5", "camera_ids": many_ids},
        )

        from app.tbc.live import MAX_BIRDSEYE_CAMERAS

        self.assertLessEqual(len(database.get_birdseye_camera_ids(main.SETTINGS.database_path)), MAX_BIRDSEYE_CAMERAS)

    def test_page_starts_the_composite_stream_when_enabled(self):
        database.set_birdseye_settings(main.SETTINGS.database_path, enabled=True, columns=2, fps=5)
        database.set_birdseye_camera_ids(main.SETTINGS.database_path, self.camera_ids)

        with patch.object(main.LIVE_MANAGER, "start_composite") as start_composite, patch.object(
            main.LIVE_MANAGER, "wait_until_ready", return_value=(True, "ready")
        ), patch.object(main.LIVE_MANAGER, "status", return_value="running"):
            response = CLIENT.get("/birdseye")

        self.assertEqual(response.status_code, 200)
        start_composite.assert_called_once()
        called_sources = start_composite.call_args.args[1]
        self.assertEqual(len(called_sources), 2)
        self.assertIn("/birdseye/stream/index.m3u8", response.text)

    def test_disabled_birdseye_does_not_start_a_stream(self):
        with patch.object(main.LIVE_MANAGER, "start_composite") as start_composite:
            response = CLIENT.get("/birdseye")

        self.assertEqual(response.status_code, 200)
        start_composite.assert_not_called()

    def test_stream_playlist_404s_when_nothing_is_running(self):
        response = CLIENT.get("/birdseye/stream/index.m3u8")

        self.assertEqual(response.status_code, 404)


class HomeKitRouteTests(unittest.TestCase):
    """HOMEKIT_MANAGER.start/stop are always patched here - a real call would
    spawn the app.tbc.homekit_worker subprocess, which tries to bind a real
    port and register real mDNS via zeroconf, neither of which belongs in a
    test run."""

    def setUp(self):
        _reset_database()
        _login()
        self.camera_id = database.create_camera(
            main.SETTINGS.database_path,
            name="HomeKit camera",
            host="203.0.113.30",
            onvif_port=8000,
            http_port=80,
            username="admin",
            password="secret",
        )
        database.update_camera_probe(
            main.SETTINGS.database_path,
            self.camera_id,
            status="ok",
            message="ready",
            stream_uri="rtsp://203.0.113.30:554/live",
        )

    def test_unauthenticated_request_is_redirected_to_login(self):
        CLIENT.post("/logout")

        response = CLIENT.get("/homekit", follow_redirects=False)

        self.assertEqual(response.status_code, 303)
        self.assertEqual(response.headers["location"], "/login")
        _login()

    def test_viewer_cannot_change_settings(self):
        database.create_user(main.SETTINGS.database_path, username="hk-viewer", password="viewerpass123", role="viewer")
        CLIENT.post("/logout")
        CLIENT.post("/login", data={"username": "hk-viewer", "password": "viewerpass123"})

        response = CLIENT.post(
            "/homekit/settings",
            data={"camera_ids": [str(self.camera_id)]},
            follow_redirects=False,
        )

        self.assertEqual(response.status_code, 303)
        self.assertFalse(database.get_homekit_settings(main.SETTINGS.database_path)["enabled"])
        _login()

    def test_admin_saves_settings_and_starts_the_bridge(self):
        with patch.object(main.HOMEKIT_MANAGER, "start") as start, patch.object(main.HOMEKIT_MANAGER, "stop"):
            response = CLIENT.post(
                "/homekit/settings",
                data={"enabled": "on", "camera_ids": [str(self.camera_id)]},
                follow_redirects=False,
            )

        self.assertEqual(response.status_code, 303)
        self.assertEqual(response.headers["location"], "/homekit")
        settings = database.get_homekit_settings(main.SETTINGS.database_path)
        self.assertTrue(settings["enabled"])
        aids = database.get_homekit_camera_aids(main.SETTINGS.database_path)
        self.assertEqual(list(aids.keys()), [self.camera_id])
        start.assert_called_once()
        configs, pincode = start.call_args.args
        self.assertEqual(configs[0]["stream_uri"], "rtsp://203.0.113.30:554/live")
        self.assertEqual(pincode, settings["pincode"])

    def test_disabling_stops_without_starting(self):
        database.set_homekit_enabled(main.SETTINGS.database_path, True)
        database.set_homekit_camera_ids(main.SETTINGS.database_path, [self.camera_id])

        with patch.object(main.HOMEKIT_MANAGER, "start") as start, patch.object(main.HOMEKIT_MANAGER, "stop") as stop:
            response = CLIENT.post(
                "/homekit/settings",
                data={"camera_ids": []},
                follow_redirects=False,
            )

        self.assertEqual(response.status_code, 303)
        stop.assert_called_once()
        start.assert_not_called()
        self.assertFalse(database.get_homekit_settings(main.SETTINGS.database_path)["enabled"])

    def test_start_failure_is_surfaced_as_a_flash_instead_of_a_500(self):
        with patch.object(main.HOMEKIT_MANAGER, "start", side_effect=RuntimeError("ffmpeg is not installed")):
            with patch.object(main.HOMEKIT_MANAGER, "stop"):
                response = CLIENT.post(
                    "/homekit/settings",
                    data={"enabled": "on", "camera_ids": [str(self.camera_id)]},
                    follow_redirects=False,
                )

        self.assertEqual(response.status_code, 303)
        page = CLIENT.get("/homekit")
        self.assertIn("ffmpeg is not installed", page.text)

    def test_reset_pairing_stops_resets_and_restarts(self):
        database.set_homekit_enabled(main.SETTINGS.database_path, True)
        database.set_homekit_camera_ids(main.SETTINGS.database_path, [self.camera_id])

        with patch.object(main.HOMEKIT_MANAGER, "stop") as stop, patch.object(
            main.HOMEKIT_MANAGER, "reset_pairing"
        ) as reset_pairing, patch.object(main.HOMEKIT_MANAGER, "start") as start:
            response = CLIENT.post("/homekit/reset-pairing", follow_redirects=False)

        self.assertEqual(response.status_code, 303)
        reset_pairing.assert_called_once()
        stop.assert_called_once()
        start.assert_called_once()

    def test_page_renders_for_admin(self):
        with patch.object(main.HOMEKIT_MANAGER, "pairing_info", return_value={"paired": False, "pincode": None, "xhm_uri": None}):
            response = CLIENT.get("/homekit")

        self.assertEqual(response.status_code, 200)
        self.assertIn("HomeKit camera", response.text)


class DebugLogExportTests(unittest.TestCase):
    def setUp(self):
        _reset_database()
        _login()

    def test_admin_can_download_the_complete_retained_debug_log(self):
        marker = "debug-export-regression-marker"
        logging.getLogger("tbc.tests.debug_export").warning(marker)

        response = CLIENT.get("/api/debug-log/export")

        self.assertEqual(response.status_code, 200)
        self.assertIn("text/plain", response.headers["content-type"])
        self.assertIn("attachment; filename=\"TBC_debug-log_", response.headers["content-disposition"])
        self.assertIn("TBC Camera Manager debug log", response.text)
        self.assertIn(marker, response.text)


class AutoThemeTests(unittest.TestCase):
    def setUp(self):
        _reset_database()
        _login()

    def test_auto_design_loads_light_plus_dark_media_stylesheets(self):
        CLIENT.post("/design/activate", data={"theme_key": "auto"})
        response = CLIENT.get("/cameras")
        self.assertIn("/design/standard/static/", response.text)
        self.assertIn('media="(prefers-color-scheme: dark)"', response.text)
        self.assertIn("/design/midnight/static/", response.text)

    def test_explicit_design_still_loads_a_single_stylesheet(self):
        CLIENT.post("/design/activate", data={"theme_key": "standard"})
        response = CLIENT.get("/cameras")
        self.assertIn("/design/standard/static/", response.text)
        self.assertNotIn('media="(prefers-color-scheme: dark)"', response.text)

    def test_pwa_manifest_is_served_with_ingress_prefixed_urls(self):
        plain = CLIENT.get("/manifest.webmanifest").json()
        self.assertEqual(plain["start_url"], "/cameras")
        prefixed = CLIENT.get(
            "/manifest.webmanifest", headers={"X-Ingress-Path": "/api/hassio_ingress/token123"}
        ).json()
        self.assertEqual(prefixed["start_url"], "/api/hassio_ingress/token123/cameras")
        self.assertTrue(
            all(icon["src"].startswith("/api/hassio_ingress/token123/static/") for icon in prefixed["icons"])
        )


class CameraStorageQuotaTests(unittest.TestCase):
    def setUp(self):
        _reset_database()
        _login()
        self.camera_id = _create_camera()

    def test_quota_form_creates_updates_and_removes_a_camera_scoped_rule(self):
        db = main.SETTINGS.database_path

        CLIENT.post(f"/cameras/{self.camera_id}/storage-quota", data={"quota_max_age_days": "14", "quota_max_size_gb": "25.5"})
        rule = database.get_camera_quota_rule(db, self.camera_id)
        self.assertIsNotNone(rule)
        self.assertEqual(rule["max_age_days"], 14)
        self.assertAlmostEqual(rule["max_size_gb"], 25.5)
        self.assertEqual(rule["camera_id"], self.camera_id)

        CLIENT.post(f"/cameras/{self.camera_id}/storage-quota", data={"quota_max_age_days": "7", "quota_max_size_gb": ""})
        updated = database.get_camera_quota_rule(db, self.camera_id)
        self.assertEqual(updated["id"], rule["id"])
        self.assertEqual(updated["max_age_days"], 7)
        self.assertIsNone(updated["max_size_gb"])

        CLIENT.post(f"/cameras/{self.camera_id}/storage-quota", data={"quota_max_age_days": "", "quota_max_size_gb": ""})
        self.assertIsNone(database.get_camera_quota_rule(db, self.camera_id))

    def test_quota_rule_feeds_the_existing_retention_cleanup(self):
        from app.tbc import maintenance

        db = main.SETTINGS.database_path
        CLIENT.post(f"/cameras/{self.camera_id}/storage-quota", data={"quota_max_age_days": "1", "quota_max_size_gb": ""})
        recording_id = database.create_recording(
            db,
            camera_id=self.camera_id,
            storage_id=None,
            detection_key="motion",
            event_label="Motion",
            storage_kind="local",
            started_at="2020-01-01 00:00:00",
        )
        database.update_recording_finished(
            db,
            recording_id,
            status="ready",
            file_name="old.mp4",
            local_path="/nonexistent/old.mp4",
            size_bytes=1024,
            duration_seconds=10,
        )
        doomed = maintenance.cleanup_preview(db)
        self.assertIn(recording_id, [int(item["id"]) for item in doomed])


class TwoFactorAuthTests(unittest.TestCase):
    def setUp(self):
        _reset_database()
        database.set_onboarding_dismissed(main.SETTINGS.database_path, True)
        _login()

    def _enable_2fa(self) -> tuple[str, list[str]]:
        from app.tbc import security

        setup_page = CLIENT.get("/account/2fa")
        secret = re.search(r"<code>([A-Z2-7]{16,})</code>", setup_page.text).group(1)
        enable = CLIENT.post("/account/2fa/enable", data={"code": security.totp_code(secret)})
        recovery_codes = re.findall(r"<code>([0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4})</code>", enable.text)
        return secret, recovery_codes

    def test_full_enable_login_and_recovery_flow(self):
        from app.tbc import security

        secret, recovery_codes = self._enable_2fa()
        self.assertEqual(len(recovery_codes), 8)

        # Password alone must no longer authenticate - it parks the login on the 2FA step.
        CLIENT.post("/logout")
        response = CLIENT.post(
            "/login", data={"username": "admin", "password": "adminpass123"}, follow_redirects=False
        )
        self.assertEqual(response.headers["location"], "/login/2fa")
        protected = CLIENT.get("/cameras", follow_redirects=False)
        self.assertEqual(protected.status_code, 303, "session must not be authenticated before the code")

        # A real browser loads the 2FA page (which mints the post-login-clear
        # CSRF token into the meta tag) before submitting the code.
        CLIENT.get("/login/2fa")

        # Wrong code is rejected, correct TOTP code completes the login.
        wrong = CLIENT.post("/login/2fa", data={"code": "000000"})
        self.assertEqual(wrong.status_code, 401)
        done = CLIENT.post("/login/2fa", data={"code": security.totp_code(secret)}, follow_redirects=False)
        self.assertEqual(done.headers["location"], "/cameras")
        self.assertEqual(CLIENT.get("/cameras").status_code, 200)

        # A recovery code also completes the login - but only once.
        CLIENT.post("/logout")
        CLIENT.post("/login", data={"username": "admin", "password": "adminpass123"})
        CLIENT.get("/login/2fa")
        used = CLIENT.post("/login/2fa", data={"code": recovery_codes[0]}, follow_redirects=False)
        self.assertEqual(used.headers["location"], "/cameras")
        CLIENT.post("/logout")
        CLIENT.post("/login", data={"username": "admin", "password": "adminpass123"})
        CLIENT.get("/login/2fa")
        reused = CLIENT.post("/login/2fa", data={"code": recovery_codes[0]})
        self.assertEqual(reused.status_code, 401)

    def test_admin_can_disable_2fa_for_a_locked_out_user(self):

        secret, _codes = self._enable_2fa()
        admin_id = next(
            user["id"] for user in database.list_users(main.SETTINGS.database_path) if user["username"] == "admin"
        )
        CLIENT.post(f"/users/{admin_id}/totp-disable")
        CLIENT.post("/logout")
        response = CLIENT.post(
            "/login", data={"username": "admin", "password": "adminpass123"}, follow_redirects=False
        )
        self.assertEqual(response.headers["location"], "/cameras")

    def test_disable_requires_the_correct_password(self):

        secret, _codes = self._enable_2fa()
        rejected = CLIENT.post("/account/2fa/disable", data={"password": "wrong"}, follow_redirects=False)
        self.assertEqual(rejected.status_code, 303)
        user = database.authenticate_user(main.SETTINGS.database_path, "admin", "adminpass123")
        self.assertEqual(int(user["totp_enabled"]), 1, "2FA must stay on after a wrong password")
        CLIENT.post("/account/2fa/disable", data={"password": "adminpass123"})
        user = database.authenticate_user(main.SETTINGS.database_path, "admin", "adminpass123")
        self.assertEqual(int(user["totp_enabled"]), 0)


class OnboardingTests(unittest.TestCase):
    def setUp(self):
        _reset_database()

    def test_first_login_on_empty_install_lands_on_onboarding(self):
        response = CLIENT.post(
            "/login", data={"username": "admin", "password": "adminpass123"}, follow_redirects=False
        )
        self.assertEqual(response.headers["location"], "/onboarding")
        page = CLIENT.get("/onboarding")
        self.assertIn("data-i18n=\"onboarding.step_password\"", page.text)
        # This test harness's admin account is created with a real custom
        # password (TBC_ADMIN_PASSWORD=adminpass123, set at module import time),
        # matching an operator who already configured one - so step 1 correctly
        # reads "done" here. The still-default case is covered by
        # test_still_default_admin_password_shows_the_step_as_open below.
        self.assertIn("status-active", page.text)

    def test_still_default_admin_password_shows_the_step_as_open(self):
        from app.tbc.routers.auth import DEFAULT_ADMIN_PASSWORD

        database.update_user(
            main.SETTINGS.database_path,
            next(user["id"] for user in database.list_users(main.SETTINGS.database_path) if user["username"] == "admin"),
            username="admin",
            role="admin",
            password=DEFAULT_ADMIN_PASSWORD,
        )
        CLIENT.post("/login", data={"username": "admin", "password": DEFAULT_ADMIN_PASSWORD})
        page = CLIENT.get("/onboarding")
        self.assertIn("status-error", page.text)

    def test_login_with_a_camera_already_configured_skips_onboarding(self):
        _create_camera()
        response = CLIENT.post(
            "/login", data={"username": "admin", "password": "adminpass123"}, follow_redirects=False
        )
        self.assertEqual(response.headers["location"], "/cameras")

    def test_changing_the_password_flips_the_step_to_done(self):
        _login()
        CLIENT.post("/onboarding/password", data={"new_password": "brandnewpass1", "confirm_password": "brandnewpass1"})
        page = CLIENT.get("/onboarding")
        self.assertIn("onboarding.password_done_hint", page.text)
        self.assertIsNotNone(
            database.authenticate_user(main.SETTINGS.database_path, "admin", "brandnewpass1"),
            "new password must actually work",
        )
        self.assertIsNone(
            database.authenticate_user(main.SETTINGS.database_path, "admin", "adminpass123"),
            "old password must stop working",
        )

    def test_mismatched_or_weak_password_is_rejected(self):
        _login()
        CLIENT.post("/onboarding/password", data={"new_password": "aaaaaaaa", "confirm_password": "bbbbbbbb"})
        self.assertIsNotNone(database.authenticate_user(main.SETTINGS.database_path, "admin", "adminpass123"))
        CLIENT.post("/onboarding/password", data={"new_password": "short", "confirm_password": "short"})
        self.assertIsNotNone(database.authenticate_user(main.SETTINGS.database_path, "admin", "adminpass123"))

    def test_dismiss_skips_onboarding_permanently(self):
        CLIENT.post("/onboarding/dismiss", data={})
        _login()
        response = CLIENT.post(
            "/login", data={"username": "admin", "password": "adminpass123"}, follow_redirects=False
        )
        self.assertEqual(response.headers["location"], "/cameras")

    def test_viewer_login_never_redirects_to_onboarding(self):
        _login()
        database.create_user(main.SETTINGS.database_path, username="viewer1", password="viewerpass123", role="viewer")
        CLIENT.post("/logout")
        response = CLIENT.post(
            "/login", data={"username": "viewer1", "password": "viewerpass123"}, follow_redirects=False
        )
        self.assertEqual(response.headers["location"], "/cameras")


class InvalidSessionRecoveryTests(unittest.TestCase):
    """A session cookie can outlive the account it points at - e.g. an admin
    deletes a user, or someone restores an older database backup, while that
    user's browser still holds a valid, unexpired session. Regression test for
    the resulting bug: every route that reaches this state used to raise an
    uncaught exception (a plain-text 500, not JSON), which is what surfaced in
    the browser as e.g. the live view's generic "Live-API could not be loaded"
    fallback instead of a clean re-login.
    """

    def setUp(self):
        _reset_database()
        database.set_onboarding_dismissed(main.SETTINGS.database_path, True)
        _login()
        self.admin_id = next(
            user["id"] for user in database.list_users(main.SETTINGS.database_path) if user["username"] == "admin"
        )
        database.delete_user(main.SETTINGS.database_path, self.admin_id)

    def test_api_route_returns_json_401_instead_of_a_bare_500(self):
        response = CLIENT.get("/api/live/status")
        self.assertEqual(response.status_code, 401)
        self.assertEqual(response.json(), {"error": "unauthorized"})

    def test_page_route_redirects_to_login_instead_of_a_bare_500(self):
        response = CLIENT.get("/cameras", follow_redirects=False)
        self.assertEqual(response.status_code, 303)
        self.assertEqual(response.headers["location"], "/login")

    def test_session_is_cleared_so_a_fresh_login_works_afterward(self):
        CLIENT.get("/cameras", follow_redirects=False)
        database.ensure_admin_user(main.SETTINGS.database_path, main.SETTINGS.admin_username, main.SETTINGS.admin_password)
        response = CLIENT.post("/login", data={"username": "admin", "password": "adminpass123"}, follow_redirects=False)
        self.assertEqual(response.status_code, 303)
        self.assertEqual(response.headers["location"], "/cameras")


class SmartSearchFallbackTests(unittest.TestCase):
    """The /recordings "smart_search" checkbox must never crash or silently reach the network
    (see clip_backend.get_clip_encoders' own model-download side effect) - it degrades to the
    plain text-search listing whenever semantic search isn't enabled or its model isn't ready,
    which this exercises through the full route rather than just the unit-level ranking helper.
    """

    def setUp(self):
        _reset_database()
        _login()
        self.camera_id = _create_camera()
        self.recording_id = database.create_recording(
            main.SETTINGS.database_path,
            camera_id=self.camera_id,
            storage_id=1,
            detection_key="ai_vehicle",
            event_label="Fahrzeug erkannt",
            storage_kind="local",
            started_at="2000-06-01T12:00:00",
        )

    def test_falls_back_to_normal_listing_when_feature_disabled(self):
        # "Fahrzeug" (not the smart-search-only "a red van" phrasing) so that the fallback's
        # plain LIKE search - the behavior actually being verified here - still matches it.
        response = CLIENT.get("/recordings", params={"search": "Fahrzeug", "smart_search": "1"})
        self.assertEqual(response.status_code, 200)
        self.assertIn("recordings.smart_search_unavailable", response.text)
        self.assertIn("Fahrzeug erkannt", response.text)

    def test_falls_back_to_normal_listing_when_model_not_ready(self):
        database.update_search_settings(main.SETTINGS.database_path, enabled=True, model_name="ViT-B-32__openai")
        with patch("app.tbc.routers.recordings.get_clip_encoders", return_value=None) as mock_get_encoders:
            response = CLIENT.get("/recordings", params={"search": "Fahrzeug", "smart_search": "1"})
        mock_get_encoders.assert_called_once()
        self.assertEqual(response.status_code, 200)
        self.assertIn("recordings.smart_search_unavailable", response.text)
        self.assertIn("Fahrzeug erkannt", response.text)

    def test_ranks_by_similarity_when_model_available(self):
        other_id = database.create_recording(
            main.SETTINGS.database_path,
            camera_id=self.camera_id,
            storage_id=1,
            detection_key="ai_vehicle",
            event_label="Anderes Fahrzeug",
            storage_kind="local",
            started_at="2000-06-01T13:00:00",
        )
        database.update_search_settings(main.SETTINGS.database_path, enabled=True, model_name="ViT-B-32__openai")
        database.upsert_recording_embedding(main.SETTINGS.database_path, self.recording_id, "ViT-B-32__openai", [1.0, 0.0])
        database.upsert_recording_embedding(main.SETTINGS.database_path, other_id, "ViT-B-32__openai", [0.0, 1.0])

        fake_text_encoder = type("FakeTextEncoder", (), {"encode_text": staticmethod(lambda text: [1.0, 0.0])})()
        with patch(
            "app.tbc.routers.recordings.get_clip_encoders",
            return_value=(None, fake_text_encoder),
        ):
            response = CLIENT.get("/recordings", params={"search": "a red van", "smart_search": "1"})

        self.assertEqual(response.status_code, 200)
        self.assertNotIn("recordings.smart_search_unavailable", response.text)
        body = response.text
        self.assertLess(body.index("Fahrzeug erkannt"), body.index("Anderes Fahrzeug"))


class EmptyCameraIdFilterTests(unittest.TestCase):
    """A "Camera: All" <select> submits camera_id=<empty string>, not an omitted param - every
    page with such a dropdown must treat that the same as "no camera filter" (None) rather than
    raise. Regression test for a 422 that used to reach the user as a raw JSON error page whenever
    the filter form's Camera dropdown was left on its default "All" option (see _parse_optional_int
    in app/tbc/main.py) - not a hypothetical edge case, it's the default value of the dropdown.
    """

    def setUp(self):
        _reset_database()
        _login()
        self.camera_id = _create_camera()

    def test_recordings_page_treats_empty_camera_id_as_no_filter(self):
        response = CLIENT.get("/recordings", params={"camera_id": ""})
        self.assertEqual(response.status_code, 200)

    def test_timeline_page_treats_empty_camera_id_as_no_filter(self):
        response = CLIENT.get("/timeline", params={"camera_id": ""})
        self.assertEqual(response.status_code, 200)

    def test_sd_card_page_treats_empty_camera_id_as_no_filter(self):
        response = CLIENT.get("/sd-card", params={"camera_id": ""})
        self.assertEqual(response.status_code, 200)

    def test_recognition_page_treats_empty_camera_id_as_no_filter(self):
        response = CLIENT.get("/recognition", params={"camera_id": ""})
        self.assertEqual(response.status_code, 200)

    def test_api_v1_recordings_treats_empty_camera_id_as_no_filter(self):
        token = _create_token("empty-camera-id", can_control=False)
        response = CLIENT.get("/api/v1/recordings", params={"camera_id": ""}, headers=_auth(token))
        self.assertEqual(response.status_code, 200)

    def test_recordings_page_still_filters_on_a_real_camera_id(self):
        other_camera_id = database.create_camera(
            main.SETTINGS.database_path, name="Other", host="203.0.113.6",
            onvif_port=8000, http_port=80, username="admin", password="secret",
        )
        database.create_recording(
            main.SETTINGS.database_path, camera_id=self.camera_id, storage_id=1,
            detection_key="person", event_label="Front camera event", storage_kind="local",
            started_at="2000-06-01T12:00:00",
        )
        database.create_recording(
            main.SETTINGS.database_path, camera_id=other_camera_id, storage_id=1,
            detection_key="person", event_label="Other camera event", storage_kind="local",
            started_at="2000-06-01T12:00:00",
        )
        response = CLIENT.get("/recordings", params={"camera_id": str(self.camera_id)})
        self.assertEqual(response.status_code, 200)
        self.assertIn("Front camera event", response.text)
        self.assertNotIn("Other camera event", response.text)


class LineCrossingZoneRouteTests(unittest.TestCase):
    def setUp(self):
        _reset_database()
        _login()
        self.camera_id = _create_camera()

    def test_line_mode_with_exactly_two_points_succeeds(self):
        response = CLIENT.post(
            f"/cameras/{self.camera_id}/detection/zones",
            json={"name": "Tuer", "mode": "line", "classes": [], "points": [[0.2, 0.5], [0.8, 0.5]]},
        )
        self.assertEqual(response.status_code, 200)
        data = response.json()
        self.assertTrue(data["ok"])
        self.assertEqual(data["zone"]["mode"], "line")
        self.assertEqual(data["zone"]["crossing_in"], 0)
        self.assertEqual(data["zone"]["crossing_out"], 0)

    def test_line_mode_with_three_points_is_rejected(self):
        response = CLIENT.post(
            f"/cameras/{self.camera_id}/detection/zones",
            json={"name": "Tuer", "mode": "line", "classes": [], "points": [[0.2, 0.5], [0.8, 0.5], [0.5, 0.8]]},
        )
        self.assertEqual(response.status_code, 400)

    def test_line_mode_with_one_point_is_rejected(self):
        response = CLIENT.post(
            f"/cameras/{self.camera_id}/detection/zones",
            json={"name": "Tuer", "mode": "line", "classes": [], "points": [[0.2, 0.5]]},
        )
        self.assertEqual(response.status_code, 400)

    def test_reset_count_route_zeroes_an_existing_zones_counts(self):
        create_response = CLIENT.post(
            f"/cameras/{self.camera_id}/detection/zones",
            json={"name": "Tuer", "mode": "line", "classes": [], "points": [[0.2, 0.5], [0.8, 0.5]]},
        )
        zone_id = create_response.json()["zone"]["id"]
        database.increment_zone_crossing_count(main.SETTINGS.database_path, zone_id, "in")
        database.increment_zone_crossing_count(main.SETTINGS.database_path, zone_id, "out")

        response = CLIENT.post(f"/cameras/{self.camera_id}/detection/zones/{zone_id}/reset-count")
        self.assertEqual(response.status_code, 200)
        data = response.json()
        self.assertTrue(data["ok"])
        self.assertEqual(data["zone"]["crossing_in"], 0)
        self.assertEqual(data["zone"]["crossing_out"], 0)

    def test_reset_count_route_requires_admin(self):
        database.create_user(main.SETTINGS.database_path, username="viewer1", password="viewerpass123", role="viewer")
        create_response = CLIENT.post(
            f"/cameras/{self.camera_id}/detection/zones",
            json={"name": "Tuer", "mode": "line", "classes": [], "points": [[0.2, 0.5], [0.8, 0.5]]},
        )
        zone_id = create_response.json()["zone"]["id"]
        CLIENT.post("/logout")
        CLIENT.post("/login", data={"username": "viewer1", "password": "viewerpass123"})
        try:
            response = CLIENT.post(f"/cameras/{self.camera_id}/detection/zones/{zone_id}/reset-count")
            self.assertEqual(response.status_code, 403)
        finally:
            CLIENT.post("/logout")
            _login()


class BirdseyePlaybackRouteTests(unittest.TestCase):
    def setUp(self):
        _reset_database()
        _login()
        self.camera_a = database.create_camera(
            main.SETTINGS.database_path, name="Front", host="203.0.113.10",
            onvif_port=8000, http_port=80, username="admin", password="secret",
        )
        self.camera_b = database.create_camera(
            main.SETTINGS.database_path, name="Back", host="203.0.113.11",
            onvif_port=8000, http_port=80, username="admin", password="secret",
        )
        database.set_birdseye_camera_ids(main.SETTINGS.database_path, [self.camera_a, self.camera_b])

    def test_playback_page_returns_200_and_lists_selected_cameras(self):
        response = CLIENT.get("/birdseye/playback")
        self.assertEqual(response.status_code, 200)
        self.assertIn("Front", response.text)
        self.assertIn("Back", response.text)

    def test_non_admin_only_sees_cameras_they_have_access_to(self):
        user_id = database.create_user(main.SETTINGS.database_path, username="viewer1", password="viewerpass123", role="viewer")
        database.set_user_camera_access(main.SETTINGS.database_path, user_id, [self.camera_a])
        CLIENT.post("/logout")
        CLIENT.post("/login", data={"username": "viewer1", "password": "viewerpass123"})
        try:
            response = CLIENT.get("/birdseye/playback")
            self.assertEqual(response.status_code, 200)
            # Not a plain "Back" substring check - the page's own "Back to live" link would
            # give a false positive there. Checking the camera tile's own name attribute instead.
            self.assertIn('data-camera-name="Front"', response.text)
            self.assertNotIn('data-camera-name="Back"', response.text)
        finally:
            CLIENT.post("/logout")
            _login()

    def test_camera_selection_is_capped_at_max_playback_cameras(self):
        from app.tbc.routers.birdseye import MAX_PLAYBACK_CAMERAS

        extra_camera_ids = [self.camera_a, self.camera_b]
        for index in range(MAX_PLAYBACK_CAMERAS + 3):
            camera_id = database.create_camera(
                main.SETTINGS.database_path, name=f"Extra{index}", host=f"203.0.114.{index}",
                onvif_port=8000, http_port=80, username="admin", password="secret",
            )
            extra_camera_ids.append(camera_id)
        database.set_birdseye_camera_ids(main.SETTINGS.database_path, extra_camera_ids)

        response = CLIENT.get("/birdseye/playback")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.text.count('data-sync-player'), MAX_PLAYBACK_CAMERAS)


def _set_stream_uri(camera_id: int, stream_uri: str) -> None:
    with database.connect(main.SETTINGS.database_path) as db:
        db.execute("UPDATE cameras SET stream_uri = ? WHERE id = ?", (stream_uri, camera_id))


class HeatmapRouteTests(unittest.TestCase):
    def setUp(self):
        _reset_database()
        _login()
        self.camera_id = _create_camera()

    def test_returns_404_without_a_stream_uri(self):
        response = CLIENT.get(f"/cameras/{self.camera_id}/detection/heatmap.png")
        self.assertEqual(response.status_code, 404)

    def test_returns_png_with_sample_count_header(self):
        from PIL import Image

        _set_stream_uri(self.camera_id, "rtsp://fake/stream")
        database.increment_heatmap_cells(
            main.SETTINGS.database_path, self.camera_id, "2026-08-07", [("ai_person", 1, 1)]
        )
        reference = Image.new("RGB", (32, 24), color=(5, 5, 5))
        buffer = io.BytesIO()
        reference.save(buffer, format="JPEG")
        snapshot_path = Path(_TMP_ROOT) / "heatmap-reference.jpg"
        snapshot_path.write_bytes(buffer.getvalue())
        with patch.object(main.SNAPSHOT_MANAGER, "refresh_if_due", return_value=snapshot_path):
            response = CLIENT.get(f"/cameras/{self.camera_id}/detection/heatmap.png?window=all")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.headers["content-type"], "image/png")
        self.assertEqual(response.headers["x-heatmap-sample-count"], "1")

    def test_empty_heatmap_reports_zero_sample_count(self):
        from PIL import Image

        _set_stream_uri(self.camera_id, "rtsp://fake/stream")
        reference = Image.new("RGB", (32, 24), color=(5, 5, 5))
        buffer = io.BytesIO()
        reference.save(buffer, format="JPEG")
        snapshot_path = Path(_TMP_ROOT) / "heatmap-reference-empty.jpg"
        snapshot_path.write_bytes(buffer.getvalue())
        with patch.object(main.SNAPSHOT_MANAGER, "refresh_if_due", return_value=snapshot_path):
            response = CLIENT.get(f"/cameras/{self.camera_id}/detection/heatmap.png")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.headers["x-heatmap-sample-count"], "0")

    def test_viewer_without_access_is_redirected_away(self):
        _set_stream_uri(self.camera_id, "rtsp://fake/stream")
        database.create_user(main.SETTINGS.database_path, username="heatmapviewer", password="viewerpass123", role="viewer")
        CLIENT.post("/logout")
        CLIENT.post("/login", data={"username": "heatmapviewer", "password": "viewerpass123"})
        try:
            response = CLIENT.get(f"/cameras/{self.camera_id}/detection/heatmap.png", follow_redirects=False)
            self.assertIn(response.status_code, (302, 303, 307))
        finally:
            CLIENT.post("/logout")
            _login()


class HealthHistoryRouteTests(unittest.TestCase):
    def setUp(self):
        _reset_database()
        _login()
        self.camera_id = _create_camera()

    def test_returns_empty_bucket_list_with_no_samples(self):
        response = CLIENT.get(f"/cameras/{self.camera_id}/health/history.json")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json(), {"buckets": []})

    def test_returns_a_bucket_after_a_sample_is_recorded(self):
        database.insert_camera_health_sample(
            main.SETTINGS.database_path, self.camera_id, status="ok", cpu_percent=10.0, codec_rate=None, net_throughput=None
        )
        response = CLIENT.get(f"/cameras/{self.camera_id}/health/history.json?window=30d")
        self.assertEqual(response.status_code, 200)
        buckets = response.json()["buckets"]
        self.assertEqual(len(buckets), 1)
        self.assertEqual(buckets[0]["avg_cpu_percent"], 10.0)

    def test_viewer_without_access_is_redirected_away(self):
        database.create_user(main.SETTINGS.database_path, username="healthviewer", password="viewerpass123", role="viewer")
        CLIENT.post("/logout")
        CLIENT.post("/login", data={"username": "healthviewer", "password": "viewerpass123"})
        try:
            response = CLIENT.get(f"/cameras/{self.camera_id}/health/history.json", follow_redirects=False)
            self.assertIn(response.status_code, (302, 303, 307))
        finally:
            CLIENT.post("/logout")
            _login()


class SiteMapRouteTests(unittest.TestCase):
    def setUp(self):
        _reset_database()
        _login()
        self.camera_id = _create_camera()

    def test_view_page_renders_without_an_image(self):
        response = CLIENT.get("/site-map")
        self.assertEqual(response.status_code, 200)

    def test_image_route_returns_404_before_any_upload(self):
        response = CLIENT.get("/site-map/image")
        self.assertEqual(response.status_code, 404)

    def test_admin_can_upload_a_valid_image(self):
        from PIL import Image

        reference = Image.new("RGB", (40, 30), color=(1, 2, 3))
        buffer = io.BytesIO()
        reference.save(buffer, format="PNG")
        response = CLIENT.post(
            "/site-map/image",
            files={"image_file": ("map.png", buffer.getvalue(), "image/png")},
        )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(database.get_site_map_image_filename(main.SETTINGS.database_path), "map.png")
        image_response = CLIENT.get("/site-map/image")
        self.assertEqual(image_response.status_code, 200)

    def test_invalid_image_upload_is_rejected(self):
        response = CLIENT.post(
            "/site-map/image",
            files={"image_file": ("map.png", b"not an image", "image/png")},
        )
        self.assertEqual(response.status_code, 200)
        self.assertIsNone(database.get_site_map_image_filename(main.SETTINGS.database_path))

    def test_save_and_delete_marker(self):
        response = CLIENT.post(
            f"/site-map/markers/{self.camera_id}",
            data={"x_percent": "30", "y_percent": "40"},
        )
        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.json()["ok"])
        markers = database.list_site_map_markers(main.SETTINGS.database_path)
        self.assertEqual(markers, [{"camera_id": self.camera_id, "x_percent": 30.0, "y_percent": 40.0}])

        delete_response = CLIENT.post(f"/site-map/markers/{self.camera_id}/delete")
        self.assertEqual(delete_response.status_code, 200)
        self.assertEqual(database.list_site_map_markers(main.SETTINGS.database_path), [])

    def test_non_admin_cannot_save_markers(self):
        database.create_user(main.SETTINGS.database_path, username="siteviewer", password="viewerpass123", role="viewer")
        CLIENT.post("/logout")
        CLIENT.post("/login", data={"username": "siteviewer", "password": "viewerpass123"})
        try:
            response = CLIENT.post(
                f"/site-map/markers/{self.camera_id}",
                data={"x_percent": "30", "y_percent": "40"},
            )
            self.assertEqual(response.status_code, 403)
        finally:
            CLIENT.post("/logout")
            _login()

    def test_viewer_only_sees_markers_for_cameras_they_can_access(self):
        database.set_site_map_image_filename(main.SETTINGS.database_path, "map.png")
        other_camera_id = database.create_camera(
            main.SETTINGS.database_path, name="Hidden", host="203.0.113.20",
            onvif_port=8000, http_port=80, username="admin", password="secret",
        )
        database.set_site_map_marker(main.SETTINGS.database_path, self.camera_id, x_percent=10, y_percent=10)
        database.set_site_map_marker(main.SETTINGS.database_path, other_camera_id, x_percent=90, y_percent=90)
        user_id = database.create_user(main.SETTINGS.database_path, username="siteviewer2", password="viewerpass123", role="viewer")
        database.set_user_camera_access(main.SETTINGS.database_path, user_id, [self.camera_id])
        CLIENT.post("/logout")
        CLIENT.post("/login", data={"username": "siteviewer2", "password": "viewerpass123"})
        try:
            response = CLIENT.get("/site-map")
            self.assertEqual(response.status_code, 200)
            self.assertIn(f'data-camera-id="{self.camera_id}"', response.text)
            self.assertNotIn(f'data-camera-id="{other_camera_id}"', response.text)
        finally:
            CLIENT.post("/logout")
            _login()


class BulkClipActionTests(unittest.TestCase):
    def setUp(self):
        self.db = main.SETTINGS.database_path
        _login()
        self.folder = Path(tempfile.mkdtemp(prefix="tbc-bulk-"))
        self.addCleanup(shutil.rmtree, self.folder, True)
        self.camera_id = self._camera("Bulk A", "203.0.113.60")
        self.other_camera_id = self._camera("Bulk B", "203.0.113.61")
        for camera_id in (self.camera_id, self.other_camera_id):
            self.addCleanup(database.delete_camera, self.db, camera_id)

    def _camera(self, name, host):
        return database.create_camera(
            self.db, name=name, host=host, onvif_port=8000, http_port=80, username="admin", password="secret"
        )

    def _clip(self, folder, *, camera_id=None, locked=False, file_name="clip.mp4"):
        path = self.folder / folder / file_name
        path.parent.mkdir()
        path.write_bytes(folder.encode() * 1000)
        with database.connect(self.db) as db:
            clip_id = db.execute(
                "INSERT INTO recordings (camera_id, detection_key, event_label, status, started_at, file_name, local_path, locked)"
                " VALUES (?, 'motion', 'Motion', 'ready', '2026-01-05T08:00:00', ?, ?, ?)",
                (camera_id or self.camera_id, file_name, str(path), int(locked)),
            ).lastrowid
        return clip_id, path

    def _bulk(self, action, ids, **extra):
        return CLIENT.post("/recordings/bulk", data={"action": action, "ids": ids, **extra}, follow_redirects=False)

    def _archive(self, *ids):
        response = CLIENT.get("/recordings/archive.zip", params={"ids": list(ids)})
        self.assertEqual(response.status_code, 200)
        archive = zipfile.ZipFile(io.BytesIO(response.content))
        self.assertIsNone(archive.testzip())
        return archive

    def test_delete_spares_locked_clips_and_returns_to_the_filtered_page(self):
        first, first_path = self._clip("a")
        locked, locked_path = self._clip("b", locked=True)
        untouched, _ = self._clip("c")
        response = self._bulk("delete", [first, locked, 999999], return_to="/recordings?camera_id=1&page=2")
        self.assertEqual(urlsplit(response.headers["location"]).query, "camera_id=1&page=2")
        self.assertIsNone(database.get_recording(self.db, first))
        self.assertFalse(first_path.exists())
        self.assertIsNotNone(database.get_recording(self.db, locked))
        self.assertTrue(locked_path.exists())
        self.assertIsNotNone(database.get_recording(self.db, untouched))
        self.assertIn("recording.clips_deleted_partly", CLIENT.get("/recordings").text)

    def test_unreachable_storage_keeps_that_clip_but_not_the_others(self):
        broken, _ = self._clip("a")
        fine, _ = self._clip("b")
        original = recordings_router.delete_recording_files

        def fail_for_broken(recording):
            if recording["id"] == broken:
                raise OSError("storage offline")
            original(recording)

        with patch.object(recordings_router, "delete_recording_files", fail_for_broken):
            self._bulk("delete", [broken, fine])
        self.assertIsNotNone(database.get_recording(self.db, broken))
        self.assertIsNone(database.get_recording(self.db, fine))

    def test_lock_and_unlock(self):
        ids = [self._clip("a")[0], self._clip("b")[0]]
        self._bulk("lock", ids)
        self.assertTrue(all(database.get_recording(self.db, item)["locked"] for item in ids))
        self._bulk("unlock", ids)
        self.assertFalse(any(database.get_recording(self.db, item)["locked"] for item in ids))

    def test_invalid_requests_are_rejected(self):
        clip_id, _ = self._clip("a")
        self.assertEqual(self._bulk("explode", [clip_id]).status_code, 422)
        self.assertEqual(self._bulk("lock", list(range(1, 202))).status_code, 422)
        response = self._bulk("lock", [clip_id], return_to="//evil.example")
        self.assertEqual(response.headers["location"], "/recordings")

    def test_archive_contains_every_clip_under_a_unique_name(self):
        first, first_path = self._clip("a")
        second, second_path = self._clip("b")
        archive = self._archive(first, second, first)
        self.assertEqual(archive.namelist(), ["clip.mp4", f"clip-{second}.mp4"])
        self.assertEqual(archive.read("clip.mp4"), first_path.read_bytes())
        self.assertEqual(archive.read(f"clip-{second}.mp4"), second_path.read_bytes())

    def test_archive_reads_remote_clips_and_lists_missing_ones(self):
        remote, remote_path = self._clip("a", file_name="remote.mp4")
        gone, gone_path = self._clip("b", file_name="gone.mp4")
        remote_path.unlink()
        gone_path.unlink()

        def fake_s3(recording):
            return (iter([b"one", b"two"]), 6, "video/mp4") if recording["id"] == remote else None

        with patch("app.tbc.clip_archive.s3_download", fake_s3):
            archive = self._archive(gone, remote)
        self.assertEqual(archive.read("remote.mp4"), b"onetwo")
        self.assertEqual(archive.read("not-available.txt").decode(), "gone.mp4\n")

    def test_viewer_can_only_download_clips_of_permitted_cameras(self):
        allowed, _ = self._clip("a", file_name="allowed.mp4")
        hidden, _ = self._clip("b", camera_id=self.other_camera_id, file_name="hidden.mp4")
        user_id = database.create_user(self.db, username="bulkviewer", password="viewerpass123", role="viewer")
        self.addCleanup(database.delete_user, self.db, user_id)
        database.set_user_camera_access(self.db, user_id, [self.camera_id])
        CLIENT.post("/logout")
        CLIENT.post("/login", data={"username": "bulkviewer", "password": "viewerpass123"})
        try:
            self.assertEqual(self._archive(allowed, hidden).namelist(), ["allowed.mp4"])
            self.assertEqual(CLIENT.get("/recordings/archive.zip", params={"ids": hidden}).status_code, 404)
            self._bulk("delete", [allowed])
            self.assertIsNotNone(database.get_recording(self.db, allowed))
            page = CLIENT.get("/recordings").text
            self.assertIn("data-bulk-download", page)
            self.assertNotIn('value="delete"', page)
        finally:
            CLIENT.post("/logout")
            _login()



class IntegrationApiTests(unittest.TestCase):
    """/api/v1/overview, /events and the actions used by the Home Assistant integration."""

    def setUp(self):
        _reset_database()
        _login()
        self.db = main.SETTINGS.database_path
        self.read = _auth(_create_token("read", can_control=False))
        self.control = _auth(_create_token("control", can_control=True))
        self.camera_id = _create_camera()
        # A token must be enough: no session cookie may help out.
        CLIENT.cookies.clear()
        main.CONTROL_STATE_CACHE.clear()
        self.addCleanup(main.CONTROL_STATE_CACHE.clear)

    def _overview_camera(self):
        response = CLIENT.get("/api/v1/overview", headers=self.read)
        self.assertEqual(response.status_code, 200)
        return response.json()["cameras"][0]

    def test_every_new_route_requires_the_right_token(self):
        reads = ["overview", "events", "recognition-events", "recognition-events/1/snapshot", "channels/1/snapshot"]
        reads += [f"{kind}/stream/{name}" for kind in ("channels/1", "birdseye") for name in ("index.m3u8", "a.ts")]
        for path in reads:
            self.assertEqual(CLIENT.get(f"/api/v1/{path}").status_code, 401, path)
        camera = f"cameras/{self.camera_id}"
        writes = [f"{camera}/{name}" for name in ("controls/siren", "ptz", "record", "refresh", "audio-detection", "zones/1/reset")]
        for path in [*writes, "recordings/1/lock", "automations/1"]:
            self.assertEqual(CLIENT.post(f"/api/v1/{path}", json={}).status_code, 401, path)
            self.assertEqual(CLIENT.post(f"/api/v1/{path}", json={}, headers=self.read).status_code, 403, path)

    def test_overview_combines_the_state_without_leaking_credentials(self):
        database.upsert_camera_channels(
            self.db, self.camera_id, [{"channel_index": 0, "name": "Yard", "stream_uri": "rtsp://admin:secret@203.0.113.5/1"}]
        )
        zone_id = database.create_camera_detection_zone(
            self.db, self.camera_id, name="Gate", mode="line", classes=None, points=[(0, 0), (1, 1)]
        )
        database.increment_zone_crossing_count(self.db, zone_id, "in")
        database.create_recognition_event(
            self.db, recording_id=None, camera_id=self.camera_id, kind="plate", label="B-TC 1", confidence=0.9
        )
        main.CONTROL_STATE_CACHE[(self.camera_id, 0)] = {"ptz_supported": True, "siren_supported": True}
        response = CLIENT.get("/api/v1/overview", headers=self.read)
        self.assertNotIn("secret", response.text)
        camera = response.json()["cameras"][0]
        self.assertEqual(camera["channels"][0]["name"], "Yard")
        self.assertTrue(camera["channels"][0]["has_stream"])
        self.assertEqual((camera["zones"][0]["crossing_in"], camera["zones"][0]["crossing_out"]), (1, 0))
        self.assertEqual(camera["last_recognition"]["plate"]["label"], "B-TC 1")
        self.assertTrue(camera["ptz"])
        self.assertIn("siren", [control["key"] for control in camera["controls"]])

        reset = CLIENT.post(f"/api/v1/cameras/{self.camera_id}/zones/{zone_id}/reset", headers=self.control)
        self.assertEqual(reset.status_code, 200)
        self.assertEqual(self._overview_camera()["zones"][0]["crossing_in"], 0)
        self.assertEqual(
            CLIENT.post(f"/api/v1/cameras/{self.camera_id + 1}/zones/{zone_id}/reset", headers=self.control).status_code,
            404,
        )

    def test_overview_counts_todays_clips_and_all_bytes(self):
        storage_id = int(database.list_storage_targets(self.db)[0]["id"])
        for key, started_at in (("motion", f"{datetime.now():%Y-%m-%d}T12:00:00"), ("motion", "2020-01-01T00:00:00")):
            recording_id = database.create_recording(
                self.db, camera_id=self.camera_id, storage_id=storage_id, detection_key=key,
                event_label=key, storage_kind="local", started_at=started_at,
            )  # fmt: skip
            database.update_recording_finished(self.db, recording_id, status="ready", size_bytes=100)
        camera = self._overview_camera()
        self.assertEqual((camera["recordings_today"], camera["recordings_size_bytes"]), (1, 200))
        overview = CLIENT.get("/api/v1/overview", headers=self.read).json()
        self.assertEqual(overview["storage_usage_bytes"], {str(storage_id): 200})

    def test_events_deliver_detection_changes(self):
        cursor = CLIENT.get("/api/v1/overview", headers=self.read).json()["event_cursor"]
        main.CHANGE_FEED.update_detections(self.camera_id, [{"key": f"test-{self.camera_id}-{cursor}", "active": True}])
        body = CLIENT.get("/api/v1/events", params={"cursor": cursor, "wait": 5}, headers=self.read).json()
        self.assertFalse(body["reset"])
        self.assertEqual([event["type"] for event in body["events"]], ["detection_started"])
        started = time.monotonic()
        body = CLIENT.get("/api/v1/events", params={"cursor": body["cursor"], "wait": 0.5}, headers=self.read).json()
        self.assertEqual(body["events"], [])
        self.assertGreaterEqual(time.monotonic() - started, 0.4)
        self.assertTrue(CLIENT.get("/api/v1/events", headers=self.read).json()["reset"])

    def _with_module(self, **overrides):
        module = SimpleNamespace(
            label="Fake", supports=lambda capability: True, send_control=AsyncMock(), get_control_state=AsyncMock()
        )
        for name, value in overrides.items():
            setattr(module, name, value)
        patcher = patch("app.tbc.routers.api_v1_integrations.get_camera_module", return_value=module)
        patcher.start()
        self.addCleanup(patcher.stop)
        probe = patch("app.tbc.routers.api_v1_integrations._kick_off_control_probe")
        probe.start()
        self.addCleanup(probe.stop)
        return module

    def test_controls_and_ptz_reach_the_camera_module(self):
        module = self._with_module()
        main.CONTROL_STATE_CACHE[(self.camera_id, 0)] = {"volume_supported": True, "volume": 10}
        url = f"/api/v1/cameras/{self.camera_id}"
        self.assertEqual(CLIENT.post(f"{url}/controls/volume", json={"value": 20}, headers=self.control).status_code, 200)
        self.assertEqual(module.send_control.await_args.kwargs, {"action": "volume", "channel": 0, "volume": "20"})
        self.assertEqual(CLIENT.post(f"{url}/controls/volume", json={"value": 200}, headers=self.control).status_code, 400)
        self.assertEqual(CLIENT.post(f"{url}/controls/siren", json={}, headers=self.control).status_code, 404)
        body = {"command": "Left", "speed": 20, "channel": 2}
        self.assertEqual(CLIENT.post(f"{url}/ptz", json=body, headers=self.control).status_code, 200)
        self.assertEqual(
            module.send_control.await_args.kwargs, {"action": "ptz", "channel": 2, "command": "Left", "speed": 20}
        )
        self.assertEqual(CLIENT.post(f"{url}/ptz", json={"command": "x"}, headers=self.control).status_code, 400)
        module.send_control.side_effect = RuntimeError("offline")
        self.assertEqual(CLIENT.post(f"{url}/ptz", json=body, headers=self.control).status_code, 502)

    def test_settings_and_automations_can_be_changed(self):
        url = f"/api/v1/cameras/{self.camera_id}/audio-detection"
        CLIENT.post(url, json={"enabled": True}, headers=self.control)
        response = CLIENT.post(url, json={"confidence_threshold": 0.8}, headers=self.control)
        self.assertEqual(response.json(), {"enabled": True, "confidence_threshold": 0.8})
        self.assertEqual(self._overview_camera()["audio_detection_settings"]["confidence_threshold"], 0.8)
        self.assertEqual(CLIENT.post("/api/v1/automations/9", json={"enabled": True}, headers=self.control).status_code, 404)
        self.assertEqual(CLIENT.post("/api/v1/recordings/9/lock", json={}, headers=self.control).status_code, 404)

    def test_manual_recording_needs_a_stream_and_extends_a_running_one(self):
        url = f"/api/v1/cameras/{self.camera_id}/record"
        self.assertEqual(CLIENT.post(url, json={}, headers=self.control).status_code, 409)
        camera = {**database.get_camera(self.db, self.camera_id), "stream_uri": "rtsp://203.0.113.5/1"}
        with (
            patch("app.tbc.routers.api_v1_integrations.database.get_camera", return_value=camera),
            patch.object(main.RECORDING_MANAGER, "_run_job", new=AsyncMock()) as run_job,
        ):
            first = CLIENT.post(url, json={"duration_seconds": 20}, headers=self.control).json()
            active = main.RECORDING_MANAGER._active[(self.camera_id, "manual")]
            before = active.active_until
            second = CLIENT.post(url, json={"duration_seconds": 60}, headers=self.control).json()
        main.RECORDING_MANAGER._active.clear()
        self.assertEqual(first, second)
        self.assertGreater(active.active_until, before)
        self.assertEqual(run_job.await_count, 1)
        recording = database.get_recording(self.db, first["recording_id"])
        self.assertEqual((recording["detection_key"], recording["event_label"]), ("manual", "Manual recording"))
        self.assertEqual(CLIENT.post(url, json={"duration_seconds": "x"}, headers=self.control).status_code, 400)

    def test_birdseye_and_channel_streams_report_when_unavailable(self):
        for path in ("birdseye/stream/index.m3u8", "channels/99/stream/index.m3u8", "channels/99/snapshot"):
            self.assertEqual(CLIENT.get(f"/api/v1/{path}", headers=self.read).status_code, 404, path)

if __name__ == "__main__":
    unittest.main()
