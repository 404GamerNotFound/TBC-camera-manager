import tempfile
import unittest

from app.tbc import database


class SiteMapDatabaseTests(unittest.TestCase):
    def setUp(self):
        self._tempfile = tempfile.NamedTemporaryFile(suffix=".sqlite3")
        self.db_path = self._tempfile.name
        database.initialize(self.db_path)
        self.camera_id = database.create_camera(
            self.db_path, name="Hof", host="192.0.2.40", onvif_port=8000, http_port=80, username="a", password="b"
        )

    def tearDown(self):
        self._tempfile.close()

    def test_no_image_filename_by_default(self):
        self.assertIsNone(database.get_site_map_image_filename(self.db_path))

    def test_set_and_get_image_filename(self):
        database.set_site_map_image_filename(self.db_path, "map.png")
        self.assertEqual(database.get_site_map_image_filename(self.db_path), "map.png")

    def test_setting_image_filename_again_replaces_it(self):
        database.set_site_map_image_filename(self.db_path, "map.png")
        database.set_site_map_image_filename(self.db_path, "map.jpg")
        self.assertEqual(database.get_site_map_image_filename(self.db_path), "map.jpg")

    def test_no_markers_by_default(self):
        self.assertEqual(database.list_site_map_markers(self.db_path), [])

    def test_set_marker_then_list_returns_it(self):
        database.set_site_map_marker(self.db_path, self.camera_id, x_percent=25.5, y_percent=60.0)
        markers = database.list_site_map_markers(self.db_path)
        self.assertEqual(markers, [{"camera_id": self.camera_id, "x_percent": 25.5, "y_percent": 60.0}])

    def test_set_marker_again_moves_it_rather_than_duplicating(self):
        database.set_site_map_marker(self.db_path, self.camera_id, x_percent=10.0, y_percent=10.0)
        database.set_site_map_marker(self.db_path, self.camera_id, x_percent=90.0, y_percent=80.0)
        markers = database.list_site_map_markers(self.db_path)
        self.assertEqual(len(markers), 1)
        self.assertEqual(markers[0]["x_percent"], 90.0)
        self.assertEqual(markers[0]["y_percent"], 80.0)

    def test_percent_values_are_clamped_to_0_100(self):
        database.set_site_map_marker(self.db_path, self.camera_id, x_percent=-20.0, y_percent=150.0)
        markers = database.list_site_map_markers(self.db_path)
        self.assertEqual(markers[0]["x_percent"], 0.0)
        self.assertEqual(markers[0]["y_percent"], 100.0)

    def test_delete_marker_removes_it(self):
        database.set_site_map_marker(self.db_path, self.camera_id, x_percent=50.0, y_percent=50.0)
        database.delete_site_map_marker(self.db_path, self.camera_id)
        self.assertEqual(database.list_site_map_markers(self.db_path), [])

    def test_deleting_camera_cascades_to_its_marker(self):
        database.set_site_map_marker(self.db_path, self.camera_id, x_percent=50.0, y_percent=50.0)
        database.delete_camera(self.db_path, self.camera_id)
        self.assertEqual(database.list_site_map_markers(self.db_path), [])


if __name__ == "__main__":
    unittest.main()
