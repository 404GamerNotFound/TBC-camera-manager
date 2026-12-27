"""The part of the external API (/api/v1/...) that home-automation integrations need.

Everything is read from the database and in-memory caches, so polling `/overview` never
contacts a camera. `/events` is long-polled for changes in between.

See app/tbc/main.py's router-include block for why the `from ..main import (...)` below is
safe despite looking circular.
"""
from __future__ import annotations

import asyncio
import json
import time
from datetime import date
from pathlib import Path
from typing import Any

from fastapi import APIRouter, Query, Request, status
from fastapi.responses import FileResponse, JSONResponse, Response

from .. import audit, database
from ..camera_modules import CameraCapability, get_camera_module
from ..camera_modules.registry import UnknownCameraModuleError
from ..change_feed import CHANGE_FEED
from ..control_entities import ControlValueError, control_command, describe_controls, describe_sensors
from ..live import stream_uri_for
from ..main import (
    CHANNEL_SNAPSHOT_MANAGER,
    CONTROL_STATE_CACHE,
    CONTROL_TIMEOUT_SECONDS,
    LIVE_MANAGER,
    LOGGER,
    RECORDING_MANAGER,
    SETTINGS,
    SNAPSHOT_SEMAPHORE,
    _api_token_username,
    _camera_supports,
    _detection_settings_public_dict,
    _kick_off_control_probe,
    _refresh_camera,
    _require_api_key,
    _require_api_key_control,
    _require_api_key_stream,
    _rewrite_playlist_with_auth,
)
from .birdseye import _birdseye_sources, _start_birdseye

router = APIRouter()

# Short enough that a waiting client does not hold up a restart of the server, which
# finishes open requests first.
MAX_EVENT_WAIT_SECONDS = 8
PTZ_COMMANDS = (
    "Up", "Down", "Left", "Right", "LeftUp", "LeftDown", "RightUp", "RightDown", "ZoomInc", "ZoomDec", "Stop",
)  # fmt: skip


def _error(message: str, status_code: int) -> JSONResponse:
    return JSONResponse({"error": message}, status_code=status_code)


async def _json_body(request: Request) -> dict[str, Any]:
    try:
        payload = await request.json()
    except (json.JSONDecodeError, UnicodeDecodeError):
        return {}
    return payload if isinstance(payload, dict) else {}


def _log(request: Request, action: str, target_type: str, target_id: int, detail: Any = None) -> None:
    audit.log_event(
        request,
        SETTINGS.database_path,
        action,
        target_type=target_type,
        target_id=target_id,
        detail=detail,
        username_override=_api_token_username(request),
    )


def _channel_public_dict(channel: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": int(channel["id"]),
        "index": int(channel["channel_index"]),
        "name": channel["name"],
        "enabled": bool(channel["enabled"]),
        "has_stream": bool(channel.get("stream_uri")),
    }


def _detection_public_dict(detection: dict[str, Any]) -> dict[str, Any]:
    return {
        "key": detection["detection_key"],
        "label": detection["label"],
        "category": detection["category"],
        "channel": detection["channel"],
        "supported": bool(detection["supported"]),
        "active": bool(detection["active"]),
        "source": detection["source"],
        "last_seen": detection["last_seen"],
    }


def _zone_public_dict(zone: dict[str, Any]) -> dict[str, Any]:
    public = {"id": int(zone["id"]), "name": zone["name"], "mode": zone["mode"], "classes": zone["classes"]}
    if zone["mode"] == "line":
        public.update(crossing_in=zone["crossing_in"], crossing_out=zone["crossing_out"])
    return public


def _recognition_public_dict(event: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": int(event["id"]),
        "camera_id": int(event["camera_id"]),
        "kind": event["kind"],
        "label": event["label"],
        "known": bool(event.get("matched_face_id") or event.get("matched_plate_id")),
        "confidence": event["confidence"],
        "recording_id": event["recording_id"],
        "created_at": event["created_at"],
        "snapshot_url": f"/api/v1/recognition-events/{event['id']}/snapshot" if event.get("snapshot_path") else None,
    }


def _audio_settings_public_dict(settings: dict[str, Any] | None) -> dict[str, Any]:
    return {
        "enabled": bool(settings and settings["enabled"]),
        "confidence_threshold": settings["confidence_threshold"] if settings else SETTINGS.audio_default_confidence_threshold,
    }


