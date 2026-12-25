"use strict";

/* Copies the brief when the button is pressed, and only then. Without this file the text
   can still be selected and copied by hand. */

const brief = document.getElementById("brief");
const copied = document.getElementById("copied");

document.getElementById("copy").addEventListener("click", async () => {
  try {
    await navigator.clipboard.writeText(brief.value);
    copied.textContent = "Brief copied";
  } catch {
    brief.select();
    copied.textContent = "The browser did not allow it. The brief is selected, copy it by hand.";
  }
});
