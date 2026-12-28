from __future__ import annotations

from io import BytesIO

import numpy as np
from PIL import Image

# Coarse bucket grid for the detection heatmap (app/tbc/database.py:camera_detection_heatmap_cells) -
# counting into a fixed grid instead of one row per raw detection keeps row growth bounded by
# grid resolution x days x classes regardless of how often something is actually detected.
GRID_WIDTH = 32
GRID_HEIGHT = 18


def centroid_to_cell(
    cx: float, cy: float, *, grid_width: int = GRID_WIDTH, grid_height: int = GRID_HEIGHT
) -> tuple[int, int]:
    """Map a normalized (0..1, 0..1) detection-box centroid to a grid cell index, clamped to
    the grid bounds (a centroid can land exactly on 1.0 for a box touching the frame edge).
    """
    cell_x = min(grid_width - 1, max(0, int(cx * grid_width)))
    cell_y = min(grid_height - 1, max(0, int(cy * grid_height)))
    return cell_x, cell_y


# Cooler-to-hotter overlay (blue -> green -> yellow -> red), the same convention as most
# activity-heatmap tools - low-count cells read as "cool", the busiest cells as "hot".
_GRADIENT_STOPS: list[tuple[float, tuple[int, int, int]]] = [
    (0.0, (0, 0, 255)),
    (0.35, (0, 255, 0)),
    (0.65, (255, 255, 0)),
    (1.0, (255, 0, 0)),
]


def _color_for(value: float) -> tuple[int, int, int]:
    value = min(1.0, max(0.0, value))
    for (start, start_color), (end, end_color) in zip(_GRADIENT_STOPS, _GRADIENT_STOPS[1:]):
        if start <= value <= end:
            span = end - start
            ratio = (value - start) / span if span else 0.0
            return (
                round(start_color[0] + (end_color[0] - start_color[0]) * ratio),
                round(start_color[1] + (end_color[1] - start_color[1]) * ratio),
                round(start_color[2] + (end_color[2] - start_color[2]) * ratio),
            )
    return _GRADIENT_STOPS[-1][1]


def render_heatmap_png(
    reference_image: Image.Image,
    cells: list[dict],
    *,
    grid_width: int,
    grid_height: int,
) -> bytes:
    """Composite a coarse detection-count grid as a translucent color overlay on top of a
    reference camera frame. `cells` is [{"cell_x", "cell_y", "count"}, ...] as returned by
    database.get_detection_heatmap - sparse (only cells that ever had a detection); an empty
    list renders the reference image unchanged rather than erroring.
    """
    grid = np.zeros((grid_height, grid_width), dtype=np.float64)
    for cell in cells:
        x, y = int(cell["cell_x"]), int(cell["cell_y"])
        if 0 <= x < grid_width and 0 <= y < grid_height:
            grid[y, x] += float(cell["count"])

    reference = reference_image.convert("RGBA")
    width, height = reference.size

    overlay = Image.new("RGBA", (grid_width, grid_height))
    max_count = grid.max()
    if max_count > 0:
        pixels = overlay.load()
        for y in range(grid_height):
            for x in range(grid_width):
                value = grid[y, x]
                if value <= 0:
                    continue
                normalized = value / max_count
                r, g, b = _color_for(normalized)
                # 60..200 alpha so even the coolest active cell stays visible against the frame.
                alpha = round(60 + normalized * 140)
                pixels[x, y] = (r, g, b, alpha)

    overlay = overlay.resize((width, height), resample=Image.BILINEAR)
    composited = Image.alpha_composite(reference, overlay)

    buffer = BytesIO()
    composited.convert("RGB").save(buffer, format="PNG")
    return buffer.getvalue()