def _build_overview() -> dict[str, Any]:
    db_path = SETTINGS.database_path
    cameras = database.list_cameras(db_path)
    channels = database.list_camera_channels_for_cameras(db_path, [int(camera["id"]) for camera in cameras])
    totals = database.recording_totals_by_camera(db_path, since=f"{date.today().isoformat()}T00:00:00")
    recognition: dict[int, dict[str, Any]] = {}
    for event in database.latest_recognition_events(db_path):
        recognition.setdefault(int(event["camera_id"]), {})[event["kind"]] = _recognition_public_dict(event)
    recording_now = RECORDING_MANAGER.recording_camera_ids()
    camera_states = []
    for camera in cameras:
        camera_id = int(camera["id"])
        detection_settings = database.get_camera_detection_settings(db_path, camera_id) or {
            "enabled": False,
            "backend": "cpu",
            "confidence_threshold": SETTINGS.detection_default_confidence_threshold,
            "sample_fps": SETTINGS.detection_default_sample_fps,
        }
        control_state = CONTROL_STATE_CACHE.get((camera_id, 0))
        camera_totals = totals.get(camera_id, {"clips": 0, "size_bytes": 0})
        camera_states.append(
            {
                "id": camera_id,
                "detections": [_detection_public_dict(row) for row in database.list_detections(db_path, camera_id)],
                "detection_settings": _detection_settings_public_dict(detection_settings, camera_id),
                "audio_detection_settings": _audio_settings_public_dict(
                    database.get_camera_audio_detection_settings(db_path, camera_id)
                ),
                "recording_settings": {
                    "duration_seconds": camera["recording_duration_seconds"],
                    "pre_seconds": camera["recording_pre_seconds"],
                    "post_seconds": camera["recording_post_seconds"],
                    "cooldown_seconds": camera["recording_cooldown_seconds"],
                },
                "recording_now": camera_id in recording_now,
                "recordings_today": camera_totals["clips"],
                "recordings_size_bytes": camera_totals["size_bytes"],
                "channels": [_channel_public_dict(channel) for channel in channels[camera_id]],
                "zones": [_zone_public_dict(zone) for zone in database.list_camera_detection_zones(db_path, camera_id)],
                "ptz": bool(control_state and control_state.get("ptz_supported")),
                "controls": describe_controls(control_state),
                "sensors": describe_sensors(control_state),
                "last_recognition": recognition.get(camera_id, {}),
            }
        )
    return {
        "cameras": camera_states,
        "storage_usage_bytes": database.recording_bytes_by_storage(db_path),
        "birdseye": {
            "enabled": bool(database.get_birdseye_settings(db_path)["enabled"]),
            "camera_ids": database.get_birdseye_camera_ids(db_path),
        },
        "automations": [
            {"id": int(rule["id"]), "name": rule["name"], "enabled": bool(rule["enabled"])}
            for rule in database.list_automation_rules(db_path)
        ],
    }


@router.get("/api/v1/overview")
async def api_v1_overview(request: Request):
    guard = _require_api_key(request)
    if guard:
        return guard
    # Taken first: a change while the state is read is then delivered again, not lost.
    cursor = CHANGE_FEED.cursor
    return {"event_cursor": cursor, **await asyncio.to_thread(_build_overview)}


@router.get("/api/v1/events")
async def api_v1_events(
    request: Request, cursor: str | None = Query(None), wait: float = Query(0, ge=0, le=MAX_EVENT_WAIT_SECONDS)
):
    guard = _require_api_key(request)
    if guard:
        return guard
    deadline = time.monotonic() + wait
    while True:
        events, new_cursor, reset = CHANGE_FEED.since(cursor)
        if events or reset or time.monotonic() >= deadline:
            return {"cursor": new_cursor, "reset": reset, "events": events}
        await asyncio.sleep(0.25)


@router.get("/api/v1/recognition-events")
async def api_v1_recognition_events(
    request: Request,
    camera_id: int | None = Query(None),
    kind: str | None = Query(None),
    limit: int = Query(100, ge=1, le=1000),
):
    guard = _require_api_key(request)
    if guard:
        return guard
    events = database.list_recognition_events(SETTINGS.database_path, camera_id=camera_id, kind=kind, limit=limit)
    return {"events": [_recognition_public_dict(event) for event in events]}


