(() => {
  "use strict";

  const root = document.querySelector("[data-activity-root]");
  if (!root) return;

  const dataScript = root.querySelector("[data-activity-json]");
  let day = "";
  let cameras = [];
  try {
    const parsed = JSON.parse((dataScript && dataScript.textContent) || "{}");
    day = parsed.day || "";
    cameras = parsed.cameras || [];
  } catch (_) {
    cameras = [];
  }

  const scrollEl = root.querySelector("[data-activity-scroll]");
  const hoursEl = root.querySelector("[data-activity-hours]");
  const gridEl = root.querySelector("[data-activity-grid]");
  const lanesEl = root.querySelector("[data-activity-lanes]");
  const countEl = root.querySelector("[data-activity-count]");
  const emptyHintEl = root.querySelector("[data-activity-empty]");
  const sdStatusEl = root.querySelector("[data-activity-sd-status]");
  const toggleSdCard = root.querySelector('[data-activity-toggle="sdcard"]');

  const sdState = {};
  const { kindOf, eventLabel, filterChips, createPreview } = window.TBCEvents;
  const preview = createPreview();
  const chips = filterChips(
    root.querySelector("[data-activity-filters]"),
    (kind) => cameras.reduce((sum, camera) => sum + (camera.events || []).filter((item) => kindOf(item.detection_key) === kind).length, 0),
    () => renderLanes()
  );

  const DAY_SECONDS = 24 * 60 * 60;
  const dayStart = day ? new Date(`${day}T00:00:00`) : new Date();
  const NICE_INTERVALS = [1800, 3600, 2 * 3600, 3 * 3600, 4 * 3600, 6 * 3600];

  const secondsOfDay = (isoString) => (new Date(isoString).getTime() - dayStart.getTime()) / 1000;
  const percent = (seconds) => Math.min(100, Math.max(0, (seconds / DAY_SECONDS) * 100));

  const formatClock = (secondsFromMidnight) => {
    const h = Math.floor(secondsFromMidnight / 3600) % 24;
    const m = Math.floor((secondsFromMidnight % 3600) / 60);
    if (m === 0) return `${String(h).padStart(2, "0")}:00`;
    return `${String(h).padStart(2, "0")}:${String(m).padStart(2, "0")}`;
  };

  const formatTime = (isoString) =>
    new Date(isoString).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" });

  function pickInterval(widthPx) {
    const minPxBetweenLabels = 56;
    for (const interval of NICE_INTERVALS) {
      const px = (interval / DAY_SECONDS) * widthPx;
      if (px >= minPxBetweenLabels) return interval;
    }
    return NICE_INTERVALS[NICE_INTERVALS.length - 1];
  }

  function renderHours() {
    if (!hoursEl) return;
    const widthPx = (hoursEl && hoursEl.clientWidth) || 760;
    hoursEl.innerHTML = "";
    if (gridEl) gridEl.innerHTML = "";
    const interval = pickInterval(widthPx);
    for (let seconds = 0; seconds <= DAY_SECONDS; seconds += interval) {
      const label = document.createElement("span");
      label.className = "timeline-hour-label";
      label.style.left = `${percent(seconds)}%`;
      label.textContent = formatClock(seconds);
      hoursEl.appendChild(label);
      if (gridEl) {
        const grid = document.createElement("div");
        grid.className = "timeline-gridline";
        grid.style.left = `${percent(seconds)}%`;
        gridEl.appendChild(grid);
      }
    }
  }

  const sdCardItemsFor = (camera) => {
    const entry = sdState[camera.id];
    return entry ? entry.items : [];
  };

  function updateCountAndHint(showSd) {
    let total = 0;
    cameras.forEach((camera) => {
      total += (camera.events || []).filter((item) => chips.matches(item.detection_key)).length;
      if (showSd && camera.sd_card_available) total += sdCardItemsFor(camera).length;
    });
    if (countEl) countEl.textContent = String(total);
    if (emptyHintEl) emptyHintEl.hidden = total > 0;
  }

  function renderLanes() {
    if (!lanesEl) return;
    lanesEl.innerHTML = "";
    const showSd = toggleSdCard ? toggleSdCard.checked : false;
    cameras.forEach((camera) => {
      const lane = document.createElement("div");
      lane.className = "nvr-lane";
      lane.dataset.cameraId = camera.id;

      const label = document.createElement("a");
      label.className = "nvr-lane-name";
      label.textContent = camera.name;
      label.href = tbcUrl(`/timeline?camera_id=${camera.id}&day=${day}`);
      const track = document.createElement("div");
      track.className = "nvr-lane-track";
      const isLoading = Boolean(showSd && sdState[camera.id]?.loading);
      track.classList.toggle("is-loading", isLoading);
      track.setAttribute("aria-busy", String(isLoading));
      lane.append(label, track);

      const items = [
        ...(camera.events || []).filter((item) => chips.matches(item.detection_key)),
        ...(showSd && camera.sd_card_available ? sdCardItemsFor(camera) : []),
      ];

      items.forEach((item) => {
        const startSeconds = secondsOfDay(item.start);
        const durationSeconds = Math.max((new Date(item.end) - new Date(item.start)) / 1000, item.duration || 0, 1);
        const isSd = item.source === "sdcard";
        const block = document.createElement("a");
        block.className = "nvr-lane-block";
        block.dataset.kind = isSd ? "sdcard" : kindOf(item.detection_key);
        block.style.left = `${percent(startSeconds)}%`;
        block.style.width = `${percent(durationSeconds)}%`;
        const text = `${isSd ? `${item.label} · ${window.tbcI18n.t("base.sd_card")}` : eventLabel(item)} · ${formatTime(item.start)}`;
        block.setAttribute("aria-label", `${camera.name} · ${text}`);
        // The time in the hash makes the timeline open at exactly this event.
        block.href = tbcUrl(`/timeline?camera_id=${camera.id}&day=${day}#t=${Math.max(0, Math.floor(startSeconds))}`);
        const show = () => {
          const box = block.getBoundingClientRect();
          preview.show(box.left + box.width / 2, box.top, text, item.snapshot_url);
        };
        block.addEventListener("mouseenter", show);
        block.addEventListener("focus", show);
        block.addEventListener("mouseleave", preview.hide);
        block.addEventListener("blur", preview.hide);
        track.appendChild(block);
      });

      lanesEl.appendChild(lane);
    });

    updateCountAndHint(showSd);
    renderSdStatus(showSd);
  }

  async function loadSdCardForCamera(camera) {
    if (!camera.sd_card_available) return;
    let entry = sdState[camera.id];
    // A failed camera is asked again when the checkbox is switched off and on.
    if (entry && !entry.error) return entry.promise;
    entry = sdState[camera.id] = { loading: true, items: [], error: "", promise: null };
    entry.promise = (async () => {
      try {
        const params = new URLSearchParams({ camera_id: String(camera.id), date_from: day, date_to: day });
        const response = await fetch(tbcUrl(`/api/sd-card/recordings?${params.toString()}`), {
          credentials: "same-origin",
          headers: { Accept: "application/json" },
        });
        const payload = await response.json().catch(() => ({}));
        if (response.ok) {
          entry.items = (payload.recordings || [])
            .filter((row) => row.start_time)
            .map((row) => ({
              id: `sd-${camera.id}-${row.source}-${row.start_id}`,
              start: String(row.start_time).replace(" ", "T"),
              end: row.end_time ? String(row.end_time).replace(" ", "T") : String(row.start_time).replace(" ", "T"),
              duration: row.duration_seconds || 0,
              label: row.trigger_label || row.file_name || window.tbcI18n.t("base.sd_card"),
              detection_key: "sdcard",
              source: "sdcard",
            }));
        } else {
          entry.error = payload.error || window.tbcI18n.t("sd_card.load_failed");
        }
      } catch (error) {
        entry.error = window.tbcI18n.t("sd_card.load_failed");
      } finally {
        entry.loading = false;
        // Right away: an unreachable camera must not hold back the clips of the others.
        renderLanes();
      }
    })();
    return entry.promise;
  }

  function loadAllSdCard() {
    cameras.forEach(loadSdCardForCamera);
    renderLanes();
  }

  function renderSdStatus(showSd) {
    if (!sdStatusEl) return;
    const asked = showSd ? cameras.filter((camera) => sdState[camera.id]) : [];
    const loading = asked.filter((camera) => sdState[camera.id].loading);
    const lines = asked
      .filter((camera) => sdState[camera.id].error)
      .map((camera) => `${camera.name}: ${sdState[camera.id].error}`);
    if (loading.length) {
      const t = window.tbcI18n.t;
      lines.unshift(`${t("sd_card.loading_sd_card_content")} (${asked.length - loading.length}/${asked.length})`);
    } else if (asked.length && !lines.length && !asked.some((camera) => sdState[camera.id].items.length)) {
      lines.push(window.tbcI18n.t("sd_card.no_sd_card_recordings_found"));
    }
    sdStatusEl.classList.toggle("is-loading", loading.length > 0);
    sdStatusEl.replaceChildren(
      ...lines.map((line) => {
        const row = document.createElement("p");
        row.textContent = line;
        return row;
      })
    );
  }

  if (toggleSdCard) {
    toggleSdCard.addEventListener("change", () => {
      if (toggleSdCard.checked) loadAllSdCard();
      else renderLanes();
    });
  }

  const renderAll = () => {
    chips.render();
    renderHours();
    renderLanes();
  };
  renderAll();
  document.addEventListener("tbc:i18n-ready", renderAll);
  document.querySelector("[data-activity-day]")?.addEventListener("change", (event) => {
    if (event.target.value) event.target.form.requestSubmit();
  });
  window.addEventListener("resize", renderHours);
  if (toggleSdCard && toggleSdCard.checked) loadAllSdCard();
})();
