(() => {
  const tabs = Array.from(document.querySelectorAll("[data-detail-tab]"));
  const panels = Array.from(document.querySelectorAll("[data-detail-panel]"));
  if (!tabs.length || !panels.length) return;

  const available = new Set(tabs.map((tab) => tab.dataset.detailTab));

  function activate(name, updateHash = true) {
    const selected = available.has(name) ? name : "overview";
    tabs.forEach((tab) => {
      const active = tab.dataset.detailTab === selected;
      tab.setAttribute("aria-selected", String(active));
      tab.tabIndex = active ? 0 : -1;
    });
    panels.forEach((panel) => {
      panel.hidden = panel.dataset.detailPanel !== selected;
    });
    if (updateHash) history.replaceState(null, "", `#${selected}`);
  }

  tabs.forEach((tab, index) => {
    tab.addEventListener("click", () => activate(tab.dataset.detailTab));
    tab.addEventListener("keydown", (event) => {
      if (!['ArrowLeft', 'ArrowRight'].includes(event.key)) return;
      event.preventDefault();
      const offset = event.key === 'ArrowRight' ? 1 : -1;
      const next = tabs[(index + offset + tabs.length) % tabs.length];
      activate(next.dataset.detailTab);
      next.focus();
    });
  });

  activate(location.hash.slice(1), false);

  document.querySelectorAll("[data-open-detail-tab]").forEach((control) => {
    control.addEventListener("click", () => {
      const name = control.dataset.openDetailTab;
      activate(name);
      document.querySelector(`[data-detail-tab="${name}"]`)?.focus();
    });
  });

  const networkPickerSelect = document.querySelector("[data-network-picker-select]");
  if (networkPickerSelect) {
    networkPickerSelect.addEventListener("change", () => networkPickerSelect.form.submit());
  }

  document.querySelectorAll("[data-trigger-fieldset]").forEach((triggerFieldset) => {
    triggerFieldset.querySelectorAll("[data-trigger-selection]").forEach((button) => {
      button.addEventListener("click", () => {
        const checked = button.dataset.triggerSelection === "all";
        triggerFieldset.querySelectorAll('input[name="trigger_keys"]').forEach((input) => {
          input.checked = checked;
        });
      });
    });
  });
})();

