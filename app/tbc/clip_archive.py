"""Streams several clips as one ZIP file.

Nothing is buffered on disk or held in memory: a selection can be many gigabytes, far
more than a small server has free, so each clip is read from its storage and passed on
in chunks. Clips are stored uncompressed because video does not shrink any further.
"""
from __future__ import annotations

import logging
import zipfile
from collections.abc import Iterator
from pathlib import Path
from typing import Any

from .recording import s3_download, webdav_download

LOGGER = logging.getLogger(__name__)
CHUNK_SIZE = 1024 * 1024
MISSING_LIST_NAME = "not-available.txt"


class _StreamBuffer:
    """Write-only, unseekable target; zipfile then writes sizes after each entry."""

    def __init__(self) -> None:
        self._parts: list[bytes] = []

    def write(self, data: bytes) -> int:
        self._parts.append(bytes(data))
        return len(data)

    def flush(self) -> None:
        pass

    def take(self) -> bytes:
        data = b"".join(self._parts)
        self._parts.clear()
        return data


def _read_file(path: Path) -> Iterator[bytes]:
    # Opened eagerly by the caller's first next(), so a vanished file counts as missing.
    with path.open("rb") as handle:
        while chunk := handle.read(CHUNK_SIZE):
            yield chunk


def _open_clip(recording: dict[str, Any]) -> tuple[bytes, Iterator[bytes]] | None:
    """First chunk plus the rest, or None. Reading the first chunk up front finds an
    unreachable clip before its entry has been started in the archive."""
    local_path = recording.get("local_path")
    if local_path and Path(local_path).exists():
        chunks = _read_file(Path(local_path))
    else:
        result = s3_download(recording) or webdav_download(recording)
        if not result:
            return None
        chunks = result[0]
    return next(chunks, b""), chunks


def _entry_name(recording: dict[str, Any], used: set[str]) -> str:
    name = str(recording.get("file_name") or "clip.mp4").replace("\\", "_").replace("/", "_")
    if name.lower() in used:
        path = Path(name)
        name = f"{path.stem}-{recording['id']}{path.suffix}"
    used.add(name.lower())
    return name


def stream_clips(recordings: list[dict[str, Any]]) -> Iterator[bytes]:
    buffer = _StreamBuffer()
    used = {MISSING_LIST_NAME}
    missing: list[str] = []
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_STORED) as archive:  # type: ignore[arg-type]
        for recording in recordings:
            name = _entry_name(recording, used)
            try:
                clip = _open_clip(recording)
            except Exception:
                LOGGER.warning("Clip %s could not be read for the ZIP download", recording.get("id"), exc_info=True)
                clip = None
            if clip is None:
                missing.append(name)
                continue
            first, rest = clip
            # An error from here on aborts the download: the browser reports it as failed,
            # which is better than a complete-looking archive with a truncated video.
            with archive.open(name, "w", force_zip64=True) as entry:
                entry.write(first)
                yield buffer.take()
                for chunk in rest:
                    entry.write(chunk)
                    yield buffer.take()
        if missing:
            archive.writestr(MISSING_LIST_NAME, "\n".join(missing) + "\n")
    yield buffer.take()
