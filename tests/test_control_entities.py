import pytest

from app.tbc.control_entities import ControlValueError, control_command, describe_controls, describe_sensors

STATE = {
    "ptz_supported": True,
    "ptz_presets": {"Gate": 3},
    "ptz_patrol_supported": True,
    "ptz_patrol_tours": {"Night": "Tour_A"},
    "floodlight_supported": True,
    "floodlight_state": 1,
    "hdr_supported": True,
    "ir_supported": True,
    "ir_enabled": False,
    "daynight_mode": "Auto",
    "volume_supported": True,
    "volume": 40,
    "zoom_supported": True,
    "zoom_position": 5,
    "zoom_range": {"min": 0, "max": 33},
    "focus_supported": True,
    "focus_range": {},
    "ai_sensitivity_rows": [{"ai_type": "dog_Cat", "label": "Pet", "value": 60}],
    "is_battery": True,
    "battery_percentage": 80,
}


def test_describes_only_supported_controls_with_their_state():
    controls = {control["key"]: control for control in describe_controls(STATE)}
    assert controls["floodlight"]["value"] is True
    assert controls["ir_lights"]["value"] is False
    assert controls["hdr"]["value"] is None  # supported, but the camera does not report it
    assert controls["daynight"]["options"] == ["Auto", "Color", "Black&White"]
    assert (controls["zoom"]["min"], controls["zoom"]["max"], controls["zoom"]["value"]) == (0, 33, 5)
    assert controls["ptz_preset"]["options"] == ["Gate"]
    assert "focus" not in controls and "siren" not in controls and "battery" not in controls
    assert [sensor["key"] for sensor in describe_sensors(STATE)] == ["battery"]
    assert describe_controls(None) == describe_sensors(None) == []


@pytest.mark.parametrize(
    ("key", "value", "expected"),
    [
        ("floodlight", False, ("floodlight", {"state": False})),
        ("volume", 55, ("volume", {"volume": "55"})),
        ("zoom", 12.0, ("zoom", {"position": 12})),
        ("ptz_preset", "Gate", ("ptz", {"preset": 3})),
        ("ptz_up", None, ("ptz", {"command": "Up"})),
        # The camera's own spelling, not the lower-cased key.
        ("ptz_patrol_tour_a", True, ("ptz_patrol", {"tour": "Tour_A", "command": "start"})),
        ("ai_sensitivity_dog_cat", 70, ("ai_sensitivity", {"value": 70, "ai_type": "dog_Cat"})),
    ],
)
def test_translates_values_into_commands(key, value, expected):
    assert control_command(STATE, key, value) == expected


@pytest.mark.parametrize(
    ("key", "value"),
    [("floodlight", "on"), ("volume", 101), ("volume", True), ("volume", None), ("daynight", "Night"), ("zoom", 34)],
)
def test_rejects_invalid_values(key, value):
    with pytest.raises(ControlValueError):
        control_command(STATE, key, value)


def test_rejects_unsupported_control():
    with pytest.raises(KeyError):
        control_command(STATE, "siren", None)
