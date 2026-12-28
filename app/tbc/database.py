from __future__ import annotations

import json
import secrets
import sqlite3
from contextlib import contextmanager
from datetime import date, timedelta
from pathlib import Path
from typing import Any, Iterable

from .security import (
    SecretDecryptionError,
    decrypt_secret,
    encrypt_secret,
    hash_password,
    is_encrypted_secret,
    verify_password,
)


_ENCRYPTION_KEY: str | None = None


def configure_encryption(secret_key: str) -> None:
    """Set the process-wide key used to encrypt/decrypt stored secrets.

    Called once at app startup with SETTINGS.secret_key.
    """
    global _ENCRYPTION_KEY
    _ENCRYPTION_KEY = secret_key


def _encrypt_field(value: str | None) -> str | None:
    if _ENCRYPTION_KEY is None or not value:
        return value
    return encrypt_secret(_ENCRYPTION_KEY, value)


def _decrypt_field(value: str | None) -> str | None:
    if _ENCRYPTION_KEY is None or not value:
        return value
    try:
        return decrypt_secret(_ENCRYPTION_KEY, value)
    except SecretDecryptionError:
        return value


# Stream addresses usually contain the camera's user name and password.
CAMERA_SECRET_FIELDS = ("password", "manual_stream_uri", "stream_uri", "manual_substream_uri", "substream_uri")
CHANNEL_SECRET_FIELDS = ("stream_uri", "substream_uri")


def _decrypt_row(row: dict[str, Any], fields: Iterable[str]) -> dict[str, Any]:
    for field in fields:
        if field in row:
            row[field] = _decrypt_field(row[field])
    return row


def _encrypt_sensitive_config_values(config: dict[str, Any], sensitive_keys: Iterable[str]) -> dict[str, Any]:
    """Encrypt every password-type field in a cloud/network account's config_json.

    `"secret"` is always treated as sensitive (the generic identifier/secret
    pair's own field name); `sensitive_keys` adds whichever other config keys
    the module declared as password-type fields (e.g. a module using "email"/
    "password" instead of "identifier"/"secret") - without this, only a field
    literally named "secret" ever got encrypted, leaving custom-named
    password fields stored in plaintext in config_json.
    """
    stored_config = dict(config)
    for key in {"secret", *sensitive_keys}:
        value = stored_config.get(key)
        if isinstance(value, str) and value:
            stored_config[key] = _encrypt_field(value)
    return stored_config


def _decrypt_config_values(config: dict[str, Any]) -> dict[str, Any]:
    """Decrypt every string value in a hydrated account config.

    Mirrors _encrypt_sensitive_config_values() without needing to know which
    keys were sensitive at read time: _decrypt_field() already safely passes
    plaintext values through unchanged (see its SecretDecryptionError
    fallback), so attempting to decrypt every string is harmless and correct
    for both old plaintext rows and newly-encrypted ones.
    """
    for key, value in config.items():
        if isinstance(value, str) and value:
            config[key] = _decrypt_field(value)
    return config


SCHEMA = """
PRAGMA journal_mode=WAL;
PRAGMA foreign_keys=ON;

CREATE TABLE IF NOT EXISTS users (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    username TEXT NOT NULL UNIQUE,
    password_hash TEXT NOT NULL,
    role TEXT NOT NULL DEFAULT 'admin',
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS user_recovery_codes (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER NOT NULL,
    code_hash TEXT NOT NULL,
    used INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    FOREIGN KEY(user_id) REFERENCES users(id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS cameras (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    module_key TEXT NOT NULL DEFAULT 'standard_onvif',
    name TEXT NOT NULL,
    host TEXT NOT NULL,
    onvif_port INTEGER NOT NULL DEFAULT 8000,
    http_port INTEGER NOT NULL DEFAULT 80,
    rtsp_port INTEGER NOT NULL DEFAULT 554,
    username TEXT NOT NULL,
    password TEXT NOT NULL,
    enabled INTEGER NOT NULL DEFAULT 1,
    manufacturer TEXT,
    model TEXT,
    firmware TEXT,
    serial TEXT,
    manual_stream_uri TEXT,
    stream_uri TEXT,
    manual_substream_uri TEXT,
    substream_uri TEXT,
    recording_enabled INTEGER NOT NULL DEFAULT 0,
    recording_duration_seconds INTEGER NOT NULL DEFAULT 30,
    recording_pre_seconds INTEGER NOT NULL DEFAULT 0,
    recording_post_seconds INTEGER NOT NULL DEFAULT 10,
    recording_cooldown_seconds INTEGER NOT NULL DEFAULT 90,
    snapshot_enabled INTEGER NOT NULL DEFAULT 1,
    recording_storage_id INTEGER,
    recording_last_started_at TEXT,
    continuous_recording_enabled INTEGER NOT NULL DEFAULT 0,
    continuous_segment_seconds INTEGER NOT NULL DEFAULT 300,
    continuous_storage_id INTEGER,
    last_probe_at TEXT,
    last_probe_status TEXT,
    last_probe_message TEXT,
    performance_cpu REAL,
    performance_codec_rate INTEGER,
    performance_net_throughput INTEGER,
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS user_camera_access (
    user_id INTEGER NOT NULL,
    camera_id INTEGER NOT NULL,
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    FOREIGN KEY(user_id) REFERENCES users(id) ON DELETE CASCADE,
    FOREIGN KEY(camera_id) REFERENCES cameras(id) ON DELETE CASCADE,
    UNIQUE(user_id, camera_id)
);

CREATE TABLE IF NOT EXISTS storage_targets (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL UNIQUE,
    kind TEXT NOT NULL DEFAULT 'local',
    local_path TEXT,
    s3_endpoint_url TEXT,
    s3_region TEXT,
    s3_bucket TEXT,
    s3_prefix TEXT,
    s3_access_key_id TEXT,
    s3_secret_access_key TEXT,
    webdav_url TEXT,
    webdav_username TEXT,
    webdav_password TEXT,
    retention_days INTEGER,
    retention_max_gb REAL,
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS backup_schedule (
    id INTEGER PRIMARY KEY CHECK (id = 1),
    enabled INTEGER NOT NULL DEFAULT 0,
    interval_hours INTEGER NOT NULL DEFAULT 24,
    retain_count INTEGER NOT NULL DEFAULT 7,
    storage_id INTEGER,
    last_run_at TEXT,
    last_status TEXT,
    last_message TEXT,
    updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    FOREIGN KEY(storage_id) REFERENCES storage_targets(id) ON DELETE SET NULL
);

CREATE TABLE IF NOT EXISTS camera_channels (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    camera_id INTEGER NOT NULL,
    channel_index INTEGER NOT NULL,
    name TEXT NOT NULL,
    enabled INTEGER NOT NULL DEFAULT 1,
    stream_uri TEXT,
    substream_uri TEXT,
    last_seen_at TEXT,
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    FOREIGN KEY(camera_id) REFERENCES cameras(id) ON DELETE CASCADE,
    UNIQUE(camera_id, channel_index)
);

CREATE TABLE IF NOT EXISTS camera_detections (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    camera_id INTEGER NOT NULL,
    detection_key TEXT NOT NULL,
    label TEXT NOT NULL,
    category TEXT NOT NULL,
    channel INTEGER,
    supported INTEGER NOT NULL DEFAULT 0,
    active INTEGER NOT NULL DEFAULT 0,
    source TEXT NOT NULL DEFAULT 'catalog',
    last_seen TEXT,
    raw_value TEXT,
    updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    FOREIGN KEY(camera_id) REFERENCES cameras(id) ON DELETE CASCADE,
    UNIQUE(camera_id, detection_key)
);

CREATE TABLE IF NOT EXISTS camera_recording_triggers (
    camera_id INTEGER NOT NULL,
    detection_key TEXT NOT NULL,
    enabled INTEGER NOT NULL DEFAULT 1,
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    FOREIGN KEY(camera_id) REFERENCES cameras(id) ON DELETE CASCADE,
    UNIQUE(camera_id, detection_key)
);

CREATE TABLE IF NOT EXISTS camera_detection_settings (
    camera_id INTEGER PRIMARY KEY,
    enabled INTEGER NOT NULL DEFAULT 0,
    backend TEXT NOT NULL DEFAULT 'cpu',
    confidence_threshold REAL NOT NULL DEFAULT 0.5,
    sample_fps REAL NOT NULL DEFAULT 2.0,
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    FOREIGN KEY(camera_id) REFERENCES cameras(id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS camera_audio_detection_settings (
    camera_id INTEGER PRIMARY KEY,
    enabled INTEGER NOT NULL DEFAULT 0,
    confidence_threshold REAL NOT NULL DEFAULT 0.5,
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    FOREIGN KEY(camera_id) REFERENCES cameras(id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS camera_detection_zones (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    camera_id INTEGER NOT NULL,
    name TEXT NOT NULL,
    mode TEXT NOT NULL DEFAULT 'include',
    classes_json TEXT,
    points_json TEXT NOT NULL,
    min_dwell_seconds INTEGER NOT NULL DEFAULT 10,
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    FOREIGN KEY(camera_id) REFERENCES cameras(id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS camera_events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    camera_id INTEGER NOT NULL,
    detection_key TEXT,
    event_type TEXT NOT NULL,
    source TEXT NOT NULL,
    payload TEXT,
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    FOREIGN KEY(camera_id) REFERENCES cameras(id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS recordings (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    camera_id INTEGER NOT NULL,
    storage_id INTEGER,
    detection_key TEXT NOT NULL,
    event_label TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'recording',
    storage_kind TEXT NOT NULL DEFAULT 'local',
    file_name TEXT,
    local_path TEXT,
    remote_key TEXT,
    snapshot_path TEXT,
    snapshot_remote_key TEXT,
    mime_type TEXT NOT NULL DEFAULT 'video/mp4',
    duration_seconds INTEGER,
    size_bytes INTEGER,
    message TEXT,
    started_at TEXT NOT NULL,
    ended_at TEXT,
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    FOREIGN KEY(camera_id) REFERENCES cameras(id) ON DELETE CASCADE,
    FOREIGN KEY(storage_id) REFERENCES storage_targets(id) ON DELETE SET NULL
);

CREATE TABLE IF NOT EXISTS retention_rules (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL,
    enabled INTEGER NOT NULL DEFAULT 1,
    camera_id INTEGER,
    detection_key TEXT,
    max_age_days INTEGER,
    max_size_gb REAL,
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    FOREIGN KEY(camera_id) REFERENCES cameras(id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS notification_channels (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL,
    kind TEXT NOT NULL,
    enabled INTEGER NOT NULL DEFAULT 1,
    event_filter TEXT,
    url TEXT,
    token TEXT,
    chat_id TEXT,
    sender_id TEXT,
    email_to TEXT,
    email_from TEXT,
    smtp_host TEXT,
    smtp_port INTEGER,
    smtp_username TEXT,
    smtp_password TEXT,
    ha_service TEXT,
    include_snapshot INTEGER NOT NULL DEFAULT 1,
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS notification_event_templates (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    channel_id INTEGER NOT NULL,
    event_type TEXT NOT NULL,
    enabled INTEGER NOT NULL DEFAULT 1,
    title_template TEXT NOT NULL DEFAULT '{{ title }}',
    message_template TEXT NOT NULL DEFAULT '{{ message }}',
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    FOREIGN KEY(channel_id) REFERENCES notification_channels(id) ON DELETE CASCADE,
    UNIQUE(channel_id, event_type)
);

CREATE TABLE IF NOT EXISTS health_status (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    component_type TEXT NOT NULL,
    component_id TEXT NOT NULL,
    status TEXT NOT NULL,
    message TEXT,
    checked_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    UNIQUE(component_type, component_id)
);

CREATE TABLE IF NOT EXISTS health_events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    component_type TEXT NOT NULL,
    component_id TEXT NOT NULL,
    previous_status TEXT,
    status TEXT NOT NULL,
    message TEXT,
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS mqtt_config (
    id INTEGER PRIMARY KEY CHECK (id = 1),
    enabled INTEGER NOT NULL DEFAULT 0,
    host TEXT,
    port INTEGER NOT NULL DEFAULT 1883,
    username TEXT,
    password TEXT,
    topic_prefix TEXT NOT NULL DEFAULT 'tbc',
    discovery_enabled INTEGER NOT NULL DEFAULT 1,
    discovery_prefix TEXT NOT NULL DEFAULT 'homeassistant',
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS api_config (
    id INTEGER PRIMARY KEY CHECK (id = 1),
    enabled INTEGER NOT NULL DEFAULT 0,
    require_api_key INTEGER NOT NULL DEFAULT 1,
    api_key_hash TEXT,
    api_key_prefix TEXT,
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS api_tokens (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL,
    token_hash TEXT NOT NULL,
    token_prefix TEXT NOT NULL,
    can_control INTEGER NOT NULL DEFAULT 0,
    created_by_user_id INTEGER,
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    last_used_at TEXT,
    revoked_at TEXT,
    FOREIGN KEY(created_by_user_id) REFERENCES users(id) ON DELETE SET NULL
);

CREATE TABLE IF NOT EXISTS audit_log (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    user_id INTEGER,
    username TEXT,
    action TEXT NOT NULL,
    target_type TEXT,
    target_id TEXT,
    detail_json TEXT,
    ip_address TEXT
);

CREATE TABLE IF NOT EXISTS ui_settings (
    id INTEGER PRIMARY KEY CHECK (id = 1),
    active_theme_key TEXT NOT NULL DEFAULT 'standard',
    date_format TEXT NOT NULL DEFAULT 'de',
    time_format TEXT NOT NULL DEFAULT '24h',
    timezone TEXT NOT NULL DEFAULT 'Europe/Berlin',
    show_seconds INTEGER NOT NULL DEFAULT 0,
    compact_mode INTEGER NOT NULL DEFAULT 1,
    dashboard_refresh_seconds INTEGER NOT NULL DEFAULT 0,
    live_grid_columns INTEGER NOT NULL DEFAULT 3,
    live_rotation_enabled INTEGER NOT NULL DEFAULT 0,
    live_rotation_seconds INTEGER NOT NULL DEFAULT 15,
    updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS live_layout (
    live_key TEXT PRIMARY KEY,
    column_span INTEGER NOT NULL DEFAULT 1,
    row_span INTEGER NOT NULL DEFAULT 1,
    sort_order INTEGER NOT NULL DEFAULT 0,
    updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS birdseye_cameras (
    camera_id INTEGER PRIMARY KEY REFERENCES cameras(id) ON DELETE CASCADE,
    sort_order INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE IF NOT EXISTS homekit_cameras (
    camera_id INTEGER PRIMARY KEY REFERENCES cameras(id) ON DELETE CASCADE,
    aid INTEGER NOT NULL UNIQUE
);

CREATE TABLE IF NOT EXISTS cloud_accounts (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    module_key TEXT NOT NULL,
    label TEXT NOT NULL,
    host TEXT,
    port INTEGER,
    verify_ssl INTEGER NOT NULL DEFAULT 0,
    identifier TEXT NOT NULL,
    secret TEXT NOT NULL,
    config_json TEXT NOT NULL DEFAULT '{}',
    enabled INTEGER NOT NULL DEFAULT 1,
    last_test_status TEXT,
    last_test_message TEXT,
    last_test_at TEXT,
    pending_verification_field TEXT,
    pending_verification_message TEXT,
    pending_verification_at TEXT,
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS network_accounts (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    module_key TEXT NOT NULL,
    label TEXT NOT NULL,
    host TEXT,
    port INTEGER,
    verify_ssl INTEGER NOT NULL DEFAULT 0,
    identifier TEXT NOT NULL,
    secret TEXT NOT NULL,
    config_json TEXT NOT NULL DEFAULT '{}',
    enabled INTEGER NOT NULL DEFAULT 1,
    last_test_status TEXT,
    last_test_message TEXT,
    last_test_at TEXT,
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS plugin_sources (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    plugin_kind TEXT NOT NULL,
    label TEXT NOT NULL,
    repo_url TEXT NOT NULL,
    ref TEXT NOT NULL DEFAULT 'main',
    subdirectory TEXT NOT NULL DEFAULT '',
    installed_key TEXT,
    installed_ref_sha TEXT,
    latest_ref_sha TEXT,
    update_available INTEGER NOT NULL DEFAULT 0,
    last_sync_status TEXT,
    last_sync_message TEXT,
    last_sync_at TEXT,
    last_checked_at TEXT,
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS recognition_settings (
    id INTEGER PRIMARY KEY CHECK (id = 1),
    face_enabled INTEGER NOT NULL DEFAULT 0,
    face_mode TEXT NOT NULL DEFAULT 'snapshot',
    face_match_threshold REAL NOT NULL DEFAULT 0.363,
    plate_enabled INTEGER NOT NULL DEFAULT 0,
    plate_mode TEXT NOT NULL DEFAULT 'snapshot',
    updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS known_faces (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL,
    embedding TEXT NOT NULL,
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS known_plates (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    plate_text TEXT NOT NULL,
    label TEXT,
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS recognition_events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    recording_id INTEGER,
    camera_id INTEGER NOT NULL,
    kind TEXT NOT NULL,
    matched_face_id INTEGER,
    matched_plate_id INTEGER,
    label TEXT NOT NULL,
    confidence REAL,
    snapshot_path TEXT,
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    FOREIGN KEY(recording_id) REFERENCES recordings(id) ON DELETE CASCADE,
    FOREIGN KEY(camera_id) REFERENCES cameras(id) ON DELETE CASCADE,
    FOREIGN KEY(matched_face_id) REFERENCES known_faces(id) ON DELETE SET NULL,
    FOREIGN KEY(matched_plate_id) REFERENCES known_plates(id) ON DELETE SET NULL
);

CREATE TABLE IF NOT EXISTS search_settings (
    id INTEGER PRIMARY KEY CHECK (id = 1),
    enabled INTEGER NOT NULL DEFAULT 0,
    model_name TEXT NOT NULL DEFAULT 'ViT-B-32__openai',
    updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS recording_embeddings (
    recording_id INTEGER PRIMARY KEY,
    model_name TEXT NOT NULL,
    embedding TEXT NOT NULL,
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    FOREIGN KEY(recording_id) REFERENCES recordings(id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS camera_zone_crossing_counts (
    zone_id INTEGER NOT NULL,
    direction TEXT NOT NULL CHECK (direction IN ('in', 'out')),
    count INTEGER NOT NULL DEFAULT 0,
    updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    PRIMARY KEY (zone_id, direction),
    FOREIGN KEY(zone_id) REFERENCES camera_detection_zones(id) ON DELETE CASCADE
);

-- One row per (camera, detected class, day, coarse grid cell) with a running count,
-- rather than one row per raw detection - keeps row growth bounded by grid resolution
-- and retention window regardless of how often something is actually detected
-- (same upsert-a-counter shape as camera_zone_crossing_counts above).
CREATE TABLE IF NOT EXISTS camera_detection_heatmap_cells (
    camera_id INTEGER NOT NULL,
    detection_key TEXT NOT NULL,
    day TEXT NOT NULL,
    cell_x INTEGER NOT NULL,
    cell_y INTEGER NOT NULL,
    count INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (camera_id, detection_key, day, cell_x, cell_y),
    FOREIGN KEY(camera_id) REFERENCES cameras(id) ON DELETE CASCADE
);
CREATE INDEX IF NOT EXISTS idx_heatmap_camera_day ON camera_detection_heatmap_cells(camera_id, day);

-- One row per camera per poll cycle (app/tbc/main.py:_refresh_camera), pruned by
-- maintenance so this stays bounded - see prune_camera_health_samples.
CREATE TABLE IF NOT EXISTS camera_health_samples (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    camera_id INTEGER NOT NULL,
    checked_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    status TEXT NOT NULL,
    cpu_percent REAL,
    codec_rate REAL,
    net_throughput REAL,
    FOREIGN KEY(camera_id) REFERENCES cameras(id) ON DELETE CASCADE
);
CREATE INDEX IF NOT EXISTS idx_health_samples_camera_checked ON camera_health_samples(camera_id, checked_at);

CREATE TABLE IF NOT EXISTS site_map_settings (
    id INTEGER PRIMARY KEY CHECK (id = 1),
    image_filename TEXT,
    updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS site_map_markers (
    camera_id INTEGER PRIMARY KEY,
    x_percent REAL NOT NULL,
    y_percent REAL NOT NULL,
    updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    FOREIGN KEY(camera_id) REFERENCES cameras(id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS automation_rules (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL,
    enabled INTEGER NOT NULL DEFAULT 1,
    source TEXT NOT NULL,
    camera_id INTEGER,
    event_type TEXT,
    kind TEXT,
    matched_face_id INTEGER,
    matched_plate_id INTEGER,
    unknown_only INTEGER NOT NULL DEFAULT 0,
    cooldown_seconds INTEGER NOT NULL DEFAULT 0,
    last_fired_at TEXT,
    notification_channel_id INTEGER NOT NULL,
    title_template TEXT NOT NULL DEFAULT '{{ title }}',
    message_template TEXT NOT NULL DEFAULT '{{ message }}',
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    FOREIGN KEY(camera_id) REFERENCES cameras(id) ON DELETE CASCADE,
    FOREIGN KEY(matched_face_id) REFERENCES known_faces(id) ON DELETE SET NULL,
    FOREIGN KEY(matched_plate_id) REFERENCES known_plates(id) ON DELETE SET NULL,
    FOREIGN KEY(notification_channel_id) REFERENCES notification_channels(id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS network_device_status (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    camera_id INTEGER NOT NULL,
    online INTEGER,
    connection_type TEXT,
    uplink_name TEXT,
    signal_dbm INTEGER,
    checked_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    UNIQUE(camera_id),
    FOREIGN KEY(camera_id) REFERENCES cameras(id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS network_device_events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    camera_id INTEGER NOT NULL,
    previous_online INTEGER,
    online INTEGER,
    connection_type TEXT,
    uplink_name TEXT,
    signal_dbm INTEGER,
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    FOREIGN KEY(camera_id) REFERENCES cameras(id) ON DELETE CASCADE
);

-- SQLite doesn't index foreign keys automatically, and these are the
-- columns the clip browser, timeline, cleanup/retention pass, and event/
-- audit lists actually filter or sort by (see list_recordings,
-- list_ready_recordings_for_cleanup, list_recent_events, list_detections,
-- list_recognition_events, list_network_device_events, list_audit_events
-- in database.py). IF NOT EXISTS makes these safe to add here rather than
-- as a MIGRATIONS entry - they backfill on every existing database's next
-- startup same as the CREATE TABLE statements above.
CREATE INDEX IF NOT EXISTS idx_recordings_camera_started ON recordings(camera_id, started_at);
CREATE INDEX IF NOT EXISTS idx_recordings_status ON recordings(status);
CREATE INDEX IF NOT EXISTS idx_recordings_started ON recordings(started_at, id);
CREATE INDEX IF NOT EXISTS idx_recordings_detection_started ON recordings(detection_key, started_at);
CREATE INDEX IF NOT EXISTS idx_camera_events_camera_id ON camera_events(camera_id);
CREATE INDEX IF NOT EXISTS idx_camera_detections_camera_id ON camera_detections(camera_id);
CREATE INDEX IF NOT EXISTS idx_recognition_events_camera_id ON recognition_events(camera_id);
CREATE INDEX IF NOT EXISTS idx_recognition_events_created_at ON recognition_events(created_at);
CREATE INDEX IF NOT EXISTS idx_recognition_events_matched_face_id ON recognition_events(matched_face_id);
CREATE INDEX IF NOT EXISTS idx_recognition_events_matched_plate_id ON recognition_events(matched_plate_id);
CREATE INDEX IF NOT EXISTS idx_network_device_events_camera_id ON network_device_events(camera_id);
CREATE INDEX IF NOT EXISTS idx_audit_log_action ON audit_log(action);
CREATE INDEX IF NOT EXISTS idx_audit_log_username ON audit_log(username);
CREATE INDEX IF NOT EXISTS idx_automation_rules_source ON automation_rules(source);
CREATE INDEX IF NOT EXISTS idx_camera_channels_camera_id ON camera_channels(camera_id);
"""