(() => {
  const panel = document.querySelector("[data-control-panel]");
  if (!panel) return;
  const t = (key, parameters) => window.tbcI18n.t(key, parameters);

  const channelSelect = panel.querySelector("[data-control-channel-select]");
  if (channelSelect) {
    channelSelect.addEventListener("change", () => channelSelect.form.submit());
  }

  const toastStack = panel.querySelector("[data-toast-stack]");

  function showToast(message, ok) {
    if (!toastStack) return;
    const toast = document.createElement("div");
    toast.className = `tbc-toast flash-${ok ? "success" : "error"}`;
    toast.setAttribute("role", "status");
    toast.textContent = message;
    toastStack.appendChild(toast);
    setTimeout(() => toast.remove(), 4500);
  }

  const livePlayerContainer = panel.querySelector("[data-control-live-player]");
  let livePreviewStarted = false;

  function setLivePlaceholder(text) {
    livePlayerContainer.innerHTML = "";
    const placeholder = document.createElement("div");
    placeholder.className = "live-placeholder";
    placeholder.textContent = text;
    livePlayerContainer.append(placeholder);
  }

  function showLiveVideo(playlistUrl) {
    if (!window.TBCPlayer) return;
    livePlayerContainer.innerHTML = "";
    const video = document.createElement("video");
    video.className = "live-video";
    livePlayerContainer.append(video);
    const cameraId = livePlayerContainer.dataset.cameraId;
    const channel = Number(livePlayerContainer.dataset.controlChannel || 0);
    const ptzSupported = livePlayerContainer.dataset.ptzSupported === "1";
    new window.TBCPlayer(video, {
      mode: "live",
      src: playlistUrl,
      autoplay: true,
      muted: true,
      ptz: ptzSupported && cameraId ? { cameraId, channel, onError: (message) => showToast(message, false) } : null,
      detection: cameraId ? { cameraId } : null,
    });
  }

  async function pollLivePreview(liveKey, attempt = 0) {
    try {
      const response = await fetch(tbcUrl("/api/live/status"), { credentials: "same-origin" });
      const data = await response.json().catch(() => ({ items: [] }));
      const item = (data.items || []).find((entry) => entry.key === liveKey);
      if (item && item.status === "running") {
        showLiveVideo(item.playlist_url);
        return;
      }
      if (item && (item.status === "failed" || item.status === "missing")) {
        setLivePlaceholder(item.message || t("camera.stream_unavailable"));
        return;
      }
    } catch (error) {
      // ignored, retried below
    }
    if (attempt < 10) {
      setTimeout(() => pollLivePreview(liveKey, attempt + 1), 1500);
    } else {
      setLivePlaceholder(t("camera.stream_start_failed"));
    }
  }

  async function startLivePreview() {
    if (livePreviewStarted || !livePlayerContainer) return;
    livePreviewStarted = true;
    const liveKey = livePlayerContainer.dataset.liveKey;
    setLivePlaceholder(t("live.stream_starting_progress"));
    try {
      const response = await fetch(tbcUrl(`/api/live/${encodeURIComponent(liveKey)}/start`), {
        method: "POST",
        credentials: "same-origin",
      });
      const data = await response.json().catch(() => null);
      if (data && data.item && data.item.status === "running") {
        showLiveVideo(data.item.playlist_url);
        return;
      }
    } catch (error) {
      // fall through to polling below
    }
    pollLivePreview(liveKey);
  }

  if (livePlayerContainer) {
    const controlTabButton = document.querySelector('[data-detail-tab="control"]');
    controlTabButton?.addEventListener("click", startLivePreview, { once: true });
    if (location.hash.slice(1) === "control") startLivePreview();
  }

  panel.querySelectorAll("[data-control-form]").forEach((form) => {
    form.addEventListener("submit", async (event) => {
      event.preventDefault();
      const submitButton = form.querySelector('button[type="submit"]');
      const originalLabel = submitButton ? submitButton.textContent : null;
      if (submitButton) {
        submitButton.disabled = true;
        submitButton.textContent = "…";
      }
      const pillTarget = form.dataset.controlPillTarget;
      const pillValue = form.dataset.controlPillValue;
      const pill = pillTarget ? panel.querySelector(`[data-control-pill="${pillTarget}"]`) : null;
      const previousPillText = pill ? pill.textContent : null;
      const previousPillClass = pill ? pill.className : null;
      if (pill && pillValue) {
        pill.textContent = pillValue;
        pill.className = `status-pill ${pillValue === "off" ? "status-idle" : "status-active"}`;
      }
      try {
        const response = await fetch(form.action, {
          method: "POST",
          body: new FormData(form),
          headers: { "X-Requested-With": "fetch" },
        });
        const data = await response.json().catch(() => null);
        const ok = response.ok && data && data.ok;
        showToast((data && data.message) || t(ok ? "camera.command_sent" : "camera.command_failed"), ok);
        if (!ok && pill && previousPillText !== null) {
          pill.textContent = previousPillText;
          pill.className = previousPillClass;
        }
      } catch (error) {
        showToast(t("camera.command_network_failed"), false);
        if (pill && previousPillText !== null) {
          pill.textContent = previousPillText;
          pill.className = previousPillClass;
        }
      } finally {
        if (submitButton) {
          submitButton.disabled = false;
          submitButton.textContent = originalLabel;
        }
      }
    });
  });
})();

