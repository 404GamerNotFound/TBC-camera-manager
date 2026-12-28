(() => {
  "use strict";

  const root = document.querySelector("[data-timeline-root]");
  if (!root) return;

  const { ICONS, kindOf, eventLabel, icon, filterChips, createPreview } = window.TBCEvents;
  const t = (key, params) => window.tbcI18n.t(key, params);
  const $ = (name) => root.querySelector(`[data-${name}]`);

  let data = { segments: [], events: [], day: "", camera_id: null, sd_card_available: false };
  try {
    data = Object.assign(data, JSON.parse(root.querySelector("[data-timeline-json]").textContent));
  } catch (_) {
    // keep defaults
  }

  const DAY = 24 * 60 * 60;
  const dayStart = new Date(`${data.day}T00:00:00`).getTime();
  const MIN_SPAN = 5 * 60;
  const TICKS = [10, 30, 60, 300, 600, 900, 1800, 3600, 7200, 14400];
  const HEIGHT = 112;
  const TRACK_TOP = 58;
  const TRACK_HEIGHT = 30;

  const video = $("video");
  const canvas = $("track");
  const pill = $("clock");
  const gap = $("gap");
  const list = $("list");
  const zoomInput = $("zoom");
  const sdToggle = $("sd-toggle");
  const context = canvas.getContext("2d");
  const preview = createPreview();

  const clamp = (value, low, high) => Math.min(high, Math.max(low, value));
  const clock = (seconds, withSeconds = true) =>
    new Date(dayStart + clamp(seconds, 0, DAY - 1) * 1000).toLocaleTimeString([], {
      hour: "2-digit",
      minute: "2-digit",
      ...(withSeconds ? { second: "2-digit" } : {}),
    });

  // Everything on the page works in seconds since midnight.
  const toItems = (rows, source) =>
    rows
      .map((row) => {
        const start = (new Date(row.start).getTime() - dayStart) / 1000;
        const length = Math.max((new Date(row.end) - new Date(row.start)) / 1000 || 0, row.duration || 0, 1);
        return { ...row, id: String(row.id), source, start, end: start + length };
      })
      .sort((a, b) => a.start - b.start);

  const continuous = toItems(data.segments, "continuous");
  const events = toItems(data.events, "event");
  let sdCard = [];
  const sdItems = () => (sdToggle && sdToggle.checked ? sdCard : []);

  const chips = filterChips(
    $("filters"),
    (kind) => events.filter((item) => kindOf(item.detection_key) === kind).length,
    () => { renderList(); draw(); }
  );
  const shownEvents = () => events.filter((item) => chips.matches(item.detection_key));

  let cursor = 0;
  let span = 4 * 3600;
  let current = null;
  let pendingOffset = null;
  let dragging = false;
  let markers = [];

  // ---- footage lookup -------------------------------------------------

  const covers = (seconds) => (item) => item.start <= seconds && item.end > seconds;
  const footageAt = (seconds) =>
    continuous.find(covers(seconds)) || events.find(covers(seconds)) || sdItems().find(covers(seconds)) || null;
  const footageAfter = (seconds) =>
    [continuous, shownEvents(), sdItems()]
      .map((items) => items.find((item) => item.start >= seconds))
      .filter(Boolean)
      .sort((a, b) => a.start - b.start)[0] || null;

  // ---- playback -------------------------------------------------

  function load(item, offset, play) {
    const same = current === item;
    current = item;
    gap.hidden = true;
    cursor = item.start + offset;
    if (same && video.readyState > 0) {
      pendingOffset = null;
      video.currentTime = offset;
    } else {
      pendingOffset = offset;
      video.poster = item.snapshot_url || "";
      video.src = item.media_url;
    }
    if (play) video.play().catch(() => {});
    const download = $("download");
    download.hidden = item.source === "sdcard";
    if (!download.hidden) download.href = item.media_url.replace(/\/media$/, "/download");
    markActive();
    draw();
  }

  function seek(seconds, { play = !video.paused, snap = 0 } = {}) {
    const target = clamp(seconds, 0, DAY - 1);
    const hit = footageAt(target);
    if (hit) return load(hit, target - hit.start, play);
    // Next to a clip the nearest one is meant; far away from any footage say so instead
    // of jumping hours ahead.
    const near = [...continuous, ...shownEvents(), ...sdItems()]
      .map((item) => ({ item, distance: Math.min(Math.abs(item.start - target), Math.abs(item.end - target)) }))
      .filter((entry) => entry.distance <= snap)
      .sort((a, b) => a.distance - b.distance)[0];
    if (near) return load(near.item, 0, play);
    video.pause();
    current = null;
    cursor = target;
    gap.hidden = false;
    markActive();
    draw();
  }

  function advance() {
    if (!current) return;
    const end = current.end + 0.05;
    const next = footageAt(end) || footageAfter(end);
    if (next && next !== current) load(next, Math.max(0, end - next.start), true);
  }

  function togglePlay() {
    if (!video.paused) return video.pause();
    if (current) return video.play().catch(() => {});
    const next = footageAfter(cursor);
    if (next) load(next, 0, true);
  }

  function stepEvent(direction) {
    const items = shownEvents();
    const from = current && current.source === "event" ? current.start : cursor;
    const next =
      direction > 0
        ? items.find((item) => item.start > from + 0.5)
        : items.filter((item) => item.start < from - 0.5).pop();
    if (next) load(next, 0, true);
  }

  video.addEventListener("loadedmetadata", () => {
    video.playbackRate = Number($("speed").value);
    if (pendingOffset) video.currentTime = Math.min(pendingOffset, Math.max(0, video.duration - 0.1) || pendingOffset);
    pendingOffset = null;
  });
  video.addEventListener("ended", advance);
  const showPlayState = () => {
    $("play").classList.toggle("is-playing", !video.paused);
    if (!video.paused) requestAnimationFrame(follow);
  };
  video.addEventListener("play", showPlayState);
  video.addEventListener("pause", showPlayState);
  video.addEventListener("click", togglePlay);
  video.addEventListener("seeked", () => { if (video.paused) syncCursor(); });

  function syncCursor() {
    if (!current || dragging || pendingOffset !== null) return;
    cursor = clamp(current.start + video.currentTime, 0, DAY - 1);
    draw();
  }
  function follow() {
    syncCursor();
    if (!video.paused) requestAnimationFrame(follow);
  }

  $("play").addEventListener("click", togglePlay);
  $("back").addEventListener("click", () => seek(cursor - 10, { snap: 10 }));
  $("forward").addEventListener("click", () => seek(cursor + 10, { snap: 10 }));
  $("prev-event").addEventListener("click", () => stepEvent(-1));
  $("next-event").addEventListener("click", () => stepEvent(1));
  $("speed").addEventListener("change", () => { video.playbackRate = Number($("speed").value); });
  $("mute").addEventListener("click", () => {
    video.muted = !video.muted;
    $("mute").setAttribute("aria-pressed", String(video.muted));
  });
  $("fullscreen").addEventListener("click", () => {
    const stage = $("stage");
    if (document.fullscreenElement) document.exitFullscreen();
    else if (stage.requestFullscreen) stage.requestFullscreen().catch(() => {});
    else if (video.webkitEnterFullscreen) video.webkitEnterFullscreen(); // iPhone
  });

  // ---- drawing -------------------------------------------------

  let colors = {};
  function readColors() {
    const style = getComputedStyle(root);
    colors = Object.fromEntries(
      ["text", "muted", "line", "brand", "surface", "surface-soft", "accent", "kind-person", "kind-vehicle", "kind-animal", "kind-motion", "kind-other"].map(
        (name) => [name, style.getPropertyValue(`--${name}`).trim()]
      )
    );
  }

  const paths = Object.fromEntries(Object.entries(ICONS).map(([kind, path]) => [kind, new Path2D(path)]));
  const PRIORITY = ["person", "vehicle", "animal", "other", "motion"];

  let frame = 0;
  function draw() {
    if (!frame) frame = requestAnimationFrame(paint);
  }

  function paint() {
    frame = 0;
    const width = canvas.clientWidth;
    if (!width) return;
    const ratio = window.devicePixelRatio || 1;
    if (canvas.width !== Math.round(width * ratio)) {
      canvas.width = Math.round(width * ratio);
      canvas.height = Math.round(HEIGHT * ratio);
    }
    context.setTransform(ratio, 0, 0, ratio, 0, 0);
    context.clearRect(0, 0, width, HEIGHT);

    const scale = width / span;
    const from = cursor - span / 2;
    const to = cursor + span / 2;
    const x = (seconds) => (seconds - from) * scale;
    const visible = (item) => item.end >= from && item.start <= to;
    const bar = (item, color, top, height, minimum) => {
      context.fillStyle = color;
      context.beginPath();
      context.roundRect(x(item.start), top, Math.max(minimum, (item.end - item.start) * scale), height, Math.min(3, height / 2));
      context.fill();
    };

    // The day itself; anything beyond midnight stays empty.
    context.fillStyle = colors["surface-soft"];
    context.fillRect(Math.max(0, x(0)), TRACK_TOP, Math.min(width, x(DAY)) - Math.max(0, x(0)), TRACK_HEIGHT);

    const step = TICKS.find((value) => value * scale >= 74) || TICKS[TICKS.length - 1];
    context.font = "600 11px Inter, system-ui, sans-serif";
    context.textAlign = "center";
    context.textBaseline = "middle";
    for (let tick = Math.max(0, Math.ceil(from / (step / 5)) * (step / 5)); tick <= Math.min(DAY, to); tick += step / 5) {
      const major = Math.abs(tick / step - Math.round(tick / step)) < 1e-6;
      context.fillStyle = colors.line;
      context.fillRect(Math.round(x(tick)), major ? 20 : 24, 1, major ? 8 : 4);
      if (major) {
        context.fillStyle = colors.muted;
        context.fillText(tick >= DAY ? "24:00" : clock(tick, step < 60), x(tick), 10);
      }
    }

    context.globalAlpha = 0.35;
    continuous.filter(visible).forEach((item) => bar(item, colors.brand, TRACK_TOP, TRACK_HEIGHT, 1));
    context.globalAlpha = 1;
    sdItems().filter(visible).forEach((item) => bar(item, colors.accent, TRACK_TOP + TRACK_HEIGHT + 6, 6, 2));

    markers = [];
    shownEvents().filter(visible).forEach((item) => {
      const kind = kindOf(item.detection_key);
      bar(item, colors[`kind-${kind}`], TRACK_TOP, TRACK_HEIGHT, 3);
      const position = clamp(x(item.start), 12, width - 12);
      const last = markers[markers.length - 1];
      if (last && position - last.x < 30) {
        last.count += 1;
        if (PRIORITY.indexOf(kind) < PRIORITY.indexOf(last.kind)) Object.assign(last, { kind, item });
      } else {
        markers.push({ x: position, kind, item, count: 1 });
      }
    });
    markers.forEach((marker) => {
      context.fillStyle = colors[`kind-${marker.kind}`];
      context.beginPath();
      context.arc(marker.x, 42, 11, 0, Math.PI * 2);
      context.fill();
      context.save();
      context.translate(marker.x - 7, 35);
      context.scale(14 / 24, 14 / 24);
      context.strokeStyle = "#fff";
      context.lineWidth = 2.4;
      context.lineCap = "round";
      context.lineJoin = "round";
      context.stroke(paths[marker.kind]);
      context.restore();
      if (marker.count > 1) {
        const text = marker.count > 99 ? "99+" : String(marker.count);
        context.font = "700 9px Inter, system-ui, sans-serif";
        const badge = Math.max(13, context.measureText(text).width + 6);
        context.fillStyle = colors.surface;
        context.beginPath();
        context.roundRect(marker.x + 3, 27, badge, 13, 6.5);
        context.fill();
        context.fillStyle = colors.text;
        context.fillText(text, marker.x + 3 + badge / 2, 34);
      }
    });

    context.fillStyle = colors.text;
    context.fillRect(Math.round(width / 2) - 1, 22, 2, HEIGHT - 22);

    pill.textContent = clock(cursor);
    canvas.setAttribute("aria-valuenow", String(Math.round(cursor)));
    canvas.setAttribute("aria-valuetext", clock(cursor));
  }

  // ---- zoom -------------------------------------------------

  const unit = (value, name) =>
    new Intl.NumberFormat(document.documentElement.lang || undefined, { style: "unit", unit: name, unitDisplay: "short", maximumFractionDigits: 1 }).format(value);

  function setSpan(next) {
    span = clamp(next, MIN_SPAN, DAY);
    // Logarithmic, so each step of the slider feels equally large.
    zoomInput.value = String(Math.round((1 - Math.log(span / MIN_SPAN) / Math.log(DAY / MIN_SPAN)) * 100));
    const label = span >= 3600 ? unit(span / 3600, "hour") : unit(Math.round(span / 60), "minute");
    $("zoom-label").textContent = label;
    zoomInput.setAttribute("aria-valuetext", label);
    draw();
  }

  zoomInput.addEventListener("input", () => {
    setSpan(MIN_SPAN * (DAY / MIN_SPAN) ** (1 - Number(zoomInput.value) / 100));
  });
  $("zoom-in").addEventListener("click", () => setSpan(span / 1.6));
  $("zoom-out").addEventListener("click", () => setSpan(span * 1.6));

  // ---- pointer, wheel and keyboard on the track -------------------------------------------------

  const pointers = new Map();
  let gesture = null;
  let lastScrub = 0;
  const secondsAt = (clientX) => {
    const box = canvas.getBoundingClientRect();
    return cursor + ((clientX - box.left) / box.width - 0.5) * span;
  };
  const pinchDistance = () => {
    const [a, b] = [...pointers.values()];
    return Math.abs(a - b) || 1;
  };

  // Moves the playhead without loading anything new; footage that is already open
  // follows along, which is what makes dragging feel like scrubbing.
  function scrubTo(seconds) {
    cursor = clamp(seconds, 0, DAY - 1);
    const now = performance.now();
    if (current && current.start <= cursor && current.end > cursor && video.readyState > 1 && now - lastScrub > 120) {
      lastScrub = now;
      video.currentTime = cursor - current.start;
    }
    draw();
  }

  canvas.addEventListener("pointerdown", (event) => {
    if (event.button) return;
    canvas.setPointerCapture(event.pointerId);
    pointers.set(event.pointerId, event.clientX);
    preview.hide();
    if (pointers.size === 2) gesture = { pinch: pinchDistance(), span };
    else gesture = { x: event.clientX, cursor, moved: false, playing: !video.paused };
  });

  canvas.addEventListener("pointermove", (event) => {
    if (!pointers.has(event.pointerId)) return hover(event);
    pointers.set(event.pointerId, event.clientX);
    if (!gesture) return;
    if (gesture.pinch) {
      if (pointers.size === 2) setSpan((gesture.span * gesture.pinch) / pinchDistance());
      return;
    }
    const distance = event.clientX - gesture.x;
    if (!gesture.moved && Math.abs(distance) < 5) return;
    if (!gesture.moved) {
      gesture.moved = true;
      dragging = true;
      gap.hidden = true;
      video.pause();
      canvas.classList.add("is-dragging");
    }
    scrubTo(gesture.cursor - (distance / canvas.clientWidth) * span);
  });

  function release(event) {
    if (!pointers.delete(event.pointerId) || !gesture) return;
    const done = gesture;
    if (done.pinch) {
      if (!pointers.size) gesture = null;
      return;
    }
    gesture = null;
    dragging = false;
    canvas.classList.remove("is-dragging");
    if (done.moved) return seek(cursor, { play: done.playing, snap: span * 0.02 });
    if (event.type === "pointercancel") return;
    const box = canvas.getBoundingClientRect();
    const marker = event.clientY - box.top < TRACK_TOP && markerAt(event.clientX - box.left);
    const sdClip = sdClipAt(event, box);
    if (marker) load(marker.item, 0, true);
    else if (sdClip) load(sdClip, 0, true);
    else seek(secondsAt(event.clientX), { play: true, snap: span * 0.02 });
  }
  canvas.addEventListener("pointerup", release);
  canvas.addEventListener("pointercancel", release);
  canvas.addEventListener("pointerleave", () => preview.hide());

  const markerAt = (x) => markers.find((marker) => Math.abs(marker.x - x) <= 13);

  // SD clips have their own strip below the track. Looked up separately, because a local
  // recording of the same moment takes precedence everywhere else.
  function sdClipAt(event, box) {
    if (event.clientY - box.top < TRACK_TOP + TRACK_HEIGHT) return null;
    const seconds = secondsAt(event.clientX);
    const distance = (item) => Math.max(item.start - seconds, seconds - item.end, 0);
    const nearest = sdItems().reduce((best, item) => (!best || distance(item) < distance(best) ? item : best), null);
    return nearest && distance(nearest) <= (6 / box.width) * span ? nearest : null;
  }

  function hover(event) {
    if (event.pointerType !== "mouse") return;
    const box = canvas.getBoundingClientRect();
    const seconds = secondsAt(event.clientX);
    if (seconds < 0 || seconds >= DAY) return preview.hide();
    const marker = event.clientY - box.top < TRACK_TOP && markerAt(event.clientX - box.left);
    const tolerance = (4 / box.width) * span;
    const item = marker
      ? marker.item
      : sdClipAt(event, box) ||
        shownEvents().find((entry) => entry.start - tolerance <= seconds && entry.end + tolerance >= seconds);
    const label = item && (item.source === "sdcard" ? `${t("base.sd_card")} · ${item.label}` : eventLabel(item));
    preview.show(
      event.clientX,
      box.top - 26, // above the clock on the playhead
      item ? `${label} · ${clock(item.start)}` : clock(seconds),
      item && item.snapshot_url
    );
  }

  let wheelTimer = 0;
  canvas.addEventListener(
    "wheel",
    (event) => {
      event.preventDefault();
      if (Math.abs(event.deltaX) > Math.abs(event.deltaY)) {
        const playing = wheelTimer ? canvas.dataset.resume === "1" : !video.paused;
        canvas.dataset.resume = playing ? "1" : "";
        video.pause();
        dragging = true;
        scrubTo(cursor + (event.deltaX / canvas.clientWidth) * span);
        window.clearTimeout(wheelTimer);
        wheelTimer = window.setTimeout(() => {
          wheelTimer = 0;
          dragging = false;
          seek(cursor, { play: playing, snap: span * 0.02 });
        }, 250);
      } else {
        setSpan(span * Math.exp(clamp(event.deltaY, -60, 60) / 200));
      }
    },
    { passive: false }
  );

  root.addEventListener("keydown", (event) => {
    if (event.ctrlKey || event.metaKey || event.altKey) return;
    if (event.target !== canvas && event.target.closest("input, select, button, a")) return;
    const actions = {
      ArrowLeft: () => seek(cursor - (event.shiftKey ? 60 : 10), { snap: 10 }),
      ArrowRight: () => seek(cursor + (event.shiftKey ? 60 : 10), { snap: 10 }),
      PageDown: () => stepEvent(1),
      PageUp: () => stepEvent(-1),
      "+": () => setSpan(span / 1.6),
      "-": () => setSpan(span * 1.6),
      " ": togglePlay,
    };
    if (!actions[event.key]) return;
    event.preventDefault();
    actions[event.key]();
  });

  // ---- event list -------------------------------------------------

  function renderList() {
    const items = shownEvents().reverse();
    $("list-count").textContent = String(items.length);
    list.replaceChildren(
      ...items.map((item) => {
        const row = document.createElement("li");
        const button = document.createElement("button");
        button.type = "button";
        button.className = "nvr-event";
        button.dataset.eventId = item.id;
        const kind = kindOf(item.detection_key);
        button.dataset.kind = kind;
        const thumb = document.createElement("span");
        thumb.className = "nvr-event-thumb";
        if (item.snapshot_url) {
          const image = document.createElement("img");
          image.loading = "lazy";
          image.alt = "";
          image.src = item.snapshot_url;
          image.addEventListener("error", () => image.remove());
          thumb.append(image);
        }
        const badge = document.createElement("span");
        badge.className = "nvr-event-kind";
        badge.append(icon(ICONS[kind]));
        thumb.append(badge);
        const text = document.createElement("span");
        text.className = "nvr-event-text";
        const title = document.createElement("strong");
        title.textContent = eventLabel(item);
        const time = document.createElement("span");
        time.textContent = `${clock(item.start)} · ${unit(Math.round(item.end - item.start), "second")}`;
        text.append(title, time);
        button.append(thumb, text);
        button.addEventListener("click", () => load(item, 0, true));
        row.append(button);
        return row;
      })
    );
    if (!items.length) {
      const empty = document.createElement("li");
      empty.className = "nvr-empty";
      empty.textContent = t("timeline.no_events");
      list.append(empty);
    }
    markActive();
  }

  function markActive() {
    list.querySelector("[aria-current]")?.removeAttribute("aria-current");
    if (!current) return;
    const active = list.querySelector(`[data-event-id="${CSS.escape(current.id)}"]`);
    if (!active) return;
    active.setAttribute("aria-current", "true");
    // Scroll the list only, never the page.
    const box = list.getBoundingClientRect();
    const row = active.getBoundingClientRect();
    if (row.top < box.top) list.scrollTop -= box.top - row.top + 8;
    else if (row.bottom > box.bottom) list.scrollTop += row.bottom - box.bottom + 8;
  }

  // ---- SD card (loaded on demand, the camera has to be asked) -------------------------------------------------

  let sdRequested = false;
  let sdMessage = () => "";
  let sdLoading = false;
  function showSdStatus(message = sdMessage, loading = sdLoading) {
    sdMessage = message;
    sdLoading = loading;
    const status = $("sd-status");
    if (!status) return;
    status.textContent = sdToggle?.checked ? sdMessage() : "";
    status.classList.toggle("is-loading", Boolean(sdToggle?.checked && sdLoading));
  }

  async function loadSdCard() {
    if (sdRequested || !data.sd_card_available || !data.camera_id) return;
    sdRequested = true;
    showSdStatus(() => t("sd_card.loading_sd_card_content"), true);
    try {
      const params = new URLSearchParams({ camera_id: String(data.camera_id), date_from: data.day, date_to: data.day });
      const response = await fetch(tbcUrl(`/api/sd-card/recordings?${params}`), {
        credentials: "same-origin",
        headers: { Accept: "application/json" },
      });
      const payload = await response.json().catch(() => ({}));
      if (!response.ok) throw new Error(payload.error || "");
      const iso = (value) => String(value).replace(" ", "T");
      sdCard = toItems(
        (payload.recordings || [])
          .filter((row) => row.start_time)
          .map((row) => ({
            id: `sd-${row.source}-${row.start_id}`,
            start: iso(row.start_time),
            end: iso(row.end_time || row.start_time),
            duration: row.duration_seconds || 0,
            label: row.trigger_label || row.file_name,
            media_url: row.media_url,
            detection_key: "sdcard",
          })),
        "sdcard"
      );
      showSdStatus(() => (sdCard.length ? "" : t("sd_card.no_sd_card_recordings_found")), false);
      if (!current && gap.hidden === false) start();
      draw();
    } catch (error) {
      // The timeline still works with local recordings. Switching the SD card off and on
      // again asks the camera once more.
      sdRequested = false;
      showSdStatus(() => error.message || t("sd_card.load_failed"), false);
    }
  }
  sdToggle?.addEventListener("change", () => {
    showSdStatus();
    if (sdToggle.checked) loadSdCard();
    draw();
  });

  // ---- camera and day navigation -------------------------------------------------

  // Switching the camera keeps the moment, so one event can be followed across cameras.
  root.querySelectorAll("[data-camera-link]").forEach((link) => {
    const keepTime = () => { link.hash = `t=${Math.round(cursor)}`; };
    link.addEventListener("click", keepTime);
    link.addEventListener("auxclick", keepTime);
  });
  // After the page itself: a stale snapshot makes the server ask the camera first.
  window.addEventListener("load", () => {
    // One at a time: offline cameras take seconds to fail, and browsers only open six
    // connections per server - all at once they would hold up the video and event list.
    const images = [...root.querySelectorAll("[data-camera-thumb]")];
    const loadNext = () => {
      const image = images.shift();
      if (!image) return;
      image.addEventListener("load", loadNext, { once: true });
      image.addEventListener("error", () => { image.remove(); loadNext(); }, { once: true });
      image.src = image.dataset.src;
    };
    loadNext();
  });
  root.querySelector("[data-camera-link][aria-current]")?.scrollIntoView({ block: "nearest", inline: "center" });
  $("day").addEventListener("change", (event) => {
    if (event.target.value) event.target.form.requestSubmit();
  });

  // ---- init -------------------------------------------------

  function start() {
    const requested = /^#t=(\d+)/.exec(window.location.hash);
    if (requested) return seek(Number(requested[1]), { play: false, snap: 60 });
    const newest = [continuous, events, sdItems()].map((items) => items[items.length - 1]).filter(Boolean).sort((a, b) => b.start - a.start)[0];
    if (newest) return load(newest, 0, false);
    const now = (Date.now() - dayStart) / 1000;
    return seek(now >= 0 && now < DAY ? now : DAY / 2, { play: false });
  }

  function renderTexts() {
    chips.render();
    renderList();
    showSdStatus();
    setSpan(span);
  }

  readColors();
  renderTexts();
  start();
  if (sdToggle?.checked) loadSdCard();
  document.addEventListener("tbc:i18n-ready", renderTexts);
  new ResizeObserver(draw).observe(canvas);
  window.matchMedia("(prefers-color-scheme: dark)").addEventListener("change", () => { readColors(); draw(); });
})();