MIGRATIONS: tuple[str, ...] = (
    "ALTER TABLE cameras ADD COLUMN module_key TEXT NOT NULL DEFAULT 'reolink'",
    "ALTER TABLE cameras ADD COLUMN rtsp_port INTEGER NOT NULL DEFAULT 554",
    "ALTER TABLE users ADD COLUMN role TEXT NOT NULL DEFAULT 'admin'",
    "ALTER TABLE cameras ADD COLUMN recording_enabled INTEGER NOT NULL DEFAULT 0",
    "ALTER TABLE cameras ADD COLUMN recording_duration_seconds INTEGER NOT NULL DEFAULT 30",
    "ALTER TABLE cameras ADD COLUMN recording_pre_seconds INTEGER NOT NULL DEFAULT 0",
    "ALTER TABLE cameras ADD COLUMN recording_post_seconds INTEGER NOT NULL DEFAULT 10",
    "ALTER TABLE cameras ADD COLUMN recording_cooldown_seconds INTEGER NOT NULL DEFAULT 90",
    "ALTER TABLE cameras ADD COLUMN snapshot_enabled INTEGER NOT NULL DEFAULT 1",
    "ALTER TABLE cameras ADD COLUMN recording_storage_id INTEGER",
    "ALTER TABLE cameras ADD COLUMN recording_last_started_at TEXT",
    "ALTER TABLE cameras ADD COLUMN manual_stream_uri TEXT",
    "ALTER TABLE cameras ADD COLUMN manual_substream_uri TEXT",
    "ALTER TABLE cameras ADD COLUMN substream_uri TEXT",
    "ALTER TABLE camera_channels ADD COLUMN substream_uri TEXT",
    "ALTER TABLE cameras ADD COLUMN performance_cpu REAL",
    "ALTER TABLE cameras ADD COLUMN performance_codec_rate INTEGER",
    "ALTER TABLE cameras ADD COLUMN performance_net_throughput INTEGER",
    "ALTER TABLE storage_targets ADD COLUMN retention_days INTEGER",
    "ALTER TABLE storage_targets ADD COLUMN retention_max_gb REAL",
    "ALTER TABLE cameras ADD COLUMN continuous_recording_enabled INTEGER NOT NULL DEFAULT 0",
    "ALTER TABLE cameras ADD COLUMN continuous_segment_seconds INTEGER NOT NULL DEFAULT 300",
    "ALTER TABLE cameras ADD COLUMN continuous_storage_id INTEGER",
    "ALTER TABLE ui_settings ADD COLUMN live_grid_columns INTEGER NOT NULL DEFAULT 3",
    "ALTER TABLE ui_settings ADD COLUMN live_rotation_enabled INTEGER NOT NULL DEFAULT 0",
    "ALTER TABLE ui_settings ADD COLUMN live_rotation_seconds INTEGER NOT NULL DEFAULT 15",
    "ALTER TABLE cloud_accounts ADD COLUMN config_json TEXT NOT NULL DEFAULT '{}'",
    "ALTER TABLE cloud_accounts ADD COLUMN pending_verification_field TEXT",
    "ALTER TABLE cloud_accounts ADD COLUMN pending_verification_message TEXT",
    "ALTER TABLE cloud_accounts ADD COLUMN pending_verification_at TEXT",
    "ALTER TABLE plugin_sources ADD COLUMN installed_ref_sha TEXT",
    "ALTER TABLE plugin_sources ADD COLUMN latest_ref_sha TEXT",
    "ALTER TABLE plugin_sources ADD COLUMN update_available INTEGER NOT NULL DEFAULT 0",
    "ALTER TABLE plugin_sources ADD COLUMN last_checked_at TEXT",
    "ALTER TABLE camera_detection_zones ADD COLUMN min_dwell_seconds INTEGER NOT NULL DEFAULT 10",
    "ALTER TABLE ui_settings ADD COLUMN live_webrtc_enabled INTEGER NOT NULL DEFAULT 0",
    "ALTER TABLE recordings ADD COLUMN locked INTEGER NOT NULL DEFAULT 0",
    "ALTER TABLE recordings ADD COLUMN locked_at TEXT",
    "ALTER TABLE api_tokens ADD COLUMN can_control INTEGER NOT NULL DEFAULT 0",
    "ALTER TABLE cameras ADD COLUMN network_account_id INTEGER",
    "ALTER TABLE cameras ADD COLUMN network_device_mac TEXT",
    "ALTER TABLE users ADD COLUMN totp_secret TEXT",
    "ALTER TABLE users ADD COLUMN totp_enabled INTEGER NOT NULL DEFAULT 0",
    "ALTER TABLE ui_settings ADD COLUMN onboarding_dismissed INTEGER NOT NULL DEFAULT 0",
    "ALTER TABLE ui_settings ADD COLUMN date_format TEXT NOT NULL DEFAULT 'de'",
    "ALTER TABLE ui_settings ADD COLUMN time_format TEXT NOT NULL DEFAULT '24h'",
    "ALTER TABLE ui_settings ADD COLUMN timezone TEXT NOT NULL DEFAULT 'Europe/Berlin'",
    "ALTER TABLE ui_settings ADD COLUMN show_seconds INTEGER NOT NULL DEFAULT 0",
    "ALTER TABLE ui_settings ADD COLUMN compact_mode INTEGER NOT NULL DEFAULT 1",
    "ALTER TABLE ui_settings ADD COLUMN dashboard_refresh_seconds INTEGER NOT NULL DEFAULT 0",
    "ALTER TABLE ui_settings ADD COLUMN birdseye_enabled INTEGER NOT NULL DEFAULT 0",
    "ALTER TABLE ui_settings ADD COLUMN birdseye_columns INTEGER NOT NULL DEFAULT 3",
    "ALTER TABLE ui_settings ADD COLUMN birdseye_fps INTEGER NOT NULL DEFAULT 5",
    "ALTER TABLE ui_settings ADD COLUMN homekit_enabled INTEGER NOT NULL DEFAULT 0",
    "ALTER TABLE ui_settings ADD COLUMN homekit_pincode TEXT",
    "ALTER TABLE notification_channels ADD COLUMN sender_id TEXT",
    "ALTER TABLE storage_targets ADD COLUMN webdav_url TEXT",
    "ALTER TABLE storage_targets ADD COLUMN webdav_username TEXT",
    "ALTER TABLE storage_targets ADD COLUMN webdav_password TEXT",
    "ALTER TABLE recordings ADD COLUMN sub_label TEXT",
    "ALTER TABLE recordings ADD COLUMN sub_color TEXT",
)

# Indexes on columns that only exist once MIGRATIONS has run, so they can't live in SCHEMA.
POST_MIGRATION_INDEXES: tuple[str, ...] = (
    "CREATE INDEX IF NOT EXISTS idx_recordings_sub_label ON recordings(sub_label) WHERE sub_label IS NOT NULL",
    "CREATE INDEX IF NOT EXISTS idx_recordings_sub_color ON recordings(sub_color) WHERE sub_color IS NOT NULL",
)


NOTIFICATION_EVENT_DEFAULTS: tuple[dict[str, str], ...] = (
    {"event_type": "recording_finished", "label": "Recording finished"},
    {"event_type": "recording_failed", "label": "Recording failed"},
    {"event_type": "known_face_detected", "label": "Known face detected"},
    {"event_type": "unknown_face_detected", "label": "Unknown face detected"},
    {"event_type": "known_plate_detected", "label": "Known plate detected"},
    {"event_type": "unknown_plate_detected", "label": "Unknown plate detected"},
    {"event_type": "cleanup_finished", "label": "Retention cleanup finished"},
    {"event_type": "health_status_changed", "label": "Health status changed"},
)


@contextmanager
def connect(database_path: str):
    Path(database_path).parent.mkdir(parents=True, exist_ok=True)
    connection = sqlite3.connect(database_path)
    connection.row_factory = sqlite3.Row
    try:
        connection.execute("PRAGMA foreign_keys=ON")
        # WAL lets the many concurrent short-lived connections here (web requests,
        # pollers, detection workers) read while another one writes, instead of
        # serializing every reader behind the single writer. journal_mode is a
        # persistent database property (a no-op re-statement after the first call);
        # busy_timeout and synchronous are per-connection and must be set each time.
        # synchronous=NORMAL is the documented safe pairing with WAL: a power loss
        # can only lose the last transactions, never corrupt the database.
        connection.execute("PRAGMA journal_mode=WAL")
        connection.execute("PRAGMA busy_timeout=5000")
        connection.execute("PRAGMA synchronous=NORMAL")
        yield connection
        connection.commit()
    finally:
        connection.close()


def initialize(database_path: str, default_recordings_path: str = "/recordings") -> None:
    with connect(database_path) as db:
        db.executescript(SCHEMA)
        for statement in MIGRATIONS:
            try:
                db.execute(statement)
            except sqlite3.OperationalError as exc:
                if "duplicate column name" not in str(exc):
                    raise
        for statement in POST_MIGRATION_INDEXES:
            db.execute(statement)
        row = db.execute("SELECT COUNT(*) AS total FROM storage_targets").fetchone()
        if row["total"] == 0:
            db.execute(
                """
                INSERT INTO storage_targets (name, kind, local_path)
                VALUES (?, ?, ?)
                """,
                ("Lokaler Container-Speicher", "local", default_recordings_path),
            )
        db.execute(
            """
            INSERT OR IGNORE INTO mqtt_config (id, enabled, host, port, topic_prefix, discovery_enabled, discovery_prefix)
            VALUES (1, 0, NULL, 1883, 'tbc', 1, 'homeassistant')
            """
        )
        db.execute(
            "INSERT OR IGNORE INTO ui_settings (id, active_theme_key) VALUES (1, 'standard')"
        )
        db.execute(
            """
            INSERT OR IGNORE INTO backup_schedule (id, enabled, interval_hours, retain_count)
            VALUES (1, 0, 24, 7)
            """
        )
    _encrypt_plaintext_secrets_in_place(database_path)


def _encrypt_plaintext_secrets_in_place(database_path: str) -> None:
    """One-time upgrade pass: encrypt any secrets still stored as plaintext.

    Safe to run on every startup - values already prefixed with the encrypted
    marker are left untouched by _encrypt_field/_decrypt_field's passthrough.
    """
    if _ENCRYPTION_KEY is None:
        return
    with connect(database_path) as db:
        # Overwrite the replaced plaintext in the file instead of only releasing its space.
        db.execute("PRAGMA secure_delete=ON")
        for table, id_column, fields in (
            ("cameras", "id", CAMERA_SECRET_FIELDS),
            ("camera_channels", "id", CHANNEL_SECRET_FIELDS),
            ("cloud_accounts", "id", ("secret",)),
            ("network_accounts", "id", ("secret",)),
            ("storage_targets", "id", ("s3_secret_access_key", "webdav_password")),
            ("mqtt_config", "id", ("password",)),
            ("notification_channels", "id", ("token", "smtp_password")),
        ):
            rows = db.execute(f"SELECT {id_column}, {', '.join(fields)} FROM {table}").fetchall()
            for row in rows:
                for field in fields:
                    value = row[field]
                    if value and not is_encrypted_secret(value):
                        db.execute(
                            f"UPDATE {table} SET {field} = ? WHERE {id_column} = ?",
                            (_encrypt_field(value), row[id_column]),
                        )
        for row in db.execute("SELECT id, config_json FROM cloud_accounts"):
            try:
                config = json.loads(row["config_json"] or "{}")
            except (TypeError, json.JSONDecodeError):
                continue
            if not isinstance(config, dict):
                continue
            secret = config.get("secret")
            if secret and not is_encrypted_secret(secret):
                config["secret"] = _encrypt_field(secret)
                db.execute(
                    "UPDATE cloud_accounts SET config_json = ? WHERE id = ?",
                    (json.dumps(config, ensure_ascii=False, separators=(",", ":")), row["id"]),
                )


def ensure_admin_user(database_path: str, username: str, password: str) -> None:
    with connect(database_path) as db:
        row = db.execute("SELECT COUNT(*) AS total FROM users").fetchone()
        if row["total"] == 0:
            db.execute(
                "INSERT INTO users (username, password_hash, role) VALUES (?, ?, 'admin')",
                (username, hash_password(password)),
            )


def authenticate_user(database_path: str, username: str, password: str) -> dict[str, Any] | None:
    with connect(database_path) as db:
        row = db.execute("SELECT * FROM users WHERE username = ?", (username,)).fetchone()
    if row is None or not verify_password(password, row["password_hash"]):
        return None
    return dict(row)


def set_user_totp(database_path: str, user_id: int, *, secret: str | None, enabled: bool) -> None:
    with connect(database_path) as db:
        db.execute(
            "UPDATE users SET totp_secret = ?, totp_enabled = ? WHERE id = ?",
            (secret, 1 if enabled else 0, user_id),
        )
        if not enabled:
            db.execute("DELETE FROM user_recovery_codes WHERE user_id = ?", (user_id,))


def replace_user_recovery_codes(database_path: str, user_id: int, code_hashes: list[str]) -> None:
    with connect(database_path) as db:
        db.execute("DELETE FROM user_recovery_codes WHERE user_id = ?", (user_id,))
        db.executemany(
            "INSERT INTO user_recovery_codes (user_id, code_hash) VALUES (?, ?)",
            [(user_id, code_hash) for code_hash in code_hashes],
        )


def consume_recovery_code(database_path: str, user_id: int, code_hash: str) -> bool:
    with connect(database_path) as db:
        cursor = db.execute(
            "UPDATE user_recovery_codes SET used = 1 WHERE user_id = ? AND code_hash = ? AND used = 0",
            (user_id, code_hash),
        )
        return cursor.rowcount > 0


def count_unused_recovery_codes(database_path: str, user_id: int) -> int:
    with connect(database_path) as db:
        row = db.execute(
            "SELECT COUNT(*) AS total FROM user_recovery_codes WHERE user_id = ? AND used = 0",
            (user_id,),
        ).fetchone()
    return int(row["total"])


def get_user(database_path: str, user_id: int) -> dict[str, Any] | None:
    with connect(database_path) as db:
        row = db.execute(
            "SELECT id, username, role, created_at, totp_secret, totp_enabled FROM users WHERE id = ?",
            (user_id,),
        ).fetchone()
    return dict(row) if row else None


def list_users(database_path: str) -> list[dict[str, Any]]:
    with connect(database_path) as db:
        rows = db.execute(
            """
            SELECT u.id, u.username, u.role, u.created_at, u.totp_enabled,
                   COUNT(a.camera_id) AS camera_count
              FROM users u
              LEFT JOIN user_camera_access a ON a.user_id = u.id
             GROUP BY u.id
             ORDER BY u.username COLLATE NOCASE
            """
        ).fetchall()
    return [dict(row) for row in rows]


def create_user(database_path: str, *, username: str, password: str, role: str) -> int:
    with connect(database_path) as db:
        cursor = db.execute(
            "INSERT INTO users (username, password_hash, role) VALUES (?, ?, ?)",
            (username, hash_password(password), _valid_role(role)),
        )
        return int(cursor.lastrowid)


def update_user(database_path: str, user_id: int, *, username: str, role: str, password: str | None = None) -> None:
    with connect(database_path) as db:
        if password:
            db.execute(
                "UPDATE users SET username = ?, role = ?, password_hash = ? WHERE id = ?",
                (username, _valid_role(role), hash_password(password), user_id),
            )
        else:
            db.execute(
                "UPDATE users SET username = ?, role = ? WHERE id = ?",
                (username, _valid_role(role), user_id),
            )


