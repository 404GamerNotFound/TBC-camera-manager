(() => {
  "use strict";

  const root = document.querySelector("[data-site-map-root]");
  const editToggle = document.querySelector("[data-site-map-edit-toggle]");
  const uploadForm = document.querySelector("[data-site-map-upload-form]");
  const sidebar = document.querySelector("[data-site-map-sidebar]");

  if (editToggle) {
    editToggle.addEventListener("click", () => {
      const editing = editToggle.getAttribute("aria-expanded") === "true";
      const next = !editing;
      editToggle.setAttribute("aria-expanded", String(next));
      if (uploadForm) uploadForm.hidden = !next;
      if (sidebar) sidebar.hidden = !next;
      if (root) root.classList.toggle("is-editing", next);
      document.querySelectorAll("[data-site-map-remove]").forEach((button) => {
        button.hidden = !next;
      });
    });
  }

  if (!root) return;

  const imageWrap = root.querySelector("[data-site-map-image-wrap]");
  const unplacedList = root.querySelector("[data-site-map-unplaced-list]");

  function clampPercent(value) {
    return Math.min(100, Math.max(0, value));
  }

  async function saveMarkerPosition(cameraId, xPercent, yPercent) {
    const body = new URLSearchParams({
      x_percent: String(xPercent),
      y_percent: String(yPercent),
    });
    await fetch(tbcUrl(`/site-map/markers/${cameraId}`), {
      method: "POST",
      headers: { "Content-Type": "application/x-www-form-urlencoded" },
      credentials: "same-origin",
      body,
    });
  }

  function attachDrag(marker) {
    const cameraId = marker.dataset.cameraId;
    let dragging = false;

    marker.addEventListener("pointerdown", (event) => {
      if (!root.classList.contains("is-editing")) return;
      if (event.target.closest("[data-site-map-remove]")) return;
      dragging = true;
      marker.setPointerCapture(event.pointerId);
      marker.classList.add("is-dragging");
    });

    marker.addEventListener("pointermove", (event) => {
      if (!dragging) return;
      const rect = imageWrap.getBoundingClientRect();
      const xPercent = clampPercent(((event.clientX - rect.left) / rect.width) * 100);
      const yPercent = clampPercent(((event.clientY - rect.top) / rect.height) * 100);
      marker.style.left = `${xPercent}%`;
      marker.style.top = `${yPercent}%`;
    });

    async function endDrag(event) {
      if (!dragging) return;
      dragging = false;
      marker.classList.remove("is-dragging");
      const rect = imageWrap.getBoundingClientRect();
      const xPercent = clampPercent(((event.clientX - rect.left) / rect.width) * 100);
      const yPercent = clampPercent(((event.clientY - rect.top) / rect.height) * 100);
      await saveMarkerPosition(cameraId, xPercent, yPercent);
    }

    marker.addEventListener("pointerup", endDrag);
    marker.addEventListener("pointercancel", () => {
      dragging = false;
      marker.classList.remove("is-dragging");
    });

    marker.addEventListener("click", (event) => {
      if (root.classList.contains("is-editing")) {
        // Edit mode reassigns clicks to dragging - don't also navigate away mid-edit.
        event.preventDefault();
        return;
      }
      window.location.href = tbcUrl(`/cameras/${cameraId}`);
    });
  }

  function createMarker(cameraId, cameraName, xPercent, yPercent) {
    const marker = document.createElement("div");
    marker.className = "site-map-marker is-error";
    marker.dataset.siteMapMarker = "";
    marker.dataset.cameraId = cameraId;
    marker.style.left = `${xPercent}%`;
    marker.style.top = `${yPercent}%`;

    const dot = document.createElement("span");
    dot.className = "site-map-marker-dot";
    dot.setAttribute("aria-hidden", "true");
    marker.appendChild(dot);

    const label = document.createElement("span");
    label.className = "site-map-marker-label";
    label.textContent = cameraName;
    marker.appendChild(label);

    const removeButton = document.createElement("button");
    removeButton.type = "button";
    removeButton.className = "site-map-marker-remove";
    removeButton.dataset.siteMapRemove = cameraId;
    removeButton.textContent = "×";
    removeButton.hidden = !root.classList.contains("is-editing");
    marker.appendChild(removeButton);

    imageWrap.appendChild(marker);
    attachDrag(marker);
    return marker;
  }

  root.querySelectorAll("[data-site-map-marker]").forEach(attachDrag);

  root.addEventListener("click", async (event) => {
    const placeButton = event.target.closest("[data-site-map-place]");
    if (placeButton) {
      const cameraId = placeButton.dataset.siteMapPlace;
      const listItem = placeButton.closest("li");
      const cameraName = listItem ? listItem.querySelector("span")?.textContent || "" : "";
      await saveMarkerPosition(cameraId, 50, 50);
      createMarker(cameraId, cameraName, 50, 50);
      listItem?.remove();
      if (unplacedList && !unplacedList.querySelector("li[data-unplaced-camera-id]")) {
        const empty = document.createElement("li");
        empty.className = "quiet-box";
        empty.dataset.siteMapUnplacedEmpty = "";
        empty.textContent = window.tbcI18n
          ? window.tbcI18n.t("site_map.all_placed")
          : "Every accessible camera is placed on the map";
        unplacedList.appendChild(empty);
      }
      return;
    }

    const removeButton = event.target.closest("[data-site-map-remove]");
    if (removeButton) {
      const cameraId = removeButton.dataset.siteMapRemove;
      const marker = removeButton.closest("[data-site-map-marker]");
      const cameraName = marker?.querySelector(".site-map-marker-label")?.textContent || "";
      await fetch(tbcUrl(`/site-map/markers/${cameraId}/delete`), {
        method: "POST",
        credentials: "same-origin",
      });
      marker?.remove();
      if (unplacedList) {
        unplacedList.querySelector("[data-site-map-unplaced-empty]")?.remove();
        const item = document.createElement("li");
        item.dataset.unplacedCameraId = cameraId;
        const nameSpan = document.createElement("span");
        nameSpan.textContent = cameraName;
        const placeButtonEl = document.createElement("button");
        placeButtonEl.className = "text-button";
        placeButtonEl.type = "button";
        placeButtonEl.dataset.siteMapPlace = cameraId;
        placeButtonEl.textContent = window.tbcI18n ? window.tbcI18n.t("site_map.place") : "Place on map";
        item.appendChild(nameSpan);
        item.appendChild(placeButtonEl);
        unplacedList.appendChild(item);
      }
    }
  });
})();
