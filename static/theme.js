"use strict";
/* Runs before the page is drawn so the right theme shows from the start. */
(() => {
  const root = document.documentElement, dark = matchMedia("(prefers-color-scheme: dark)");
  let saved = null;
  try { saved = localStorage.getItem("theme"); } catch { /* storage may be blocked */ }
  const set = t => {
    root.dataset.theme = t;
    const b = document.getElementById("theme");
    if (b) b.textContent = t === "dark" ? "☀ Light theme" : "☾ Dark theme";
    document.dispatchEvent(new Event("themechange"));
  };
  set(saved === "dark" || saved === "light" ? saved : dark.matches ? "dark" : "light");
  dark.addEventListener("change", e => { if (!saved) set(e.matches ? "dark" : "light"); });
  addEventListener("DOMContentLoaded", () => {
    set(root.dataset.theme);
    document.getElementById("theme").onclick = () => {
      saved = root.dataset.theme === "dark" ? "light" : "dark"; set(saved);
      try { localStorage.setItem("theme", saved); } catch { /* keep it for this visit */ }
    };
  });
})();
