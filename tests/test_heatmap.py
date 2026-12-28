import io
import tempfile
import unittest
from datetime import date

from PIL import Image

from app.tbc import database
from app.tbc.heatmap import GRID_HEIGHT, GRID_WIDTH, centroid_to_cell, render_heatmap_png


class CentroidToCellTests(unittest.TestCase):
    def test_top_left_corner_maps_to_first_cell(self):
        self.assertEqual(centroid_to_cell(0.0, 0.0), (0, 0))

    def test_bottom_right_edge_clamps_into_the_grid(self):
        # A centroid of exactly 1.0 (a box touching the frame edge) must not overflow the grid.
        self.assertEqual(centroid_to_cell(1.0, 1.0), (GRID_WIDTH - 1, GRID_HEIGHT - 1))

    def test_center_maps_to_middle_cell(self):
        self.assertEqual(centroid_to_cell(0.5, 0.5), (GRID_WIDTH // 2, GRID_HEIGHT // 2))

    def test_out_of_range_values_still_clamp(self):
        self.assertEqual(centroid_to_cell(-0.5, 2.0), (0, GRID_HEIGHT - 1))


class HeatmapDatabaseTests(unittest.TestCase):
    def setUp(self):
        self._tempfile = tempfile.NamedTemporaryFile(suffix=".sqlite3")
        self.db_path = self._tempfile.name
        database.initialize(self.db_path)
        self.camera_id = database.create_camera(
            self.db_path, name="Einfahrt", host="192.0.2.20", onvif_port=8000, http_port=80, username="a", password="b"
        )

    def tearDown(self):
        self._tempfile.close()

    def test_increment_heatmap_cells_accumulates_counts(self):
        database.increment_heatmap_cells(
            self.db_path, self.camera_id, "2026-08-07", [("ai_person", 3, 4), ("ai_person", 3, 4)]
        )
        cells = database.get_detection_heatmap(self.db_path, self.camera_id)
        self.assertEqual(cells, [{"cell_x": 3, "cell_y": 4, "count": 2}])

    def test_get_detection_heatmap_sums_across_days_by_default(self):
        database.increment_heatmap_cells(self.db_path, self.camera_id, "2026-08-01", [("ai_person", 1, 1)])
        database.increment_heatmap_cells(self.db_path, self.camera_id, "2026-08-07", [("ai_person", 1, 1)])
        cells = database.get_detection_heatmap(self.db_path, self.camera_id)
        self.assertEqual(cells, [{"cell_x": 1, "cell_y": 1, "count": 2}])

    def test_since_day_filter_excludes_older_days(self):
        database.increment_heatmap_cells(self.db_path, self.camera_id, "2026-08-01", [("ai_person", 1, 1)])
        database.increment_heatmap_cells(self.db_path, self.camera_id, "2026-08-07", [("ai_person", 2, 2)])
        cells = database.get_detection_heatmap(self.db_path, self.camera_id, since_day="2026-08-05")
        self.assertEqual(cells, [{"cell_x": 2, "cell_y": 2, "count": 1}])

    def test_detection_key_filter_only_returns_matching_class(self):
        database.increment_heatmap_cells(self.db_path, self.camera_id, "2026-08-07", [("ai_person", 1, 1)])
        database.increment_heatmap_cells(self.db_path, self.camera_id, "2026-08-07", [("ai_vehicle", 2, 2)])
        cells = database.get_detection_heatmap(self.db_path, self.camera_id, detection_key="ai_vehicle")
        self.assertEqual(cells, [{"cell_x": 2, "cell_y": 2, "count": 1}])

    def test_prune_removes_only_stale_days(self):
        database.increment_heatmap_cells(self.db_path, self.camera_id, "2000-01-01", [("ai_person", 1, 1)])
        database.increment_heatmap_cells(self.db_path, self.camera_id, date.today().isoformat(), [("ai_person", 2, 2)])
        database.prune_detection_heatmap(self.db_path, max_age_days=90)
        cells = database.get_detection_heatmap(self.db_path, self.camera_id)
        self.assertEqual(cells, [{"cell_x": 2, "cell_y": 2, "count": 1}])

    def test_deleting_camera_cascades_to_heatmap_cells(self):
        database.increment_heatmap_cells(self.db_path, self.camera_id, "2026-08-07", [("ai_person", 1, 1)])
        database.delete_camera(self.db_path, self.camera_id)
        self.assertEqual(database.get_detection_heatmap(self.db_path, self.camera_id), [])


class RenderHeatmapPngTests(unittest.TestCase):
    def test_empty_cells_returns_unmodified_reference_image_dimensions(self):
        reference = Image.new("RGB", (64, 48), color=(10, 20, 30))
        png_bytes = render_heatmap_png(reference, [], grid_width=GRID_WIDTH, grid_height=GRID_HEIGHT)
        result = Image.open(io.BytesIO(png_bytes))
        self.assertEqual(result.size, (64, 48))

    def test_populated_cells_change_pixel_colors(self):
        reference = Image.new("RGB", (64, 48), color=(10, 20, 30))
        cells = [{"cell_x": 0, "cell_y": 0, "count": 5}]
        png_bytes = render_heatmap_png(reference, cells, grid_width=GRID_WIDTH, grid_height=GRID_HEIGHT)
        result = Image.open(io.BytesIO(png_bytes)).convert("RGB")
        top_left_pixel = result.getpixel((0, 0))
        self.assertNotEqual(top_left_pixel, (10, 20, 30))

    def test_ignores_out_of_bounds_cells(self):
        reference = Image.new("RGB", (64, 48), color=(10, 20, 30))
        cells = [{"cell_x": 999, "cell_y": 999, "count": 5}]
        png_bytes = render_heatmap_png(reference, cells, grid_width=GRID_WIDTH, grid_height=GRID_HEIGHT)
        result = Image.open(io.BytesIO(png_bytes))
        self.assertEqual(result.size, (64, 48))


if __name__ == "__main__":
    unittest.main()