(() => {
  const section = document.querySelector("[data-firmware-section]");
  if (!section) return;
  const t = (key, parameters) => window.tbcI18n.t(key, parameters);

  const cameraId = section.dataset.cameraId;
  const channel = Number(section.dataset.controlChannel || 0);
  const currentEl = section.querySelector("[data-firmware-current]");
  const resultEl = section.querySelector("[data-firmware-result]");
  const checkButton = section.querySelector("[data-firmware-check]");
  const updateButton = section.querySelector("[data-firmware-update]");
  const progressWrap = section.querySelector("[data-firmware-progress]");
  const progressFill = section.querySelector("[data-firmware-progress-fill]");

  let pollTimer = null;

  function showResult(message, kind) {
    if (!resultEl) return;
    resultEl.textContent = message;
    resultEl.className = `diagnostic-note diagnostic-${kind}`;
    resultEl.hidden = !message;
  }

  function setProgress(percent) {
    if (!progressWrap || !progressFill) return;
    const clamped = Math.max(0, Math.min(100, percent));
    progressWrap.hidden = clamped <= 0 || clamped >= 100;
    progressFill.style.width = `${clamped}%`;
  }

  async function postJson(path) {
    const response = await fetch(path, {
      method: "POST",
      credentials: "same-origin",
      headers: {"Content-Type": "application/x-www-form-urlencoded"},
      body: new URLSearchParams({channel: String(channel)}),
    });
    const data = await response.json().catch(() => null);
    return {ok: response.ok, data};
  }

  async function getJson(path) {
    const response = await fetch(`${path}?channel=${encodeURIComponent(channel)}`, {credentials: "same-origin"});
    const data = await response.json().catch(() => null);
    return {ok: response.ok, data};
  }

  function stopPolling() {
    window.clearInterval(pollTimer);
    pollTimer = null;
  }

  async function pollStatus() {
    const {ok, data} = await getJson(`/cameras/${cameraId}/firmware/status`);
    if (!ok || !data) return;
    setProgress(data.progress || 0);
    if (data.status === "updating") {
      showResult(data.message || t("firmware.updating"), "warning");
      return;
    }
    stopPolling();
    if (data.status === "done") {
      showResult(t("firmware.updated"), "ok");
      if (updateButton) updateButton.hidden = true;
      if (checkButton) checkButton.disabled = false;
    } else if (data.status === "failed") {
      showResult(t("firmware.failed", {error: data.message || t("common.unknown_error")}), "error");
      if (checkButton) checkButton.disabled = false;
      if (updateButton) updateButton.disabled = false;
    }
  }

  checkButton?.addEventListener("click", async () => {
    checkButton.disabled = true;
    if (updateButton) updateButton.hidden = true;
    showResult(t("firmware.checking"), "warning");
    const {ok, data} = await postJson(`/cameras/${cameraId}/firmware/check`);
    checkButton.disabled = false;
    if (!ok || !data || !data.ok) {
      showResult((data && data.message) || t("firmware.check_failed"), "error");
      return;
    }
    if (currentEl && data.current) currentEl.textContent = data.current;
    if (data.update_available) {
      const version = `${data.latest}${data.release_notes ? " – " + data.release_notes : ""}`;
      showResult(t("firmware.new_available", {version}), "warning");
      if (updateButton) updateButton.hidden = false;
    } else {
      showResult(t("firmware.current"), "ok");
    }
  });

  updateButton?.addEventListener("click", async () => {
    const confirmed = window.confirm(t("firmware.confirm"));
    if (!confirmed) return;
    updateButton.disabled = true;
    checkButton.disabled = true;
    showResult(t("firmware.starting"), "warning");
    setProgress(1);
    const {ok, data} = await postJson(`/cameras/${cameraId}/firmware/update`);
    if (!ok || !data || !data.ok) {
      showResult((data && data.message) || t("firmware.start_failed"), "error");
      updateButton.disabled = false;
      checkButton.disabled = false;
      setProgress(0);
      return;
    }
    updateButton.hidden = true;
    stopPolling();
    pollTimer = window.setInterval(pollStatus, 2000);
    pollStatus();
  });
})();