def delete_user(database_path: str, user_id: int) -> None:
    with connect(database_path) as db:
        db.execute("DELETE FROM users WHERE id = ?", (user_id,))


def set_user_camera_access(database_path: str, user_id: int, camera_ids: Iterable[int]) -> None:
    with connect(database_path) as db:
        db.execute("DELETE FROM user_camera_access WHERE user_id = ?", (user_id,))
        for camera_id in camera_ids:
            db.execute(
                "INSERT OR IGNORE INTO user_camera_access (user_id, camera_id) VALUES (?, ?)",
                (user_id, int(camera_id)),
            )


def list_user_camera_ids(database_path: str, user_id: int) -> list[int]:
    with connect(database_path) as db:
        rows = db.execute(
            "SELECT camera_id FROM user_camera_access WHERE user_id = ? ORDER BY camera_id",
            (user_id,),
        ).fetchall()
    return [int(row["camera_id"]) for row in rows]


def user_can_access_camera(database_path: str, user_id: int, role: str, camera_id: int) -> bool:
    if role == "admin":
        return True
    with connect(database_path) as db:
        row = db.execute(
            """
            SELECT 1
              FROM user_camera_access
             WHERE user_id = ? AND camera_id = ?
            """,
            (user_id, camera_id),
        ).fetchone()
    return row is not None


def list_cameras(database_path: str) -> list[dict[str, Any]]:
    with connect(database_path) as db:
        rows = db.execute(
            """
            SELECT c.*,
                   s.name AS storage_name,
                   s.kind AS storage_kind,
                   COUNT(d.id) AS detection_count,
                   SUM(CASE WHEN d.supported = 1 THEN 1 ELSE 0 END) AS supported_count,
                   SUM(CASE WHEN d.active = 1 THEN 1 ELSE 0 END) AS active_count
            FROM cameras c
            LEFT JOIN storage_targets s ON s.id = c.recording_storage_id
            LEFT JOIN camera_detections d ON d.camera_id = c.id
            GROUP BY c.id
            ORDER BY c.name COLLATE NOCASE
            """
        ).fetchall()
    return [_decrypt_row(dict(row), CAMERA_SECRET_FIELDS) for row in rows]


def list_cameras_for_user(database_path: str, user_id: int, role: str) -> list[dict[str, Any]]:
    if role == "admin":
        return list_cameras(database_path)
    with connect(database_path) as db:
        rows = db.execute(
            """
            SELECT c.*,
                   s.name AS storage_name,
                   s.kind AS storage_kind,
                   COUNT(d.id) AS detection_count,
                   SUM(CASE WHEN d.supported = 1 THEN 1 ELSE 0 END) AS supported_count,
                   SUM(CASE WHEN d.active = 1 THEN 1 ELSE 0 END) AS active_count
              FROM cameras c
              JOIN user_camera_access a ON a.camera_id = c.id AND a.user_id = ?
              LEFT JOIN storage_targets s ON s.id = c.recording_storage_id
              LEFT JOIN camera_detections d ON d.camera_id = c.id
             GROUP BY c.id
             ORDER BY c.name COLLATE NOCASE
            """,
            (user_id,),
        ).fetchall()
    return [_decrypt_row(dict(row), CAMERA_SECRET_FIELDS) for row in rows]


def get_camera(database_path: str, camera_id: int) -> dict[str, Any] | None:
    with connect(database_path) as db:
        row = db.execute(
            """
            SELECT c.*, s.name AS storage_name, s.kind AS storage_kind
              FROM cameras c
              LEFT JOIN storage_targets s ON s.id = c.recording_storage_id
             WHERE c.id = ?
            """,
            (camera_id,),
        ).fetchone()
    return _decrypt_row(dict(row), CAMERA_SECRET_FIELDS) if row else None


def count_cameras_by_module(database_path: str, module_key: str) -> int:
    with connect(database_path) as db:
        row = db.execute(
            "SELECT COUNT(*) AS total FROM cameras WHERE module_key = ?",
            (module_key,),
        ).fetchone()
    return int(row["total"] if row else 0)


def list_camera_ids_by_module(database_path: str, module_key: str) -> list[int]:
    with connect(database_path) as db:
        rows = db.execute(
            "SELECT id FROM cameras WHERE module_key = ?",
            (module_key,),
        ).fetchall()
    return [int(row["id"]) for row in rows]


def create_cloud_account(
    database_path: str,
    *,
    module_key: str,
    label: str,
    host: str | None = None,
    port: int | None = None,
    verify_ssl: bool = False,
    identifier: str = "",
    secret: str = "",
    config: dict[str, Any] | None = None,
    sensitive_keys: Iterable[str] = (),
) -> int:
    account_config = dict(config or {})
    if not account_config:
        account_config = {
            "host": host or "",
            "port": port or 443,
            "verify_ssl": verify_ssl,
            "identifier": identifier,
            "secret": secret,
        }
    host = str(account_config.get("host") or host or "").strip() or None
    raw_port = account_config.get("port", port)
    port = int(raw_port) if raw_port not in (None, "") else None
    verify_ssl = bool(account_config.get("verify_ssl", verify_ssl))
    identifier = str(account_config.get("identifier") or identifier or "")
    secret = str(account_config.get("secret") or secret or "")
    stored_config = _encrypt_sensitive_config_values(account_config, sensitive_keys)
    with connect(database_path) as db:
        cursor = db.execute(
            """
            INSERT INTO cloud_accounts (
                module_key, label, host, port, verify_ssl, identifier, secret, config_json
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                module_key,
                label,
                host,
                port,
                1 if verify_ssl else 0,
                identifier,
                _encrypt_field(secret),
                json.dumps(stored_config, ensure_ascii=False, separators=(",", ":")),
            ),
        )
        return int(cursor.lastrowid)


def list_cloud_accounts(database_path: str) -> list[dict[str, Any]]:
    with connect(database_path) as db:
        rows = db.execute("SELECT * FROM cloud_accounts ORDER BY label COLLATE NOCASE").fetchall()
    return [_hydrate_cloud_account(row) for row in rows]


def get_cloud_account(database_path: str, account_id: int) -> dict[str, Any] | None:
    with connect(database_path) as db:
        row = db.execute("SELECT * FROM cloud_accounts WHERE id = ?", (account_id,)).fetchone()
    return _hydrate_cloud_account(row) if row else None


def update_cloud_account_configuration(
    database_path: str,
    account_id: int,
    *,
    label: str,
    config: dict[str, Any],
    sensitive_keys: Iterable[str] = (),
) -> None:
    host = str(config.get("host") or "").strip() or None
    raw_port = config.get("port")
    port = int(raw_port) if raw_port not in (None, "") else None
    verify_ssl = bool(config.get("verify_ssl", False))
    identifier = str(config.get("identifier") or "")
    secret = str(config.get("secret") or "")
    stored_config = _encrypt_sensitive_config_values(config, sensitive_keys)
    with connect(database_path) as db:
        db.execute(
            """
            UPDATE cloud_accounts
               SET label = ?, host = ?, port = ?, verify_ssl = ?,
                   identifier = ?, secret = ?, config_json = ?,
                   pending_verification_field = NULL,
                   pending_verification_message = NULL,
                   pending_verification_at = NULL,
                   updated_at = CURRENT_TIMESTAMP
             WHERE id = ?
            """,
            (
                label,
                host,
                port,
                1 if verify_ssl else 0,
                identifier,
                _encrypt_field(secret),
                json.dumps(stored_config, ensure_ascii=False, separators=(",", ":")),
                account_id,
            ),
        )


def set_cloud_account_pending_verification(
    database_path: str, account_id: int, *, field_key: str, message: str
) -> None:
    with connect(database_path) as db:
        db.execute(
            """
            UPDATE cloud_accounts
               SET pending_verification_field = ?,
                   pending_verification_message = ?,
                   pending_verification_at = CURRENT_TIMESTAMP,
                   updated_at = CURRENT_TIMESTAMP
             WHERE id = ?
            """,
            (field_key, message, account_id),
        )


def clear_cloud_account_pending_verification(database_path: str, account_id: int) -> None:
    with connect(database_path) as db:
        db.execute(
            """
            UPDATE cloud_accounts
               SET pending_verification_field = NULL,
                   pending_verification_message = NULL,
                   pending_verification_at = NULL,
                   updated_at = CURRENT_TIMESTAMP
             WHERE id = ?
            """,
            (account_id,),
        )


def clear_cloud_account_configuration_fields(
    database_path: str, account_id: int, field_keys: Iterable[str]
) -> None:
    account = get_cloud_account(database_path, account_id)
    if account is None:
        return
    config = dict(account.get("config") or {})
    for key in field_keys:
        if key in config:
            config[key] = ""
    update_cloud_account_configuration(
        database_path,
        account_id,
        label=str(account["label"]),
        config=config,
    )


def _hydrate_cloud_account(row: sqlite3.Row) -> dict[str, Any]:
    account = dict(row)
    account["secret"] = _decrypt_field(account.get("secret"))
    try:
        config = json.loads(account.get("config_json") or "{}")
    except (TypeError, json.JSONDecodeError):
        config = {}
    if not isinstance(config, dict) or not config:
        config = {
            "host": account.get("host") or "",
            "port": account.get("port") or 443,
            "verify_ssl": bool(account.get("verify_ssl")),
            "identifier": account.get("identifier") or "",
            "secret": account.get("secret") or "",
        }
    else:
        config = _decrypt_config_values(config)
    account["config"] = config
    account.update(config)
    return account


def update_cloud_account_test_result(
    database_path: str, account_id: int, *, status: str, message: str
) -> None:
    with connect(database_path) as db:
        db.execute(
            """
            UPDATE cloud_accounts
               SET last_test_status = ?,
                   last_test_message = ?,
                   last_test_at = CURRENT_TIMESTAMP,
                   updated_at = CURRENT_TIMESTAMP
             WHERE id = ?
            """,
            (status, message, account_id),
        )


def delete_cloud_account(database_path: str, account_id: int) -> None:
    with connect(database_path) as db:
        db.execute("DELETE FROM cloud_accounts WHERE id = ?", (account_id,))


def count_cloud_accounts_by_module(database_path: str, module_key: str) -> int:
    with connect(database_path) as db:
        row = db.execute(
            "SELECT COUNT(*) AS total FROM cloud_accounts WHERE module_key = ?",
            (module_key,),
        ).fetchone()
    return int(row["total"] if row else 0)


def create_network_account(
    database_path: str,
    *,
    module_key: str,
    label: str,
    config: dict[str, Any],
    sensitive_keys: Iterable[str] = (),
) -> int:
    host = str(config.get("host") or "").strip() or None
    raw_port = config.get("port")
    port = int(raw_port) if raw_port not in (None, "") else None
    verify_ssl = bool(config.get("verify_ssl", False))
    identifier = str(config.get("identifier") or "")
    secret = str(config.get("secret") or "")
    stored_config = _encrypt_sensitive_config_values(config, sensitive_keys)
    with connect(database_path) as db:
        cursor = db.execute(
            """
            INSERT INTO network_accounts (
                module_key, label, host, port, verify_ssl, identifier, secret, config_json
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                module_key,
                label,
                host,
                port,
                1 if verify_ssl else 0,
                identifier,
                _encrypt_field(secret),
                json.dumps(stored_config, ensure_ascii=False, separators=(",", ":")),
            ),
        )
        return int(cursor.lastrowid)


def list_network_accounts(database_path: str) -> list[dict[str, Any]]:
    with connect(database_path) as db:
        rows = db.execute("SELECT * FROM network_accounts ORDER BY label COLLATE NOCASE").fetchall()
    return [_hydrate_network_account(row) for row in rows]


def get_network_account(database_path: str, account_id: int) -> dict[str, Any] | None:
    with connect(database_path) as db:
        row = db.execute("SELECT * FROM network_accounts WHERE id = ?", (account_id,)).fetchone()
    return _hydrate_network_account(row) if row else None


def update_network_account_configuration(
    database_path: str,
    account_id: int,
    *,
    label: str,
    config: dict[str, Any],
    sensitive_keys: Iterable[str] = (),
) -> None:
    host = str(config.get("host") or "").strip() or None
    raw_port = config.get("port")
    port = int(raw_port) if raw_port not in (None, "") else None
    verify_ssl = bool(config.get("verify_ssl", False))
    identifier = str(config.get("identifier") or "")
    secret = str(config.get("secret") or "")
    stored_config = _encrypt_sensitive_config_values(config, sensitive_keys)
    with connect(database_path) as db:
        db.execute(
            """
            UPDATE network_accounts
               SET label = ?, host = ?, port = ?, verify_ssl = ?,
                   identifier = ?, secret = ?, config_json = ?,
                   updated_at = CURRENT_TIMESTAMP
             WHERE id = ?
            """,
            (
                label,
                host,
                port,
                1 if verify_ssl else 0,
                identifier,
                _encrypt_field(secret),
                json.dumps(stored_config, ensure_ascii=False, separators=(",", ":")),
                account_id,
            ),
        )


def _hydrate_network_account(row: sqlite3.Row) -> dict[str, Any]:
    account = dict(row)
    account["secret"] = _decrypt_field(account.get("secret"))
    try:
        config = json.loads(account.get("config_json") or "{}")
    except (TypeError, json.JSONDecodeError):
        config = {}
    if not isinstance(config, dict) or not config:
        config = {
            "host": account.get("host") or "",
            "port": account.get("port") or 443,
            "verify_ssl": bool(account.get("verify_ssl")),
            "identifier": account.get("identifier") or "",
            "secret": account.get("secret") or "",
        }
    else:
        config = _decrypt_config_values(config)
    account["config"] = config
    account.update(config)
    return account


def update_network_account_test_result(
    database_path: str, account_id: int, *, status: str, message: str
) -> None:
    with connect(database_path) as db:
        db.execute(
            """
            UPDATE network_accounts
               SET last_test_status = ?,
                   last_test_message = ?,
                   last_test_at = CURRENT_TIMESTAMP,
                   updated_at = CURRENT_TIMESTAMP
             WHERE id = ?
            """,
            (status, message, account_id),
        )


def delete_network_account(database_path: str, account_id: int) -> None:
    with connect(database_path) as db:
        db.execute(
            "UPDATE cameras SET network_account_id = NULL, network_device_mac = NULL WHERE network_account_id = ?",
            (account_id,),
        )
        db.execute("DELETE FROM network_accounts WHERE id = ?", (account_id,))


def count_network_accounts_by_module(database_path: str, module_key: str) -> int:
    with connect(database_path) as db:
        row = db.execute(
            "SELECT COUNT(*) AS total FROM network_accounts WHERE module_key = ?",
            (module_key,),
        ).fetchone()
    return int(row["total"] if row else 0)


def set_camera_network_mapping(
    database_path: str, camera_id: int, *, network_account_id: int, mac: str
) -> None:
    with connect(database_path) as db:
        db.execute(
            """
            UPDATE cameras
               SET network_account_id = ?, network_device_mac = ?, updated_at = CURRENT_TIMESTAMP
             WHERE id = ?
            """,
            (network_account_id, mac.strip().lower(), camera_id),
        )


def clear_camera_network_mapping(database_path: str, camera_id: int) -> None:
    with connect(database_path) as db:
        db.execute(
            """
            UPDATE cameras
               SET network_account_id = NULL, network_device_mac = NULL, updated_at = CURRENT_TIMESTAMP
             WHERE id = ?
            """,
            (camera_id,),
        )


