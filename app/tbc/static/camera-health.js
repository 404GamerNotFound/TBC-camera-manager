(() => {
  "use strict";

  const panel = document.querySelector("[data-health-history]");
  if (!panel) return;

  const cameraId = panel.dataset.cameraId;
  const windowSelect = panel.querySelector("[data-health-history-window]");
  const chartsContainer = panel.querySelector("[data-health-history-charts]");
  const emptyHint = panel.querySelector("[data-health-history-empty]");

  const SVG_NS = "http://www.w3.org/2000/svg";
  const CHART_WIDTH = 640;
  const CHART_HEIGHT = 60;

  function label(key, fallback) {
    return window.tbcI18n ? window.tbcI18n.t(key) : fallback;
  }

  function buildAvailabilityStrip(buckets) {
    const wrap = document.createElement("div");
    wrap.className = "health-availability-strip";
    buckets.forEach((bucket) => {
      const segment = document.createElement("span");
      const ratio = bucket.sample_count > 0 ? bucket.error_count / bucket.sample_count : 0;
      segment.className = `health-availability-segment ${ratio === 0 ? "is-ok" : ratio < 0.5 ? "is-warning" : "is-error"}`;
      segment.title = `${bucket.bucket_start}: ${bucket.error_count}/${bucket.sample_count}`;
      wrap.appendChild(segment);
    });
    return wrap;
  }

  function buildSparkline(rowLabel, buckets, key, unit) {
    const values = buckets.map((bucket) => bucket[key]).filter((value) => value !== null && value !== undefined);
    if (values.length === 0) return null;

    const min = Math.min(...values);
    const max = Math.max(...values);
    const span = max - min || 1;

    const points = buckets
      .map((bucket, index) => {
        const value = bucket[key];
        if (value === null || value === undefined) return null;
        const x = (index / Math.max(1, buckets.length - 1)) * CHART_WIDTH;
        const y = CHART_HEIGHT - ((value - min) / span) * (CHART_HEIGHT - 8) - 4;
        return `${x.toFixed(1)},${y.toFixed(1)}`;
      })
      .filter(Boolean);

    const svg = document.createElementNS(SVG_NS, "svg");
    svg.setAttribute("viewBox", `0 0 ${CHART_WIDTH} ${CHART_HEIGHT}`);
    svg.setAttribute("preserveAspectRatio", "none");
    svg.classList.add("health-sparkline-svg");

    const polyline = document.createElementNS(SVG_NS, "polyline");
    polyline.setAttribute("points", points.join(" "));
    polyline.setAttribute("class", "health-sparkline-line");
    svg.appendChild(polyline);

    const row = document.createElement("div");
    row.className = "health-sparkline";
    const heading = document.createElement("span");
    heading.className = "health-sparkline-label";
    heading.textContent = `${rowLabel} (${values[values.length - 1].toFixed(1)}${unit})`;
    row.appendChild(heading);
    row.appendChild(svg);
    return row;
  }

  async function refresh() {
    const windowValue = windowSelect.value;
    let response;
    try {
      response = await fetch(
        tbcUrl(`/cameras/${cameraId}/health/history.json?window=${encodeURIComponent(windowValue)}`),
        { credentials: "same-origin" }
      );
    } catch (_) {
      return;
    }
    if (!response.ok) return;
    const data = await response.json();
    const buckets = data.buckets || [];
    chartsContainer.innerHTML = "";
    if (buckets.length === 0) {
      if (emptyHint) {
        emptyHint.hidden = false;
        chartsContainer.appendChild(emptyHint);
      }
      return;
    }
    if (emptyHint) emptyHint.hidden = true;
    chartsContainer.appendChild(buildAvailabilityStrip(buckets));
    const cpuRow = buildSparkline(label("camera.cpu_load", "CPU load"), buckets, "avg_cpu_percent", "%");
    if (cpuRow) chartsContainer.appendChild(cpuRow);
    const codecRow = buildSparkline(label("camera.codec_data_rate", "Codec data rate"), buckets, "avg_codec_rate", "");
    if (codecRow) chartsContainer.appendChild(codecRow);
    const throughputRow = buildSparkline(
      label("camera.network_throughput", "Network throughput"),
      buckets,
      "avg_net_throughput",
      ""
    );
    if (throughputRow) chartsContainer.appendChild(throughputRow);
  }

  windowSelect?.addEventListener("change", refresh);
  refresh();
  document.addEventListener("tbc:i18n-ready", refresh, { once: true });
})();