(() => {
  const editor = document.querySelector("[data-zone-editor]");
  if (!editor) return;
  const t = (key, parameters) => window.tbcI18n.t(key, parameters);

  const cameraId = editor.dataset.cameraId;
  const image = editor.querySelector("[data-zone-image]");
  const canvas = editor.querySelector("[data-zone-canvas]");
  const startButton = editor.querySelector("[data-zone-start-draw]");
  const startLineButton = editor.querySelector("[data-zone-start-draw-line]");
  const cancelDrawButton = editor.querySelector("[data-zone-cancel-draw]");
  const hint = editor.querySelector("[data-zone-hint]");
  const form = editor.querySelector("[data-zone-form]");
  const nameInput = editor.querySelector("[data-zone-name-input]");
  const modeInput = editor.querySelector("[data-zone-mode-input]");
  const dwellField = editor.querySelector("[data-zone-dwell-field]");
  const dwellInput = editor.querySelector("[data-zone-dwell-input]");
  const classInputs = Array.from(editor.querySelectorAll("[data-zone-class-input]"));
  const discardButton = editor.querySelector("[data-zone-discard]");
  const list = editor.querySelector("[data-zone-list]");
  const initialData = editor.querySelector("[data-zone-initial]");
  const ctx = canvas.getContext("2d");

  const classLabels = {};
  classInputs.forEach((input) => {
    const label = input.closest("label");
    classLabels[input.value] = label ? label.textContent.trim() : input.value;
  });

  let zones = [];
  try {
    zones = initialData ? JSON.parse(initialData.textContent) : [];
  } catch (error) {
    zones = [];
  }
  let drawingPoints = null;
  let pendingPoints = null;
  let drawingLineMode = false;

  function resizeCanvas() {
    canvas.width = canvas.clientWidth;
    canvas.height = canvas.clientHeight;
    draw();
  }

  function toCanvasPoints(points) {
    return points.map(([x, y]) => [x * canvas.width, y * canvas.height]);
  }

  function drawPolygon(points, color, close) {
    if (points.length < 2) return;
    ctx.beginPath();
    ctx.moveTo(points[0][0], points[0][1]);
    for (const [x, y] of points.slice(1)) ctx.lineTo(x, y);
    if (close) ctx.closePath();
    if (close) {
      ctx.globalAlpha = 0.18;
      ctx.fillStyle = color;
      ctx.fill();
      ctx.globalAlpha = 1;
    }
    ctx.strokeStyle = color;
    ctx.lineWidth = 2;
    ctx.stroke();
    points.forEach(([x, y]) => {
      ctx.beginPath();
      ctx.arc(x, y, 3.5, 0, Math.PI * 2);
      ctx.fillStyle = color;
      ctx.fill();
    });
  }

  function drawLine(points, color) {
    if (points.length < 2) return;
    const [x1, y1] = points[0];
    const [x2, y2] = points[1];
    ctx.beginPath();
    ctx.moveTo(x1, y1);
    ctx.lineTo(x2, y2);
    ctx.strokeStyle = color;
    ctx.lineWidth = 2;
    ctx.stroke();
    points.forEach(([x, y]) => {
      ctx.beginPath();
      ctx.arc(x, y, 3.5, 0, Math.PI * 2);
      ctx.fillStyle = color;
      ctx.fill();
    });
    // Direction arrow at the midpoint, perpendicular to the line - rotated the same way
    // crossing_side() computes its sign server-side, so the arrow always points toward
    // whichever side actually gets counted as "in".
    const midX = (x1 + x2) / 2;
    const midY = (y1 + y2) / 2;
    const dx = x2 - x1;
    const dy = y2 - y1;
    const length = Math.hypot(dx, dy) || 1;
    const normX = -dy / length;
    const normY = dx / length;
    const arrowLength = 22;
    const tipX = midX + normX * arrowLength;
    const tipY = midY + normY * arrowLength;
    ctx.beginPath();
    ctx.moveTo(midX, midY);
    ctx.lineTo(tipX, tipY);
    ctx.stroke();
    const headSize = 7;
    const angle = Math.atan2(tipY - midY, tipX - midX);
    ctx.beginPath();
    ctx.moveTo(tipX, tipY);
    ctx.lineTo(tipX - headSize * Math.cos(angle - Math.PI / 6), tipY - headSize * Math.sin(angle - Math.PI / 6));
    ctx.lineTo(tipX - headSize * Math.cos(angle + Math.PI / 6), tipY - headSize * Math.sin(angle + Math.PI / 6));
    ctx.closePath();
    ctx.fillStyle = color;
    ctx.fill();
  }

  function zoneColor(mode) {
    const styles = getComputedStyle(document.documentElement);
    if (mode === "exclude") return styles.getPropertyValue("--danger").trim();
    if (mode === "loiter") return styles.getPropertyValue("--warn").trim();
    if (mode === "line") return styles.getPropertyValue("--brand").trim();
    return styles.getPropertyValue("--accent").trim();
  }

  function zoneModeLabel(zone) {
    if (zone.mode === "exclude") return t("zones.mode_exclude");
    if (zone.mode === "loiter") return t("zones.mode_loiter", {seconds: zone.min_dwell_seconds});
    if (zone.mode === "line") return t("zones.mode_line");
    return t("zones.mode_include");
  }

  function zoneStatusClass(mode) {
    if (mode === "exclude") return "status-idle";
    if (mode === "loiter") return "status-warning";
    return "status-active";
  }

  function updateDwellFieldVisibility() {
    dwellField.hidden = modeInput.value !== "loiter";
  }

  function draw() {
    ctx.clearRect(0, 0, canvas.width, canvas.height);
    zones.forEach((zone) => {
      const canvasPoints = toCanvasPoints(zone.points);
      if (zone.mode === "line") {
        drawLine(canvasPoints, zoneColor(zone.mode));
      } else {
        drawPolygon(canvasPoints, zoneColor(zone.mode), true);
      }
    });
    if (drawingPoints && drawingPoints.length) {
      const canvasDrawing = toCanvasPoints(drawingPoints);
      if (drawingLineMode) {
        drawLine(canvasDrawing, zoneColor("line"));
      } else {
        drawPolygon(canvasDrawing, zoneColor(modeInput.value), false);
      }
    }
  }

  function renderList() {
    list.innerHTML = "";
    if (!zones.length) {
      const empty = document.createElement("li");
      empty.className = "quiet-box";
      empty.textContent = t("zones.empty");
      list.appendChild(empty);
      return;
    }
    zones.forEach((zone) => {
      const item = document.createElement("li");
      item.dataset.zoneId = zone.id;
      const classText = zone.classes && zone.classes.length
        ? zone.classes.map((key) => classLabels[key] || key).join(", ")
        : t("common.all_classes");
      const countsHtml = zone.mode === "line"
        ? `<span class="zone-crossing-counts"></span><button class="text-button" type="button" data-zone-reset-count="${zone.id}"></button>`
        : "";
      item.innerHTML = `
        <div class="zone-list-heading">
          <strong></strong>
          <span class="status-pill ${zoneStatusClass(zone.mode)}"></span>
        </div>
        <span class="zone-classes"></span>
        ${countsHtml}
        <button class="text-button" type="button" data-zone-delete="${zone.id}"></button>
      `;
      item.querySelector(".zone-list-heading strong").textContent = zone.name;
      item.querySelector(".status-pill").textContent = zoneModeLabel(zone);
      item.querySelector(".zone-classes").textContent = classText;
      if (zone.mode === "line") {
        item.querySelector(".zone-crossing-counts").textContent = t("zones.crossing_counts", {
          in: zone.crossing_in || 0,
          out: zone.crossing_out || 0,
        });
        item.querySelector("[data-zone-reset-count]").textContent = t("zones.reset_count");
      }
      item.querySelector("[data-zone-delete]").textContent = t("common.delete");
      list.appendChild(item);
    });
  }

  function resetForm() {
    form.hidden = true;
    form.reset();
    modeInput.disabled = false;
    pendingPoints = null;
  }

  function stopDrawing() {
    drawingPoints = null;
    drawingLineMode = false;
    cancelDrawButton.hidden = true;
    hint.hidden = true;
    startButton.hidden = false;
    startLineButton.hidden = false;
    draw();
  }

  function finishDrawing(points) {
    pendingPoints = points;
    drawingPoints = null;
    drawingLineMode = false;
    cancelDrawButton.hidden = true;
    hint.hidden = true;
    startButton.hidden = false;
    startLineButton.hidden = false;
    form.hidden = false;
    if (pendingPoints.length === 2) {
      modeInput.value = "line";
      modeInput.disabled = true;
    } else {
      modeInput.disabled = false;
    }
    updateDwellFieldVisibility();
    nameInput.focus();
  }

  startButton.addEventListener("click", () => {
    resetForm();
    drawingPoints = [];
    drawingLineMode = false;
    startButton.hidden = true;
    startLineButton.hidden = true;
    cancelDrawButton.hidden = false;
    hint.hidden = false;
  });

  startLineButton.addEventListener("click", () => {
    resetForm();
    drawingPoints = [];
    drawingLineMode = true;
    startButton.hidden = true;
    startLineButton.hidden = true;
    cancelDrawButton.hidden = false;
    hint.hidden = false;
  });

  cancelDrawButton.addEventListener("click", stopDrawing);

  canvas.addEventListener("click", (event) => {
    if (!drawingPoints) return;
    const rect = canvas.getBoundingClientRect();
    const x = (event.clientX - rect.left) / rect.width;
    const y = (event.clientY - rect.top) / rect.height;
    drawingPoints.push([Math.max(0, Math.min(1, x)), Math.max(0, Math.min(1, y))]);
    if (drawingLineMode && drawingPoints.length === 2) {
      finishDrawing(drawingPoints);
      return;
    }
    draw();
  });

  canvas.addEventListener("dblclick", (event) => {
    event.preventDefault();
    if (!drawingPoints || drawingLineMode || drawingPoints.length < 3) return;
    finishDrawing(drawingPoints);
  });

  modeInput.addEventListener("change", updateDwellFieldVisibility);

  discardButton.addEventListener("click", () => {
    resetForm();
    draw();
  });

  form.addEventListener("submit", async (event) => {
    event.preventDefault();
    const isLine = modeInput.value === "line";
    if (!pendingPoints || (isLine ? pendingPoints.length !== 2 : pendingPoints.length < 3)) return;
    const submitButton = form.querySelector('button[type="submit"]');
    submitButton.disabled = true;
    try {
      const response = await fetch(tbcUrl(`/cameras/${cameraId}/detection/zones`), {
        method: "POST",
        credentials: "same-origin",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          name: nameInput.value,
          mode: modeInput.value,
          classes: classInputs.filter((input) => input.checked).map((input) => input.value),
          points: pendingPoints,
          min_dwell_seconds: Number(dwellInput.value) || 10,
        }),
      });
      const data = await response.json().catch(() => null);
      if (!response.ok || !data || !data.ok) {
        window.alert((data && data.message) || t("zones.save_failed"));
        return;
      }
      zones.push(data.zone);
      resetForm();
      renderList();
      draw();
    } catch (error) {
      window.alert(t("zones.save_network_failed"));
    } finally {
      submitButton.disabled = false;
    }
  });

  list.addEventListener("click", async (event) => {
    const resetButton = event.target.closest("[data-zone-reset-count]");
    if (resetButton) {
      const zoneId = resetButton.dataset.zoneResetCount;
      resetButton.disabled = true;
      try {
        const response = await fetch(tbcUrl(`/cameras/${cameraId}/detection/zones/${zoneId}/reset-count`), {
          method: "POST",
          credentials: "same-origin",
        });
        const data = await response.json().catch(() => null);
        if (!response.ok || !data || !data.ok) {
          window.alert(t("zones.reset_count_failed"));
          return;
        }
        const zone = zones.find((item) => String(item.id) === String(zoneId));
        if (zone && data.zone) {
          zone.crossing_in = data.zone.crossing_in;
          zone.crossing_out = data.zone.crossing_out;
        }
        renderList();
      } catch (error) {
        window.alert(t("zones.reset_count_network_failed"));
      } finally {
        resetButton.disabled = false;
      }
      return;
    }

    const button = event.target.closest("[data-zone-delete]");
    if (!button) return;
    const zoneId = button.dataset.zoneDelete;
    button.disabled = true;
    try {
      const response = await fetch(tbcUrl(`/cameras/${cameraId}/detection/zones/${zoneId}`), {
        method: "DELETE",
        credentials: "same-origin",
      });
      if (!response.ok) {
        window.alert(t("zones.delete_failed"));
        button.disabled = false;
        return;
      }
      zones = zones.filter((zone) => String(zone.id) !== String(zoneId));
      renderList();
      draw();
    } catch (error) {
      window.alert(t("zones.delete_network_failed"));
      button.disabled = false;
    }
  });

  if (image.complete) {
    resizeCanvas();
  } else {
    image.addEventListener("load", resizeCanvas);
    image.addEventListener("error", resizeCanvas);
  }
  window.addEventListener("resize", resizeCanvas);
})();