@router.get("/api/v1/recognition-events/{event_id}/snapshot")
async def api_v1_recognition_snapshot(request: Request, event_id: int):
    guard = _require_api_key(request)
    if guard:
        return guard
    event = database.get_recognition_event(SETTINGS.database_path, event_id)
    path = event.get("snapshot_path") if event else None
    if not path or not Path(path).exists():
        return _error("snapshot not available", status.HTTP_404_NOT_FOUND)
    return FileResponse(path, media_type="image/jpeg")


# --- Camera actions --------------------------------------------------------


async def _send_control(
    request: Request, camera: dict[str, Any], *, action: str, params: dict[str, Any], channel: int = 0
) -> Any:
    camera_id = int(camera["id"])
    try:
        camera_module = get_camera_module(camera.get("module_key"))
    except UnknownCameraModuleError as exc:
        return _error(str(exc), status.HTTP_404_NOT_FOUND)
    if not camera_module.supports(CameraCapability.CONTROL):
        return _error("this camera does not support control", status.HTTP_400_BAD_REQUEST)
    try:
        await asyncio.wait_for(
            camera_module.send_control(camera, action=action, channel=channel, **params),
            timeout=CONTROL_TIMEOUT_SECONDS,
        )
    except asyncio.TimeoutError:
        return _error(f"camera did not respond within {CONTROL_TIMEOUT_SECONDS}s", status.HTTP_504_GATEWAY_TIMEOUT)
    except Exception as exc:
        LOGGER.info("API control action %s failed for camera %s: %s", action, camera_id, exc)
        return _error(f"camera rejected the command: {exc}", status.HTTP_502_BAD_GATEWAY)
    _kick_off_control_probe(camera_id, camera, camera_module, channel=channel)
    _log(request, "camera.control_via_api", "camera", camera_id, {"action": action, "channel": channel, **params})
    return {"ok": True}


@router.post("/api/v1/cameras/{camera_id}/controls/{key}")
async def api_v1_camera_control(request: Request, camera_id: int, key: str):
    guard = _require_api_key_control(request)
    if guard:
        return guard
    camera = database.get_camera(SETTINGS.database_path, camera_id)
    state = CONTROL_STATE_CACHE.get((camera_id, 0))
    if not camera or not state:
        return _error("control not available", status.HTTP_404_NOT_FOUND)
    payload = await _json_body(request)
    try:
        action, params = control_command(state, key, payload.get("value"))
    except KeyError:
        return _error("control not available", status.HTTP_404_NOT_FOUND)
    except ControlValueError as exc:
        return _error(str(exc), status.HTTP_400_BAD_REQUEST)
    return await _send_control(request, camera, action=action, params=params)


@router.post("/api/v1/cameras/{camera_id}/ptz")
async def api_v1_camera_ptz(request: Request, camera_id: int):
    guard = _require_api_key_control(request)
    if guard:
        return guard
    camera = database.get_camera(SETTINGS.database_path, camera_id)
    if not camera:
        return _error("not found", status.HTTP_404_NOT_FOUND)
    payload = await _json_body(request)
    command = payload.get("command")
    if command not in PTZ_COMMANDS:
        return _error(f"command must be one of: {', '.join(PTZ_COMMANDS)}", status.HTTP_400_BAD_REQUEST)
    params: dict[str, Any] = {"command": command}
    try:
        channel = int(payload.get("channel") or 0)
        if payload.get("speed") is not None:
            params["speed"] = int(payload["speed"])
    except (TypeError, ValueError):
        return _error("channel and speed must be integers", status.HTTP_400_BAD_REQUEST)
    return await _send_control(request, camera, action="ptz", params=params, channel=channel)


@router.post("/api/v1/cameras/{camera_id}/record")
async def api_v1_camera_record(request: Request, camera_id: int):
    guard = _require_api_key_control(request)
    if guard:
        return guard
    camera = database.get_camera(SETTINGS.database_path, camera_id)
    if not camera:
        return _error("not found", status.HTTP_404_NOT_FOUND)
    payload = await _json_body(request)
    try:
        duration = int(payload.get("duration_seconds", 30))
    except (TypeError, ValueError):
        return _error("duration_seconds must be an integer", status.HTTP_400_BAD_REQUEST)
    try:
        recording_id = RECORDING_MANAGER.start_manual_recording(camera, duration)
    except RuntimeError as exc:
        return _error(str(exc), status.HTTP_409_CONFLICT)
    _log(request, "camera.manual_recording_via_api", "camera", camera_id, {"duration_seconds": duration})
    return {"recording_id": recording_id}