def upsert_network_device_status(
    database_path: str,
    camera_id: int,
    *,
    online: bool | None,
    connection_type: str | None,
    uplink_name: str | None,
    signal_dbm: int | None,
) -> None:
    """Record a camera's current network-connectivity snapshot.

    Mirrors upsert_health_status()/health_events: network_device_status holds
    only the latest snapshot per camera (so "where was it last seen" survives
    a probe that returns nothing, e.g. the device went offline and dropped
    out of the controller's client list); a network_device_events row is
    appended only when online state or the uplink device changes, so the log
    doesn't grow every poll cycle (default 60s) for an unchanged camera.
    """
    with connect(database_path) as db:
        previous = db.execute(
            "SELECT online, uplink_name FROM network_device_status WHERE camera_id = ?",
            (camera_id,),
        ).fetchone()
        db.execute(
            """
            INSERT INTO network_device_status (
                camera_id, online, connection_type, uplink_name, signal_dbm, checked_at
            )
            VALUES (?, ?, ?, ?, ?, CURRENT_TIMESTAMP)
            ON CONFLICT(camera_id) DO UPDATE SET
                online = excluded.online,
                connection_type = excluded.connection_type,
                uplink_name = excluded.uplink_name,
                signal_dbm = excluded.signal_dbm,
                checked_at = CURRENT_TIMESTAMP
            """,
            (camera_id, online, connection_type, uplink_name, signal_dbm),
        )
        changed = previous is None or bool(previous["online"]) != bool(online) or previous["uplink_name"] != uplink_name
        if changed:
            db.execute(
                """
                INSERT INTO network_device_events (
                    camera_id, previous_online, online, connection_type, uplink_name, signal_dbm
                )
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                (
                    camera_id,
                    previous["online"] if previous else None,
                    online,
                    connection_type,
                    uplink_name,
                    signal_dbm,
                ),
            )


def get_network_device_status(database_path: str, camera_id: int) -> dict[str, Any] | None:
    with connect(database_path) as db:
        row = db.execute(
            "SELECT * FROM network_device_status WHERE camera_id = ?", (camera_id,)
        ).fetchone()
    return dict(row) if row else None


def list_network_device_events(database_path: str, camera_id: int, limit: int = 50) -> list[dict[str, Any]]:
    with connect(database_path) as db:
        rows = db.execute(
            """
            SELECT * FROM network_device_events
             WHERE camera_id = ?
             ORDER BY id DESC
             LIMIT ?
            """,
            (camera_id, limit),
        ).fetchall()
    return [dict(row) for row in rows]


def create_plugin_source(
    database_path: str,
    *,
    plugin_kind: str,
    label: str,
    repo_url: str,
    ref: str,
    subdirectory: str,
) -> int:
    with connect(database_path) as db:
        cursor = db.execute(
            """
            INSERT INTO plugin_sources (plugin_kind, label, repo_url, ref, subdirectory)
            VALUES (?, ?, ?, ?, ?)
            """,
            (plugin_kind, label, repo_url, ref or "main", subdirectory or ""),
        )
        return int(cursor.lastrowid)


def list_plugin_sources(database_path: str) -> list[dict[str, Any]]:
    with connect(database_path) as db:
        rows = db.execute("SELECT * FROM plugin_sources ORDER BY label COLLATE NOCASE").fetchall()
    return [dict(row) for row in rows]


def get_plugin_source(database_path: str, source_id: int) -> dict[str, Any] | None:
    with connect(database_path) as db:
        row = db.execute("SELECT * FROM plugin_sources WHERE id = ?", (source_id,)).fetchone()
    return dict(row) if row else None


def update_plugin_source_sync_result(
    database_path: str,
    source_id: int,
    *,
    status: str,
    message: str,
    installed_key: str | None = None,
    installed_ref_sha: str | None = None,
) -> None:
    with connect(database_path) as db:
        db.execute(
            """
            UPDATE plugin_sources
               SET last_sync_status = ?,
                   last_sync_message = ?,
                   last_sync_at = CURRENT_TIMESTAMP,
                   installed_key = COALESCE(?, installed_key),
                   installed_ref_sha = COALESCE(?, installed_ref_sha),
                   update_available = CASE WHEN ? = 'ok' THEN 0 ELSE update_available END,
                   updated_at = CURRENT_TIMESTAMP
             WHERE id = ?
            """,
            (status, message, installed_key, installed_ref_sha, status, source_id),
        )


def update_plugin_source_check_result(
    database_path: str,
    source_id: int,
    *,
    latest_ref_sha: str | None,
    update_available: bool,
) -> None:
    with connect(database_path) as db:
        db.execute(
            """
            UPDATE plugin_sources
               SET latest_ref_sha = ?,
                   update_available = ?,
                   last_checked_at = CURRENT_TIMESTAMP,
                   updated_at = CURRENT_TIMESTAMP
             WHERE id = ?
            """,
            (latest_ref_sha, 1 if update_available else 0, source_id),
        )


def count_plugin_sources_with_update(database_path: str) -> int:
    with connect(database_path) as db:
        row = db.execute(
            "SELECT COUNT(*) AS total FROM plugin_sources WHERE update_available = 1"
        ).fetchone()
    return int(row["total"] if row else 0)


def delete_plugin_source(database_path: str, source_id: int) -> None:
    with connect(database_path) as db:
        db.execute("DELETE FROM plugin_sources WHERE id = ?", (source_id,))


def get_storage_target(database_path: str, storage_id: int) -> dict[str, Any] | None:
    with connect(database_path) as db:
        row = db.execute("SELECT * FROM storage_targets WHERE id = ?", (storage_id,)).fetchone()
    return _decrypt_row(dict(row), ("s3_secret_access_key", "webdav_password")) if row else None


def list_storage_targets(database_path: str) -> list[dict[str, Any]]:
    with connect(database_path) as db:
        rows = db.execute(
            "SELECT * FROM storage_targets ORDER BY name COLLATE NOCASE"
        ).fetchall()
    return [_decrypt_row(dict(row), ("s3_secret_access_key", "webdav_password")) for row in rows]


def get_backup_schedule(database_path: str) -> dict[str, Any]:
    """Return the singleton automated-backup configuration with safe defaults."""
    with connect(database_path) as db:
        db.execute(
            """
            INSERT OR IGNORE INTO backup_schedule (id, enabled, interval_hours, retain_count)
            VALUES (1, 0, 24, 7)
            """
        )
        row = db.execute("SELECT * FROM backup_schedule WHERE id = 1").fetchone()
    assert row is not None
    schedule = dict(row)
    schedule["enabled"] = bool(schedule["enabled"])
    return schedule


def update_backup_schedule(
    database_path: str,
    *,
    enabled: bool,
    interval_hours: int,
    retain_count: int,
    storage_id: int | None,
) -> None:
    if interval_hours not in {6, 12, 24, 168}:
        raise ValueError("Unsupported backup interval")
    if not 1 <= retain_count <= 365:
        raise ValueError("Backup retention must be between 1 and 365")
    with connect(database_path) as db:
        db.execute(
            """
            INSERT INTO backup_schedule (id, enabled, interval_hours, retain_count, storage_id)
            VALUES (1, ?, ?, ?, ?)
            ON CONFLICT(id) DO UPDATE SET
                enabled = excluded.enabled,
                interval_hours = excluded.interval_hours,
                retain_count = excluded.retain_count,
                storage_id = excluded.storage_id,
                updated_at = CURRENT_TIMESTAMP
            """,
            (1 if enabled else 0, interval_hours, retain_count, storage_id),
        )


def record_backup_schedule_run(
    database_path: str,
    *,
    status: str,
    message: str | None = None,
) -> None:
    if status not in {"success", "error"}:
        raise ValueError("Unsupported backup schedule status")
    with connect(database_path) as db:
        db.execute(
            """
            UPDATE backup_schedule
               SET last_run_at = CURRENT_TIMESTAMP,
                   last_status = ?,
                   last_message = ?,
                   updated_at = CURRENT_TIMESTAMP
             WHERE id = 1
            """,
            (status, (message or None)[:1000]),
        )


def create_storage_target(
    database_path: str,
    *,
    name: str,
    kind: str,
    local_path: str | None = None,
    s3_endpoint_url: str | None = None,
    s3_region: str | None = None,
    s3_bucket: str | None = None,
    s3_prefix: str | None = None,
    s3_access_key_id: str | None = None,
    s3_secret_access_key: str | None = None,
    webdav_url: str | None = None,
    webdav_username: str | None = None,
    webdav_password: str | None = None,
) -> int:
    with connect(database_path) as db:
        cursor = db.execute(
            """
            INSERT INTO storage_targets (
                name, kind, local_path, s3_endpoint_url, s3_region, s3_bucket,
                s3_prefix, s3_access_key_id, s3_secret_access_key,
                webdav_url, webdav_username, webdav_password
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                name,
                kind,
                local_path,
                s3_endpoint_url,
                s3_region,
                s3_bucket,
                s3_prefix,
                s3_access_key_id,
                _encrypt_field(s3_secret_access_key),
                webdav_url,
                webdav_username,
                _encrypt_field(webdav_password),
            ),
        )
        return int(cursor.lastrowid)


def update_storage_target(
    database_path: str,
    storage_id: int,
    *,
    name: str,
    kind: str,
    local_path: str | None = None,
    s3_endpoint_url: str | None = None,
    s3_region: str | None = None,
    s3_bucket: str | None = None,
    s3_prefix: str | None = None,
    s3_access_key_id: str | None = None,
    s3_secret_access_key: str | None = None,
    webdav_url: str | None = None,
    webdav_username: str | None = None,
    webdav_password: str | None = None,
    retention_days: int | None = None,
    retention_max_gb: float | None = None,
) -> None:
    with connect(database_path) as db:
        db.execute(
            """
            UPDATE storage_targets
               SET name = ?,
                   kind = ?,
                   local_path = ?,
                   s3_endpoint_url = ?,
                   s3_region = ?,
                   s3_bucket = ?,
                   s3_prefix = ?,
                   s3_access_key_id = ?,
                   s3_secret_access_key = ?,
                   webdav_url = ?,
                   webdav_username = ?,
                   webdav_password = ?,
                   retention_days = ?,
                   retention_max_gb = ?,
                   updated_at = CURRENT_TIMESTAMP
             WHERE id = ?
            """,
            (
                name,
                kind,
                local_path,
                s3_endpoint_url,
                s3_region,
                s3_bucket,
                s3_prefix,
                s3_access_key_id,
                _encrypt_field(s3_secret_access_key),
                webdav_url,
                webdav_username,
                _encrypt_field(webdav_password),
                retention_days,
                retention_max_gb,
                storage_id,
            ),
        )


def delete_storage_target(database_path: str, storage_id: int) -> None:
    with connect(database_path) as db:
        db.execute(
            "UPDATE cameras SET recording_storage_id = NULL WHERE recording_storage_id = ?",
            (storage_id,),
        )
        db.execute("UPDATE backup_schedule SET storage_id = NULL WHERE storage_id = ?", (storage_id,))
        db.execute("DELETE FROM storage_targets WHERE id = ?", (storage_id,))


def create_camera(
    database_path: str,
    *,
    name: str,
    host: str,
    onvif_port: int,
    http_port: int,
    username: str,
    password: str,
    module_key: str = "standard_onvif",
    rtsp_port: int = 554,
    manual_stream_uri: str | None = None,
) -> int:
    with connect(database_path) as db:
        cursor = db.execute(
            """
            INSERT INTO cameras (
                module_key, name, host, onvif_port, http_port, rtsp_port,
                username, password, manual_stream_uri
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                module_key, name, host, onvif_port, http_port, rtsp_port,
                username, _encrypt_field(password), _encrypt_field(manual_stream_uri),
            ),
        )
        return int(cursor.lastrowid)


def delete_camera(database_path: str, camera_id: int) -> None:
    with connect(database_path) as db:
        db.execute("DELETE FROM cameras WHERE id = ?", (camera_id,))


def update_camera_connection(
    database_path: str,
    camera_id: int,
    *,
    name: str,
    host: str,
    onvif_port: int,
    http_port: int,
    username: str,
    password: str | None = None,
    rtsp_port: int | None = None,
    manual_stream_uri: str | None = None,
    clear_manual_stream_uri: bool = False,
    manual_substream_uri: str | None = None,
    clear_manual_substream_uri: bool = False,
) -> None:
    with connect(database_path) as db:
        db.execute(
            """
            UPDATE cameras
               SET name = ?,
                   host = ?,
                   onvif_port = ?,
                   http_port = ?,
                   rtsp_port = COALESCE(?, rtsp_port),
                   username = ?,
                   password = COALESCE(?, password),
                   manual_stream_uri = CASE
                       WHEN ? = 1 THEN NULL
                       WHEN ? IS NOT NULL THEN ?
                       ELSE manual_stream_uri
                   END,
                   manual_substream_uri = CASE
                       WHEN ? = 1 THEN NULL
                       ELSE COALESCE(?, manual_substream_uri)
                   END,
                   manufacturer = NULL,
                   model = NULL,
                   firmware = NULL,
                   serial = NULL,
                   stream_uri = NULL,
                   substream_uri = NULL,
                   last_probe_status = NULL,
                   last_probe_message = NULL,
                   updated_at = CURRENT_TIMESTAMP
             WHERE id = ?
            """,
            (
                name, host, onvif_port, http_port, rtsp_port, username, _encrypt_field(password),
                1 if clear_manual_stream_uri else 0,
                manual_stream_uri,
                _encrypt_field(manual_stream_uri),
                1 if clear_manual_substream_uri else 0,
                _encrypt_field(manual_substream_uri),
                camera_id,
            ),
        )


def upsert_camera_channels(database_path: str, camera_id: int, channels: Iterable[dict[str, Any]]) -> None:
    with connect(database_path) as db:
        for channel in channels:
            channel_index = int(channel["channel_index"])
            name = str(channel.get("name") or f"Channel {channel_index + 1}")
            stream_uri = _encrypt_field(channel.get("stream_uri"))
            substream_uri = _encrypt_field(channel.get("substream_uri"))
            db.execute(
                """
                INSERT INTO camera_channels (camera_id, channel_index, name, stream_uri, substream_uri, last_seen_at)
                VALUES (?, ?, ?, ?, ?, CURRENT_TIMESTAMP)
                ON CONFLICT(camera_id, channel_index) DO UPDATE SET
                    name = COALESCE(camera_channels.name, excluded.name),
                    stream_uri = COALESCE(excluded.stream_uri, camera_channels.stream_uri),
                    substream_uri = CASE
                        WHEN excluded.stream_uri IS NULL THEN camera_channels.substream_uri
                        ELSE excluded.substream_uri
                    END,
                    last_seen_at = CURRENT_TIMESTAMP,
                    updated_at = CURRENT_TIMESTAMP
                """,
                (camera_id, channel_index, name, stream_uri, substream_uri),
            )


def list_camera_channels(database_path: str, camera_id: int) -> list[dict[str, Any]]:
    with connect(database_path) as db:
        rows = db.execute(
            """
            SELECT *
              FROM camera_channels
             WHERE camera_id = ?
             ORDER BY channel_index
            """,
            (camera_id,),
        ).fetchall()
    return [_decrypt_row(dict(row), CHANNEL_SECRET_FIELDS) for row in rows]


def list_camera_channels_for_cameras(
    database_path: str, camera_ids: list[int]
) -> dict[int, list[dict[str, Any]]]:
    """Channels for several cameras in one query - used by the live wall, which
    otherwise re-queries per camera on every ~3s status poll (see live.js).
    """
    if not camera_ids:
        return {}
    with connect(database_path) as db:
        placeholders = ",".join("?" for _ in camera_ids)
        rows = db.execute(
            f"""
            SELECT *
              FROM camera_channels
             WHERE camera_id IN ({placeholders})
             ORDER BY camera_id, channel_index
            """,
            camera_ids,
        ).fetchall()
    channels_by_camera: dict[int, list[dict[str, Any]]] = {camera_id: [] for camera_id in camera_ids}
    for row in rows:
        channels_by_camera[row["camera_id"]].append(_decrypt_row(dict(row), CHANNEL_SECRET_FIELDS))
    return channels_by_camera


def get_camera_channel(database_path: str, channel_id: int) -> dict[str, Any] | None:
    with connect(database_path) as db:
        row = db.execute(
            """
            SELECT ch.*, c.name AS camera_name, c.stream_uri AS camera_stream_uri
              FROM camera_channels ch
              JOIN cameras c ON c.id = ch.camera_id
             WHERE ch.id = ?
            """,
            (channel_id,),
        ).fetchone()
    return _decrypt_row(dict(row), (*CHANNEL_SECRET_FIELDS, "camera_stream_uri")) if row else None


def update_camera_channel(database_path: str, channel_id: int, *, name: str, enabled: bool) -> None:
    with connect(database_path) as db:
        db.execute(
            """
            UPDATE camera_channels
               SET name = ?, enabled = ?, updated_at = CURRENT_TIMESTAMP
             WHERE id = ?
            """,
            (name, 1 if enabled else 0, channel_id),
        )


def update_camera_recording_settings(
    database_path: str,
    camera_id: int,
    *,
    recording_enabled: bool,
    recording_duration_seconds: int,
    recording_pre_seconds: int,
    recording_post_seconds: int,
    recording_cooldown_seconds: int,
    snapshot_enabled: bool,
    recording_storage_id: int | None,
    trigger_keys: Iterable[str],
) -> None:
    with connect(database_path) as db:
        db.execute(
            """
            UPDATE cameras
               SET recording_enabled = ?,
                   recording_duration_seconds = ?,
                   recording_pre_seconds = ?,
                   recording_post_seconds = ?,
                   recording_cooldown_seconds = ?,
                   snapshot_enabled = ?,
                   recording_storage_id = ?,
                   updated_at = CURRENT_TIMESTAMP
             WHERE id = ?
            """,
            (
                1 if recording_enabled else 0,
                recording_duration_seconds,
                recording_pre_seconds,
                recording_post_seconds,
                recording_cooldown_seconds,
                1 if snapshot_enabled else 0,
                recording_storage_id,
                camera_id,
            ),
        )
        db.execute("DELETE FROM camera_recording_triggers WHERE camera_id = ?", (camera_id,))
        for trigger_key in trigger_keys:
            db.execute(
                """
                INSERT INTO camera_recording_triggers (camera_id, detection_key, enabled)
                VALUES (?, ?, 1)
                """,
                (camera_id, trigger_key),
            )


def update_camera_continuous_settings(
    database_path: str,
    camera_id: int,
    *,
    continuous_recording_enabled: bool,
    continuous_segment_seconds: int,
    continuous_storage_id: int | None,
) -> None:
    with connect(database_path) as db:
        db.execute(
            """
            UPDATE cameras
               SET continuous_recording_enabled = ?,
                   continuous_segment_seconds = ?,
                   continuous_storage_id = ?,
                   updated_at = CURRENT_TIMESTAMP
             WHERE id = ?
            """,
            (
                1 if continuous_recording_enabled else 0,
                continuous_segment_seconds,
                continuous_storage_id,
                camera_id,
            ),
        )


def list_camera_recording_triggers(database_path: str, camera_id: int) -> list[str]:
    with connect(database_path) as db:
        rows = db.execute(
            """
            SELECT detection_key
              FROM camera_recording_triggers
             WHERE camera_id = ? AND enabled = 1
             ORDER BY detection_key
            """,
            (camera_id,),
        ).fetchall()
    return [str(row["detection_key"]) for row in rows]


def get_camera_detection_settings(database_path: str, camera_id: int) -> dict[str, Any] | None:
    with connect(database_path) as db:
        row = db.execute(
            "SELECT * FROM camera_detection_settings WHERE camera_id = ?",
            (camera_id,),
        ).fetchone()
    if row is None:
        return None
    settings = dict(row)
    settings["enabled"] = bool(settings["enabled"])
    return settings


def update_camera_detection_settings(
    database_path: str,
    camera_id: int,
    *,
    enabled: bool,
    backend: str,
    confidence_threshold: float,
    sample_fps: float,
) -> None:
    with connect(database_path) as db:
        db.execute(
            """
            INSERT INTO camera_detection_settings (camera_id, enabled, backend, confidence_threshold, sample_fps, updated_at)
            VALUES (?, ?, ?, ?, ?, CURRENT_TIMESTAMP)
            ON CONFLICT(camera_id) DO UPDATE SET
                enabled = excluded.enabled,
                backend = excluded.backend,
                confidence_threshold = excluded.confidence_threshold,
                sample_fps = excluded.sample_fps,
                updated_at = CURRENT_TIMESTAMP
            """,
            (camera_id, 1 if enabled else 0, backend, confidence_threshold, sample_fps),
        )


def get_camera_audio_detection_settings(database_path: str, camera_id: int) -> dict[str, Any] | None:
    with connect(database_path) as db:
        row = db.execute(
            "SELECT * FROM camera_audio_detection_settings WHERE camera_id = ?",
            (camera_id,),
        ).fetchone()
    if row is None:
        return None
    settings = dict(row)
    settings["enabled"] = bool(settings["enabled"])
    return settings


def update_camera_audio_detection_settings(
    database_path: str,
    camera_id: int,
    *,
    enabled: bool,
    confidence_threshold: float,
) -> None:
    with connect(database_path) as db:
        db.execute(
            """
            INSERT INTO camera_audio_detection_settings (camera_id, enabled, confidence_threshold, updated_at)
            VALUES (?, ?, ?, CURRENT_TIMESTAMP)
            ON CONFLICT(camera_id) DO UPDATE SET
                enabled = excluded.enabled,
                confidence_threshold = excluded.confidence_threshold,
                updated_at = CURRENT_TIMESTAMP
            """,
            (camera_id, 1 if enabled else 0, confidence_threshold),
        )


def list_enabled_camera_audio_detection_settings(database_path: str) -> list[dict[str, Any]]:
    with connect(database_path) as db:
        rows = db.execute(
            """
            SELECT c.id AS camera_id,
                   c.name AS camera_name,
                   s.confidence_threshold
              FROM camera_audio_detection_settings s
              JOIN cameras c ON c.id = s.camera_id
             WHERE s.enabled = 1
             ORDER BY c.name COLLATE NOCASE
            """
        ).fetchall()
    return [dict(row) for row in rows]


def list_enabled_camera_detection_settings(database_path: str) -> list[dict[str, Any]]:
    with connect(database_path) as db:
        rows = db.execute(
            """
            SELECT c.id AS camera_id,
                   c.name AS camera_name,
                   s.backend,
                   s.confidence_threshold,
                   s.sample_fps,
                   (SELECT COUNT(*) FROM camera_detection_zones z WHERE z.camera_id = c.id) AS zone_count
              FROM camera_detection_settings s
              JOIN cameras c ON c.id = s.camera_id
             WHERE s.enabled = 1
             ORDER BY c.name COLLATE NOCASE
            """
        ).fetchall()
    return [dict(row) for row in rows]


def list_camera_detection_zones(database_path: str, camera_id: int) -> list[dict[str, Any]]:
    with connect(database_path) as db:
        rows = db.execute(
            "SELECT * FROM camera_detection_zones WHERE camera_id = ? ORDER BY id",
            (camera_id,),
        ).fetchall()
    zones = [_detection_zone_row(row) for row in rows]
    for zone in zones:
        if zone["mode"] == "line":
            zone.update(_zone_crossing_counts_dict(database_path, zone["id"]))
    return zones


def get_camera_detection_zone(database_path: str, zone_id: int) -> dict[str, Any] | None:
    with connect(database_path) as db:
        row = db.execute("SELECT * FROM camera_detection_zones WHERE id = ?", (zone_id,)).fetchone()
    if row is None:
        return None
    zone = _detection_zone_row(row)
    if zone["mode"] == "line":
        zone.update(_zone_crossing_counts_dict(database_path, zone["id"]))
    return zone


def create_camera_detection_zone(
    database_path: str,
    camera_id: int,
    *,
    name: str,
    mode: str,
    classes: list[str] | None,
    points: list[tuple[float, float]],
    min_dwell_seconds: int = 10,
) -> int:
    with connect(database_path) as db:
        cursor = db.execute(
            """
            INSERT INTO camera_detection_zones (camera_id, name, mode, classes_json, points_json, min_dwell_seconds)
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            (
                camera_id,
                name,
                _valid_zone_mode(mode),
                json.dumps(list(classes)) if classes else None,
                json.dumps([list(point) for point in points]),
                max(1, min(3600, int(min_dwell_seconds))),
            ),
        )
        return int(cursor.lastrowid)


