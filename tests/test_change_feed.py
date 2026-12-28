from app.tbc.change_feed import ChangeFeed


def _types(events):
    return [(event["type"], event["camera_id"], event.get("detection_key")) for event in events]


def test_only_changed_detections_are_published():
    feed = ChangeFeed()
    start = feed.cursor
    feed.update_detections(1, [{"key": "person", "active": False}, {"key": "motion", "active": True}])
    feed.update_detections(1, [{"key": "motion", "active": True}])
    feed.update_detections(2, [{"key": "motion", "active": True}])
    feed.update_detections(1, [{"key": "motion", "active": False}])
    events, cursor, reset = feed.since(start)
    assert not reset
    assert _types(events) == [
        ("detection_started", 1, "motion"),
        ("detection_started", 2, "motion"),
        ("detection_ended", 1, "motion"),
    ]
    assert feed.since(cursor) == ([], cursor, False)


def test_unknown_or_outdated_cursor_resets():
    feed = ChangeFeed(max_events=2)
    start = feed.cursor
    for _ in range(3):
        feed.publish("recording_started", 1)
    for cursor in (None, "", "garbage", "other-1", start, f"{start.split('-')[0]}-99"):
        events, current, reset = feed.since(cursor)
        assert (events, reset) == ([], True)
        assert current == feed.cursor
    # Exactly the oldest buffered event is still reachable.
    events, _, reset = feed.since(f"{start.split('-')[0]}-1")
    assert len(events) == 2 and not reset
