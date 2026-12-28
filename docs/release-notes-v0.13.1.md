# TBC 0.13.1 - Security updates

## Highlights

- Updated Pillow to 13 and the bundled pip to 26.3.1. This fixes several known vulnerabilities, five
  of them critical, in image decoding and in packages that pip brings along. Updating is recommended.
- Fixed the Coral image build. Google shut down its package repository, so the same Edge TPU runtime
  now comes from Google's release archive, pinned by checksum.

## Upgrade notes

- No configuration changes are needed when coming from 0.13.0.
- When updating from 0.12.0 or older, create a backup first: stream addresses are now encrypted in the
  database, and older versions cannot read them. See the [0.13.0 release notes](https://github.com/404GamerNotFound/TBC-camera-manager/releases/tag/v0.13.0).

## Full changelog

https://github.com/404GamerNotFound/TBC-camera-manager/compare/v0.13.0...v0.13.1
