// agent-eval-loop site: a fast boot log, then a retro desktop with windows.
// Every boot line describes the real tool. No libraries, nothing from the network.
document.documentElement.classList.add("js");
if (localStorage.getItem("ael-screen") === "lcd") document.documentElement.classList.remove("crt");

(() => {
  "use strict";

  // ---- pixel icons (12×12) ------------------------------------------------
  const PAL = {
    k: "#1a1a2e", w: "#ffffff", g: "#c3c3d6", d: "#7d7d96", b: "#2f6fd6", c: "#5fd3f3",
    y: "#f5d142", o: "#f08a24", r: "#d93a3a", m: "#c040c0", G: "#3cb043", p: "#8a6bd1",
  };
  const ICONS = {
    chip: [
      "kkkkkkkkkkkk", "kwwwwwwwwwwk", "kwkkkkkkkkwk", "kwkbbkkyykwk", "kwkbbkkyykwk", "kwkkkkkkkkwk",
      "kwkGGkkrrkwk", "kwkGGkkrrkwk", "kwkkkkkkkkwk", "kwwwwwwwwwwk", "kkkkkkkkkkkk", "..kk....kk..",
    ],
    about: [
      "kkkkkkkkkkkk", "kggggggggggk", "kgkkkkkkkkgk", "kgkcwcccckgk", "kgkcccccbkgk", "kgkccccbbkgk",
      "kgkkkkkkkkgk", "kggggggggggk", "kkkkkkkkkkkk", "...kggggk...", ".kkkkkkkkkk.", ".kddddddddk.",
    ],
    rules: [
      ".kkkkkkkkkk.", "kwwwwkkwwwwk", "kwkkwkkwkkwk", "kwwwwkkwwwwk", "kwkkwkkwkkwk", "kwwwwkkwwwwk",
      "kwkkwkkwkkwk", "kwwwwkkwwwwk", "kwkkwkkwkkwk", "kwwwwkkwwwwk", "kkkkkkkkkkkk", ".kmmk..kppk.",
    ],
    trace: [
      "kkkk........", "kbbk........", "kkkk........", ".k..........", ".kkkkkkk....", ".k....kccck.",
      ".k....kccck.", ".k....kkkkk.", ".kkkkkkk....", "......kyyyk.", "......kyyyk.", "......kkkkk.",
    ],
    score: [
      ".....kk.....", "....kyyk....", "....kyyk....", "kkkkkyykkkkk", "kyyyyyyyyyyk", ".kyyyyyyyyk.",
      "..kyyyyyyk..", "..kyyyyyyk..", ".kyyykkyyyk.", ".kyyk..kyyk.", "kyyk....kyyk", "kkk......kkk",
    ],
    dataset: [
      "..kkkkkkkk..", ".kGGGGGGGGk.", ".kkkkkkkkkk.", ".kGGGGGGGGk.", ".kGwGGGGGGk.", ".kkkkkkkkkk.",
      ".kGGGGGGGGk.", ".kGwGGGGGGk.", ".kkkkkkkkkk.", ".kGGGGGGGGk.", ".kGwGGGGGGk.", "..kkkkkkkk..",
    ],
    run: [
      "kkkkkkkkkkkk", "kwwwwwwwwwwk", "kwwkkwwwwwwk", "kwwkrkkwwwwk", "kwwkrrrkkwwk", "kwwkrrrrrkwk",
      "kwwkrrrrrkwk", "kwwkrrrkkwwk", "kwwkrkkwwwwk", "kwwkkwwwwwwk", "kwwwwwwwwwwk", "kkkkkkkkkkkk",
    ],
    report: [
      "kkkkkkkk....", "kwwwwwwkk...", "kwwwwwwkwk..", "kwwwwwwkkkk.", "kwwwwwwwwwk.", "kwwwwwwwbwk.",
      "kwwwwwbwbwk.", "kwwywwbwbwk.", "kwwywrbwbwk.", "kwwywrbwbwk.", "kwwwwwwwwwk.", "kkkkkkkkkkk.",
    ],
    plugin: [
      "....kkkk....", "...kppppk...", "...kppppk...", "kkkkppppkkkk", "kppppppppppk", "kppppppppppk",
      "kkkppppppkkk", "..kppppppk..", "kkkppppppkkk", "kppppppppppk", "kppppppppppk", "kkkkkkkkkkkk",
    ],
    start: [
      "kkkkkkkkkkkk", "kgggggggggrk", "kkkkkkkkkkkk", "kkkkkkkkkkkk", "kGkkkkkkkkkk", "kkGkkkkkkkkk",
      "kkkGkkkkkkkk", "kkGkkkkkkkkk", "kGkkkGGGGkkk", "kkkkkkkkkkkk", "kkkkkkkkkkkk", "kkkkkkkkkkkk",
    ],
    bin: [
      "....kkkk....", "kkkkkkkkkkkk", "kggggggggggk", "kkkkkkkkkkkk", ".kgdgdgdgdk.", ".kgdgdgdgdk.",
      ".kgdrgdrgdk.", ".kgdgrrgddk.", ".kgdgrrgddk.", ".kgdrgdrgdk.", ".kgdgdgdgdk.", ".kkkkkkkkkk.",
    ],
  };
  const SVGNS = "http://www.w3.org/2000/svg";
  function icon(name) {
    const map = ICONS[name];
    const svg = document.createElementNS(SVGNS, "svg");
    svg.setAttribute("viewBox", "0 0 12 12");
    svg.setAttribute("shape-rendering", "crispEdges");
    svg.setAttribute("aria-hidden", "true");
    map.forEach((row, y) => {
      for (let x = 0; x < row.length; x++) {
        const ch = row[x];
        if (ch === ".") continue;
        const r = document.createElementNS(SVGNS, "rect");
        r.setAttribute("x", x); r.setAttribute("y", y);
        r.setAttribute("width", 1); r.setAttribute("height", 1);
        r.setAttribute("fill", PAL[ch]);
        svg.appendChild(r);
      }
    });
    return svg;
  }

  // ---- boot log ------------------------------------------------------------
  const cpus = Math.max(1, Math.min(16, navigator.hardwareConcurrency || 4));
  const L = (...parts) => parts; // [class, text] pairs
  function bootLines() {
    return [
      L(["w", "Welcome to "], ["c", "agent"], ["m", "-eval-"], ["y", "loop"], ["w", "!"]),
      L(["w", "\u00a0"]),
      L(["g", "  Found Python standard library. "], ["c", "No other dependency needed."]),
      L(["c", "Probing LLM SDKs... "], ["m", "openai"], ["c", ": wrapped. "], ["m", "anthropic"], ["c", ": OpenTelemetry spans."]),
      L(["c", "Mounting "], ["y", ".agent-eval-loop/loop.db"], ["c", " (SQLite)... Done."]),
      L(["g", "  Kept out of git: "], ["w", "traces can hold personal data."]),
      L(["c", "Loading redaction rules: "], ["m", "[EMAIL] [CPF] [CNPJ] [CARD] [SECRET]"], ["c", "... Done."]),
      L(["c", "Starting OTLP receiver on "], ["y", "127.0.0.1:4318"], ["c", " (loopback only)... Started."]),
      L(["w", "INIT: checks before the judge"]),
      L(["g", "  Deterministic checks available: "], ["y", "13"], ["g", ". Cost: "], ["y", "free"], ["g", "."]),
      L(["g", "  Judge model: "], ["m", "not set"], ["g", " (you pick it)."]),
      L(["g", "  Rubric "], ["y", "rubric_v0"], ["g", ": frozen by hash before any answer is scored."]),
      L(["g", "  Logical processors found: "], ["y", String(cpus)]),
      L(["g", "  Screen is "], ["y", innerWidth + "x" + innerHeight], ["g", " using a "], ["y", document.documentElement.classList.contains("crt") ? "CRT" : "LCD"], ["g", " monitor."]),
      L(["c", "Connecting agent adapters: "], ["m", "file.py:fn  module:fn  http  cmd"]),
      "BAR",
      L(["g", "  improve: "], ["w", "never applies a change."]),
      L(["c", "Network... "], ["y", "not required"], ["c", "."]),
      L(["w", "INIT: Entering runlevel 5"]),
    ];
  }

  const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
  let skipping = false;
  let booting = false;

  function line(parts) {
    const div = document.createElement("div");
    for (const [cls, text] of parts) {
      const s = document.createElement("span");
      s.className = cls;
      s.textContent = text;
      div.appendChild(s);
    }
    return div;
  }

  async function runBoot(desktopReady) {
    if (booting) return;
    booting = true;
    skipping = false;
    const reduce = matchMedia("(prefers-reduced-motion: reduce)").matches;
    const root = document.documentElement;
    const log = document.getElementById("boot-log");
    const row = document.getElementById("boot-cpus");
    log.textContent = "";
    row.textContent = "";
    root.classList.remove("booted");
    for (let i = 0; i < cpus; i++) row.appendChild(icon("chip"));
    const fast = () => skipping || reduce;

    for (const item of bootLines()) {
      if (item === "BAR") {
        const div = line([["w", "Autoconfiguring adapters... "]]);
        const bar = document.createElement("span");
        bar.className = "bar";
        const spin = document.createElement("span");
        div.append(bar, spin);
        log.appendChild(div);
        const total = 24;
        for (let i = 1; i <= total && !fast(); i++) {
          bar.textContent = "█".repeat(i);
          spin.textContent = "|/-\\"[i % 4];
          await sleep(28);
        }
        bar.textContent = "█".repeat(total);
        spin.textContent = "";
        div.appendChild(line([["w", " Done"]]).firstChild);
        continue;
      }
      log.appendChild(line(item));
      if (!fast()) await sleep(55 + Math.random() * 70);
    }
    await sleep(fast() ? (reduce && !skipping ? 600 : 0) : 380);
    root.classList.add("booted");
    sessionStorage.setItem("ael-booted", "1");
    booting = false;
    desktopReady();
  }

  // ---- desktop windows -----------------------------------------------------
  let z = 10;
  let cascade = 0;
  const openers = new Map();

  function openWin(id, opener) {
    const win = document.getElementById(id);
    if (!win || !win.classList.contains("doc")) return;
    if (opener) openers.set(id, opener);
    if (!win.classList.contains("open")) {
      const w = Math.min(680, innerWidth - 24);
      const left = Math.max(8, Math.min(innerWidth - w - 8, (innerWidth - w) / 2 + (cascade % 5) * 28 - 56));
      const top = Math.max(8, 40 + (cascade % 5) * 26);
      win.style.left = left + "px";
      win.style.top = top + "px";
      cascade++;
      win.classList.add("open");
    }
    win.style.zIndex = String(++z);
    const h = win.querySelector("h2");
    h.setAttribute("tabindex", "-1");
    h.focus({ preventScroll: true });
    history.replaceState(null, "", "#" + id);
  }

  function closeWin(win) {
    win.classList.remove("open");
    const opener = openers.get(win.id);
    const rest = [...document.querySelectorAll(".doc.open")].sort((a, b) => b.style.zIndex - a.style.zIndex);
    history.replaceState(null, "", rest.length ? "#" + rest[0].id : location.pathname);
    if (opener && document.contains(opener)) opener.focus();
  }

  function setupDesktop() {
    document.querySelectorAll(".icon[data-icon]").forEach((el) => el.prepend(icon(el.dataset.icon)));

    document.addEventListener("click", (e) => {
      const a = e.target.closest("[data-open]");
      if (a) { e.preventDefault(); openWin(a.dataset.open, a); return; }
      const x = e.target.closest(".win-close");
      if (x) closeWin(x.closest(".doc"));
    });

    document.querySelectorAll(".doc").forEach((win) => {
      win.addEventListener("pointerdown", () => { win.style.zIndex = String(++z); });
      const bar = win.querySelector(".win-title");
      bar.addEventListener("pointerdown", (e) => {
        if (e.target.closest(".win-close") || innerWidth <= 640) return;
        const r = win.getBoundingClientRect();
        const dx = e.clientX - r.left, dy = e.clientY - r.top;
        bar.setPointerCapture(e.pointerId);
        const move = (ev) => {
          win.style.left = Math.max(-r.width + 80, Math.min(innerWidth - 80, ev.clientX - dx)) + "px";
          win.style.top = Math.max(0, Math.min(innerHeight - 40, ev.clientY - dy)) + "px";
        };
        const up = () => { bar.removeEventListener("pointermove", move); bar.removeEventListener("pointerup", up); };
        bar.addEventListener("pointermove", move);
        bar.addEventListener("pointerup", up);
      });
    });

    document.addEventListener("keydown", (e) => {
      if (e.key !== "Escape") return;
      const top = [...document.querySelectorAll(".doc.open")].sort((a, b) => b.style.zIndex - a.style.zIndex)[0];
      if (top) closeWin(top);
    });

    const crt = document.getElementById("crt");
    const syncCrt = () => crt.setAttribute("aria-checked", String(document.documentElement.classList.contains("crt")));
    syncCrt();
    crt.addEventListener("click", () => {
      const on = document.documentElement.classList.toggle("crt");
      localStorage.setItem("ael-screen", on ? "crt" : "lcd");
      syncCrt();
    });

    document.getElementById("reboot").addEventListener("click", () => {
      document.querySelectorAll(".doc.open").forEach((w) => w.classList.remove("open"));
      runBoot(afterBoot);
    });
  }

  function afterBoot() {
    const id = location.hash.slice(1);
    if (id && document.getElementById(id)?.classList.contains("doc")) openWin(id);
  }

  function start() {
    setupDesktop();
    const skip = () => { skipping = true; };
    document.getElementById("boot-skip").addEventListener("click", skip);
    document.getElementById("boot").addEventListener("pointerdown", skip);
    document.addEventListener("keydown", () => { if (booting) skip(); });
    if (sessionStorage.getItem("ael-booted")) {
      document.documentElement.classList.add("booted");
      afterBoot();
    } else {
      runBoot(afterBoot);
    }
  }

  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", start);
  else start();
})();
