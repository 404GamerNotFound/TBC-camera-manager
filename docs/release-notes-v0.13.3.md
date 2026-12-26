# TBC 0.13.3 - Faster SD card view

## Highlights

- SD-card recordings on the activity page now appear camera by camera as soon as each one answers.
  Before, a single slow or unreachable camera kept all of them invisible.
- The activity page and the timeline show an animation while SD cards are being read. The activity
  page also shows the progress and lists cameras that could not be read, with the reason.
- SD cards of cameras on the same recorder are read one after another, and a camera that does not
  answer is given up on after 60 seconds.

## Upgrade notes

- No configuration changes are needed when coming from 0.13.0 or newer.
- When updating from 0.12.0 or older, create a backup first: stream addresses are now encrypted in the
  database, and older versions cannot read them. See the [0.13.0 release notes](https://github.com/404GamerNotFound/TBC-camera-manager/releases/tag/v0.13.0).

## Full changelog

https://github.com/404GamerNotFound/TBC-camera-manager/compare/v0.13.2...v0.13.3