def delete_camera_detection_zone(database_path: str, camera_id: int, zone_id: int) -> None:
    with connect(database_path) as db:
        db.execute(
            "DELETE FROM camera_detection_zones WHERE id = ? AND camera_id = ?",
            (zone_id, camera_id),
        )


def _detection_zone_row(row: sqlite3.Row) -> dict[str, Any]:
    zone = dict(row)
    zone["classes"] = json.loads(zone["classes_json"]) if zone["classes_json"] else None
    zone["points"] = json.loads(zone["points_json"])
    return zone


def _valid_zone_mode(mode: str) -> str:
    if mode in {"exclude", "loiter", "line"}:
        return mode
    return "include"


def increment_zone_crossing_count(database_path: str, zone_id: int, direction: str) -> None:
    if direction not in ("in", "out"):
        return
    with connect(database_path) as db:
        db.execute(
            """
            INSERT INTO camera_zone_crossing_counts (zone_id, direction, count)
            VALUES (?, ?, 1)
            ON CONFLICT(zone_id, direction) DO UPDATE SET
                count = count + 1,
                updated_at = CURRENT_TIMESTAMP
            """,
            (zone_id, direction),
        )


def get_zone_crossing_counts(database_path: str, zone_id: int) -> dict[str, int]:
    with connect(database_path) as db:
        rows = db.execute(
            "SELECT direction, count FROM camera_zone_crossing_counts WHERE zone_id = ?",
            (zone_id,),
        ).fetchall()
    counts = {"in": 0, "out": 0}
    for row in rows:
        counts[row["direction"]] = int(row["count"])
    return counts


def _zone_crossing_counts_dict(database_path: str, zone_id: int) -> dict[str, int]:
    counts = get_zone_crossing_counts(database_path, zone_id)
    return {"crossing_in": counts["in"], "crossing_out": counts["out"]}


def reset_zone_crossing_counts(database_path: str, zone_id: int) -> None:
    with connect(database_path) as db:
        db.execute("DELETE FROM camera_zone_crossing_counts WHERE zone_id = ?", (zone_id,))


def increment_heatmap_cells(
    database_path: str, camera_id: int, day: str, cells: Iterable[tuple[str, int, int]]
) -> None:
    """Bump (detection_key, cell_x, cell_y) counters for one camera/day in one transaction.

    `cells` may repeat the same (detection_key, cell_x, cell_y) more than once (e.g. several
    detections of the same class landed in the same grid cell within one frame) - each
    occurrence increments the counter separately, same as if called individually.
    """
    with connect(database_path) as db:
        for detection_key, cell_x, cell_y in cells:
            db.execute(
                """
                INSERT INTO camera_detection_heatmap_cells
                    (camera_id, detection_key, day, cell_x, cell_y, count)
                VALUES (?, ?, ?, ?, ?, 1)
                ON CONFLICT(camera_id, detection_key, day, cell_x, cell_y) DO UPDATE SET
                    count = count + 1
                """,
                (camera_id, detection_key, day, cell_x, cell_y),
            )


def get_detection_heatmap(
    database_path: str,
    camera_id: int,
    *,
    since_day: str | None = None,
    detection_key: str | None = None,
) -> list[dict[str, Any]]:
    query = (
        "SELECT cell_x, cell_y, SUM(count) AS count FROM camera_detection_heatmap_cells "
        "WHERE camera_id = ?"
    )
    params: list[Any] = [camera_id]
    if since_day:
        query += " AND day >= ?"
        params.append(since_day)
    if detection_key:
        query += " AND detection_key = ?"
        params.append(detection_key)
    query += " GROUP BY cell_x, cell_y"
    with connect(database_path) as db:
        rows = db.execute(query, params).fetchall()
    return [{"cell_x": row["cell_x"], "cell_y": row["cell_y"], "count": row["count"]} for row in rows]


def prune_detection_heatmap(database_path: str, *, max_age_days: int = 90) -> None:
    with connect(database_path) as db:
        db.execute(
            "DELETE FROM camera_detection_heatmap_cells WHERE day < date('now', ?)",
            (f"-{max_age_days} days",),
        )


def mark_recording_started(database_path: str, camera_id: int) -> None:
    with connect(database_path) as db:
        db.execute(
            """
            UPDATE cameras
               SET recording_last_started_at = CURRENT_TIMESTAMP,
                   updated_at = CURRENT_TIMESTAMP
             WHERE id = ?
            """,
            (camera_id,),
        )


def list_recent_events(database_path: str, camera_id: int, limit: int = 20) -> list[dict[str, Any]]:
    with connect(database_path) as db:
        rows = db.execute(
            """
            SELECT *
              FROM camera_events
             WHERE camera_id = ?
             ORDER BY id DESC
             LIMIT ?
            """,
            (camera_id, limit),
        ).fetchall()
    return [dict(row) for row in rows]


def create_recording(
    database_path: str,
    *,
    camera_id: int,
    storage_id: int | None,
    detection_key: str,
    event_label: str,
    storage_kind: str,
    started_at: str,
    sub_label: str | None = None,
) -> int:
    with connect(database_path) as db:
        cursor = db.execute(
            """
            INSERT INTO recordings (
                camera_id, storage_id, detection_key, event_label, storage_kind, status, started_at, sub_label
            )
            VALUES (?, ?, ?, ?, ?, 'recording', ?, ?)
            """,
            (camera_id, storage_id, detection_key, event_label, storage_kind, started_at, sub_label),
        )
        return int(cursor.lastrowid)


def update_recording_sub_color(database_path: str, recording_id: int, sub_color: str) -> None:
    with connect(database_path) as db:
        db.execute("UPDATE recordings SET sub_color = ? WHERE id = ?", (sub_color, recording_id))


def update_recording_finished(
    database_path: str,
    recording_id: int,
    *,
    status: str,
    file_name: str | None = None,
    local_path: str | None = None,
    remote_key: str | None = None,
    snapshot_path: str | None = None,
    snapshot_remote_key: str | None = None,
    duration_seconds: int | None = None,
    size_bytes: int | None = None,
    message: str | None = None,
    ended_at: str | None = None,
) -> None:
    with connect(database_path) as db:
        db.execute(
            """
            UPDATE recordings
               SET status = ?,
                   file_name = COALESCE(?, file_name),
                   local_path = COALESCE(?, local_path),
                   remote_key = COALESCE(?, remote_key),
                   snapshot_path = COALESCE(?, snapshot_path),
                   snapshot_remote_key = COALESCE(?, snapshot_remote_key),
                   duration_seconds = COALESCE(?, duration_seconds),
                   size_bytes = COALESCE(?, size_bytes),
                   message = ?,
                   ended_at = COALESCE(?, ended_at),
                   updated_at = CURRENT_TIMESTAMP
             WHERE id = ?
            """,
            (
                status,
                file_name,
                local_path,
                remote_key,
                snapshot_path,
                snapshot_remote_key,
                duration_seconds,
                size_bytes,
                message,
                ended_at,
                recording_id,
            ),
        )


def create_continuous_recording(
    database_path: str,
    *,
    camera_id: int,
    storage_id: int,
    storage_kind: str,
    file_name: str,
    local_path: str | None,
    remote_key: str | None,
    duration_seconds: int,
    size_bytes: int,
    started_at: str,
    ended_at: str,
) -> int:
    with connect(database_path) as db:
        cursor = db.execute(
            """
            INSERT INTO recordings (
                camera_id, storage_id, detection_key, event_label, status, storage_kind,
                file_name, local_path, remote_key, duration_seconds, size_bytes,
                started_at, ended_at
            )
            VALUES (?, ?, 'continuous', 'Continuous', 'ready', ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                camera_id,
                storage_id,
                storage_kind,
                file_name,
                local_path,
                remote_key,
                duration_seconds,
                size_bytes,
                started_at,
                ended_at,
            ),
        )
        return int(cursor.lastrowid)


def list_continuous_file_names(database_path: str, camera_id: int, limit: int = 3000) -> list[str]:
    with connect(database_path) as db:
        rows = db.execute(
            """
            SELECT file_name
              FROM recordings
             WHERE camera_id = ? AND detection_key = 'continuous' AND file_name IS NOT NULL
             ORDER BY id DESC
             LIMIT ?
            """,
            (camera_id, limit),
        ).fetchall()
    return [str(row["file_name"]) for row in rows]


def list_recordings_for_range(
    database_path: str,
    *,
    camera_id: int,
    start_at: str,
    end_at: str,
) -> list[dict[str, Any]]:
    with connect(database_path) as db:
        rows = db.execute(
            """
            SELECT r.*, c.name AS camera_name
              FROM recordings r
              JOIN cameras c ON c.id = r.camera_id
             WHERE r.camera_id = ? AND r.status = 'ready'
               AND r.started_at >= ? AND r.started_at < ?
             ORDER BY r.started_at ASC, r.id ASC
            """,
            (camera_id, start_at, end_at),
        ).fetchall()
    return [dict(row) for row in rows]


def list_event_recordings_for_cameras_range(
    database_path: str,
    *,
    camera_ids: list[int],
    start_at: str,
    end_at: str,
) -> list[dict[str, Any]]:
    """Event recordings (excludes 24/7 continuous segments) across several cameras at
    once, for the cross-camera activity timeline - one query instead of one per camera.
    """
    if not camera_ids:
        return []
    with connect(database_path) as db:
        placeholders = ",".join("?" for _ in camera_ids)
        rows = db.execute(
            f"""
            SELECT r.*, c.name AS camera_name
              FROM recordings r
              JOIN cameras c ON c.id = r.camera_id
             WHERE r.camera_id IN ({placeholders}) AND r.status = 'ready' AND r.detection_key != 'continuous'
               AND r.started_at >= ? AND r.started_at < ?
             ORDER BY r.started_at ASC, r.id ASC
            """,
            (*camera_ids, start_at, end_at),
        ).fetchall()
    return [dict(row) for row in rows]


def list_recordings_for_cameras_range(
    database_path: str,
    *,
    camera_ids: list[int],
    start_at: str,
    end_at: str,
) -> list[dict[str, Any]]:
    """Continuous segments and event recordings across several cameras at once, for a
    synchronized multi-camera playback timeline - unlike list_event_recordings_for_cameras_range
    above, this does not exclude 24/7 continuous footage, since a synced timeline needs it as the
    backbone to scrub through. Kept as a separate function rather than adding a flag to the
    existing one so the Activity page's events-only contract stays untouched.
    """
    if not camera_ids:
        return []
    with connect(database_path) as db:
        placeholders = ",".join("?" for _ in camera_ids)
        rows = db.execute(
            f"""
            SELECT r.*, c.name AS camera_name
              FROM recordings r
              JOIN cameras c ON c.id = r.camera_id
             WHERE r.camera_id IN ({placeholders}) AND r.status = 'ready'
               AND r.started_at >= ? AND r.started_at < ?
             ORDER BY r.started_at ASC, r.id ASC
            """,
            (*camera_ids, start_at, end_at),
        ).fetchall()
    return [dict(row) for row in rows]


def get_recording(database_path: str, recording_id: int) -> dict[str, Any] | None:
    with connect(database_path) as db:
        row = db.execute(
            """
            SELECT r.*, c.name AS camera_name, s.kind AS target_kind,
                   s.s3_endpoint_url, s.s3_region, s.s3_bucket, s.s3_prefix,
                   s.s3_access_key_id, s.s3_secret_access_key,
                   s.webdav_url, s.webdav_username, s.webdav_password
              FROM recordings r
              JOIN cameras c ON c.id = r.camera_id
              LEFT JOIN storage_targets s ON s.id = r.storage_id
             WHERE r.id = ?
            """,
            (recording_id,),
        ).fetchone()
    return _decrypt_row(dict(row), ("s3_secret_access_key", "webdav_password")) if row else None


def _date_to_bound(date_to: str) -> tuple[str, str]:
    """A plain date means "including that day" - compared as text, "2026-01-05" would
    otherwise sort before every timestamp of January 5th and drop the whole day."""
    try:
        if len(date_to) == 10:
            return "<", (date.fromisoformat(date_to) + timedelta(days=1)).isoformat()
    except (ValueError, OverflowError):
        pass
    return "<=", date_to


def _recording_filters(
    *,
    camera_id: int | None,
    detection_key: str | None,
    date_from: str | None,
    date_to: str | None,
    search: str | None,
    user_id: int | None,
    role: str,
    sub_label: str | None = None,
    sub_color: str | None = None,
) -> tuple[str, str, list[Any]]:
    filters = []
    params: list[Any] = []
    if camera_id:
        filters.append("r.camera_id = ?")
        params.append(camera_id)
    if detection_key:
        filters.append("r.detection_key = ?")
        params.append(detection_key)
    else:
        filters.append("r.detection_key != 'continuous'")
    if date_from:
        filters.append("r.started_at >= ?")
        params.append(date_from)
    if date_to:
        operator, value = _date_to_bound(date_to)
        filters.append(f"r.started_at {operator} ?")
        params.append(value)
    if sub_label:
        filters.append("r.sub_label = ?")
        params.append(sub_label)
    if sub_color:
        filters.append("r.sub_color = ?")
        params.append(sub_color)
    if search:
        escaped = search.strip().replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
        needle = f"%{escaped}%"
        filters.append("(r.event_label LIKE ? ESCAPE '\\' OR r.message LIKE ? ESCAPE '\\' OR c.name LIKE ? ESCAPE '\\')")
        params.extend([needle, needle, needle])
    join_access = ""
    if role != "admin":
        join_access = "JOIN user_camera_access a ON a.camera_id = r.camera_id AND a.user_id = ?"
        params.insert(0, user_id)
    where = f"WHERE {' AND '.join(filters)}" if filters else ""
    return join_access, where, params


def list_recordings(
    database_path: str,
    *,
    camera_id: int | None = None,
    detection_key: str | None = None,
    date_from: str | None = None,
    date_to: str | None = None,
    search: str | None = None,
    user_id: int | None = None,
    role: str = "admin",
    sub_label: str | None = None,
    sub_color: str | None = None,
    limit: int = 60,
    offset: int = 0,
) -> list[dict[str, Any]]:
    join_access, where, params = _recording_filters(
        camera_id=camera_id,
        detection_key=detection_key,
        date_from=date_from,
        date_to=date_to,
        search=search,
        user_id=user_id,
        role=role,
        sub_label=sub_label,
        sub_color=sub_color,
    )
    sql = f"""
        SELECT r.*, c.name AS camera_name
          FROM recordings r
          JOIN cameras c ON c.id = r.camera_id
          {join_access}
          {where}
         ORDER BY r.started_at DESC, r.id DESC
         LIMIT ? OFFSET ?
    """
    params = [*params, limit, offset]
    with connect(database_path) as db:
        rows = db.execute(sql, params).fetchall()
    return [dict(row) for row in rows]


def count_recordings(
    database_path: str,
    *,
    camera_id: int | None = None,
    detection_key: str | None = None,
    date_from: str | None = None,
    date_to: str | None = None,
    search: str | None = None,
    user_id: int | None = None,
    role: str = "admin",
    sub_label: str | None = None,
    sub_color: str | None = None,
) -> int:
    join_access, where, params = _recording_filters(
        camera_id=camera_id,
        detection_key=detection_key,
        date_from=date_from,
        date_to=date_to,
        search=search,
        user_id=user_id,
        role=role,
        sub_label=sub_label,
        sub_color=sub_color,
    )
    sql = f"""
        SELECT COUNT(*) AS total
          FROM recordings r
          JOIN cameras c ON c.id = r.camera_id
          {join_access}
          {where}
    """
    with connect(database_path) as db:
        row = db.execute(sql, params).fetchone()
    return int(row["total"]) if row else 0


def delete_recording_metadata(database_path: str, recording_id: int) -> None:
    with connect(database_path) as db:
        db.execute("DELETE FROM recordings WHERE id = ?", (recording_id,))


def list_recording_event_keys(database_path: str) -> list[str]:
    with connect(database_path) as db:
        rows = db.execute(
            "SELECT DISTINCT detection_key FROM recordings ORDER BY detection_key"
        ).fetchall()
    return [str(row["detection_key"]) for row in rows]


def list_recording_sub_labels(database_path: str) -> list[str]:
    with connect(database_path) as db:
        rows = db.execute(
            "SELECT DISTINCT sub_label FROM recordings WHERE sub_label IS NOT NULL ORDER BY sub_label"
        ).fetchall()
    return [str(row["sub_label"]) for row in rows]


def list_recording_sub_colors(database_path: str) -> list[str]:
    with connect(database_path) as db:
        rows = db.execute(
            "SELECT DISTINCT sub_color FROM recordings WHERE sub_color IS NOT NULL ORDER BY sub_color"
        ).fetchall()
    return [str(row["sub_color"]) for row in rows]


def list_recording_sizes_by_camera_event(database_path: str) -> list[dict[str, Any]]:
    with connect(database_path) as db:
        rows = db.execute(
            """
            SELECT c.name AS camera_name, r.camera_id, r.detection_key,
                   r.storage_id,
                   COALESCE(s.name, r.storage_kind, 'Unknown storage') AS storage_name,
                   COUNT(*) AS clip_count,
                   COALESCE(SUM(r.size_bytes), 0) AS size_bytes
              FROM recordings r
              JOIN cameras c ON c.id = r.camera_id
              LEFT JOIN storage_targets s ON s.id = r.storage_id
             WHERE r.status = 'ready'
             GROUP BY r.camera_id, r.detection_key, r.storage_id
             ORDER BY size_bytes DESC
            """
        ).fetchall()
    return [dict(row) for row in rows]


def list_ready_recording_ids_by_camera_event(
    database_path: str,
    *,
    camera_id: int,
    detection_key: str,
    storage_id: int | None,
) -> list[int]:
    """Return the exact ready-clip group shown in the storage explorer."""
    storage_filter = "r.storage_id IS NULL" if storage_id is None else "r.storage_id = ?"
    params: tuple[Any, ...] = (camera_id, detection_key) if storage_id is None else (camera_id, detection_key, storage_id)
    with connect(database_path) as db:
        rows = db.execute(
            f"""
            SELECT r.id
              FROM recordings r
             WHERE r.status = 'ready'
               AND r.camera_id = ?
               AND r.detection_key = ?
               AND {storage_filter}
             ORDER BY r.id
            """,
            params,
        ).fetchall()
    return [int(row["id"]) for row in rows]


def list_ready_recordings_for_cleanup(database_path: str) -> list[dict[str, Any]]:
    """Only the columns retention rules are evaluated on - this walks the whole archive, so
    full rows are loaded separately (get_cleanup_recordings) for the few clips selected."""
    with connect(database_path) as db:
        rows = db.execute(
            """
            SELECT id, camera_id, detection_key, storage_id, size_bytes, started_at
              FROM recordings
             WHERE status = 'ready' AND locked = 0
             ORDER BY started_at ASC, id ASC
            """
        ).fetchall()
    return [dict(row) for row in rows]


def get_cleanup_recordings(database_path: str, recording_ids: Iterable[int]) -> dict[int, dict[str, Any]]:
    """Full rows by id; clips locked or removed since they were selected are left out."""
    ids = list(recording_ids)
    result: dict[int, dict[str, Any]] = {}
    with connect(database_path) as db:
        # Chunked to stay below SQLite's bound-parameter limit (999 on older builds).
        for start in range(0, len(ids), 500):
            chunk = ids[start : start + 500]
            placeholders = ",".join("?" for _ in chunk)
            rows = db.execute(
                f"""
                SELECT r.*, c.name AS camera_name
                  FROM recordings r
                  JOIN cameras c ON c.id = r.camera_id
                 WHERE r.id IN ({placeholders}) AND r.status = 'ready' AND r.locked = 0
                """,
                chunk,
            ).fetchall()
            result.update((int(row["id"]), dict(row)) for row in rows)
    return result


def sum_recording_bytes_by_storage(database_path: str) -> dict[int, int]:
    """Bytes of ready, unlocked clips per storage target."""
    with connect(database_path) as db:
        rows = db.execute(
            """
            SELECT storage_id, COALESCE(SUM(size_bytes), 0) AS total
              FROM recordings
             WHERE status = 'ready' AND locked = 0 AND storage_id IS NOT NULL
             GROUP BY storage_id
            """
        ).fetchall()
    return {int(row["storage_id"]): int(row["total"]) for row in rows}


def list_retention_rules(database_path: str) -> list[dict[str, Any]]:
    with connect(database_path) as db:
        rows = db.execute(
            """
            SELECT rr.*, c.name AS camera_name
              FROM retention_rules rr
              LEFT JOIN cameras c ON c.id = rr.camera_id
             ORDER BY rr.enabled DESC, rr.name COLLATE NOCASE
            """
        ).fetchall()
    return [dict(row) for row in rows]


def create_retention_rule(
    database_path: str,
    *,
    name: str,
    enabled: bool,
    camera_id: int | None,
    detection_key: str | None,
    max_age_days: int | None,
    max_size_gb: float | None,
) -> int:
    with connect(database_path) as db:
        cursor = db.execute(
            """
            INSERT INTO retention_rules (
                name, enabled, camera_id, detection_key, max_age_days, max_size_gb
            )
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            (name, 1 if enabled else 0, camera_id, detection_key, max_age_days, max_size_gb),
        )
        return int(cursor.lastrowid)