(() => {
  const editor = document.querySelector("[data-md-zone-editor]");
  if (!editor) return;

  const grid = editor.querySelector("[data-md-zone-grid]");
  const cellsInput = editor.querySelector("[data-md-zone-cells]");
  const selectAllButton = editor.querySelector("[data-md-zone-select-all]");
  const clearButton = editor.querySelector("[data-md-zone-clear]");
  if (!grid || !cellsInput) return;

  const columns = Math.max(1, parseInt(grid.dataset.columns, 10) || 1);
  const rows = Math.max(1, parseInt(grid.dataset.rows, 10) || 1);
  const total = columns * rows;
  grid.style.gridTemplateColumns = `repeat(${columns}, 1fr)`;

  const cells = [];
  for (let index = 0; index < total; index += 1) {
    const cell = document.createElement("div");
    cell.className = "md-zone-cell md-zone-cell-active";
    cell.dataset.active = "1";
    cell.addEventListener("click", () => {
      const active = cell.dataset.active === "1";
      cell.dataset.active = active ? "0" : "1";
      cell.classList.toggle("md-zone-cell-active", !active);
      syncCellsInput();
    });
    grid.appendChild(cell);
    cells.push(cell);
  }

  function syncCellsInput() {
    cellsInput.value = cells.map((cell) => cell.dataset.active).join("");
  }

  function setAll(active) {
    cells.forEach((cell) => {
      cell.dataset.active = active ? "1" : "0";
      cell.classList.toggle("md-zone-cell-active", active);
    });
    syncCellsInput();
  }

  selectAllButton?.addEventListener("click", () => setAll(true));
  clearButton?.addEventListener("click", () => setAll(false));

  syncCellsInput();
})();

