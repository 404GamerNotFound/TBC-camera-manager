import sqlite3
import unittest
from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory

from app.tbc import database

MAIN = "rtsp://admin:geheim-1@192.0.2.10/main"
SUB = "rtsp://admin:geheim-1@192.0.2.10/sub"


class StreamAddressEncryptionTests(unittest.TestCase):
    def setUp(self):
        self.addCleanup(database.configure_encryption, database._ENCRYPTION_KEY)
        temp_dir = TemporaryDirectory()
        self.addCleanup(temp_dir.cleanup)
        self.path = str(Path(temp_dir.name) / "tbc.db")

    def _fill(self):
        database.initialize(self.path)
        self.camera_id = database.create_camera(
            self.path, name="Cam", host="192.0.2.10", onvif_port=80, http_port=80,
            username="admin", password="geheim-1", manual_stream_uri=MAIN,
        )
        database.update_camera_connection(
            self.path, self.camera_id, name="Cam", host="192.0.2.10", onvif_port=80, http_port=80,
            username="admin", manual_stream_uri=MAIN, manual_substream_uri=SUB,
        )
        database.update_camera_probe(
            self.path, self.camera_id, status="ok", message="", stream_uri=MAIN, substream_uri=SUB
        )
        database.upsert_camera_channels(
            self.path, self.camera_id,
            [{"channel_index": 0, "name": "Lens 1", "stream_uri": MAIN, "substream_uri": SUB}],
        )

    def _assert_readable(self):
        cameras = [
            database.get_camera(self.path, self.camera_id),
            *database.list_cameras(self.path),
        ]
        for camera in cameras:
            self.assertEqual(camera["password"], "geheim-1")
            self.assertEqual((camera["manual_stream_uri"], camera["stream_uri"]), (MAIN, MAIN))
            self.assertEqual((camera["manual_substream_uri"], camera["substream_uri"]), (SUB, SUB))
        channel = database.list_camera_channels(self.path, self.camera_id)[0]
        single = database.get_camera_channel(self.path, channel["id"])
        self.assertEqual(single["camera_stream_uri"], MAIN)
        grouped = database.list_camera_channels_for_cameras(self.path, [self.camera_id])[self.camera_id][0]
        for row in (channel, single, grouped):
            self.assertEqual((row["stream_uri"], row["substream_uri"]), (MAIN, SUB))

    def _file_content(self):
        with closing(sqlite3.connect(self.path)) as db:
            db.execute("PRAGMA wal_checkpoint(TRUNCATE)")
        return b"".join(file.read_bytes() for file in Path(self.path).parent.iterdir())

    def test_new_addresses_are_stored_encrypted(self):
        database.configure_encryption("test-key")
        self._fill()
        self._assert_readable()
        self.assertNotIn(b"geheim-1", self._file_content())

    def test_existing_addresses_are_encrypted_on_startup(self):
        database.configure_encryption(None)
        self._fill()
        self.assertIn(b"geheim-1", self._file_content())

        database.configure_encryption("test-key")
        self._assert_readable()
        database.initialize(self.path)
        self._assert_readable()
        self.assertNotIn(b"geheim-1", self._file_content())

        before = self._file_content()
        database.initialize(self.path)
        self.assertEqual(before, self._file_content())

    def test_a_failed_check_keeps_the_addresses(self):
        database.configure_encryption("test-key")
        self._fill()
        database.update_camera_probe(self.path, self.camera_id, status="error", message="offline")
        self._assert_readable()


if __name__ == "__main__":
    unittest.main()
