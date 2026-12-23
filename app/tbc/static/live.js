(() => {
  const t = (key, parameters) => window.tbcI18n.t(key, parameters);
  const cards = Array.from(document.querySelectorAll("[data-live-card]"));
  const summary = document.querySelector("[data-live-summary]");
  const refreshButton = document.querySelector("[data-live-refresh]");
  const fullscreenButton = document.querySelector("[data-live-fullscreen]");
  const kioskExitButton = document.querySelector("[data-live-kiosk-exit]");
  const layoutToggleButton = document.querySelector("[data-live-layout-toggle]");
  const layoutForm = document.querySelector("[data-live-layout-form]");
  const rotationToggle = document.querySelector("[data-live-rotation-toggle]");
  const grid = document.querySelector("[data-live-grid]");
  const columnButtons = [...document.querySelectorAll("[data-live-columns-choice]")];
  const unfocusButton = document.querySelector("[data-live-unfocus]");
  const initialItemsElement = document.querySelector("[data-live-initial-items]");

  const initialItems = (() => {
    try {
      const items = JSON.parse(initialItemsElement?.textContent || "[]");
      return Array.isArray(items) ? items : [];
    } catch (_) {
      return [];
    }
  })();

  if (!cards.length) {
    // t() falls back to the raw key if this runs before i18n.js's own
    // locale fetch resolves (see the comment next to `tbc:i18n-ready` in
    // i18n.js) - redo it once ready instead of leaving "live.no_streams" on
    // screen.
    if (summary) {
      summary.textContent = t("live.no_streams");
      document.addEventListener(
        "tbc:i18n-ready",
        () => { summary.textContent = t("live.no_streams"); },
        { once: true },
      );
    }
    return;
  }

  const byKey = new Map(cards.map((card) => [card.dataset.liveKey, card]));
  const latestItems = new Map();
  let pollTimer = null;
  let focusedKey = null;
  let suspended = false;

  // --- WebRTC (go2rtc) transport preference --------------------------------
  // The admin-side toggle (live.html's layout form) only decides whether
  // WebRTC exists as an option at all (item.webrtc_available); which
  // transport an individual tile actually uses is the viewer's own choice,
  // remembered per tile so it survives reloads. A tile that fails to reach a
  // connected WebRTC state within WEBRTC_FALLBACK_MS - or drops afterward -
  // falls back to HLS for the rest of this page session without touching the
  // saved preference, so a transient hiccup doesn't silently forget the
  // viewer's choice.
  const WEBRTC_FALLBACK_MS = 5000;
  const webrtcFallback = new Set();
  const transportStorageKey = (key) => `tbc-live-transport-${key}`;

  const getPreferredTransport = (item) => {
    if (!item.webrtc_available || webrtcFallback.has(item.key)) return "hls";
    return window.localStorage.getItem(transportStorageKey(item.key)) === "webrtc" ? "webrtc" : "hls";
  };

  const setPreferredTransport = (key, transport) => {
    window.localStorage.setItem(transportStorageKey(key), transport);
    webrtcFallback.delete(key);
  };

  const statusClass = (status) => {
    if (status === "running") return "status-active";
    if (status === "starting") return "status-warning";
    if (status === "failed" || status === "missing") return "status-error";
    return "status-idle";
  };

  const setSummary = (items) => {
    if (!summary) return;
    const running = items.filter((item) => item.status === "running").length;
    const starting = items.filter((item) => item.status === "starting").length;
    const failed = items.filter((item) => item.status === "failed" || item.status === "missing").length;
    summary.className = `status-pill ${failed ? "status-error" : starting ? "status-warning" : "status-active"}`;
    const startingText = starting ? t("live.starting_count", {count: starting}) : "";
    const failedText = failed ? t("live.error_count", {count: failed}) : "";
    summary.textContent = `${running}/${items.length} ${t("live.status_live")}${startingText}${failedText}`;
  };

  const placeholderText = (status) => {
    if (status === "starting") return t("live.stream_starting");
    if (status === "failed") return t("live.stream_failed");
    if (status === "missing") return t("live.missing");
    if (status === "stopped") return t("live.stream_stopped");
    return t("live.waiting");
  };

  // --- Picture quality -------------------------------------------------------
  // Tiles show the camera's low-resolution stream if it has one (item.tile). The full stream is
  // only requested for the enlarged camera and for tiles about as large as that.
  const FULL_QUALITY_MIN_WIDTH = 700;

  const wantsFullQuality = (card) =>
    focusedKey ? card.dataset.liveKey === focusedKey : !card.hidden && card.clientWidth >= FULL_QUALITY_MIN_WIDTH;

  const fullQualityMissing = (item) =>
    item.tile.stream_key !== item.stream_key && item.status !== "running" && wantsFullQuality(byKey.get(item.key));

  // The item with the stream its tile should show now. Until the full stream runs, the small one
  // stays on screen.
  const shownStream = (item) => {
    const card = byKey.get(item.key);
    const full = card && item.status === "running" && (wantsFullQuality(card) || item.tile.status !== "running");
    return full ? item : { ...item, ...item.tile };
  };

  const endPlayer = (container, slot) => {
    const player = container[slot];
    if (!player) return null;
    container[slot] = null;
    player.destroy();
    // Browsers playing HLS themselves would go on loading, which keeps the stream alive.
    player.video.pause();
    player.video.removeAttribute("src");
    player.video.load();
    return player;
  };

  const destroyPlayer = (container) => {
    endPlayer(container, "_tbcNext");
    endPlayer(container, "_tbcPlayer");
  };

  const ensurePlaceholder = (container, status) => {
    const current = container.querySelector(".live-placeholder");
    if (current) {
      current.textContent = placeholderText(status);
      return;
    }
    destroyPlayer(container);
    container.innerHTML = "";
    const placeholder = document.createElement("div");
    placeholder.className = "live-placeholder";
    placeholder.textContent = placeholderText(status);
    container.append(placeholder);
  };

  // Builds the TBCPlayer options for a live item, including the WebRTC
  // connect-timeout/drop fallback wiring when the chosen transport is
  // "webrtc".
  const makeLiveOptions = (item, cameraId, channel, canControl, isShown, onFallback) => {
    const transport = getPreferredTransport(item);
    const src = transport === "webrtc" ? item.webrtc_offer_url : item.playlist_url;
    const options = {
      mode: "live",
      src,
      transport,
      autoplay: true,
      muted: true,
      ptz: canControl && cameraId ? { cameraId, channel, onError: () => {} } : null,
      detection: cameraId ? { cameraId } : null,
    };
    if (transport === "webrtc") {
      let timeoutId = null;
      const fallback = () => {
        if (timeoutId) {
          window.clearTimeout(timeoutId);
          timeoutId = null;
        }
        // Replaced in the meantime, e.g. by the stream of another quality.
        if (!isShown() || webrtcFallback.has(item.key)) return;
        webrtcFallback.add(item.key);
        onFallback();
      };
      timeoutId = window.setTimeout(fallback, WEBRTC_FALLBACK_MS);
      options.onWebrtcError = fallback;
      options.onWebrtcStateChange = (state) => {
        if (state === "connected" || state === "completed") {
          if (timeoutId) {
            window.clearTimeout(timeoutId);
            timeoutId = null;
          }
        } else if (state === "failed" || state === "disconnected" || state === "closed") {
          fallback();
        }
      };
    }
    return options;
  };

  const updateTransportSwitch = (card, item) => {
    const switchEl = card && card.querySelector("[data-live-transport-switch]");
    if (!switchEl) return;
    if (!item.webrtc_available) {
      switchEl.hidden = true;
      return;
    }
    switchEl.hidden = false;
    const active = getPreferredTransport(item);
    switchEl.querySelectorAll("[data-live-transport-btn]").forEach((button) => {
      button.classList.toggle("is-active", button.dataset.liveTransportBtn === active);
    });
  };

  const ensureVideo = (container, item) => {
    const transport = getPreferredTransport(item);
    const src = transport === "webrtc" ? item.webrtc_offer_url : item.playlist_url;
    const card = container.closest("[data-live-card]");
    const shows = (player) => player?.video.dataset.tbcSrc === src && player.video.dataset.tbcTransport === transport;
    const removeLayer = (slot) => endPlayer(container, slot)?.shell.parentElement.remove();
    updateTransportSwitch(card, item);
    if (shows(container._tbcNext)) return;
    removeLayer("_tbcNext");
    if (shows(container._tbcPlayer)) return;

    // A picture that is already playing stays until the new stream shows its first one.
    const playing = container._tbcPlayer?.video.readyState >= 2;
    if (!playing) {
      destroyPlayer(container);
      container.innerHTML = "";
    }
    const layer = document.createElement("div");
    layer.className = "live-layer";
    const video = document.createElement("video");
    video.className = "live-video";
    layer.append(video);
    container.append(layer);
    const cameraId = container.dataset.cameraId;
    const canControl = container.dataset.canControl === "1" && !!item.ptz_supported;
    const options = makeLiveOptions(
      item,
      cameraId,
      Number(container.dataset.controlChannel || 0),
      canControl,
      () => container.contains(video),
      () => {
        const latest = latestItems.get(item.key);
        if (latest) renderItem(latest);
      }
    );
    const player = new window.TBCPlayer(video, options);
    if (!playing) {
      container._tbcPlayer = player;
      return;
    }
    container._tbcNext = player;
    layer.classList.add("is-loading");
    const swap = () => {
      if (container._tbcNext !== player) return;
      if (container.contains(document.fullscreenElement)) {
        // Removing the old player now would throw the viewer out of full screen.
        document.addEventListener("fullscreenchange", swap, { once: true });
        return;
      }
      const old = container._tbcPlayer?.video;
      if (old && !old.muted) {
        video.volume = old.volume;
        video.muted = false;
      }
      container._tbcNext = null;
      removeLayer("_tbcPlayer");
      container._tbcPlayer = player;
      layer.classList.remove("is-loading");
    };
    video.addEventListener("playing", swap, { once: true });
  };

  // Without a manual restart button on the wall, a camera that once
  // fails would otherwise stay dark until someone reloads the page. Retry it
  // automatically instead, with a cooldown so a persistently broken camera
  // doesn't get hammered every poll cycle.
  const AUTO_RETRY_COOLDOWN_MS = 20000;
  const lastAutoRetry = new Map();

  const maybeAutoRetry = (item) => {
    if (item.status !== "failed") return;
    const last = lastAutoRetry.get(item.stream_key) || 0;
    const now = Date.now();
    if (now - last < AUTO_RETRY_COOLDOWN_MS) return;
    lastAutoRetry.set(item.stream_key, now);
    startLiveItem(item.stream_key).catch(() => {});
  };

  const renderItem = (latest) => {
    if (suspended) return;
    latestItems.set(latest.key, latest);
    const card = byKey.get(latest.key);
    if (!card) return;
    const item = shownStream(latest);
    card.dataset.liveState = item.status;
    const pill = card.querySelector("[data-live-status]");
    const message = card.querySelector("[data-live-message]");
    const errorDetails = card.querySelector("[data-live-error-details]");
    const player = card.querySelector("[data-live-player]");
    if (pill) {
      pill.className = `status-pill ${statusClass(item.status)}`;
      const statusKey = `status.${item.status}`;
      const statusText = t(statusKey);
      pill.textContent = statusText === statusKey ? item.status : statusText;
    }
    if (message) {
      message.textContent = item.message || "";
    }
    if (errorDetails) {
      // The API already redacts RTSP credentials before placing this message
      // in the item payload. Only show the expandable diagnostic on an actual
      // failed/missing stream, not while a healthy stream is starting.
      const hasErrorDetails = Boolean(item.message) && (item.status === "failed" || item.status === "missing");
      errorDetails.hidden = !hasErrorDetails;
      if (!hasErrorDetails) errorDetails.open = false;
    }
    if (player) {
      if (item.status === "running") {
        ensureVideo(player, item);
      } else {
        ensurePlaceholder(player, item.status);
        updateTransportSwitch(card, item);
      }
    }
    maybeAutoRetry(item);
  };

  const renderItems = (items) => {
    items.forEach(renderItem);
    setSummary(items.map(shownStream));
  };

  // The Home Assistant Supervisor strips the ingress prefix before forwarding
  // requests to TBC, but browser-side requests still need that prefix. The
  // template normally supplies it via TBC_INGRESS_PREFIX. Android WebViews
  // and installed PWAs can retain a page while the Supervisor rotates an
  // ingress token, however, so also recover it from the current URL instead
  // of falling back to Home Assistant's own root-level /api endpoint.
  const ingressPrefixFromLocation = () =>
    window.location.pathname.match(/^\/api\/hassio_ingress\/[^/]+(?=\/|$)/)?.[0] || "";

  const withIngressPrefix = (path) => {
    const prefix = window.TBC_INGRESS_PREFIX || ingressPrefixFromLocation();
    return prefix + path;
  };

  const fetchJson = async (url, options = {}) => {
    const response = await fetch(withIngressPrefix(url), {
      credentials: "same-origin",
      headers: {"Accept": "application/json"},
      ...options,
    });
    const data = await response.json().catch(() => ({}));
    if (response.status === 401) {
      // A session can expire while the live wall remains open in a mobile
      // WebView. Reload through the app's own login route rather than keeping
      // a stale page alive and repeatedly showing a generic API failure.
      window.location.assign(withIngressPrefix("/login"));
      throw new Error("unauthorized");
    }
    if (!response.ok) {
      throw new Error(data.error || t("live.api_failed"));
    }
    return data;
  };

  const refresh = async () => {
    const full = cards.filter(wantsFullQuality).map((card) => encodeURIComponent(card.dataset.liveKey));
    const data = await fetchJson(`/api/live/status?watching=1&full=${full.join(",")}`);
    renderItems(data.items || []);
    return data.items || [];
  };

  const startLiveItem = async (key) => {
    const data = await fetchJson(`/api/live/${encodeURIComponent(key)}/start`, {method: "POST"});
    return data.item;
  };

  let pollFailures = 0;

  const schedulePolling = () => {
    window.clearTimeout(pollTimer);
    if (suspended) return;
    // Look more often while a stream is about to appear.
    const starting = [...latestItems.values()].some(
      (item) => shownStream(item).status === "starting" || fullQualityMissing(item)
    );
    pollTimer = window.setTimeout(() => {
      refresh()
        .then(() => {
          pollFailures = 0;
        })
        .catch((error) => {
          // A single failed poll is usually a transient hiccup (mobile network,
          // Ingress proxy blip) that the next 3s cycle heals on its own - only
          // surface the error once it persists, so the summary doesn't flicker
          // red while the streams themselves keep playing fine.
          pollFailures += 1;
          // The initial state is rendered by the server, so a browser-side
          // polling outage must not replace a working wall with a misleading
          // global "Live API could not be loaded" message. Keep showing the
          // last known stream state and retry on the next cycle.
          if (pollFailures < 2 || !summary || latestItems.size) return;
          summary.className = "status-pill status-warning";
          summary.textContent = t("live.starting");
        })
        .finally(schedulePolling);
    }, starting ? 1000 : 3000);
  };

  // --- Hidden page -----------------------------------------------------------
  // Nobody watches a hidden tab: end its players and stop asking, so the server can stop the
  // streams. A short look at another tab does not interrupt anything.
  const SUSPEND_AFTER_MS = 30000;
  let suspendTimer = null;

  const suspend = () => {
    if (!document.hidden || document.pictureInPictureElement) return;
    suspended = true;
    window.clearTimeout(pollTimer);
    cards.forEach((card) => {
      ensurePlaceholder(card.querySelector("[data-live-player]"), "starting");
      card.dataset.liveState = "starting";
    });
  };

  document.addEventListener("visibilitychange", () => {
    window.clearTimeout(suspendTimer);
    if (document.hidden) {
      suspendTimer = window.setTimeout(suspend, SUSPEND_AFTER_MS);
    } else if (suspended) {
      suspended = false;
      refresh().catch(() => {}).finally(schedulePolling);
    }
  });

  // --- Fullscreen / kiosk mode -------------------------------------------
  const setKiosk = (active) => {
    document.body.classList.toggle("live-kiosk", active);
    if (kioskExitButton) kioskExitButton.hidden = !active;
    layoutChanged();
  };

  const leaveKiosk = () => {
    if (document.fullscreenElement) document.exitFullscreen();
    else setKiosk(false);
  };

  fullscreenButton?.addEventListener("click", () => {
    const root = document.documentElement;
    // iPhones and some embedded browsers have no page fullscreen: still hide the app's own bars.
    if (!root.requestFullscreen) setKiosk(true);
    else root.requestFullscreen().catch(() => setKiosk(true));
  });

  kioskExitButton?.addEventListener("click", leaveKiosk);

  // A single player going fullscreen fires this too; only the whole page is the kiosk.
  document.addEventListener("fullscreenchange", () => setKiosk(document.fullscreenElement === document.documentElement));

  // --- Columns -------------------------------------------------------------
  // The administrator's layout is the default; a viewer can pick another number of columns for
  // this browser. Tiles never span more columns than there are, or the grid would grow sideways.
  const COLUMNS_STORAGE_KEY = "tbc-live-columns";
  const phone = window.matchMedia("(max-width: 760px)");
  let columns = 3;

  // Detection boxes are drawn for the player's current size and are redrawn on resize.
  const layoutChanged = () => window.dispatchEvent(new Event("resize"));

  const applySpan = (card, columnSpan, rowSpan) => {
    const width = Math.min(columns, columnSpan);
    card.style.gridColumn = `span ${width}`;
    card.style.gridRow = `span ${phone.matches ? width : rowSpan}`;
  };

  const applyColumns = () => {
    const stored = window.localStorage.getItem(COLUMNS_STORAGE_KEY) || "";
    const choice = columnButtons.some((button) => button.dataset.liveColumnsChoice === stored) ? stored : "";
    columnButtons.forEach((button) => {
      button.setAttribute("aria-pressed", String(button.dataset.liveColumnsChoice === choice));
    });
    if (phone.matches) columns = choice ? 2 : 1;
    else columns = Number(choice || grid.dataset.liveColumns || 3);
    grid.style.setProperty("--live-columns", columns);
    cards.forEach((card) => applySpan(card, Number(card.dataset.columnSpan || 1), Number(card.dataset.rowSpan || 1)));
    applyRotation();
    layoutChanged();
  };

  columnButtons.forEach((button) => {
    button.addEventListener("click", () => {
      window.localStorage.setItem(COLUMNS_STORAGE_KEY, button.dataset.liveColumnsChoice);
      applyColumns();
    });
  });
  phone.addEventListener("change", () => applyColumns());

  // --- Focus: one camera large, the others next to it ------------------------
  // Only CSS changes, so every stream keeps playing. The camera is kept in the address, so a
  // reload or a bookmark opens the same view.
  const setFocus = (key) => {
    focusedKey = byKey.has(key) ? key : null;
    grid.classList.toggle("is-focus", !!focusedKey);
    cards.forEach((card) => {
      const focused = card.dataset.liveKey === focusedKey;
      card.classList.toggle("is-focused", focused);
      card.querySelector("[data-live-focus]")?.setAttribute("aria-pressed", String(focused));
    });
    document.querySelectorAll("[data-live-rotation-control], [data-live-columns-control]").forEach((control) => {
      control.hidden = !!focusedKey;
    });
    if (unfocusButton) unfocusButton.hidden = !focusedKey;
    // The large picture is at the top of the page, the selected tile may have been far
    // below. Not animated: the page gets shorter in the same step, which cancels the animation.
    if (focusedKey) window.scrollTo({ top: 0, behavior: "instant" });
    const { pathname, search } = window.location;
    window.history.replaceState(null, "", pathname + search + (focusedKey ? `#${focusedKey}` : ""));
    applyRotation();
    layoutChanged();
    if (!latestItems.size) return;
    renderItems([...latestItems.values()]);
    refresh().catch(() => {}).finally(schedulePolling);
  };

  cards.forEach((card) => {
    const key = card.dataset.liveKey;
    card.querySelector("[data-live-expand]")?.addEventListener("click", (event) => {
      if (key === focusedKey || event.target.closest(".tbc-player-bar, .tbc-ptz, button, input, a")) return;
      setFocus(key);
    });
    card.querySelector("[data-live-focus]")?.addEventListener("click", () => {
      setFocus(key === focusedKey ? null : key);
    });
    card.querySelectorAll("[data-live-transport-btn]").forEach((button) => {
      button.addEventListener("click", (event) => {
        event.stopPropagation();
        setPreferredTransport(key, button.dataset.liveTransportBtn);
        const item = latestItems.get(key);
        if (item) renderItem(item);
      });
    });
  });

  unfocusButton?.addEventListener("click", () => setFocus(null));
  document.addEventListener("keydown", (event) => {
    // While the browser is in fullscreen it handles Escape itself.
    if (event.key !== "Escape" || document.fullscreenElement || document.querySelector("dialog[open]")) return;
    if (focusedKey) setFocus(null);
    else if (document.body.classList.contains("live-kiosk")) setKiosk(false);
  });

  // --- Admin: drag-to-resize card corner ------------------------------------
  // Pixels of drag movement per grid-unit step. Deliberately not measured from
  // the actual rendered column/row size (which varies with content and would
  // make the drag feel jumpy) - a fixed step gives a predictable, steady feel
  // while still growing/shrinking the tile as the pointer moves.
  const RESIZE_COLUMN_STEP_PX = 70;
  const RESIZE_ROW_STEP_PX = 90;

  document.querySelectorAll("[data-live-resize-handle]").forEach((handle) => {
    const card = handle.closest("[data-live-card]");
    const key = card.dataset.liveKey;

    const saveSpan = async (columnSpan, rowSpan) => {
      try {
        await fetchJson("/api/live/layout/item", {
          method: "POST",
          headers: {"Content-Type": "application/json"},
          body: JSON.stringify({
            live_key: key,
            column_span: columnSpan,
            row_span: rowSpan,
            sort_order: Number(card.dataset.sortOrder || 0),
          }),
        });
      } catch (error) {
        // best effort; the visual change already applied locally
      }
    };

    handle.addEventListener("pointerdown", (event) => {
      event.preventDefault();
      const startX = event.clientX;
      const startY = event.clientY;
      const startColumnSpan = Number(card.dataset.columnSpan || 1);
      const startRowSpan = Number(card.dataset.rowSpan || 1);
      let columnSpan = startColumnSpan;
      let rowSpan = startRowSpan;
      card.classList.add("is-resizing");

      const onMove = (moveEvent) => {
        const deltaX = moveEvent.clientX - startX;
        const deltaY = moveEvent.clientY - startY;
        columnSpan = Math.max(1, Math.min(4, startColumnSpan + Math.round(deltaX / RESIZE_COLUMN_STEP_PX)));
        rowSpan = Math.max(1, Math.min(4, startRowSpan + Math.round(deltaY / RESIZE_ROW_STEP_PX)));
        applySpan(card, columnSpan, rowSpan);
      };

      const onUp = () => {
        document.removeEventListener("pointermove", onMove);
        document.removeEventListener("pointerup", onUp);
        card.classList.remove("is-resizing");
        card.dataset.columnSpan = String(columnSpan);
        card.dataset.rowSpan = String(rowSpan);
        layoutChanged();
        if (columnSpan !== startColumnSpan || rowSpan !== startRowSpan) {
          saveSpan(columnSpan, rowSpan);
        }
      };

      document.addEventListener("pointermove", onMove);
      document.addEventListener("pointerup", onUp);
    });
  });

  // --- Admin: drag-and-drop tile reordering ---------------------------------
  let draggedKey = null;

  const persistOrder = () => {
    const ordered = Array.from(grid?.querySelectorAll("[data-live-card]") || []);
    ordered.forEach((card, index) => {
      card.dataset.sortOrder = String(index);
      const key = card.dataset.liveKey;
      const columnSpan = Number(card.dataset.columnSpan || 1);
      const rowSpan = Number(card.dataset.rowSpan || 1);
      fetchJson("/api/live/layout/item", {
        method: "POST",
        headers: {"Content-Type": "application/json"},
        body: JSON.stringify({live_key: key, column_span: columnSpan, row_span: rowSpan, sort_order: index}),
      }).catch(() => {});
    });
  };

  cards.forEach((card) => {
    const handle = card.querySelector("[data-live-drag-handle]");
    if (!handle) return;
    handle.addEventListener("dragstart", (event) => {
      draggedKey = card.dataset.liveKey;
      card.classList.add("is-dragging");
      event.dataTransfer.effectAllowed = "move";
      event.dataTransfer.setData("text/plain", draggedKey);
    });
    handle.addEventListener("dragend", () => {
      card.classList.remove("is-dragging");
      cards.forEach((other) => other.classList.remove("is-drop-target"));
    });
    card.addEventListener("dragover", (event) => {
      if (!draggedKey || draggedKey === card.dataset.liveKey) return;
      event.preventDefault();
      event.dataTransfer.dropEffect = "move";
      card.classList.add("is-drop-target");
    });
    card.addEventListener("dragleave", () => {
      card.classList.remove("is-drop-target");
    });
    card.addEventListener("drop", (event) => {
      event.preventDefault();
      card.classList.remove("is-drop-target");
      if (!draggedKey || draggedKey === card.dataset.liveKey || !grid) return;
      const draggedCard = byKey.get(draggedKey);
      if (!draggedCard) return;
      const targetRect = card.getBoundingClientRect();
      const insertAfter = event.clientX - targetRect.left > targetRect.width / 2;
      grid.insertBefore(draggedCard, insertAfter ? card.nextSibling : card);
      draggedKey = null;
      persistOrder();
    });
  });

  // --- Admin: layout panel toggle -------------------------------------------
  layoutToggleButton?.addEventListener("click", () => {
    if (!layoutForm) return;
    const nowHidden = !layoutForm.hidden;
    layoutForm.hidden = nowHidden;
    layoutToggleButton.setAttribute("aria-expanded", String(!nowHidden));
  });

  // --- Rotation: cycle through pages of cards when there are more than fit
  // on one screen. Page size is columns x columns (a simple, predictable
  // square page rather than trying to fit exact remaining vertical space,
  // which would need per-card span-aware bin packing).
  let rotationTimer = null;
  let rotationPage = 0;

  const applyRotation = () => {
    window.clearInterval(rotationTimer);
    const seconds = Number(grid.dataset.rotationSeconds || 15);
    const pageSize = Math.max(1, columns * columns);
    const enabled = !!rotationToggle?.checked && !focusedKey;
    // Tiles can have been dragged into another order since the page loaded.
    const ordered = [...grid.querySelectorAll("[data-live-card]")];
    if (!enabled || cards.length <= pageSize) {
      cards.forEach((card) => {
        card.hidden = false;
      });
      return;
    }
    const pageCount = Math.ceil(cards.length / pageSize);
    const showPage = (page) => {
      ordered.forEach((card, index) => {
        card.hidden = Math.floor(index / pageSize) !== page;
      });
    };
    rotationPage = rotationPage % pageCount;
    showPage(rotationPage);
    rotationTimer = window.setInterval(() => {
      rotationPage = (rotationPage + 1) % pageCount;
      showPage(rotationPage);
    }, Math.max(5, seconds) * 1000);
  };

  rotationToggle?.addEventListener("change", applyRotation);
  applyColumns();
  grid.style.setProperty("--live-others", Math.max(1, cards.length - 1));
  if (byKey.has(window.location.hash.slice(1))) setFocus(window.location.hash.slice(1));

  refreshButton?.addEventListener("click", () => {
    refresh().catch((error) => {
      if (summary && !latestItems.size) {
        summary.className = "status-pill status-warning";
        summary.textContent = t("live.starting");
      }
    });
  });

  renderItems(initialItems);
  refresh().catch(() => {}).finally(schedulePolling);
})();