(() => {
  const editor = document.querySelector("[data-privacy-mask-editor]");
  if (!editor) return;

  const imageWrap = editor.querySelector("[data-privacy-mask-image-wrap]");
  const image = editor.querySelector("[data-privacy-mask-image]");
  const pointsInput = editor.querySelector("[data-privacy-mask-points]");
  const undoButton = editor.querySelector("[data-privacy-mask-undo]");
  const clearButton = editor.querySelector("[data-privacy-mask-clear]");
  if (!imageWrap || !image || !pointsInput) return;

  let points = [];
  const markers = [];

  function syncPointsInput() {
    // ONVIF normalized device coordinates: -1..1 on both axes, (0,0) at center.
    pointsInput.value = JSON.stringify(points.map(([nx, ny]) => [nx, ny]));
  }

  function renderMarkers() {
    markers.forEach((marker) => marker.remove());
    markers.length = 0;
    const rect = image.getBoundingClientRect();
    points.forEach(([nx, ny]) => {
      const marker = document.createElement("div");
      marker.className = "privacy-mask-point";
      marker.style.left = `${((nx + 1) / 2) * rect.width}px`;
      marker.style.top = `${((ny + 1) / 2) * rect.height}px`;
      imageWrap.appendChild(marker);
      markers.push(marker);
    });
  }

  image.addEventListener("click", (event) => {
    const rect = image.getBoundingClientRect();
    const fracX = (event.clientX - rect.left) / rect.width;
    const fracY = (event.clientY - rect.top) / rect.height;
    points.push([fracX * 2 - 1, fracY * 2 - 1]);
    syncPointsInput();
    renderMarkers();
  });

  undoButton?.addEventListener("click", () => {
    points.pop();
    syncPointsInput();
    renderMarkers();
  });

  clearButton?.addEventListener("click", () => {
    points = [];
    syncPointsInput();
    renderMarkers();
  });

  window.addEventListener("resize", renderMarkers);
  syncPointsInput();
})();

