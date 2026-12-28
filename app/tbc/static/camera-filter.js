(() => {
  "use strict";

  // Status tiles and search field on the camera overview. The selection lives in
  // the URL so it survives the optional dashboard auto-refresh and can be bookmarked.
  const cards = Array.from(document.querySelectorAll("[data-camera-card]"));
  const buttons = Array.from(document.querySelectorAll("[data-fleet-filter]"));
  const search = document.querySelector("[data-camera-search]");
  const empty = document.querySelector("[data-camera-filter-empty]");
  if (!cards.length) return;

  const params = new URLSearchParams(window.location.search);
  let status = buttons.some((button) => button.dataset.fleetFilter === params.get("status")) ? params.get("status") : "";
  if (search) search.value = params.get("q") || "";

  const apply = () => {
    const query = (search?.value || "").trim().toLowerCase();
    let visible = 0;
    cards.forEach((card) => {
      const matchesStatus =
        !status || (status === "recording" ? card.dataset.recording === "1" : card.dataset.fleet === status);
      card.hidden = !(matchesStatus && card.dataset.search.toLowerCase().includes(query));
      if (!card.hidden) visible += 1;
    });
    buttons.forEach((button) => button.setAttribute("aria-pressed", String(button.dataset.fleetFilter === status)));
    if (empty) empty.hidden = visible > 0;

    const next = new URL(window.location.href);
    if (status) next.searchParams.set("status", status);
    else next.searchParams.delete("status");
    if (query) next.searchParams.set("q", query);
    else next.searchParams.delete("q");
    window.history.replaceState(window.history.state, "", next);
  };

  buttons.forEach((button) => {
    button.addEventListener("click", () => {
      status = status === button.dataset.fleetFilter ? "" : button.dataset.fleetFilter;
      apply();
    });
  });
  search?.addEventListener("input", apply);
  apply();
})();
