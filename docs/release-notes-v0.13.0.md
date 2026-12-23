# TBC 0.13.0 - Timeline, live wall & privacy

## Highlights

- Rebuilt the timeline around a fixed playhead: drag to scrub, zoom from 24 hours to 5 minutes,
  preview images on hover, jumps between events, and adjustable playback speed.
- Rebuilt the live wall. Selecting a camera enlarges it while the others keep playing beside it, and
  every viewer can choose the number of columns.
- Small live tiles use the camera's low-resolution stream when it has one; the enlarged camera
  switches to full quality without a gap.
- Live streams start only when someone watches and stop about 90 seconds after the last viewer left.
  The live page opens immediately with the last preview images.
- New look for both built-in themes, an icon bar on desktop, and bottom navigation on phones.
- Several clips can be selected at once to download, lock, unlock, or delete them. Destructive
  actions now always ask for confirmation.
- Added a site map with camera markers on a floor plan, synchronized playback of several cameras,
  counting lines, a detection heatmap, and a health history per camera.
- Stream addresses, which usually contain the camera password, are now encrypted in the database.
- Slow storage destinations and unreachable cameras no longer hold up live view and other cameras.

## Upgrade notes

- **Create a backup before updating.** Existing databases migrate automatically, but older versions
  cannot read the encrypted stream addresses, so going back requires that backup.
- Keep `TBC_SECRET_KEY` unchanged. Without it, camera passwords and stream addresses cannot be read.
- ONVIF cameras report their low-resolution stream at the next camera check. For other cameras, enter
  it in the camera's **Connection** settings.

## Full changelog

https://github.com/404GamerNotFound/TBC-camera-manager/compare/v0.12.0...v0.13.0
