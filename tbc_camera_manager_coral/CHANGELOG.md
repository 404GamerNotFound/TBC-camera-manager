# Changelog

## 0.14.1 - "Dependency updates"
- Kept the Coral Home Assistant app in version lockstep with the standard 0.14.1 release,
  including the shared Python dependency updates.

## 0.14.0 - "Home Assistant integration"
- Kept the Coral Home Assistant app in version lockstep with the standard 0.14.0 release, including
  the new API for the Home Assistant integration.

## 0.13.4 - "New README"
- Version bump to match the regular Home Assistant app. The 0.13.4 release only updates the README; the
  application itself is unchanged.

## 0.13.3 - "Faster SD card view"

- Kept the Coral Home Assistant app in version lockstep with the standard
  0.13.3 release, including the SD-card fixes on the activity page.

## 0.13.2 - "SD card playback"

- Kept the Coral Home Assistant app in version lockstep with the standard
  0.13.2 release, including the SD-card fixes on the timeline.

## 0.13.1 - "Security updates"

- Kept the Coral Home Assistant app in version lockstep with the standard
  0.13.1 release, including the updated image libraries.
- The Edge TPU runtime now comes from Google's release archive, because Google
  shut down the package repository used before.

## 0.13.0 - "Timeline, live wall & privacy"

- Kept the Coral Home Assistant app in version lockstep with the standard
  0.13.0 release, including the rebuilt timeline and live wall, low-resolution
  streams for live tiles, encrypted stream addresses, the site map, counting
  lines, and synchronized multi-camera playback.

## 0.12.0 - "Search, store & detect"

- Kept the Coral Home Assistant app in version lockstep with the standard
  0.12.0 release, including semantic clip search, richer local-AI clip metadata,
  WebDAV storage, additional notification channels, and the experimental Hailo
  backend for standalone deployments.

## 0.11.0 - "Redesigned & connected"

- Kept the Coral Home Assistant app in version lockstep with the standard
  0.11.0 release, including the redesigned home page, loading improvements,
  HomeKit integration, and bird's-eye view.

## 0.10.0 - "Automated backups"

- Kept the Coral Home Assistant app in version lockstep with the standard 0.10.0 release, including automated encrypted backups, retention, optional external replication, and backup status reporting.


## 0.9.8 - "Automated backups"

- Kept in version lockstep with the standard app's 0.9.8 release, including
  automated encrypted database backups, configurable schedules and retention,
  optional local or S3 replication, and backup execution status.

## 0.9.7 - "Diagnosis you can trust"

- Kept in version lockstep with the standard app's 0.9.7 release: fixes a race condition (issue #34) where the live-stream diagnosis message could be lost on a fast crash-and-retry. No Coral-specific changes in this release.

## 0.9.6 - "Coral, for real"

- Initial release of the Coral Edge TPU-accelerated Home Assistant app variant, built from
  `Dockerfile.coral`. Bundles `ai-edge-litert` (Google's maintained successor to
  `tflite-runtime`, which - like `pycoral` - never shipped a Linux wheel past Python 3.9,
  incompatible with this project's other pinned dependencies) and Google's
  `libedgetpu1-std` runtime, so the Coral backend actually works instead of reporting
  itself unavailable. Runs the exact same `requirements.txt` and Python version as the
  standard app. Requests `usb: true` for Coral USB Accelerator passthrough. `amd64` only,
  matching Coral accelerator hardware. The image builds, boots, and its Python-level Coral
  detection has been exercised without a real device attached - not yet verified against
  real Edge TPU hardware end to end. See this app's `DOCS.md`.
