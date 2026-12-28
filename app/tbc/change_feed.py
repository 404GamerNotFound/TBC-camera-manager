"""In-memory feed of camera events for API clients that want to react immediately.

Clients long-poll `GET /api/v1/events` with the cursor of the last event they saw. The
feed is deliberately not persisted: it only bridges the seconds between two polls of the
regular state, so after a restart (new `boot id`) a client simply reads the state again.
"""
from __future__ import annotations

import secrets
import threading
from collections import deque
from datetime import datetime, timezone
from typing import Any, Iterable

MAX_EVENTS = 500


class ChangeFeed:
    def __init__(self, max_events: int = MAX_EVENTS) -> None:
        # Recognition and recording publish from worker threads.
        self._lock = threading.Lock()
        self._boot_id = secrets.token_hex(4)
        self._sequence = 0
        self._events: deque[dict[str, Any]] = deque(maxlen=max_events)
        self._active: dict[tuple[int, str], bool] = {}

    @property
    def cursor(self) -> str:
        with self._lock:
            return self._cursor(self._sequence)

    def _cursor(self, sequence: int) -> str:
        return f"{self._boot_id}-{sequence}"

    def publish(self, event_type: str, camera_id: int, **data: Any) -> None:
        with self._lock:
            self._append(event_type, camera_id, data)

    def _append(self, event_type: str, camera_id: int, data: dict[str, Any]) -> None:
        self._sequence += 1
        self._events.append(
            {
                **data,
                "id": self._sequence,
                "type": event_type,
                "camera_id": int(camera_id),
                "created_at": datetime.now(timezone.utc).isoformat(timespec="milliseconds"),
            }
        )

    def update_detections(self, camera_id: int, detections: Iterable[dict[str, Any]]) -> None:
        """Publish only the detections whose active state changed since the last call."""
        with self._lock:
            for detection in detections:
                detection_key = str(detection.get("key") or "")
                if not detection_key:
                    continue
                active = bool(detection.get("active"))
                state_key = (int(camera_id), detection_key)
                if self._active.get(state_key, False) == active:
                    continue
                self._active[state_key] = active
                self._append(
                    "detection_started" if active else "detection_ended",
                    camera_id,
                    {"detection_key": detection_key, "source": detection.get("source")},
                )

    def since(self, cursor: str | None) -> tuple[list[dict[str, Any]], str, bool]:
        """Returns (events, new cursor, reset).

        `reset` tells the client that events may have been missed (first call, restart of
        TBC, or a cursor older than the buffer) and that it should read the state again.
        """
        with self._lock:
            current = self._cursor(self._sequence)
            boot_id, _, raw_sequence = (cursor or "").partition("-")
            if boot_id != self._boot_id or not raw_sequence.isdecimal():
                return [], current, True
            sequence = int(raw_sequence)
            oldest = self._events[0]["id"] if self._events else self._sequence + 1
            if sequence > self._sequence or sequence < oldest - 1:
                return [], current, True
            return [dict(event) for event in self._events if event["id"] > sequence], current, False


CHANGE_FEED = ChangeFeed()