def update_retention_rule(
    database_path: str,
    rule_id: int,
    *,
    name: str,
    enabled: bool,
    camera_id: int | None,
    detection_key: str | None,
    max_age_days: int | None,
    max_size_gb: float | None,
) -> None:
    with connect(database_path) as db:
        db.execute(
            """
            UPDATE retention_rules
               SET name = ?,
                   enabled = ?,
                   camera_id = ?,
                   detection_key = ?,
                   max_age_days = ?,
                   max_size_gb = ?,
                   updated_at = CURRENT_TIMESTAMP
             WHERE id = ?
            """,
            (name, 1 if enabled else 0, camera_id, detection_key, max_age_days, max_size_gb, rule_id),
        )


def delete_retention_rule(database_path: str, rule_id: int) -> None:
    with connect(database_path) as db:
        db.execute("DELETE FROM retention_rules WHERE id = ?", (rule_id,))


def any_recording_triggers_configured(database_path: str) -> bool:
    with connect(database_path) as db:
        row = db.execute("SELECT COUNT(*) AS total FROM camera_recording_triggers").fetchone()
    return int(row["total"]) > 0


def get_onboarding_dismissed(database_path: str) -> bool:
    with connect(database_path) as db:
        row = db.execute("SELECT onboarding_dismissed FROM ui_settings WHERE id = 1").fetchone()
    return bool(row and row["onboarding_dismissed"])


def set_onboarding_dismissed(database_path: str, dismissed: bool) -> None:
    with connect(database_path) as db:
        db.execute("INSERT OR IGNORE INTO ui_settings (id, active_theme_key) VALUES (1, 'standard')")
        db.execute("UPDATE ui_settings SET onboarding_dismissed = ? WHERE id = 1", (1 if dismissed else 0,))


def get_camera_quota_rule(database_path: str, camera_id: int) -> dict[str, Any] | None:
    """The camera-wide retention rule the camera detail page's quota form manages:
    scoped to exactly this camera, no detection-key restriction. Event-scoped rules
    for the same camera stay untouched by the quota form."""
    with connect(database_path) as db:
        row = db.execute(
            """
            SELECT * FROM retention_rules
             WHERE camera_id = ? AND (detection_key IS NULL OR detection_key = '')
             ORDER BY id ASC LIMIT 1
            """,
            (camera_id,),
        ).fetchone()
    return dict(row) if row else None


def recording_totals_by_camera(database_path: str, *, since: str) -> dict[int, dict[str, int]]:
    """Per camera: event clips since `since`, and bytes used by all of its recordings."""
    with connect(database_path) as db:
        rows = db.execute(
            """
            SELECT camera_id,
                   SUM(detection_key != 'continuous' AND started_at >= ?) AS clips,
                   COALESCE(SUM(size_bytes), 0) AS size_bytes
              FROM recordings
             WHERE status = 'ready'
             GROUP BY camera_id
            """,
            (since,),
        ).fetchall()
    return {
        int(row["camera_id"]): {"clips": int(row["clips"] or 0), "size_bytes": int(row["size_bytes"])} for row in rows
    }


def recording_bytes_by_storage(database_path: str) -> dict[int, int]:
    """Bytes of all finished recordings per storage target, locked ones included."""
    with connect(database_path) as db:
        rows = db.execute(
            """
            SELECT storage_id, COALESCE(SUM(size_bytes), 0) AS total
              FROM recordings
             WHERE status = 'ready' AND storage_id IS NOT NULL
             GROUP BY storage_id
            """
        ).fetchall()
    return {int(row["storage_id"]): int(row["total"]) for row in rows}


def camera_recording_usage_bytes(database_path: str, camera_id: int) -> int:
    with connect(database_path) as db:
        row = db.execute(
            "SELECT COALESCE(SUM(size_bytes), 0) AS total FROM recordings WHERE camera_id = ? AND status = 'ready'",
            (camera_id,),
        ).fetchone()
    return int(row["total"] or 0)


def list_notification_channels(database_path: str) -> list[dict[str, Any]]:
    with connect(database_path) as db:
        rows = db.execute(
            "SELECT * FROM notification_channels ORDER BY enabled DESC, name COLLATE NOCASE"
        ).fetchall()
    return [_decrypt_row(dict(row), ("token", "smtp_password")) for row in rows]


def get_notification_channel(database_path: str, channel_id: int) -> dict[str, Any] | None:
    with connect(database_path) as db:
        row = db.execute("SELECT * FROM notification_channels WHERE id = ?", (channel_id,)).fetchone()
    return _decrypt_row(dict(row), ("token", "smtp_password")) if row else None


def notification_event_defaults() -> list[dict[str, Any]]:
    """Return a fresh set of selectable notification event presets."""
    return [
        {
            **event,
            "enabled": 1,
            "title_template": "{{ title }}",
            "message_template": "{{ message }}",
        }
        for event in NOTIFICATION_EVENT_DEFAULTS
    ]


def list_notification_event_templates(database_path: str, channel_id: int, event_filter: str | None = None) -> list[dict[str, Any]]:
    """Return every event preset, filling missing rows for legacy channels.

    Old channel configurations used ``event_filter`` only.  Keeping that value
    as the fallback means they retain their previous delivery behaviour until
    an administrator saves the redesigned form.
    """
    with connect(database_path) as db:
        rows = db.execute(
            "SELECT event_type, enabled, title_template, message_template FROM notification_event_templates WHERE channel_id = ?",
            (channel_id,),
        ).fetchall()
    configured = {str(row["event_type"]): dict(row) for row in rows}
    enabled_events = {item.strip() for item in (event_filter or "").split(",") if item.strip()}
    has_legacy_filter = bool(enabled_events)
    templates: list[dict[str, Any]] = []
    for event in notification_event_defaults():
        stored = configured.get(str(event["event_type"]))
        if stored:
            event.update(stored)
        elif has_legacy_filter:
            event["enabled"] = int(event["event_type"] in enabled_events)
        templates.append(event)
    return templates


def get_notification_event_template(database_path: str, channel: dict[str, Any], event_type: str) -> dict[str, Any] | None:
    for template in list_notification_event_templates(database_path, int(channel["id"]), channel.get("event_filter")):
        if template["event_type"] == event_type:
            return template
    return None


