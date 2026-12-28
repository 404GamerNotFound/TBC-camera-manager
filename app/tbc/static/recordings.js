(() => {
  const toggle = document.querySelector("[data-filter-toggle]");
  const panel = document.querySelector("[data-filter-panel]");
  toggle?.addEventListener("click", () => {
    const open = panel.classList.toggle("is-open");
    toggle.setAttribute("aria-expanded", String(open));
  });

  const bulk = document.getElementById("clip-bulk");
  const boxes = Array.from(document.querySelectorAll("[data-clip-select]"));
  if (bulk && boxes.length) {
    const count = bulk.querySelector("[data-bulk-count]");
    const selected = () => boxes.filter((box) => box.checked);
    let last = null;

    const update = () => {
      const label = window.tbcI18n?.t("recordings.selected_count", { count: selected().length }) || "";
      count.textContent = label;
      bulk.dataset.confirmItem = label;
      bulk.hidden = selected().length === 0;
    };
    const setAll = (checked) => {
      boxes.forEach((box) => { box.checked = checked; });
      last = null;
      update();
    };

    boxes.forEach((box) => {
      // Enter would otherwise submit the form with its first button.
      box.addEventListener("keydown", (event) => {
        if (event.key === "Enter") event.preventDefault();
      });
      box.addEventListener("click", (event) => {
        // Shift+click extends the selection from the previously clicked clip.
        if (event.shiftKey && last && last !== box) {
          const [from, to] = [boxes.indexOf(last), boxes.indexOf(box)].sort((a, b) => a - b);
          boxes.slice(from, to + 1).forEach((item) => { item.checked = box.checked; });
        }
        last = box;
        update();
      });
    });
    bulk.querySelector("[data-bulk-all]").addEventListener("click", () => setAll(true));
    bulk.querySelector("[data-bulk-clear]").addEventListener("click", () => {
      setAll(false);
      boxes[0].focus({ preventScroll: true });
    });
    bulk.querySelector("[data-bulk-download]").addEventListener("click", () => {
      const query = new URLSearchParams(selected().map((box) => ["ids", box.value]));
      window.location.assign(`${bulk.dataset.archiveUrl}?${query}`);
    });
    // The back button can restore checked boxes, and the count needs the locale file.
    window.addEventListener("pageshow", update);
    document.addEventListener("tbc:i18n-ready", update);
    update();
  }

  if (!window.TBCPlayer) return;
  document.querySelectorAll("[data-clip-video]").forEach((video) => {
    new window.TBCPlayer(video, { mode: "vod", src: video.dataset.clipVideo });
  });
})();
