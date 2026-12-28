# TBC - TB Camera

[![Docker Pulls](https://img.shields.io/badge/dynamic/json?url=https%3A%2F%2Fghcr-badge.elias.eu.org%2Fapi%2F404gamernotfound%2Ftbc-camera-manager%2Ftbc-camera-manager&query=downloadCount&style=for-the-badge&logo=docker&logoColor=white&label=Docker%20Pulls&color=blue)](https://github.com/404GamerNotFound/TBC-camera-manager/pkgs/container/tbc-camera-manager)
[![HA Installs](https://img.shields.io/badge/dynamic/json?url=https%3A%2F%2Fghcr-badge.elias.eu.org%2Fapi%2F404gamernotfound%2Ftbc-camera-manager%2Ftbc-camera-manager-ha&query=downloadCount&style=for-the-badge&logo=homeassistant&logoColor=white&label=HA%20Installs&color=blue)](https://github.com/404GamerNotFound/TBC-camera-manager/pkgs/container/tbc-camera-manager-ha)
[![Stars](https://img.shields.io/github/stars/404GamerNotFound/TBC-camera-manager?style=for-the-badge&logo=github&logoColor=white&label=Stars&color=blue)](https://github.com/404GamerNotFound/TBC-camera-manager/stargazers)
[![Sponsors](https://img.shields.io/github/sponsors/404GamerNotFound?style=for-the-badge&logo=github&logoColor=white&label=Sponsors&color=blue)](https://github.com/sponsors/404GamerNotFound)
[![PayPal](https://img.shields.io/badge/PayPal-ME-blue?style=for-the-badge&logo=paypal&logoColor=white)](https://www.paypal.com/paypalme/TonyBrueser)
[![Revolut](https://img.shields.io/badge/Revolut-ME-blue?style=for-the-badge&logo=revolut&logoColor=white)](https://revolut.me/tony1995)

TBC is a self-hosted, modular camera manager. It brings cameras from different vendors into one web interface for live view, recording, playback, and local AI detection, and runs with Docker or as a Home Assistant app.

![Camera overview with status tiles and preview images](images/readme/cameras-dashboard.jpg)

- **Live wall** with HLS, optional sub-second WebRTC, and one enlarged camera next to the others
- **Timeline** for scrubbing through continuous footage, events, and SD-card clips
- **Event and continuous recording** to local, NAS, S3-compatible, or WebDAV storage
- **Local AI detection** of people, vehicles, and animals, with zones, counting lines, and heatmaps
- **Plugins** for Reolink, Aqara, TP-Link/Tapo, Axis, Foscam, Hikvision, Dahua (including Amcrest/Annke OEM devices), UniFi Protect, SONOFF, and X-Sense, plus built-in generic ONVIF and RTSP-only profiles
- **Integrations** with Home Assistant, MQTT, HomeKit, a REST API, and MCP
- **User roles**, two-factor authentication, an audit log, and encrypted camera credentials

The interface is available in 29 languages, with English as the default.

*The screenshots show a computer-generated demo property. They contain no real camera footage.*

## Contents

- [Themes and mobile view](#themes-and-mobile-view)
- [Quick start](#quick-start)
- [Home Assistant OS](#home-assistant-os)
- [Portainer installation](#portainer-installation)
- [Adding cameras](#adding-cameras)
- [Live view](#live-view)
- [Recordings and playback](#recordings-and-playback)
- [AI detection](#ai-detection)
- [Operations](#operations)
- [Integrations](#integrations)
- [Technical architecture](#technical-architecture)
- [Development](#development)

## Themes and mobile view

### Dark theme

TBC ships with a light theme (`standard`) and a dark theme (`midnight`). **Auto** follows the appearance setting of the device.

![Camera overview in the Midnight theme](images/readme/midnight-dashboard.jpg)

| Live view | Timeline |
| --- | --- |
| ![Live view in the Midnight theme](images/readme/midnight-live.jpg) | ![Timeline in the Midnight theme](images/readme/midnight-timeline.jpg) |

### On the phone

| Cameras | Live | Timeline | Clips |
| --- | --- | --- | --- |
| ![Camera overview on a phone](images/readme/mobile-cameras.jpg) | ![Live view on a phone](images/readme/mobile-live.jpg) | ![Timeline on a phone](images/readme/mobile-timeline.jpg) | ![Clips on a phone](images/readme/mobile-clips.jpg) |

## Quick start

```bash
cp .env.example .env
docker compose up --build
```

Open the web interface at <http://localhost:8732>.

Default values from `docker-compose.yml`:

- Username: `admin`
- Password: `bitte-aendern`
- Web port: `8732`
- Database: `/data/tbc.sqlite3` in the `tbc-data` Docker volume
- Recordings: `/recordings` in the `tbc-recordings` Docker volume
- Live HLS buffer: `/tmp/tbc-live`
- Imported camera plugins: `/data/camera-modules`
- Imported cloud plugins: `/data/cloud-modules`
- Imported network plugins: `/data/network-modules`
- Imported design themes: `/data/design-themes`
- Dashboard snapshots: `/data/dashboard-snapshots`, refreshed every 600 seconds by default

Change `TBC_ADMIN_PASSWORD` and `TBC_SECRET_KEY` in `.env` before using TBC outside a test environment. Keep `TBC_SECRET_KEY` safe: without it, stored camera passwords, stream addresses, and backups cannot be read. Set `TBC_PUBLIC_BASE_URL` when webhooks or Home Assistant notifications should include links to clips and snapshots.

All variables are described in [docs/deployment.md](docs/deployment.md#environment-variables).

### Prebuilt image

Every tagged release also publishes a multi-arch (`amd64`/`aarch64`) image to GHCR, so `docker compose up --build` above can be skipped in favor of a plain pull - useful for Swarm stacks too, which ignore local `build` instructions:

```bash
docker pull ghcr.io/404gamernotfound/tbc-camera-manager:latest
docker run -d --name tbc-camera-manager -p 8732:8732 \
  -e TBC_ADMIN_PASSWORD=<strong-password> -e TBC_SECRET_KEY=<long-random-string> \
  -v tbc-data:/data -v tbc-recordings:/recordings \
  ghcr.io/404gamernotfound/tbc-camera-manager:latest
```

Or point `docker-compose.yml` at it directly by replacing its `image:`/`build:` lines with `image: ghcr.io/404gamernotfound/tbc-camera-manager:latest` and removing `build: .`. Tags follow the release: `latest`, `<major>.<minor>`, and the exact `<version>` (e.g. `0.14.0`).

The pull-count badge above (via the third-party [ghcr-badge](https://github.com/eliasbenb/ghcr-badge) service) counts image pulls, not unique installs - CI runs, image updates, and re-pulls all add up, and it only covers this plain Docker image, not the separate Home Assistant app images.

## Home Assistant OS

This repository is also a Home Assistant app repository. In Home Assistant, open `Settings → Apps → App store`, open the repository menu, and add:

```text
https://github.com/404GamerNotFound/TBC-camera-manager
```

The app uses the same application image as the regular Docker deployment and supports `amd64` and `aarch64`. Application data is stored in the private Home Assistant app directory, while recordings are written to `/media/tbc-camera-manager`. Set an administrator password in the app configuration before the first start.

See [`tbc_camera_manager/DOCS.md`](tbc_camera_manager/DOCS.md) for configuration options, persistence, MQTT, and implementation details.

## Portainer installation

Portainer should build this project as a standalone stack from its Git repository. The Compose stack contains `build: .`; pasting only the Compose file into the web editor omits the Dockerfile, application code, and `requirements.txt` from the build context.

1. Open `Stacks` in Portainer and select `Add stack`.
2. Select `Repository` or `Git repository` as the build method.
3. Enter the repository URL and branch, and use `docker-compose.yml` as the Compose path.
4. Configure at least:

   ```text
   TBC_ADMIN_USERNAME=admin
   TBC_ADMIN_PASSWORD=<strong-password>
   TBC_SECRET_KEY=<long-random-string>
   TBC_PORT=8732
   ```

5. Optionally set `TBC_PUBLIC_BASE_URL=https://your-hostname`.
6. Deploy the stack and open `http://<docker-host>:8732`.

Do not deploy it as a Swarm stack unless you use a prebuilt registry image, because Docker Swarm ignores local `build` instructions. Add bind mounts to `docker-compose.yml` when recordings should be stored on a NAS or host directory, then register the container path under `Storage` in TBC.

## Adding cameras

`Add camera` first asks whether the camera is local or comes from a cloud account.

- A local camera is configured with an installed camera module, host/IP, ports, and credentials.
- A cloud account connects to a vendor account and discovers its cameras automatically.

The selected module determines which vendor API is queried and which capabilities are exposed.

![Choosing between a local camera and a cloud account](images/readme/add-camera.jpg)

### Camera details

The detail page of a camera shows its device data and a health history, and holds the settings for recording, AI detection, controls, and connection. Which tabs appear depends on the camera module.

![Camera detail page with health history](images/readme/camera-overview.jpg)

Where the camera and module support it, the **Controls** tab offers pan/tilt/zoom, presets, image settings, floodlight, siren, and more.

![PTZ controls and presets](images/readme/camera-controls.jpg)

### Site map

Upload a floor plan or site photo and place your cameras on it. Each marker shows the current status and opens the camera.

![Site map with camera markers](images/readme/site-map.jpg)

### Camera modules

The web interface and camera routes use a vendor-independent `CameraModule` interface. Modules declare support for live view, event recording, detections, multi-channel devices, controls, firmware operations, and camera archives.

Camera plugin ZIP files can be imported and exported under `Admin → Camera plugins`. Imported packages are persisted under `TBC_CAMERA_MODULES_PATH` and become available immediately. Standard public repositories can be registered under `Admin → External sources`. See [docs/plugin-sources.md](docs/plugin-sources.md) and [docs/camera-modules.md](docs/camera-modules.md).

Existing databases are migrated automatically. Legacy cameras are assigned the `reolink` module.

Notable profiles:

- `standard_onvif` uses only ONVIF device information, media profiles, event definitions, and stream URIs reported by the camera.
- `rtsp_only` accepts a complete RTSP/RTSPS URL and skips ONVIF entirely.
- `tplink` supports TP-Link/Tapo cameras through ONVIF Profile S and RTSP, with ONVIF port `2020` and RTSP port `554` as defaults.
- `aqara` checks ONVIF-compatible Aqara cameras on port `5000` and the local RTSP channel `/ch1` on port `8554`.
- `axis`, `foscam`, `hikvision`, and `dahua` use ONVIF and vendor-typical RTSP fallbacks. The Dahua module also covers common Amcrest and Annke OEM devices.
- `ubiquiti` and `sonoff` use complete stream URLs generated by UniFi Protect or eWeLink.

Credentials embedded in RTSP/RTSPS URLs are always rendered as `***:***` in forms, status messages, and detail views.

![Installed camera plugins](images/readme/camera-plugins.jpg)

### Cloud accounts

Cloud plugins are separate from camera modules. A cloud plugin signs in once, lists the cameras associated with the account, and imports selected devices as regular TBC cameras. Imported cameras then use the same live-view and control infrastructure as local cameras.

Cloud plugins are managed under `Admin → Cloud providers`; actual accounts are managed from the camera setup flow. Providers may request a verification code through a dedicated 2FA page.

The standard repositories include:

- `unifi_protect` for local controllers and the `ui.com` cloud console
- `eufy` with email verification-code support
- `ewelink` for the official CoolKit Open Platform API
- X-Sense accounts
- `google` for Nest cameras/doorbells via the official Smart Device Management API (inventory only - no stream URL, see [docs/cloud-accounts.md](docs/cloud-accounts.md))

See [docs/cloud-accounts.md](docs/cloud-accounts.md).

### External sources, updates, and plugin tests

Public GitHub repositories can be registered as plugin sources instead of uploading ZIP files manually. The standard repositories for camera, cloud, and network plugins are preconfigured and can be installed directly under `Admin → External sources`.

![Standard plugin repositories](images/readme/external-sources.jpg)

Synchronization downloads and validates the current branch, tag, or subdirectory through the same safety checks as uploaded packages. TBC checks registered sources hourly by comparing commit SHAs and lists available updates under `Admin → Updates`.

Camera and cloud plugins may include a `tests/` directory. These tests can be run directly from the corresponding plugin administration page. Ready-to-install templates are available for camera plugins, cloud plugins, and themes.

### Network accounts

Network plugins read clients from a router or controller, such as UniFi Network or AVM FRITZ!Box. Map a camera to its MAC address to see whether it is online, how it is connected, and its signal strength. See [docs/network-accounts.md](docs/network-accounts.md).

### NVRs and multiple channels

When a module reports multiple channels, TBC stores them individually. Channels can be renamed, disabled, and started independently in live view. Disabled channels do not produce active detections or recordings. Camera controls retain their channel association.

### Design themes

Design themes are isolated packages containing a manifest, stylesheets, metadata, and images, but no executable code. Theme ZIP files can be imported, exported, activated, and removed under `Admin → Design`.

Imported themes are persisted under `TBC_THEME_MODULES_PATH`. Built-in themes cannot be overwritten or removed, and the active theme cannot be removed. See [docs/design-themes.md](docs/design-themes.md).

### Dashboard snapshots

For each enabled camera with a known stream, TBC uses `ffmpeg` to generate a JPEG preview. The protected cache is refreshed at the configured interval. The snapshot route applies the same authentication and per-camera authorization checks as detail and live views.

Configure the location and interval with `TBC_DASHBOARD_SNAPSHOTS_PATH` and `TBC_DASHBOARD_SNAPSHOT_INTERVAL_SECONDS`.

## Live view

The live wall opens immediately with the last preview images and starts the streams. Selecting a camera enlarges it while the others keep playing beside it. The address includes the enlarged camera, so the view can be bookmarked.

![Live wall with six cameras and detection boxes](images/readme/live-wall.jpg)

![Enlarged camera with detection boxes](images/readme/live-focus.jpg)

- Administrators set the default layout: columns, tile order and size, and optional page rotation. Each viewer can choose their own number of columns.
- Small tiles use the camera's low-resolution stream when it has one. The enlarged camera switches to full quality.
- Streams run only while someone is watching and stop about 90 seconds after the last viewer left.
- Full screen turns the wall into a kiosk view. PTZ controls appear on the enlarged camera.

### WebRTC (go2rtc)

HLS has a 5-10 second glass-to-glass delay, which is fine for a quick check but too slow for "who's at the door right now". TBC bundles [go2rtc](https://github.com/AlexxIT/go2rtc) as an optional, self-managed alternative that delivers sub-second WebRTC live view.

- **Enable it**: administrators find the "Enable WebRTC (go2rtc)" checkbox in the layout settings of the Live page. Toggling it starts or stops the bundled go2rtc process immediately, no restart required. An explanation of the HLS and WebRTC tradeoffs sits next to the checkbox.
- **Choose it**: once enabled by an admin, every viewer gets a per-camera HLS/WebRTC switch on the live wall. The choice is remembered per browser (`localStorage`), so different viewers can make different tradeoffs on the same tile. A tile that fails to reach a connected WebRTC state within 5 seconds - or drops later - automatically falls back to HLS.
- **Networking**: go2rtc's own HTTP API stays bound to `127.0.0.1` inside the container and is never exposed. Only its WebRTC media port, `8555/tcp+udp`, is published (see `docker-compose.yml` and the Home Assistant add-on manifest) and only needs to be reachable by clients actually using WebRTC.

### Birdseye and synchronized playback

Birdseye combines up to 16 cameras into a single video stream, for example for a Home Assistant card or a TV. It is off by default because it continuously re-encodes every selected camera.

Its **Playback** view scrubs the recordings of up to nine cameras together on one shared timeline. Synchronization is best-effort, not frame-accurate.

![Recordings of six cameras on one shared timeline](images/readme/birdseye-playback.jpg)

## Recordings and playback

TBC supports event recordings and continuous recording. Configurable values include the storage destination, minimum duration, pre-roll, post-roll, cooldown between clips, snapshots, and event types.

### Timeline

The timeline combines continuous footage, event clips, and optional SD-card recordings of one camera and day. Drag to scrub, zoom from 24 hours to 5 minutes, jump between events, and change the playback speed. Playback continues across recordings, and switching the camera keeps the selected moment.

![Timeline playing a person event](images/readme/timeline.jpg)

### Activity

The activity page shows the events of all cameras for one day, filtered by person, vehicle, animal, motion, or other. Selecting an event opens the timeline at that moment.

![Events of all cameras on one day](images/readme/activity.jpg)

### Clips

The clip browser filters by camera, event, date, detected type, and vehicle color. Several clips can be selected at once to download them as a ZIP file, lock, unlock, or delete them. Locked clips are protected from deletion and retention cleanup.

![Clip browser](images/readme/clips.jpg)

**Semantic search** can rank clips by a description such as "silver van in the driveway". It is off by default, runs locally, and downloads a model of about 600 MB on first use.

### SD card and camera archive

For supported cameras, the `SD card` area reads recordings directly from the camera or NVR, filtered by camera, channel, stream, and date. SD-card clips can also be shown on the timeline and the activity page. Viewer accounts see only archives belonging to assigned cameras. Camera-side files are not imported into TBC and are not affected by its retention rules.

### Storage destinations

- A local or mounted container path such as `/recordings` or `/recordings/nas`, including SMB and NFS shares mounted into the container
- S3-compatible object storage
- WebDAV

### Retention and storage explorer

Administrators can create retention rules globally, per camera, or per event type. Rules may delete recordings after a maximum age or when a size limit is exceeded. Storage destinations can also define their own age and size limits.

The storage explorer shows free space, usage by camera and event, and a cleanup preview. The same preview logic is used by manual cleanup and the hourly background cleanup.

![Storage explorer](images/readme/storage-explorer.jpg)

## AI detection

Local AI detection identifies people, vehicles, and animals independently of events reported by the camera. It runs on the CPU by default. Separately built images provide CUDA, Coral Edge TPU, or experimental Hailo-8/8L runtimes; see `Dockerfile.gpu`, `Dockerfile.coral`, `Dockerfile.hailo`, and [docs/deployment.md](docs/deployment.md#cpu-cuda-coral-and-hailo-images).

Each camera has its own backend, sample rate, confidence threshold, and zones. Zones can include or exclude an area, report loitering, or count crossings of a line in each direction. A heatmap shows where detections concentrate.

| Detection zones | Detection heatmap |
| --- | --- |
| ![Two zones drawn on the driveway camera](images/readme/ai-zones.jpg) | ![Heatmap on the driveway camera](images/readme/ai-heatmap.jpg) |

Optional face and license-plate recognition also runs locally and is disabled by default. Local audio detection for barking, breaking glass, and smoke alarms requires a model you configure yourself.

## Operations

### Health monitoring

Health checks cover camera status, stream readability through `ffprobe`, local storage destinations, and MQTT connectivity. Status changes are stored as health events. Checks run in the background and can also be triggered from the web interface.

![Performance and health status](images/readme/health.jpg)

### Notifications

Notification channels include webhooks, Telegram, SMTP email, Pushover, Home Assistant Notify, ntfy, Gotify, Slack, Discord, Matrix, and Signal. Channels can include snapshots and clip links where supported, and can be restricted to selected events. Automations can send a notification for specific cameras, events, or recognized faces and license plates.

### Users and roles

- `admin` can manage cameras, storage, MQTT, users, plugins, settings, and recordings.
- `viewer` can access only explicitly assigned cameras and their recordings.

Accounts can be protected with two-factor authentication. The audit log records administrative actions.

### Backup and restore

`Admin → Backup & restore` creates database archives on demand or on a schedule. Recordings and plugin packages are not included. See [docs/operations.md](docs/operations.md#backup-and-restore).

## Integrations

### MQTT and Home Assistant

TBC publishes camera and detection states under the configured MQTT topic prefix and can publish Home Assistant discovery messages, including instant per-detection motion `binary_sensor`s and PTZ/light/siren controls where the camera module supports them. Recording events such as `recording_started`, `recording_finished`, and `recording_failed` are also published.

The REST API and MCP interface are configured under `Admin → API access`. See [docs/api.md](docs/api.md) and [docs/mcp.md](docs/mcp.md). A token created there with **Allow control** checked can also change camera/detection settings and start a live stream through the API - the basis for the integration below.

For a richer Home Assistant experience - cameras with live streaming, instant detection sensors and events, camera controls and PTZ, recordings in the media browser, recognized faces and license plates, and TBC's settings - install the official **[TBC Home Assistant integration](https://github.com/404GamerNotFound/TBC-ha_integration)** (installable through HACS). It covers what the MQTT discovery above offers too, so you only need one of the two.

### HomeKit

Selected cameras can be exposed to the Apple Home app for live view. This requires host networking and is not supported in the Home Assistant app. See [docs/operations.md](docs/operations.md#homekit).

## Technical architecture

- Web server: FastAPI with Jinja2 templates
- Persistence: SQLite, normally at `/data/tbc.sqlite3`
- Authentication: signed cookie sessions and PBKDF2-SHA256 password hashes
- ONVIF: `onvif-zeep` for device, media, and event probes
- Reolink: `reolink-aio` for model-specific AI state, PTZ presets, archives, and firmware operations
- Recording: `ffmpeg`, pre-roll ring-buffer segments, and optional S3 (`boto3`) or WebDAV uploads
- Live view: authenticated HLS playlists and segments generated by `ffmpeg`, plus an optional bundled `go2rtc` process for WebRTC (WHEP signaling proxied through an authenticated route; media flows directly between browser and go2rtc on port `8555`)
- Snapshots: atomic JPEG replacement managed by `DashboardSnapshotManager`
- Debug log: in-memory ring buffer for application and `ffmpeg` messages
- Retention: `app/tbc/maintenance.py`
- Notifications: `app/tbc/notifications.py`
- Health monitoring: `app/tbc/health.py`
- MQTT: `paho-mqtt` with optional Home Assistant discovery
- Deployment: Dockerfile, Docker Compose, and Home Assistant app packaging
- Health endpoint: `/healthz`

## Development

The complete documentation is maintained in [`docs/`](docs/README.md) and is also available from
the **Docs** link in the footer of a running TBC instance. It includes the user guide, operations,
deployment, API/MCP references, and plugin-development contracts.

```bash
pytest -q
python -m unittest discover -s tests
python -m compileall app tests
ruff check app tests
docker compose config
```

Run `pytest -q --cov --cov-report=term-missing` (needs `pytest-cov`, see
[`.github/requirements-ci.txt`](.github/requirements-ci.txt)) to see per-file coverage; CI enforces a
50% floor via `--cov-fail-under=50` (see [`.coveragerc`](.coveragerc) for scope/exclusions).

## License

TBC is licensed under the [MIT License](LICENSE).
