# TBC 0.14.1 - Dependency updates

## Highlights

- Updated FastAPI, Starlette, cryptography, aiohttp, boto3, packaging, HAP-python and tokenizers.
- Updated ONNX Runtime for the CPU and optional GPU builds.
- Updated the optional NVIDIA CUDA base image to 13.5.1 with cuDNN.
- Updated additional Python and test dependencies carried forward from the latest main branch.
- Synchronized the application version and both Home Assistant OS app versions.

## Upgrade notes

No configuration changes are required when upgrading from 0.14.0. The optional CUDA build is not part of the standard published image or CI container build; verify its CUDA provider on the target GPU before production use.

Full changelog: https://github.com/404GamerNotFound/TBC-camera-manager/compare/v0.14.0...v0.14.1
