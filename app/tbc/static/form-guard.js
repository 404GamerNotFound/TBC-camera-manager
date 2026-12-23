(() => {
  "use strict";

  // Every destructive form asks before it is sent: anything submitted by a danger
  // button, plus forms marked data-confirm (data-confirm="off" opts out, e.g. where a
  // password already has to be typed). data-confirm-item names what is affected.
  // Runs in the capture phase so it also precedes page scripts that send via fetch().
  const confirmed = new WeakSet();

  const askForConfirmation = (action, item) =>
    new Promise((resolve) => {
      const t = window.tbcI18n?.t || ((key) => key);
      const dialog = document.createElement("dialog");
      dialog.className = "confirm-dialog";
      dialog.setAttribute("aria-labelledby", "confirm-dialog-title");
      dialog.setAttribute("aria-describedby", "confirm-dialog-message");
      const title = document.createElement("h2");
      title.id = "confirm-dialog-title";
      title.textContent = item ? `${action}: ${item}` : action;
      const message = document.createElement("p");
      message.id = "confirm-dialog-message";
      message.textContent = t("confirm.message");
      const row = document.createElement("div");
      row.className = "button-row";
      const cancel = document.createElement("button");
      cancel.type = "button";
      cancel.className = "secondary-button";
      cancel.autofocus = true;
      cancel.textContent = t("camera_form.cancel");
      const accept = document.createElement("button");
      accept.type = "button";
      accept.className = "danger-button";
      accept.textContent = action;
      cancel.addEventListener("click", () => dialog.close());
      accept.addEventListener("click", () => dialog.close("confirm"));
      dialog.addEventListener("click", (event) => {
        if (event.target !== dialog) return;
        const box = dialog.getBoundingClientRect();
        const inside =
          event.clientX >= box.left && event.clientX <= box.right && event.clientY >= box.top && event.clientY <= box.bottom;
        if (!inside) dialog.close();
      });
      dialog.addEventListener("close", () => {
        dialog.remove();
        resolve(dialog.returnValue === "confirm");
      });
      row.append(cancel, accept);
      dialog.append(title, message, row);
      document.body.append(dialog);
      dialog.showModal();
    });

  document.addEventListener(
    "submit",
    async (event) => {
      const form = event.target;
      if (!(form instanceof HTMLFormElement) || form.dataset.confirm === "off") return;
      if (confirmed.delete(form)) return;
      const submitter = event.submitter;
      if (!("confirm" in form.dataset) && !submitter?.matches(".danger-button, .danger-icon-button")) return;
      event.preventDefault();
      event.stopImmediatePropagation();
      const action = submitter?.getAttribute("aria-label") || submitter?.textContent.trim() || "";
      if (!(await askForConfirmation(action, form.dataset.confirmItem))) return;
      confirmed.add(form);
      form.requestSubmit(submitter);
      confirmed.delete(form);
    },
    true
  );

  // App-wide double-submit guard: once a form actually navigates (i.e. its submit
  // event was not preventDefault'ed by page-specific JS such as the zone editor),
  // its submit buttons are disabled so a second click on a slow connection can't
  // fire the same POST twice (duplicate cameras, double settings writes, ...).
  document.addEventListener("submit", (event) => {
    const form = event.target;
    if (!(form instanceof HTMLFormElement) || event.defaultPrevented) return;
    // Disable on the next tick, after the browser has serialized the form -
    // disabling synchronously would drop the clicked button's name/value from
    // the submitted data.
    window.setTimeout(() => {
      form.querySelectorAll('button[type="submit"], input[type="submit"], button:not([type])').forEach((button) => {
        button.disabled = true;
        button.setAttribute("aria-busy", "true");
      });
    }, 0);
  });

  // Coming back via the back/forward cache restores the DOM exactly as it was
  // left - mid-submit, with disabled buttons - so undo the guard there.
  window.addEventListener("pageshow", (event) => {
    if (!event.persisted) return;
    document.querySelectorAll('form [aria-busy="true"]').forEach((button) => {
      button.disabled = false;
      button.removeAttribute("aria-busy");
    });
  });
})();
