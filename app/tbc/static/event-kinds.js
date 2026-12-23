(() => {
  "use strict";

  // Groups the vendor-specific detection keys into the few kinds people actually look
  // for, with one color and icon each. Shared by the timeline and the activity page.
  const ICONS = {
    person: "M8.5 7a3.5 3.5 0 1 0 7 0 3.5 3.5 0 1 0-7 0M5 20c0-4 3-6.5 7-6.5s7 2.5 7 6.5",
    vehicle: "M4 16v-4l2-5h12l2 5v4zM4 12h16M7 16v2.5M17 16v2.5",
    animal:
      "M12 12c-3 0-5 3-5 5 0 1.6 1.3 2 2.5 2 1 0 1.5-.5 2.5-.5s1.5.5 2.5.5c1.2 0 2.5-.4 2.5-2 0-2-2-5-5-5M5.5 10v1M9.5 5.5V7M14.5 5.5V7M18.5 10v1",
    motion: "M13 3L5 14h6l-1 7 8-11h-6z",
    other: "M6 17v-6a6 6 0 0 1 12 0v6M4 17h16M10 20h4",
  };
  const PATTERNS = [
    ["person", /person|people|human|face|pedestrian/],
    ["vehicle", /vehicle|car(?![a-z])|truck|plate/],
    ["animal", /animal|dog|cat(?![a-z])|pet(?![a-z])|bark/],
    ["motion", /motion|(^|_)md(_|$)/],
  ];
  const KINDS = Object.keys(ICONS);
  const t = (key, params) => window.tbcI18n.t(key, params);

  const kindOf = (key) => {
    const value = String(key || "").toLowerCase();
    return (PATTERNS.find(([, pattern]) => pattern.test(value)) || ["other"])[0];
  };
  const kindLabel = (kind) => t(`timeline.kind_${kind}`);

  const eventLabel = (item) => {
    const plain = /^(?:ai_)?(person|vehicle|animal|motion)$/.exec(item.detection_key || "");
    if (plain) return kindLabel(plain[1]);
    const key = `detection.trigger_${item.detection_key}`;
    const translated = t(key);
    return translated === key ? item.label || kindLabel(kindOf(item.detection_key)) : translated;
  };

  const SVG = "http://www.w3.org/2000/svg";
  const icon = (path) => {
    const svg = document.createElementNS(SVG, "svg");
    svg.setAttribute("viewBox", "0 0 24 24");
    svg.setAttribute("class", "nvr-icon");
    svg.setAttribute("aria-hidden", "true");
    const shape = document.createElementNS(SVG, "path");
    shape.setAttribute("d", path);
    svg.append(shape);
    return svg;
  };

  // Filter chips: none pressed means "everything". Returns the live set of kinds.
  const filterChips = (container, countOf, onChange) => {
    const active = new Set();
    const render = () => {
      container.replaceChildren(
        ...KINDS.filter((kind) => countOf(kind) > 0).map((kind) => {
          const chip = document.createElement("button");
          chip.type = "button";
          chip.className = "nvr-chip";
          chip.dataset.kind = kind;
          chip.setAttribute("aria-pressed", String(active.has(kind)));
          const text = document.createElement("span");
          text.textContent = kindLabel(kind);
          const count = document.createElement("small");
          count.textContent = String(countOf(kind));
          chip.append(icon(ICONS[kind]), text, count);
          chip.addEventListener("click", () => {
            if (!active.delete(kind)) active.add(kind);
            chip.setAttribute("aria-pressed", String(active.has(kind)));
            onChange();
          });
          return chip;
        })
      );
    };
    return { render, matches: (key) => !active.size || active.has(kindOf(key)) };
  };

  // Floating thumbnail shown while pointing at a moment on a timeline.
  const createPreview = () => {
    const box = document.createElement("div");
    box.className = "nvr-preview";
    box.hidden = true;
    const image = document.createElement("img");
    image.alt = "";
    const text = document.createElement("span");
    box.append(image, text);
    document.body.append(box);
    image.addEventListener("error", () => { image.hidden = true; });
    return {
      show(x, top, label, src) {
        text.textContent = label;
        if (!src) image.hidden = true;
        else if (image.getAttribute("src") !== src) {
          image.hidden = false;
          image.src = src;
        }
        if (src && image.complete && image.naturalWidth) image.hidden = false;
        box.hidden = false;
        const half = box.offsetWidth / 2;
        box.style.left = `${Math.min(window.innerWidth - half - 8, Math.max(half + 8, x))}px`;
        box.style.top = `${top}px`;
      },
      hide() { box.hidden = true; },
    };
  };

  window.TBCEvents = { ICONS, KINDS, kindOf, kindLabel, eventLabel, icon, filterChips, createPreview };
})();
