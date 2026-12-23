(() => {
  const script = document.currentScript;
  const seconds = Number(script?.dataset.dashboardRefreshSeconds || 0);
  if (!Number.isFinite(seconds) || seconds < 5) return;

  // An interval, not a single timeout: a tick skipped because the tab is hidden
  // or in use must be made up for later instead of ending the refresh for good.
  window.setInterval(() => {
    // Do not interrupt someone interacting with a menu, dialog, or form.
    if (
      document.hidden ||
      document.querySelector(
        "input:focus, select:focus, textarea:focus, [contenteditable='true']:focus, dialog[open], .dropdown-menu.show"
      )
    ) return;
    window.location.reload();
  }, seconds * 1000);
})();
