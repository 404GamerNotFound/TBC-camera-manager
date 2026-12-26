# TBC 0.13.2 - SD card playback

## Highlights

- Fixed SD-card clips not being playable on the timeline when TBC had its own recording of the same
  moment. Clicking the strip below the track now plays the clip from the SD card.
- The timeline now shows whether the SD card is being read, is empty, or why reading it failed.
  Switching the SD card off and on tries again.

## Upgrade notes

- No configuration changes are needed when coming from 0.13.0 or 0.13.1.
- When updating from 0.12.0 or older, create a backup first: stream addresses are now encrypted in the
  database, and older versions cannot read them. See the [0.13.0 release notes](https://github.com/404GamerNotFound/TBC-camera-manager/releases/tag/v0.13.0).

## Full changelog

https://github.com/404GamerNotFound/TBC-camera-manager/compare/v0.13.1...v0.13.2
