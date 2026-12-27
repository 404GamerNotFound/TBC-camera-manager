"""Describes a camera's controls as plain entities for API clients.

Shares the entity table with MQTT discovery (mqtt.py), so both channels offer the same
controls, and adds the ones that need more than a single MQTT payload (zoom/focus with a
camera-specific range, PTZ presets) plus read-only device values.
"""
from __future__ import annotations

from typing import Any

from .mqtt import CONTROL_ENTITIES, _control_command_params, _dynamic_control_entities, _topic_key

# These have no state topic in MQTT discovery, but some modules do report their state.
_REPORTED_STATE_FIELDS = {"hdr": "hdr_state", "ir_lights": "ir_enabled"}

# (key, label, field with the value, field that must be truthy, unit)
_SENSORS: tuple[tuple[str, str, str, str, str | None], ...] = (
    ("battery", "Battery level", "battery_percentage", "is_battery", "%"),
    ("battery_temperature", "Battery temperature", "battery_temperature", "is_battery", "°C"),
    ("battery_status", "Battery status", "battery_status", "is_battery", None),
    ("wifi_signal", "WiFi signal", "wifi_signal_percent", "wifi_supported", "%"),
    ("sdcard_status", "SD card status", "sdcard_status", "sdcard_supported", None),
    ("sdcard_free", "SD card free space", "sdcard_free_mb", "sdcard_supported", "MB"),
    ("sdcard_capacity", "SD card capacity", "sdcard_capacity_mb", "sdcard_supported", "MB"),
)


class ControlValueError(ValueError):
    """The value sent for a control does not fit it."""


def describe_controls(state: dict[str, Any] | None) -> list[dict[str, Any]]:
    if not state:
        return []
    dynamic, dynamic_state = _dynamic_control_entities(state)
    lookup = {**state, **dynamic_state}
    controls: list[dict[str, Any]] = []
    for entity in (*CONTROL_ENTITIES, *dynamic):
        if not entity["command"]:
            continue
        supported = lookup.get(entity["supported_field"])
        if supported is None or (not supported and not entity.get("presence_check")):
            continue
        kind = entity["component"]
        state_field = entity["state_field"] or _REPORTED_STATE_FIELDS.get(entity["key"])
        value = lookup.get(state_field) if state_field else None
        control: dict[str, Any] = {"key": entity["key"], "type": kind, "label": entity["label"], "value": value}
        if kind in ("switch", "light"):
            control["value"] = None if value is None else bool(value)
        elif kind == "number":
            control["min"], control["max"] = entity["extra"]["min"], entity["extra"]["max"]
        elif kind == "select":
            control["options"] = list(entity["extra"]["options"])
        controls.append(control)
    for key in ("zoom", "focus"):
        limits = state.get(f"{key}_range") or {}
        if state.get(f"{key}_supported") and limits.get("max") is not None:
            controls.append(
                {
                    "key": key,
                    "type": "number",
                    "label": key.capitalize(),
                    "value": state.get(f"{key}_position"),
                    "min": limits.get("min") or 0,
                    "max": limits["max"],
                }
            )
    if state.get("ptz_presets"):
        controls.append(
            {
                "key": "ptz_preset",
                "type": "select",
                "label": "PTZ preset",
                "value": None,
                "options": [str(name) for name in state["ptz_presets"]],
            }
        )
    return controls


def describe_sensors(state: dict[str, Any] | None) -> list[dict[str, Any]]:
    if not state:
        return []
    return [
        {"key": key, "label": label, "value": state[field], "unit": unit}
        for key, label, field, supported_field, unit in _SENSORS
        if state.get(supported_field) and state.get(field) is not None
    ]


def control_command(state: dict[str, Any], key: str, value: Any) -> tuple[str, dict[str, Any]]:
    """Translate a control key and value into a `send_control` action.

    Raises KeyError for a control the camera does not offer and ControlValueError for a
    value outside of what the control accepts.
    """
    control = next((item for item in describe_controls(state) if item["key"] == key), None)
    if control is None:
        raise KeyError(key)
    payload = _payload(control, value)
    if key in ("zoom", "focus"):
        return key, {"position": int(float(payload))}
    if key == "ptz_preset":
        return "ptz", {"preset": next(token for name, token in state["ptz_presets"].items() if str(name) == payload)}
    # The generated keys are lower-cased for MQTT topics; look the original token up again.
    if key.startswith("ptz_patrol_"):
        for tour_token in (state.get("ptz_patrol_tours") or {}).values():
            if _topic_key(f"ptz_patrol_{tour_token}") == key:
                return "ptz_patrol", {"tour": tour_token, "command": "start" if payload == "ON" else "stop"}
    if key.startswith("ai_sensitivity_"):
        for row in state.get("ai_sensitivity_rows") or []:
            if _topic_key(f"ai_sensitivity_{row.get('ai_type')}") == key:
                return "ai_sensitivity", {"value": int(float(payload)), "ai_type": row["ai_type"]}
    action, params = _control_command_params(key, payload)
    if action is None:
        raise ControlValueError("invalid value")
    return action, params


def _payload(control: dict[str, Any], value: Any) -> str:
    kind = control["type"]
    if kind == "button":
        return "PRESS"
    if kind in ("switch", "light"):
        if not isinstance(value, bool):
            raise ControlValueError("value must be true or false")
        return "ON" if value else "OFF"
    if kind == "number":
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            raise ControlValueError("value must be a number")
        if not control["min"] <= value <= control["max"]:
            raise ControlValueError(f"value must be between {control['min']} and {control['max']}")
        return str(int(value))
    if value not in control["options"]:
        raise ControlValueError(f"value must be one of: {', '.join(control['options'])}")
    return str(value)
