import tempfile
import unittest

from app.tbc import database


class HealthHistoryDatabaseTests(unittest.TestCase):
    def setUp(self):
        self._tempfile = tempfile.NamedTemporaryFile(suffix=".sqlite3")
        self.db_path = self._tempfile.name
        database.initialize(self.db_path)
        self.camera_id = database.create_camera(
            self.db_path, name="Garten", host="192.0.2.30", onvif_port=8000, http_port=80, username="a", password="b"
        )

    def tearDown(self):
        self._tempfile.close()

    def test_insert_and_list_returns_one_bucket_for_a_single_sample(self):
        database.insert_camera_health_sample(
            self.db_path, self.camera_id, status="ok", cpu_percent=12.5, codec_rate=1000.0, net_throughput=500.0
        )
        history = database.list_camera_health_history(self.db_path, self.camera_id, since="2000-01-01", bucket_seconds=3600)
        self.assertEqual(len(history), 1)
        bucket = history[0]
        self.assertEqual(bucket["avg_cpu_percent"], 12.5)
        self.assertEqual(bucket["avg_codec_rate"], 1000.0)
        self.assertEqual(bucket["avg_net_throughput"], 500.0)
        self.assertEqual(bucket["error_count"], 0)
        self.assertEqual(bucket["sample_count"], 1)

    def test_error_status_samples_count_toward_error_count(self):
        database.insert_camera_health_sample(
            self.db_path, self.camera_id, status="error", cpu_percent=None, codec_rate=None, net_throughput=None
        )
        database.insert_camera_health_sample(
            self.db_path, self.camera_id, status="ok", cpu_percent=None, codec_rate=None, net_throughput=None
        )
        history = database.list_camera_health_history(self.db_path, self.camera_id, since="2000-01-01", bucket_seconds=3600)
        self.assertEqual(len(history), 1)
        self.assertEqual(history[0]["error_count"], 1)
        self.assertEqual(history[0]["sample_count"], 2)

    def test_null_metrics_do_not_break_averaging(self):
        database.insert_camera_health_sample(
            self.db_path, self.camera_id, status="ok", cpu_percent=None, codec_rate=None, net_throughput=None
        )
        history = database.list_camera_health_history(self.db_path, self.camera_id, since="2000-01-01", bucket_seconds=3600)
        self.assertIsNone(history[0]["avg_cpu_percent"])

    def test_since_filter_excludes_older_samples(self):
        with database.connect(self.db_path) as db:
            db.execute(
                "INSERT INTO camera_health_samples (camera_id, checked_at, status) VALUES (?, ?, ?)",
                (self.camera_id, "2000-01-01 00:00:00", "ok"),
            )
        database.insert_camera_health_sample(
            self.db_path, self.camera_id, status="ok", cpu_percent=None, codec_rate=None, net_throughput=None
        )
        history = database.list_camera_health_history(self.db_path, self.camera_id, since="2020-01-01 00:00:00", bucket_seconds=3600)
        self.assertEqual(sum(bucket["sample_count"] for bucket in history), 1)

    def test_prune_removes_only_samples_older_than_max_age(self):
        with database.connect(self.db_path) as db:
            db.execute(
                "INSERT INTO camera_health_samples (camera_id, checked_at, status) VALUES (?, ?, ?)",
                (self.camera_id, "2000-01-01 00:00:00", "ok"),
            )
        database.insert_camera_health_sample(
            self.db_path, self.camera_id, status="ok", cpu_percent=None, codec_rate=None, net_throughput=None
        )
        database.prune_camera_health_samples(self.db_path, max_age_days=30)
        history = database.list_camera_health_history(self.db_path, self.camera_id, since="2000-01-01", bucket_seconds=3600)
        self.assertEqual(sum(bucket["sample_count"] for bucket in history), 1)

    def test_deleting_camera_cascades_to_health_samples(self):
        database.insert_camera_health_sample(
            self.db_path, self.camera_id, status="ok", cpu_percent=None, codec_rate=None, net_throughput=None
        )
        database.delete_camera(self.db_path, self.camera_id)
        history = database.list_camera_health_history(self.db_path, self.camera_id, since="2000-01-01", bucket_seconds=3600)
        self.assertEqual(history, [])


if __name__ == "__main__":
    unittest.main()