@router.post("/api/v1/cameras/{camera_id}/refresh")
async def api_v1_camera_refresh(request: Request, camera_id: int):
    guard = _require_api_key_control(request)
    if guard:
        return guard
    if not database.get_camera(SETTINGS.database_path, camera_id):
        return _error("not found", status.HTTP_404_NOT_FOUND)
    try:
        snapshot = await _refresh_camera(camera_id)
    except UnknownCameraModuleError as exc:
        return _error(str(exc), status.HTTP_404_NOT_FOUND)
    return {"status": snapshot.status, "message": snapshot.message}


@router.post("/api/v1/cameras/{camera_id}/audio-detection")
async def api_v1_camera_audio_detection(request: Request, camera_id: int):
    guard = _require_api_key_control(request)
    if guard:
        return guard
    if not database.get_camera(SETTINGS.database_path, camera_id):
        return _error("not found", status.HTTP_404_NOT_FOUND)
    current = _audio_settings_public_dict(database.get_camera_audio_detection_settings(SETTINGS.database_path, camera_id))
    payload = await _json_body(request)
    try:
        confidence = float(payload.get("confidence_threshold", current["confidence_threshold"]))
    except (TypeError, ValueError):
        return _error("confidence_threshold must be a number", status.HTTP_400_BAD_REQUEST)
    database.update_camera_audio_detection_settings(
        SETTINGS.database_path,
        camera_id,
        enabled=bool(payload.get("enabled", current["enabled"])),
        confidence_threshold=min(1.0, max(0.05, confidence)),
    )
    _log(request, "camera.audio_detection_toggled_via_api", "camera", camera_id, payload)
    return _audio_settings_public_dict(database.get_camera_audio_detection_settings(SETTINGS.database_path, camera_id))


@router.post("/api/v1/cameras/{camera_id}/zones/{zone_id}/reset")
async def api_v1_zone_reset(request: Request, camera_id: int, zone_id: int):
    guard = _require_api_key_control(request)
    if guard:
        return guard
    zone = database.get_camera_detection_zone(SETTINGS.database_path, zone_id)
    if not zone or int(zone["camera_id"]) != camera_id:
        return _error("not found", status.HTTP_404_NOT_FOUND)
    database.reset_zone_crossing_counts(SETTINGS.database_path, zone_id)
    _log(request, "camera.zone_count_reset_via_api", "camera", camera_id, {"zone_id": zone_id})
    return {"ok": True}


@router.post("/api/v1/recordings/{recording_id}/lock")
async def api_v1_recording_lock(request: Request, recording_id: int):
    guard = _require_api_key_control(request)
    if guard:
        return guard
    if not database.get_recording(SETTINGS.database_path, recording_id):
        return _error("not found", status.HTTP_404_NOT_FOUND)
    locked = (await _json_body(request)).get("locked", True)
    if not isinstance(locked, bool):
        return _error("locked must be true or false", status.HTTP_400_BAD_REQUEST)
    database.set_recording_locked(SETTINGS.database_path, recording_id, locked)
    _log(request, "recording.locked" if locked else "recording.unlocked", "recording", recording_id)
    return {"id": recording_id, "locked": locked}


@router.post("/api/v1/automations/{rule_id}")
async def api_v1_update_automation(request: Request, rule_id: int):
    guard = _require_api_key_control(request)
    if guard:
        return guard
    if not database.get_automation_rule(SETTINGS.database_path, rule_id):
        return _error("not found", status.HTTP_404_NOT_FOUND)
    enabled = (await _json_body(request)).get("enabled")
    if not isinstance(enabled, bool):
        return _error("enabled must be true or false", status.HTTP_400_BAD_REQUEST)
    database.set_automation_rule_enabled(SETTINGS.database_path, rule_id, enabled)
    _log(request, "automation.toggled_via_api", "automation", rule_id, {"enabled": enabled})
    return {"id": rule_id, "enabled": enabled}


# --- NVR channels and Birdseye ---------------------------------------------


def _streamable_channel(channel_id: int) -> tuple[dict[str, Any] | None, str | None]:
    channel = database.get_camera_channel(SETTINGS.database_path, channel_id)
    if not channel or not channel["enabled"]:
        return None, None
    camera = database.get_camera(SETTINGS.database_path, int(channel["camera_id"]))
    if not camera or not _camera_supports(camera, CameraCapability.LIVE):
        return channel, None
    return channel, stream_uri_for(camera, channel)