def create_notification_channel(database_path: str, **values: Any) -> int:
    with connect(database_path) as db:
        cursor = db.execute(
            """
            INSERT INTO notification_channels (
                name, kind, enabled, event_filter, url, token, chat_id, sender_id, email_to, email_from,
                smtp_host, smtp_port, smtp_username, smtp_password, ha_service, include_snapshot
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            _notification_values(values),
        )
        channel_id = int(cursor.lastrowid)
        _replace_notification_event_templates(db, channel_id, values.get("event_templates"))
        return channel_id


def update_notification_channel(database_path: str, channel_id: int, **values: Any) -> None:
    with connect(database_path) as db:
        db.execute(
            """
            UPDATE notification_channels
               SET name = ?,
                   kind = ?,
                   enabled = ?,
                   event_filter = ?,
                   url = ?,
                   token = ?,
                   chat_id = ?,
                   sender_id = ?,
                   email_to = ?,
                   email_from = ?,
                   smtp_host = ?,
                   smtp_port = ?,
                   smtp_username = ?,
                   smtp_password = ?,
                   ha_service = ?,
                   include_snapshot = ?,
                   updated_at = CURRENT_TIMESTAMP
             WHERE id = ?
            """,
            (*_notification_values(values), channel_id),
        )
        _replace_notification_event_templates(db, channel_id, values.get("event_templates"))


def delete_notification_channel(database_path: str, channel_id: int) -> None:
    with connect(database_path) as db:
        db.execute("DELETE FROM notification_channels WHERE id = ?", (channel_id,))


def _replace_notification_event_templates(db: sqlite3.Connection, channel_id: int, templates: Any) -> None:
    """Persist the complete event-preset selection for one channel."""
    if templates is None:
        return
    by_type = {
        str(template.get("event_type")): template
        for template in templates
        if isinstance(template, dict) and template.get("event_type")
    }
    db.execute("DELETE FROM notification_event_templates WHERE channel_id = ?", (channel_id,))
    for default in notification_event_defaults():
        event_type = str(default["event_type"])
        template = by_type.get(event_type, default)
        db.execute(
            """
            INSERT INTO notification_event_templates (channel_id, event_type, enabled, title_template, message_template)
            VALUES (?, ?, ?, ?, ?)
            """,
            (
                channel_id,
                event_type,
                1 if template.get("enabled") else 0,
                str(template.get("title_template") or "{{ title }}"),
                str(template.get("message_template") or "{{ message }}"),
            ),
        )


def upsert_health_status(
    database_path: str,
    *,
    component_type: str,
    component_id: str,
    status: str,
    message: str | None = None,
) -> None:
    with connect(database_path) as db:
        previous = db.execute(
            """
            SELECT status
              FROM health_status
             WHERE component_type = ? AND component_id = ?
            """,
            (component_type, component_id),
        ).fetchone()
        db.execute(
            """
            INSERT INTO health_status (component_type, component_id, status, message, checked_at)
            VALUES (?, ?, ?, ?, CURRENT_TIMESTAMP)
            ON CONFLICT(component_type, component_id) DO UPDATE SET
                status = excluded.status,
                message = excluded.message,
                checked_at = CURRENT_TIMESTAMP
            """,
            (component_type, component_id, status, message),
        )
        if previous is None or previous["status"] != status:
            db.execute(
                """
                INSERT INTO health_events (
                    component_type, component_id, previous_status, status, message
                )
                VALUES (?, ?, ?, ?, ?)
                """,
                (component_type, component_id, previous["status"] if previous else None, status, message),
            )


def list_health_status(database_path: str) -> list[dict[str, Any]]:
    with connect(database_path) as db:
        rows = db.execute(
            """
            SELECT *
              FROM health_status
             ORDER BY CASE status WHEN 'error' THEN 0 WHEN 'warning' THEN 1 ELSE 2 END,
                      component_type, component_id
            """
        ).fetchall()
    return [dict(row) for row in rows]


def list_health_events(database_path: str, limit: int = 100) -> list[dict[str, Any]]:
    with connect(database_path) as db:
        rows = db.execute(
            """
            SELECT *
              FROM health_events
             ORDER BY id DESC
             LIMIT ?
            """,
            (limit,),
        ).fetchall()
    return [dict(row) for row in rows]


def update_camera_probe(
    database_path: str,
    camera_id: int,
    *,
    status: str,
    message: str,
    manufacturer: str | None = None,
    model: str | None = None,
    firmware: str | None = None,
    serial: str | None = None,
    stream_uri: str | None = None,
    substream_uri: str | None = None,
    metrics: dict[str, int | float] | None = None,
) -> None:
    metrics = metrics or {}
    with connect(database_path) as db:
        db.execute(
            """
            UPDATE cameras
               SET manufacturer = COALESCE(?, manufacturer),
                   model = COALESCE(?, model),
                   firmware = COALESCE(?, firmware),
                   serial = COALESCE(?, serial),
                   stream_uri = COALESCE(?, stream_uri),
                   substream_uri = CASE WHEN ? IS NULL THEN substream_uri ELSE ? END,
                   performance_cpu = ?,
                   performance_codec_rate = ?,
                   performance_net_throughput = ?,
                   last_probe_at = CURRENT_TIMESTAMP,
                   last_probe_status = ?,
                   last_probe_message = ?,
                   updated_at = CURRENT_TIMESTAMP
             WHERE id = ?
            """,
            (
                manufacturer,
                model,
                firmware,
                serial,
                _encrypt_field(stream_uri),
                stream_uri,
                _encrypt_field(substream_uri),
                metrics.get("cpu_used"),
                metrics.get("codec_rate"),
                metrics.get("net_throughput"),
                status,
                message,
                camera_id,
            ),
        )


def insert_camera_health_sample(
    database_path: str,
    camera_id: int,
    *,
    status: str,
    cpu_percent: float | None,
    codec_rate: float | None,
    net_throughput: float | None,
) -> None:
    with connect(database_path) as db:
        db.execute(
            """
            INSERT INTO camera_health_samples (camera_id, status, cpu_percent, codec_rate, net_throughput)
            VALUES (?, ?, ?, ?, ?)
            """,
            (camera_id, status, cpu_percent, codec_rate, net_throughput),
        )


def list_camera_health_history(
    database_path: str, camera_id: int, *, since: str, bucket_seconds: int
) -> list[dict[str, Any]]:
    """Bucketed time-series for the health-history chart - aggregated in SQL rather than
    returning one row per sample, since a 30-day window at a 60s poll interval would
    otherwise be tens of thousands of raw rows for the client to plot.
    """
    with connect(database_path) as db:
        rows = db.execute(
            """
            SELECT
                MIN(checked_at) AS bucket_start,
                AVG(cpu_percent) AS avg_cpu_percent,
                AVG(codec_rate) AS avg_codec_rate,
                AVG(net_throughput) AS avg_net_throughput,
                SUM(CASE WHEN status != 'ok' THEN 1 ELSE 0 END) AS error_count,
                COUNT(*) AS sample_count
              FROM camera_health_samples
             WHERE camera_id = ? AND checked_at >= ?
             GROUP BY CAST(strftime('%s', checked_at) AS INTEGER) / ?
             ORDER BY bucket_start
            """,
            (camera_id, since, bucket_seconds),
        ).fetchall()
    return [dict(row) for row in rows]


def prune_camera_health_samples(database_path: str, *, max_age_days: int = 30) -> None:
    with connect(database_path) as db:
        db.execute(
            "DELETE FROM camera_health_samples WHERE checked_at < datetime('now', ?)",
            (f"-{max_age_days} days",),
        )


def replace_detections(database_path: str, camera_id: int, detections: Iterable[dict[str, Any]]) -> None:
    with connect(database_path) as db:
        for detection in detections:
            db.execute(
                """
                INSERT INTO camera_detections (
                    camera_id, detection_key, label, category, channel, supported, active,
                    source, last_seen, raw_value, updated_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, CURRENT_TIMESTAMP)
                ON CONFLICT(camera_id, detection_key) DO UPDATE SET
                    label = excluded.label,
                    category = excluded.category,
                    channel = excluded.channel,
                    supported = excluded.supported,
                    active = excluded.active,
                    source = excluded.source,
                    last_seen = COALESCE(excluded.last_seen, camera_detections.last_seen),
                    raw_value = excluded.raw_value,
                    updated_at = CURRENT_TIMESTAMP
                """,
                (
                    camera_id,
                    detection["key"],
                    detection["label"],
                    detection["category"],
                    detection.get("channel"),
                    1 if detection.get("supported") else 0,
                    1 if detection.get("active") else 0,
                    detection.get("source", "catalog"),
                    detection.get("last_seen"),
                    detection.get("raw_value"),
                ),
            )


def list_detections(database_path: str, camera_id: int) -> list[dict[str, Any]]:
    with connect(database_path) as db:
        rows = db.execute(
            """
            SELECT *
              FROM camera_detections
             WHERE camera_id = ?
             ORDER BY channel IS NULL, channel, category, label COLLATE NOCASE
            """,
            (camera_id,),
        ).fetchall()
    return [dict(row) for row in rows]


def list_active_local_detections(database_path: str, camera_ids: list[int]) -> list[dict[str, Any]]:
    if not camera_ids:
        return []
    placeholders = ",".join("?" for _ in camera_ids)
    with connect(database_path) as db:
        rows = db.execute(
            f"""
            SELECT camera_id, detection_key, label, raw_value
              FROM camera_detections
             WHERE camera_id IN ({placeholders})
               AND source = 'local_ai'
               AND active = 1
               AND raw_value IS NOT NULL
             ORDER BY camera_id, label COLLATE NOCASE
            """,
            camera_ids,
        ).fetchall()
    return [dict(row) for row in rows]


def record_event(
    database_path: str,
    camera_id: int,
    *,
    event_type: str,
    source: str,
    detection_key: str | None = None,
    payload: str | None = None,
) -> None:
    with connect(database_path) as db:
        db.execute(
            """
            INSERT INTO camera_events (camera_id, detection_key, event_type, source, payload)
            VALUES (?, ?, ?, ?, ?)
            """,
            (camera_id, detection_key, event_type, source, payload),
        )


def get_mqtt_config(database_path: str) -> dict[str, Any]:
    with connect(database_path) as db:
        row = db.execute("SELECT * FROM mqtt_config WHERE id = 1").fetchone()
        if row is None:
            db.execute(
                """
                INSERT INTO mqtt_config (id, enabled, host, port, topic_prefix, discovery_enabled, discovery_prefix)
                VALUES (1, 0, NULL, 1883, 'tbc', 1, 'homeassistant')
                """
            )
            row = db.execute("SELECT * FROM mqtt_config WHERE id = 1").fetchone()
    return _decrypt_row(dict(row), ("password",))


def update_mqtt_config(
    database_path: str,
    *,
    enabled: bool,
    host: str | None,
    port: int,
    username: str | None,
    password: str | None,
    topic_prefix: str,
    discovery_enabled: bool,
    discovery_prefix: str,
) -> None:
    with connect(database_path) as db:
        db.execute(
            """
            INSERT INTO mqtt_config (
                id, enabled, host, port, username, password, topic_prefix, discovery_enabled, discovery_prefix
            )
            VALUES (1, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(id) DO UPDATE SET
                enabled = excluded.enabled,
                host = excluded.host,
                port = excluded.port,
                username = excluded.username,
                password = excluded.password,
                topic_prefix = excluded.topic_prefix,
                discovery_enabled = excluded.discovery_enabled,
                discovery_prefix = excluded.discovery_prefix,
                updated_at = CURRENT_TIMESTAMP
            """,
            (
                1 if enabled else 0,
                host,
                port,
                username,
                _encrypt_field(password),
                topic_prefix,
                1 if discovery_enabled else 0,
                discovery_prefix,
            ),
        )


def get_api_config(database_path: str) -> dict[str, Any]:
    with connect(database_path) as db:
        row = db.execute("SELECT * FROM api_config WHERE id = 1").fetchone()
        if row is None:
            db.execute(
                "INSERT INTO api_config (id, enabled, require_api_key) VALUES (1, 0, 1)"
            )
            row = db.execute("SELECT * FROM api_config WHERE id = 1").fetchone()
    return dict(row)


def update_api_config(database_path: str, *, enabled: bool, require_api_key: bool) -> None:
    with connect(database_path) as db:
        db.execute(
            """
            INSERT INTO api_config (id, enabled, require_api_key)
            VALUES (1, ?, ?)
            ON CONFLICT(id) DO UPDATE SET
                enabled = excluded.enabled,
                require_api_key = excluded.require_api_key,
                updated_at = CURRENT_TIMESTAMP
            """,
            (1 if enabled else 0, 1 if require_api_key else 0),
        )


def create_api_token(
    database_path: str,
    *,
    name: str,
    key_hash: str,
    key_prefix: str,
    created_by_user_id: int | None,
    can_control: bool = False,
) -> int:
    with connect(database_path) as db:
        cursor = db.execute(
            """
            INSERT INTO api_tokens (name, token_hash, token_prefix, created_by_user_id, can_control)
            VALUES (?, ?, ?, ?, ?)
            """,
            (name, key_hash, key_prefix, created_by_user_id, 1 if can_control else 0),
        )
        return int(cursor.lastrowid)


def list_api_tokens(database_path: str) -> list[dict[str, Any]]:
    with connect(database_path) as db:
        rows = db.execute(
            "SELECT * FROM api_tokens ORDER BY revoked_at IS NOT NULL, created_at DESC"
        ).fetchall()
    return [dict(row) for row in rows]


def find_active_api_token_by_prefix(database_path: str, prefix: str) -> dict[str, Any] | None:
    with connect(database_path) as db:
        row = db.execute(
            "SELECT * FROM api_tokens WHERE token_prefix = ? AND revoked_at IS NULL",
            (prefix,),
        ).fetchone()
    return dict(row) if row else None


def touch_api_token_last_used(database_path: str, token_id: int) -> None:
    with connect(database_path) as db:
        db.execute(
            "UPDATE api_tokens SET last_used_at = CURRENT_TIMESTAMP WHERE id = ?",
            (token_id,),
        )


def revoke_api_token(database_path: str, token_id: int) -> None:
    with connect(database_path) as db:
        db.execute(
            "UPDATE api_tokens SET revoked_at = CURRENT_TIMESTAMP WHERE id = ? AND revoked_at IS NULL",
            (token_id,),
        )


def delete_api_token(database_path: str, token_id: int) -> None:
    with connect(database_path) as db:
        db.execute("DELETE FROM api_tokens WHERE id = ?", (token_id,))


def record_audit_event(
    database_path: str,
    *,
    user_id: int | None,
    username: str | None,
    action: str,
    target_type: str | None = None,
    target_id: str | None = None,
    detail: dict[str, Any] | None = None,
    ip_address: str | None = None,
) -> None:
    with connect(database_path) as db:
        db.execute(
            """
            INSERT INTO audit_log (user_id, username, action, target_type, target_id, detail_json, ip_address)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (
                user_id,
                username,
                action,
                target_type,
                str(target_id) if target_id is not None else None,
                json.dumps(detail, ensure_ascii=False, separators=(",", ":")) if detail else None,
                ip_address,
            ),
        )


def list_audit_events(
    database_path: str,
    *,
    limit: int = 200,
    offset: int = 0,
    action: str | None = None,
    username: str | None = None,
) -> dict[str, Any]:
    clauses: list[str] = []
    params: list[Any] = []
    if action:
        clauses.append("action = ?")
        params.append(action)
    if username:
        clauses.append("username = ?")
        params.append(username)
    where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    with connect(database_path) as db:
        rows = db.execute(
            f"""
            SELECT * FROM audit_log
            {where}
            ORDER BY id DESC
            LIMIT ? OFFSET ?
            """,
            (*params, limit, offset),
        ).fetchall()
        total = db.execute(f"SELECT COUNT(*) AS total FROM audit_log {where}", params).fetchone()["total"]
    events = []
    for row in rows:
        event = dict(row)
        try:
            event["detail"] = json.loads(event.get("detail_json") or "null")
        except (TypeError, json.JSONDecodeError):
            event["detail"] = None
        events.append(event)
    return {"events": events, "total": int(total)}


def list_distinct_audit_actions(database_path: str) -> list[str]:
    with connect(database_path) as db:
        rows = db.execute("SELECT DISTINCT action FROM audit_log ORDER BY action").fetchall()
    return [row["action"] for row in rows]


def set_recording_locked(database_path: str, recording_id: int, locked: bool) -> None:
    with connect(database_path) as db:
        db.execute(
            """
            UPDATE recordings
               SET locked = ?,
                   locked_at = CASE WHEN ? = 1 THEN CURRENT_TIMESTAMP ELSE NULL END,
                   updated_at = CURRENT_TIMESTAMP
             WHERE id = ?
            """,
            (1 if locked else 0, 1 if locked else 0, recording_id),
        )


def get_active_theme_key(database_path: str) -> str:
    with connect(database_path) as db:
        row = db.execute("SELECT active_theme_key FROM ui_settings WHERE id = 1").fetchone()
        if row is None:
            db.execute("INSERT OR IGNORE INTO ui_settings (id, active_theme_key) VALUES (1, 'standard')")
            return "standard"
    return str(row["active_theme_key"])


def set_active_theme_key(database_path: str, theme_key: str) -> None:
    with connect(database_path) as db:
        db.execute(
            """
            INSERT INTO ui_settings (id, active_theme_key)
            VALUES (1, ?)
            ON CONFLICT(id) DO UPDATE SET
                active_theme_key = excluded.active_theme_key,
                updated_at = CURRENT_TIMESTAMP
            """,
            (theme_key,),
        )


UI_DATE_FORMATS = {"de", "iso", "us"}
UI_TIME_FORMATS = {"24h", "12h"}
UI_TIMEZONES = {
    "Pacific/Pago_Pago",
    "Pacific/Honolulu",
    "America/Anchorage",
    "America/Los_Angeles",
    "America/Denver",
    "America/Chicago",
    "America/Mexico_City",
    "America/Bogota",
    "America/Lima",
    "America/New_York",
    "America/Toronto",
    "America/Caracas",
    "America/Halifax",
    "America/Santiago",
    "America/Sao_Paulo",
    "America/Argentina/Buenos_Aires",
    "Atlantic/Azores",
    "UTC",
    "Europe/London",
    "Africa/Accra",
    "Africa/Casablanca",
    "Europe/Berlin",
    "Europe/Paris",
    "Africa/Lagos",
    "Europe/Athens",
    "Africa/Cairo",
    "Africa/Johannesburg",
    "Asia/Jerusalem",
    "Europe/Moscow",
    "Europe/Istanbul",
    "Africa/Nairobi",
    "Asia/Riyadh",
    "Asia/Baghdad",
    "Asia/Tehran",
    "Asia/Dubai",
    "Asia/Kabul",
    "Asia/Karachi",
    "Asia/Kolkata",
    "Asia/Kathmandu",
    "Asia/Dhaka",
    "Asia/Almaty",
    "Asia/Yangon",
    "Asia/Bangkok",
    "Asia/Jakarta",
    "Asia/Shanghai",
    "Asia/Singapore",
    "Asia/Hong_Kong",
    "Asia/Kuala_Lumpur",
    "Asia/Manila",
    "Australia/Perth",
    "Asia/Tokyo",
    "Asia/Seoul",
    "Australia/Adelaide",
    "Australia/Sydney",
    "Australia/Brisbane",
    "Pacific/Guam",
    "Pacific/Noumea",
    "Pacific/Auckland",
    "Pacific/Fiji",
    "Pacific/Tongatapu",
}
UI_DASHBOARD_REFRESH_INTERVALS = {0, 15, 30, 60, 300}


def get_ui_preferences(database_path: str) -> dict[str, Any]:
    """Return the instance-wide display preferences with safe defaults."""
    with connect(database_path) as db:
        row = db.execute(
            """
            SELECT date_format, time_format, timezone, show_seconds,
                   compact_mode, dashboard_refresh_seconds
            FROM ui_settings WHERE id = 1
            """
        ).fetchone()
        if row is None:
            db.execute("INSERT OR IGNORE INTO ui_settings (id) VALUES (1)")
            row = {
                "date_format": "de", "time_format": "24h", "timezone": "Europe/Berlin",
                "show_seconds": 0, "compact_mode": 1, "dashboard_refresh_seconds": 0,
            }
    preferences = dict(row)
    date_format = str(preferences.get("date_format") or "de")
    time_format = str(preferences.get("time_format") or "24h")
    timezone = str(preferences.get("timezone") or "Europe/Berlin")
    refresh_seconds = int(preferences.get("dashboard_refresh_seconds") or 0)
    return {
        "date_format": date_format if date_format in UI_DATE_FORMATS else "de",
        "time_format": time_format if time_format in UI_TIME_FORMATS else "24h",
        "timezone": timezone if timezone in UI_TIMEZONES else "Europe/Berlin",
        "show_seconds": bool(preferences.get("show_seconds")),
        "compact_mode": bool(preferences.get("compact_mode", 1)),
        "dashboard_refresh_seconds": (
            refresh_seconds if refresh_seconds in UI_DASHBOARD_REFRESH_INTERVALS else 0
        ),
    }


def update_ui_preferences(
    database_path: str,
    *,
    date_format: str,
    time_format: str,
    timezone: str,
    show_seconds: bool,
    compact_mode: bool,
    dashboard_refresh_seconds: int,
) -> None:
    """Persist validated preferences shared by all users of this instance."""
    if date_format not in UI_DATE_FORMATS:
        date_format = "de"
    if time_format not in UI_TIME_FORMATS:
        time_format = "24h"
    if timezone not in UI_TIMEZONES:
        timezone = "Europe/Berlin"
    if dashboard_refresh_seconds not in UI_DASHBOARD_REFRESH_INTERVALS:
        dashboard_refresh_seconds = 0
    with connect(database_path) as db:
        db.execute(
            """
            INSERT INTO ui_settings (
                id, date_format, time_format, timezone, show_seconds,
                compact_mode, dashboard_refresh_seconds
            ) VALUES (1, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(id) DO UPDATE SET
                date_format = excluded.date_format,
                time_format = excluded.time_format,
                timezone = excluded.timezone,
                show_seconds = excluded.show_seconds,
                compact_mode = excluded.compact_mode,
                dashboard_refresh_seconds = excluded.dashboard_refresh_seconds,
                updated_at = CURRENT_TIMESTAMP
            """,
            (
                date_format,
                time_format,
                timezone,
                1 if show_seconds else 0,
                1 if compact_mode else 0,
                dashboard_refresh_seconds,
            ),
        )


def get_live_wall_settings(database_path: str) -> dict[str, Any]:
    with connect(database_path) as db:
        row = db.execute(
            "SELECT live_grid_columns, live_rotation_enabled, live_rotation_seconds, live_webrtc_enabled"
            " FROM ui_settings WHERE id = 1"
        ).fetchone()
        if row is None:
            db.execute("INSERT OR IGNORE INTO ui_settings (id) VALUES (1)")
            return {"columns": 3, "rotation_enabled": False, "rotation_seconds": 15, "webrtc_enabled": False}
    return {
        "columns": int(row["live_grid_columns"]),
        "rotation_enabled": bool(row["live_rotation_enabled"]),
        "rotation_seconds": int(row["live_rotation_seconds"]),
        "webrtc_enabled": bool(row["live_webrtc_enabled"]),
    }


def set_live_wall_settings(
    database_path: str,
    *,
    columns: int,
    rotation_enabled: bool,
    rotation_seconds: int,
    webrtc_enabled: bool = False,
) -> None:
    columns = max(1, min(6, columns))
    rotation_seconds = max(5, min(300, rotation_seconds))
    with connect(database_path) as db:
        db.execute(
            """
            INSERT INTO ui_settings (id, live_grid_columns, live_rotation_enabled, live_rotation_seconds, live_webrtc_enabled)
            VALUES (1, ?, ?, ?, ?)
            ON CONFLICT(id) DO UPDATE SET
                live_grid_columns = excluded.live_grid_columns,
                live_rotation_enabled = excluded.live_rotation_enabled,
                live_rotation_seconds = excluded.live_rotation_seconds,
                live_webrtc_enabled = excluded.live_webrtc_enabled,
                updated_at = CURRENT_TIMESTAMP
            """,
            (columns, 1 if rotation_enabled else 0, rotation_seconds, 1 if webrtc_enabled else 0),
        )


def get_live_layout(database_path: str) -> dict[str, dict[str, int]]:
    with connect(database_path) as db:
        rows = db.execute("SELECT live_key, column_span, row_span, sort_order FROM live_layout").fetchall()
    return {
        str(row["live_key"]): {
            "column_span": int(row["column_span"]),
            "row_span": int(row["row_span"]),
            "sort_order": int(row["sort_order"]),
        }
        for row in rows
    }


def set_live_layout_item(
    database_path: str, live_key: str, *, column_span: int, row_span: int, sort_order: int
) -> None:
    column_span = max(1, min(4, column_span))
    row_span = max(1, min(4, row_span))
    with connect(database_path) as db:
        db.execute(
            """
            INSERT INTO live_layout (live_key, column_span, row_span, sort_order)
            VALUES (?, ?, ?, ?)
            ON CONFLICT(live_key) DO UPDATE SET
                column_span = excluded.column_span,
                row_span = excluded.row_span,
                sort_order = excluded.sort_order,
                updated_at = CURRENT_TIMESTAMP
            """,
            (live_key, column_span, row_span, sort_order),
        )


def get_birdseye_settings(database_path: str) -> dict[str, Any]:
    with connect(database_path) as db:
        row = db.execute(
            "SELECT birdseye_enabled, birdseye_columns, birdseye_fps FROM ui_settings WHERE id = 1"
        ).fetchone()
        if row is None:
            db.execute("INSERT OR IGNORE INTO ui_settings (id) VALUES (1)")
            return {"enabled": False, "columns": 3, "fps": 5}
    return {
        "enabled": bool(row["birdseye_enabled"]),
        "columns": int(row["birdseye_columns"]),
        "fps": int(row["birdseye_fps"]),
    }


def set_birdseye_settings(database_path: str, *, enabled: bool, columns: int, fps: int) -> None:
    columns = max(1, min(6, columns))
    fps = max(1, min(10, fps))
    with connect(database_path) as db:
        db.execute(
            """
            INSERT INTO ui_settings (id, birdseye_enabled, birdseye_columns, birdseye_fps)
            VALUES (1, ?, ?, ?)
            ON CONFLICT(id) DO UPDATE SET
                birdseye_enabled = excluded.birdseye_enabled,
                birdseye_columns = excluded.birdseye_columns,
                birdseye_fps = excluded.birdseye_fps,
                updated_at = CURRENT_TIMESTAMP
            """,
            (1 if enabled else 0, columns, fps),
        )


def get_birdseye_camera_ids(database_path: str) -> list[int]:
    with connect(database_path) as db:
        rows = db.execute("SELECT camera_id FROM birdseye_cameras ORDER BY sort_order").fetchall()
    return [int(row["camera_id"]) for row in rows]


def set_birdseye_camera_ids(database_path: str, camera_ids: list[int]) -> None:
    unique_camera_ids = list(dict.fromkeys(camera_ids))
    with connect(database_path) as db:
        db.execute("DELETE FROM birdseye_cameras")
        db.executemany(
            "INSERT INTO birdseye_cameras (camera_id, sort_order) VALUES (?, ?)",
            [(camera_id, index) for index, camera_id in enumerate(unique_camera_ids)],
        )


def get_site_map_image_filename(database_path: str) -> str | None:
    with connect(database_path) as db:
        row = db.execute("SELECT image_filename FROM site_map_settings WHERE id = 1").fetchone()
    return str(row["image_filename"]) if row and row["image_filename"] else None


def set_site_map_image_filename(database_path: str, image_filename: str) -> None:
    with connect(database_path) as db:
        db.execute(
            """
            INSERT INTO site_map_settings (id, image_filename)
            VALUES (1, ?)
            ON CONFLICT(id) DO UPDATE SET
                image_filename = excluded.image_filename,
                updated_at = CURRENT_TIMESTAMP
            """,
            (image_filename,),
        )


def list_site_map_markers(database_path: str) -> list[dict[str, Any]]:
    with connect(database_path) as db:
        rows = db.execute("SELECT camera_id, x_percent, y_percent FROM site_map_markers").fetchall()
    return [
        {"camera_id": int(row["camera_id"]), "x_percent": row["x_percent"], "y_percent": row["y_percent"]}
        for row in rows
    ]


def set_site_map_marker(database_path: str, camera_id: int, *, x_percent: float, y_percent: float) -> None:
    x_percent = max(0.0, min(100.0, x_percent))
    y_percent = max(0.0, min(100.0, y_percent))
    with connect(database_path) as db:
        db.execute(
            """
            INSERT INTO site_map_markers (camera_id, x_percent, y_percent)
            VALUES (?, ?, ?)
            ON CONFLICT(camera_id) DO UPDATE SET
                x_percent = excluded.x_percent,
                y_percent = excluded.y_percent,
                updated_at = CURRENT_TIMESTAMP
            """,
            (camera_id, x_percent, y_percent),
        )


def delete_site_map_marker(database_path: str, camera_id: int) -> None:
    with connect(database_path) as db:
        db.execute("DELETE FROM site_map_markers WHERE camera_id = ?", (camera_id,))


def _generate_homekit_pincode() -> str:
    digits = [str(secrets.randbelow(10)) for _ in range(8)]
    return f"{''.join(digits[:3])}-{''.join(digits[3:5])}-{''.join(digits[5:])}"


def get_homekit_settings(database_path: str) -> dict[str, Any]:
    with connect(database_path) as db:
        db.execute("INSERT OR IGNORE INTO ui_settings (id) VALUES (1)")
        row = db.execute("SELECT homekit_enabled, homekit_pincode FROM ui_settings WHERE id = 1").fetchone()
        pincode = row["homekit_pincode"]
        if not pincode:
            pincode = _generate_homekit_pincode()
            db.execute("UPDATE ui_settings SET homekit_pincode = ? WHERE id = 1", (pincode,))
    return {"enabled": bool(row["homekit_enabled"]), "pincode": pincode}


def set_homekit_enabled(database_path: str, enabled: bool) -> None:
    with connect(database_path) as db:
        db.execute("INSERT OR IGNORE INTO ui_settings (id) VALUES (1)")
        db.execute("UPDATE ui_settings SET homekit_enabled = ? WHERE id = 1", (1 if enabled else 0,))


def get_homekit_camera_aids(database_path: str) -> dict[int, int]:
    with connect(database_path) as db:
        rows = db.execute("SELECT camera_id, aid FROM homekit_cameras").fetchall()
    return {int(row["camera_id"]): int(row["aid"]) for row in rows}


def set_homekit_camera_ids(database_path: str, camera_ids: list[int]) -> None:
    """Replaces the exposed-camera selection, preserving each still-selected
    camera's existing HAP accessory ID (AID) and assigning a new, never
    previously used AID to any newly added camera. AIDs must stay stable
    across restarts - the Home app keys room/automation assignments on them -
    so this is deliberately not a delete-and-reinsert like
    set_birdseye_camera_ids, whose per-item state (grid sort order) has no
    such stability requirement."""
    unique_camera_ids = list(dict.fromkeys(camera_ids))
    with connect(database_path) as db:
        existing = db.execute("SELECT camera_id, aid FROM homekit_cameras").fetchall()
        existing_aids = {int(row["camera_id"]): int(row["aid"]) for row in existing}
        next_aid = max([*existing_aids.values(), 1]) + 1
        db.execute("DELETE FROM homekit_cameras")
        rows_to_insert: list[tuple[int, int]] = []
        for camera_id in unique_camera_ids:
            aid = existing_aids.get(camera_id)
            if aid is None:
                aid = next_aid
                next_aid += 1
            rows_to_insert.append((camera_id, aid))
        db.executemany("INSERT INTO homekit_cameras (camera_id, aid) VALUES (?, ?)", rows_to_insert)


def _valid_role(role: str) -> str:
    return "viewer" if role == "viewer" else "admin"


def _notification_values(values: dict[str, Any]) -> tuple[Any, ...]:
    return (
        values.get("name"),
        values.get("kind"),
        1 if values.get("enabled") else 0,
        values.get("event_filter"),
        values.get("url"),
        _encrypt_field(values.get("token")),
        values.get("chat_id"),
        values.get("sender_id"),
        values.get("email_to"),
        values.get("email_from"),
        values.get("smtp_host"),
        values.get("smtp_port"),
        values.get("smtp_username"),
        _encrypt_field(values.get("smtp_password")),
        values.get("ha_service"),
        1 if values.get("include_snapshot") else 0,
    )


def get_recognition_settings(database_path: str) -> dict[str, Any]:
    with connect(database_path) as db:
        row = db.execute("SELECT * FROM recognition_settings WHERE id = 1").fetchone()
        if row is None:
            db.execute("INSERT OR IGNORE INTO recognition_settings (id) VALUES (1)")
            row = db.execute("SELECT * FROM recognition_settings WHERE id = 1").fetchone()
    return dict(row)


def update_recognition_settings(
    database_path: str,
    *,
    face_enabled: bool,
    face_mode: str,
    face_match_threshold: float,
    plate_enabled: bool,
    plate_mode: str,
) -> None:
    with connect(database_path) as db:
        db.execute(
            """
            INSERT INTO recognition_settings (
                id, face_enabled, face_mode, face_match_threshold, plate_enabled, plate_mode
            )
            VALUES (1, ?, ?, ?, ?, ?)
            ON CONFLICT(id) DO UPDATE SET
                face_enabled = excluded.face_enabled,
                face_mode = excluded.face_mode,
                face_match_threshold = excluded.face_match_threshold,
                plate_enabled = excluded.plate_enabled,
                plate_mode = excluded.plate_mode,
                updated_at = CURRENT_TIMESTAMP
            """,
            (1 if face_enabled else 0, face_mode, face_match_threshold, 1 if plate_enabled else 0, plate_mode),
        )


def get_search_settings(database_path: str) -> dict[str, Any]:
    with connect(database_path) as db:
        row = db.execute("SELECT * FROM search_settings WHERE id = 1").fetchone()
        if row is None:
            db.execute("INSERT OR IGNORE INTO search_settings (id) VALUES (1)")
            row = db.execute("SELECT * FROM search_settings WHERE id = 1").fetchone()
    return dict(row)


def update_search_settings(database_path: str, *, enabled: bool, model_name: str) -> None:
    with connect(database_path) as db:
        db.execute(
            """
            INSERT INTO search_settings (id, enabled, model_name)
            VALUES (1, ?, ?)
            ON CONFLICT(id) DO UPDATE SET
                enabled = excluded.enabled,
                model_name = excluded.model_name,
                updated_at = CURRENT_TIMESTAMP
            """,
            (1 if enabled else 0, model_name),
        )


def upsert_recording_embedding(
    database_path: str, recording_id: int, model_name: str, embedding: list[float]
) -> None:
    with connect(database_path) as db:
        db.execute(
            """
            INSERT INTO recording_embeddings (recording_id, model_name, embedding)
            VALUES (?, ?, ?)
            ON CONFLICT(recording_id) DO UPDATE SET
                model_name = excluded.model_name,
                embedding = excluded.embedding,
                created_at = CURRENT_TIMESTAMP
            """,
            (recording_id, model_name, json.dumps(embedding)),
        )


def list_recording_embeddings(
    database_path: str,
    *,
    model_name: str,
    camera_id: int | None = None,
    detection_key: str | None = None,
    date_from: str | None = None,
    date_to: str | None = None,
    user_id: int | None = None,
    role: str = "admin",
) -> list[dict[str, Any]]:
    """Embeddings for recordings matching the given filters, for ranking against a query
    embedding (see detection.clip_backend.rank_by_similarity). Deliberately excludes the
    free-text `search` filter recordings.py's other listing functions take - semantic search
    ranking replaces that text match rather than combining with it.

    user_id/role apply the same per-camera access restriction as _recording_filters, so a
    non-admin user can never rank/see a recording from a camera they don't have access to.
    """
    filters = ["e.model_name = ?"]
    params: list[Any] = [model_name]
    if camera_id:
        filters.append("r.camera_id = ?")
        params.append(camera_id)
    if detection_key:
        filters.append("r.detection_key = ?")
        params.append(detection_key)
    if date_from:
        filters.append("r.started_at >= ?")
        params.append(date_from)
    if date_to:
        operator, value = _date_to_bound(date_to)
        filters.append(f"r.started_at {operator} ?")
        params.append(value)
    join_access = ""
    if role != "admin":
        join_access = "JOIN user_camera_access a ON a.camera_id = r.camera_id AND a.user_id = ?"
        params.insert(0, user_id)
    where = f"WHERE {' AND '.join(filters)}"
    sql = f"""
        SELECT e.recording_id AS recording_id, e.embedding AS embedding
          FROM recording_embeddings e
          JOIN recordings r ON r.id = e.recording_id
          {join_access}
          {where}
    """
    with connect(database_path) as db:
        rows = db.execute(sql, params).fetchall()
    return [{"recording_id": int(row["recording_id"]), "embedding": json.loads(row["embedding"])} for row in rows]


def list_recordings_missing_embedding(database_path: str, model_name: str, limit: int = 5) -> list[dict[str, Any]]:
    with connect(database_path) as db:
        rows = db.execute(
            """
            SELECT r.id AS id, r.snapshot_path AS snapshot_path
              FROM recordings r
              LEFT JOIN recording_embeddings e ON e.recording_id = r.id AND e.model_name = ?
             WHERE r.status = 'ready' AND r.snapshot_path IS NOT NULL AND e.recording_id IS NULL
             ORDER BY r.started_at DESC
             LIMIT ?
            """,
            (model_name, limit),
        ).fetchall()
    return [dict(row) for row in rows]


def count_recordings_missing_embedding(database_path: str, model_name: str) -> int:
    with connect(database_path) as db:
        row = db.execute(
            """
            SELECT COUNT(*) AS total
              FROM recordings r
              LEFT JOIN recording_embeddings e ON e.recording_id = r.id AND e.model_name = ?
             WHERE r.status = 'ready' AND r.snapshot_path IS NOT NULL AND e.recording_id IS NULL
            """,
            (model_name,),
        ).fetchone()
    return int(row["total"]) if row else 0


def count_recording_embeddings(database_path: str, model_name: str) -> int:
    with connect(database_path) as db:
        row = db.execute(
            "SELECT COUNT(*) AS total FROM recording_embeddings WHERE model_name = ?", (model_name,)
        ).fetchone()
    return int(row["total"]) if row else 0


def list_known_faces(database_path: str) -> list[dict[str, Any]]:
    with connect(database_path) as db:
        rows = db.execute("SELECT * FROM known_faces ORDER BY name COLLATE NOCASE").fetchall()
    return [dict(row) for row in rows]


def create_known_face(database_path: str, *, name: str, embedding: str) -> int:
    with connect(database_path) as db:
        cursor = db.execute("INSERT INTO known_faces (name, embedding) VALUES (?, ?)", (name, embedding))
        return int(cursor.lastrowid)


def delete_known_face(database_path: str, face_id: int) -> None:
    with connect(database_path) as db:
        db.execute("DELETE FROM known_faces WHERE id = ?", (face_id,))


def list_known_plates(database_path: str) -> list[dict[str, Any]]:
    with connect(database_path) as db:
        rows = db.execute("SELECT * FROM known_plates ORDER BY plate_text COLLATE NOCASE").fetchall()
    return [dict(row) for row in rows]


def create_known_plate(database_path: str, *, plate_text: str, label: str | None) -> int:
    with connect(database_path) as db:
        cursor = db.execute(
            "INSERT INTO known_plates (plate_text, label) VALUES (?, ?)",
            (plate_text.strip().upper(), label),
        )
        return int(cursor.lastrowid)


def update_known_plate(database_path: str, plate_id: int, *, plate_text: str, label: str | None) -> None:
    with connect(database_path) as db:
        db.execute(
            "UPDATE known_plates SET plate_text = ?, label = ? WHERE id = ?",
            (plate_text.strip().upper(), label, plate_id),
        )


def delete_known_plate(database_path: str, plate_id: int) -> None:
    with connect(database_path) as db:
        db.execute("DELETE FROM known_plates WHERE id = ?", (plate_id,))


def create_recognition_event(
    database_path: str,
    *,
    recording_id: int | None,
    camera_id: int,
    kind: str,
    matched_face_id: int | None = None,
    matched_plate_id: int | None = None,
    label: str,
    confidence: float | None,
    snapshot_path: str | None = None,
) -> int:
    with connect(database_path) as db:
        cursor = db.execute(
            """
            INSERT INTO recognition_events (
                recording_id, camera_id, kind, matched_face_id, matched_plate_id, label, confidence, snapshot_path
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (recording_id, camera_id, kind, matched_face_id, matched_plate_id, label, confidence, snapshot_path),
        )
        return int(cursor.lastrowid)


def _recognition_event_filters(
    *,
    camera_id: int | None,
    kind: str | None,
    matched_face_id: int | None,
    matched_plate_id: int | None,
    unknown_only: bool,
    date_from: str | None,
    date_to: str | None,
) -> tuple[str, list[Any]]:
    filters = []
    params: list[Any] = []
    if camera_id:
        filters.append("re.camera_id = ?")
        params.append(camera_id)
    if kind:
        filters.append("re.kind = ?")
        params.append(kind)
    if matched_face_id:
        filters.append("re.matched_face_id = ?")
        params.append(matched_face_id)
    if matched_plate_id:
        filters.append("re.matched_plate_id = ?")
        params.append(matched_plate_id)
    if unknown_only:
        filters.append("re.matched_face_id IS NULL AND re.matched_plate_id IS NULL")
    if date_from:
        filters.append("re.created_at >= ?")
        params.append(date_from)
    if date_to:
        filters.append("re.created_at <= ?")
        params.append(date_to)
    where = f"WHERE {' AND '.join(filters)}" if filters else ""
    return where, params


def latest_recognition_events(database_path: str) -> list[dict[str, Any]]:
    """The most recent face and plate event of every camera."""
    with connect(database_path) as db:
        rows = db.execute(
            """
            SELECT *
              FROM recognition_events
             WHERE id IN (SELECT MAX(id) FROM recognition_events GROUP BY camera_id, kind)
            """
        ).fetchall()
    return [dict(row) for row in rows]


def list_recognition_events(
    database_path: str,
    *,
    camera_id: int | None = None,
    kind: str | None = None,
    matched_face_id: int | None = None,
    matched_plate_id: int | None = None,
    unknown_only: bool = False,
    date_from: str | None = None,
    date_to: str | None = None,
    limit: int = 100,
    offset: int = 0,
) -> list[dict[str, Any]]:
    where, params = _recognition_event_filters(
        camera_id=camera_id,
        kind=kind,
        matched_face_id=matched_face_id,
        matched_plate_id=matched_plate_id,
        unknown_only=unknown_only,
        date_from=date_from,
        date_to=date_to,
    )
    params = [*params, limit, offset]
    with connect(database_path) as db:
        rows = db.execute(
            f"""
            SELECT re.*, c.name AS camera_name
              FROM recognition_events re
              JOIN cameras c ON c.id = re.camera_id
              {where}
             ORDER BY re.created_at DESC, re.id DESC
             LIMIT ? OFFSET ?
            """,
            params,
        ).fetchall()
    return [dict(row) for row in rows]


def count_recognition_events(
    database_path: str,
    *,
    camera_id: int | None = None,
    kind: str | None = None,
    matched_face_id: int | None = None,
    matched_plate_id: int | None = None,
    unknown_only: bool = False,
    date_from: str | None = None,
    date_to: str | None = None,
) -> int:
    where, params = _recognition_event_filters(
        camera_id=camera_id,
        kind=kind,
        matched_face_id=matched_face_id,
        matched_plate_id=matched_plate_id,
        unknown_only=unknown_only,
        date_from=date_from,
        date_to=date_to,
    )
    with connect(database_path) as db:
        row = db.execute(
            f"""
            SELECT COUNT(*) AS total
              FROM recognition_events re
              JOIN cameras c ON c.id = re.camera_id
              {where}
            """,
            params,
        ).fetchone()
    return int(row["total"]) if row else 0


def get_recognition_event(database_path: str, event_id: int) -> dict[str, Any] | None:
    with connect(database_path) as db:
        row = db.execute(
            """
            SELECT re.*, c.name AS camera_name
              FROM recognition_events re
              JOIN cameras c ON c.id = re.camera_id
             WHERE re.id = ?
            """,
            (event_id,),
        ).fetchone()
    return dict(row) if row else None


def list_automation_rules(database_path: str) -> list[dict[str, Any]]:
    with connect(database_path) as db:
        rows = db.execute(
            """
            SELECT ar.*, c.name AS camera_name,
                   nc.name AS channel_name,
                   kf.name AS matched_face_name,
                   kp.plate_text AS matched_plate_text, kp.label AS matched_plate_label
              FROM automation_rules ar
              LEFT JOIN cameras c ON c.id = ar.camera_id
              LEFT JOIN notification_channels nc ON nc.id = ar.notification_channel_id
              LEFT JOIN known_faces kf ON kf.id = ar.matched_face_id
              LEFT JOIN known_plates kp ON kp.id = ar.matched_plate_id
             ORDER BY ar.enabled DESC, ar.name COLLATE NOCASE
            """
        ).fetchall()
    return [dict(row) for row in rows]


def get_automation_rule(database_path: str, rule_id: int) -> dict[str, Any] | None:
    with connect(database_path) as db:
        row = db.execute("SELECT * FROM automation_rules WHERE id = ?", (rule_id,)).fetchone()
    return dict(row) if row else None


def create_automation_rule(
    database_path: str,
    *,
    name: str,
    enabled: bool,
    source: str,
    camera_id: int | None,
    event_type: str | None,
    kind: str | None,
    matched_face_id: int | None,
    matched_plate_id: int | None,
    unknown_only: bool,
    cooldown_seconds: int,
    notification_channel_id: int,
    title_template: str,
    message_template: str,
) -> int:
    with connect(database_path) as db:
        cursor = db.execute(
            """
            INSERT INTO automation_rules (
                name, enabled, source, camera_id, event_type, kind,
                matched_face_id, matched_plate_id, unknown_only, cooldown_seconds,
                notification_channel_id, title_template, message_template
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                name,
                1 if enabled else 0,
                source,
                camera_id,
                event_type,
                kind,
                matched_face_id,
                matched_plate_id,
                1 if unknown_only else 0,
                cooldown_seconds,
                notification_channel_id,
                title_template,
                message_template,
            ),
        )
        return int(cursor.lastrowid)


def update_automation_rule(
    database_path: str,
    rule_id: int,
    *,
    name: str,
    enabled: bool,
    source: str,
    camera_id: int | None,
    event_type: str | None,
    kind: str | None,
    matched_face_id: int | None,
    matched_plate_id: int | None,
    unknown_only: bool,
    cooldown_seconds: int,
    notification_channel_id: int,
    title_template: str,
    message_template: str,
) -> None:
    with connect(database_path) as db:
        db.execute(
            """
            UPDATE automation_rules
               SET name = ?,
                   enabled = ?,
                   source = ?,
                   camera_id = ?,
                   event_type = ?,
                   kind = ?,
                   matched_face_id = ?,
                   matched_plate_id = ?,
                   unknown_only = ?,
                   cooldown_seconds = ?,
                   notification_channel_id = ?,
                   title_template = ?,
                   message_template = ?,
                   updated_at = CURRENT_TIMESTAMP
             WHERE id = ?
            """,
            (
                name,
                1 if enabled else 0,
                source,
                camera_id,
                event_type,
                kind,
                matched_face_id,
                matched_plate_id,
                1 if unknown_only else 0,
                cooldown_seconds,
                notification_channel_id,
                title_template,
                message_template,
                rule_id,
            ),
        )


def set_automation_rule_enabled(database_path: str, rule_id: int, enabled: bool) -> None:
    with connect(database_path) as db:
        db.execute(
            "UPDATE automation_rules SET enabled = ?, updated_at = CURRENT_TIMESTAMP WHERE id = ?",
            (1 if enabled else 0, rule_id),
        )


def delete_automation_rule(database_path: str, rule_id: int) -> None:
    with connect(database_path) as db:
        db.execute("DELETE FROM automation_rules WHERE id = ?", (rule_id,))


def list_matching_automation_rules(
    database_path: str,
    *,
    source: str,
    camera_id: int,
    event_type: str | None = None,
    kind: str | None = None,
    matched_face_id: int | None = None,
    matched_plate_id: int | None = None,
) -> list[dict[str, Any]]:
    """Enabled rules whose scoping matches this event. camera_id/event_type/kind on the rule
    are NULL-or-equal; identity scoping requires exact agreement - a rule scoped to a specific
    known face/plate only matches that same id, unknown_only only matches an event with no
    match at all, and an unscoped rule (no identity, unknown_only=0) matches any identity.
    """
    with connect(database_path) as db:
        rows = db.execute(
            """
            SELECT * FROM automation_rules
             WHERE enabled = 1
               AND source = ?
               AND (camera_id IS NULL OR camera_id = ?)
               AND (event_type IS NULL OR event_type = ?)
               AND (kind IS NULL OR kind = ?)
               AND (
                     (unknown_only = 0 AND matched_face_id IS NULL AND matched_plate_id IS NULL)
                  OR (unknown_only = 1 AND ? IS NULL AND ? IS NULL)
                  OR (matched_face_id IS NOT NULL AND matched_face_id = ?)
                  OR (matched_plate_id IS NOT NULL AND matched_plate_id = ?)
                   )
            """,
            (
                source,
                camera_id,
                event_type,
                kind,
                matched_face_id,
                matched_plate_id,
                matched_face_id,
                matched_plate_id,
            ),
        ).fetchall()
    return [dict(row) for row in rows]


def try_fire_automation_rule(database_path: str, rule_id: int, *, cooldown_seconds: int) -> bool:
    """Atomically claims this firing with a single conditional UPDATE (not read-then-write),
    so two concurrent evaluations of the same rule - recognition workers run on separate
    threads via asyncio.to_thread - can't both pass the cooldown check and double-fire.
    """
    with connect(database_path) as db:
        cursor = db.execute(
            """
            UPDATE automation_rules
               SET last_fired_at = CURRENT_TIMESTAMP
             WHERE id = ?
               AND (last_fired_at IS NULL OR last_fired_at <= datetime(CURRENT_TIMESTAMP, '-' || ? || ' seconds'))
            """,
            (rule_id, cooldown_seconds),
        )
        return cursor.rowcount == 1
