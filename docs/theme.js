// Positive / negative print. Runs in <head> so the page never flashes the wrong way.
// Positive is the default; the visitor's choice is remembered.
(() => {
  "use strict";
  const KEY = "ael-print";
  const root = document.documentElement;
  let saved = null;
  try { saved = localStorage.getItem(KEY); } catch (e) { /* storage blocked */ }
  const neg = saved === "neg";
  root.classList.toggle("neg", neg);

  function wire() {
    const btn = document.querySelector(".print-toggle");
    if (!btn) return;
    const label = () => {
      const on = root.classList.contains("neg");
      btn.setAttribute("aria-pressed", String(on));
      btn.querySelector(".pt-state").textContent = on ? "neg" : "pos";
    };
    label();
    btn.addEventListener("click", () => {
      const on = root.classList.toggle("neg");
      try { localStorage.setItem(KEY, on ? "neg" : "pos"); } catch (e) { /* storage blocked */ }
      label();
      dispatchEvent(new Event("themechange"));
    });
  }
  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", wire);
  else wire();
})();