async def _playlist_response(request: Request, live_key: str, path: str) -> Response:
    ready, _message = await asyncio.to_thread(LIVE_MANAGER.wait_until_ready, live_key, 8)
    if not ready:
        return _error("not ready", status.HTTP_404_NOT_FOUND)
    text = await asyncio.to_thread(LIVE_MANAGER.playlist_path(live_key).read_text, encoding="utf-8")
    rewritten = _rewrite_playlist_with_auth(
        text,
        stream_base_url=f"{str(request.base_url).rstrip('/')}{path}",
        api_key_value=getattr(request.state, "api_key_value", None),
    )
    return Response(rewritten, media_type="application/vnd.apple.mpegurl", headers={"Cache-Control": "no-cache"})


def _segment_response(live_key: str, segment: str) -> Response:
    if not segment.endswith(".ts") or segment.startswith("."):
        return _error("invalid segment", status.HTTP_404_NOT_FOUND)
    LIVE_MANAGER.touch(live_key)
    path = LIVE_MANAGER.segment_path(live_key, segment)
    if not path.exists():
        return _error("not found", status.HTTP_404_NOT_FOUND)
    return FileResponse(path, media_type="video/mp2t", headers={"Cache-Control": "no-cache"})


@router.get("/api/v1/channels/{channel_id}/snapshot")
async def api_v1_channel_snapshot(request: Request, channel_id: int):
    guard = _require_api_key(request)
    if guard:
        return guard
    _channel, uri = _streamable_channel(channel_id)
    if not uri:
        return _error("snapshot not available", status.HTTP_404_NOT_FOUND)
    async with SNAPSHOT_SEMAPHORE:
        path = await asyncio.to_thread(CHANNEL_SNAPSHOT_MANAGER.refresh_if_due, channel_id, uri)
    if path is None or not path.exists():
        return _error("snapshot not available", status.HTTP_404_NOT_FOUND)
    return FileResponse(path, media_type="image/jpeg", headers={"Cache-Control": "private, no-store, max-age=0"})


@router.get("/api/v1/channels/{channel_id}/stream/index.m3u8")
async def api_v1_channel_playlist(request: Request, channel_id: int):
    guard = _require_api_key_stream(request)
    if guard:
        return guard
    _channel, uri = _streamable_channel(channel_id)
    if not uri:
        return _error("no live stream available for this channel", status.HTTP_404_NOT_FOUND)
    live_key = f"api-channel-{channel_id}"
    try:
        LIVE_MANAGER.start(live_key, uri)
    except RuntimeError as exc:
        return _error(str(exc), status.HTTP_503_SERVICE_UNAVAILABLE)
    return await _playlist_response(request, live_key, f"/api/v1/channels/{channel_id}/stream")


@router.get("/api/v1/channels/{channel_id}/stream/{segment}")
async def api_v1_channel_segment(request: Request, channel_id: int, segment: str):
    guard = _require_api_key_stream(request)
    if guard:
        return guard
    return _segment_response(f"api-channel-{channel_id}", segment)


@router.get("/api/v1/birdseye/stream/index.m3u8")
async def api_v1_birdseye_playlist(request: Request):
    guard = _require_api_key_stream(request)
    if guard:
        return guard
    settings = database.get_birdseye_settings(SETTINGS.database_path)
    camera_ids = database.get_birdseye_camera_ids(SETTINGS.database_path)
    sources = _birdseye_sources(camera_ids)
    if not settings["enabled"] or not sources:
        return _error("Birdseye is not enabled", status.HTTP_404_NOT_FOUND)
    # Shared with the web UI: the mosaic is transcoded, so it must only ever run once.
    LIVE_MANAGER.claim_resume("birdseye")
    try:
        await asyncio.to_thread(_start_birdseye, settings, camera_ids, sources)
    except RuntimeError as exc:
        return _error(str(exc), status.HTTP_503_SERVICE_UNAVAILABLE)
    return await _playlist_response(request, "birdseye", "/api/v1/birdseye/stream")


@router.get("/api/v1/birdseye/stream/{segment}")
async def api_v1_birdseye_segment(request: Request, segment: str):
    guard = _require_api_key_stream(request)
    if guard:
        return guard
    return _segment_response("birdseye", segment)
