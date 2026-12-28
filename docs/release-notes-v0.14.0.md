# TBC 0.14.0 - Home Assistant integration

## Highlights

- The [TBC integration for Home Assistant](https://github.com/404GamerNotFound/TBC-ha_integration) (HACS)
  can now use nearly everything TBC offers: detections that switch immediately, activity events,
  camera controls and PTZ, recording on demand, recognized faces and license plates, counting lines,
  automation rules, NVR channels, and Birdseye. Use integration version 1.1.0 or newer.
- API: `GET /api/v1/overview` returns the state of all cameras in one request, and
  `GET /api/v1/events` reports detections, recordings, and recognized faces and plates as they happen.
- API: new endpoints operate camera controls, move PTZ cameras, record a clip, lock recordings, switch
  automation rules and audio detection, reset counting lines, and stream single NVR channels and
  Birdseye. They follow the existing token rules: everything that changes something needs a token with
  control access. See the [API documentation](api.md).
- MQTT: the names of the PTZ buttons are now English.

## Upgrade notes

- No configuration changes are needed when coming from 0.13.0 or newer.
- If you use the Home Assistant integration together with TBC's MQTT discovery, detections and camera
  controls exist twice in Home Assistant. Turn off discovery in TBC unless you need it for something else.
- When updating from 0.12.0 or older, create a backup first: stream addresses are now encrypted in the
  database, and older versions cannot read them. See the [0.13.0 release notes](https://github.com/404GamerNotFound/TBC-camera-manager/releases/tag/v0.13.0).

## Full changelog

https://github.com/404GamerNotFound/TBC-camera-manager/compare/v0.13.4...v0.14.0
