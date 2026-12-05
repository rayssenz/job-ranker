"use strict";

/* The keys of the rating page: 1 to 5 rate the job, S skips it, B opens the last rating.
   Each key presses the button or follows the link that names it. Without this file the
   buttons still work. */

/* One key per page. The answer is a new page, so a second key would rate the same job twice. */
let used = false;

document.addEventListener("keydown", (event) => {
  /* A key that is held down repeats on the next page too, and would rate the next job. */
  if (used || event.repeat || event.ctrlKey || event.metaKey || event.altKey) {
    return;
  }
  const where = event.target;
  if (
    where instanceof HTMLInputElement ||
    where instanceof HTMLTextAreaElement ||
    where instanceof HTMLSelectElement ||
    (where instanceof HTMLElement && where.isContentEditable)
  ) {
    return;
  }
  const key = event.key.toLowerCase();
  let named = null;
  for (const element of document.querySelectorAll("[data-key]")) {
    if (element.dataset.key === key) {
      named = element;
      break;
    }
  }
  if (!named) {
    return;
  }
  event.preventDefault();
  used = true;
  if (named instanceof HTMLButtonElement && named.form) {
    named.form.requestSubmit(named);
  } else {
    named.click();
  }
});

/* A page restored by the back button of the browser takes a key again. */
window.addEventListener("pageshow", () => {
  used = false;
});
