"""Site map ("E-Map"): a single admin-uploaded floor plan/site image with camera markers
placed on it, showing each camera's live probe status at a glance - a faster overview than
the camera list once an install has more than a handful of cameras.

Extracted-router style like the other routers/*.py modules - see app/tbc/main.py's
router-include block at the bottom for why `from ..main import (...)` below is safe.
"""
from __future__ import annotations

from io import BytesIO
from pathlib import Path

from fastapi import File, Form, Request, UploadFile, status
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse
from PIL import Image
from fastapi import APIRouter

from .. import audit, database
from ..main import (
    SETTINGS,
    _current_user,
    _pop_flash,
    _redirect,
    _require_admin,
    _require_login,
    _set_flash,
    templates,
)

router = APIRouter()

MAX_SITE_MAP_IMAGE_BYTES = 10 * 1024 * 1024
_IMAGE_EXTENSION_BY_FORMAT = {"JPEG": "jpg", "PNG": "png", "WEBP": "webp"}


@router.get("/site-map", response_class=HTMLResponse)
async def site_map_view(request: Request):
    guard = _require_login(request)
    if guard:
        return guard
    user = _current_user(request)
    accessible_cameras = database.list_cameras_for_user(SETTINGS.database_path, int(user["id"]), str(user["role"]))
    accessible_ids = {int(camera["id"]) for camera in accessible_cameras}
    marker_by_camera = {
        marker["camera_id"]: marker
        for marker in database.list_site_map_markers(SETTINGS.database_path)
        if marker["camera_id"] in accessible_ids
    }
    placed_cameras = []
    unplaced_cameras = []
    for camera in accessible_cameras:
        camera_id = int(camera["id"])
        marker = marker_by_camera.get(camera_id)
        if marker:
            placed_cameras.append({**camera, "x_percent": marker["x_percent"], "y_percent": marker["y_percent"]})
        else:
            unplaced_cameras.append(camera)
    has_image = database.get_site_map_image_filename(SETTINGS.database_path) is not None
    return templates.TemplateResponse(
        request,
        "site_map.html",
        {
            "app_name": SETTINGS.app_name,
            "username": request.session.get("username"),
            "role": user["role"],
            "has_image": has_image,
            "placed_cameras": placed_cameras,
            "unplaced_cameras": unplaced_cameras,
            "flash": _pop_flash(request),
        },
    )


@router.get("/site-map/image")
async def site_map_image_route(request: Request):
    guard = _require_login(request)
    if guard:
        return guard
    filename = database.get_site_map_image_filename(SETTINGS.database_path)
    if not filename:
        return JSONResponse({"error": "not found"}, status_code=status.HTTP_404_NOT_FOUND)
    path = Path(SETTINGS.site_map_path) / filename
    if not path.exists():
        return JSONResponse({"error": "not found"}, status_code=status.HTTP_404_NOT_FOUND)
    return FileResponse(path, headers={"Cache-Control": "private, no-store, max-age=0"})


@router.post("/site-map/image")
async def upload_site_map_image(request: Request, image_file: UploadFile = File(...)):
    guard = _require_admin(request)
    if guard:
        return guard
    data = await image_file.read(MAX_SITE_MAP_IMAGE_BYTES + 1)
    await image_file.close()
    if len(data) > MAX_SITE_MAP_IMAGE_BYTES:
        _set_flash(request, "site_map.image_too_large", None, "error")
        return _redirect("/site-map")
    try:
        with Image.open(BytesIO(data)) as probe:
            probe.verify()
        image_format = Image.open(BytesIO(data)).format
    except Exception:
        image_format = None
    extension = _IMAGE_EXTENSION_BY_FORMAT.get(image_format or "")
    if not extension:
        _set_flash(request, "site_map.invalid_image", None, "error")
        return _redirect("/site-map")

    root = Path(SETTINGS.site_map_path)
    root.mkdir(parents=True, exist_ok=True)
    previous_filename = database.get_site_map_image_filename(SETTINGS.database_path)
    if previous_filename:
        (root / previous_filename).unlink(missing_ok=True)
    filename = f"map.{extension}"
    (root / filename).write_bytes(data)
    database.set_site_map_image_filename(SETTINGS.database_path, filename)
    audit.log_event(request, SETTINGS.database_path, "site_map.image_uploaded")
    _set_flash(request, "site_map.image_saved")
    return _redirect("/site-map")


@router.post("/site-map/markers/{camera_id}")
async def save_site_map_marker(
    request: Request, camera_id: int, x_percent: float = Form(...), y_percent: float = Form(...)
):
    guard = _require_admin(request)
    if guard:
        return JSONResponse({"error": "forbidden"}, status_code=status.HTTP_403_FORBIDDEN)
    camera = database.get_camera(SETTINGS.database_path, camera_id)
    if not camera:
        return JSONResponse({"error": "camera not found"}, status_code=status.HTTP_404_NOT_FOUND)
    database.set_site_map_marker(SETTINGS.database_path, camera_id, x_percent=x_percent, y_percent=y_percent)
    return {"ok": True}


@router.post("/site-map/markers/{camera_id}/delete")
async def delete_site_map_marker_route(request: Request, camera_id: int):
    guard = _require_admin(request)
    if guard:
        return JSONResponse({"error": "forbidden"}, status_code=status.HTTP_403_FORBIDDEN)
    database.delete_site_map_marker(SETTINGS.database_path, camera_id)
    return {"ok": True}