(() => {
  "use strict";

  const panel = document.querySelector("[data-heatmap-panel]");
  if (!panel) return;

  const cameraId = panel.dataset.cameraId;
  const windowSelect = panel.querySelector("[data-heatmap-window]");
  const classSelect = panel.querySelector("[data-heatmap-class]");
  const image = panel.querySelector("[data-heatmap-image]");
  const emptyHint = panel.querySelector("[data-heatmap-empty]");

  async function refresh() {
    const window_ = windowSelect.value;
    const detectionKey = classSelect.value;
    const url = tbcUrl(
      `/cameras/${cameraId}/detection/heatmap.png?window=${encodeURIComponent(window_)}&detection_key=${encodeURIComponent(detectionKey)}`
    );
    try {
      const response = await fetch(url, { credentials: "same-origin" });
      if (!response.ok) return;
      const sampleCount = Number(response.headers.get("X-Heatmap-Sample-Count") || "0");
      const blob = await response.blob();
      const objectUrl = URL.createObjectURL(blob);
      const previousUrl = image.dataset.objectUrl;
      image.src = objectUrl;
      image.dataset.objectUrl = objectUrl;
      if (previousUrl) URL.revokeObjectURL(previousUrl);
      if (emptyHint) emptyHint.hidden = sampleCount > 0;
    } catch (_) {
      // Reference image not available yet (e.g. camera never probed) - leave the previous
      // frame (or the empty <img>) in place rather than showing a broken-image icon.
    }
  }

  windowSelect?.addEventListener("change", refresh);
  classSelect?.addEventListener("change", refresh);
  refresh();
})();
