// agent-eval-loop site: a title screen, then a pixel RPG screen whose quest log
// opens windows. No libraries, nothing from the network.
document.documentElement.classList.add("js");
if (localStorage.getItem("ael-screen") === "lcd") document.documentElement.classList.remove("crt");

(() => {
  "use strict";
  const PX = window.PX;
  const root = document.documentElement;

  // ---- rounds: the example agent, measured -----------------------------------
  const ROUNDS = [
    { pass: 13, cap: "baseline prompt" },
    { pass: 14, cap: "a wider prompt alone" },
    { pass: 20, cap: "a wider help-centre search · victory" },
  ];
  let round = 0;
  function showRound() {
    const r = ROUNDS[round];
    const fail = 20 - r.pass;
    document.getElementById("hp-agent").style.width = `calc((100% - 4px) * ${r.pass / 20})`;
    document.getElementById("hp-foe").style.width = `calc((100% - 4px) * ${fail / 20})`;
    PX.label(document.getElementById("round"), `Round ${round + 1}`, "#f5c542");
    PX.label(document.getElementById("hp-agent-txt"), `Pass ${r.pass}/20`, "#ffffff");
    PX.label(document.getElementById("hp-foe-txt"), `Fail ${fail}/20`, "#ffffff");
    document.getElementById("round-cap").textContent = r.cap;
    window.SCENE?.setRound(round + 1);
  }

  // ---- whole-pixel scaling: the scene is 192 px wide ------------------------
  function fit() {
    const chrome = 26;                                   // frame padding + borders around the canvas
    const availW = innerWidth - 24 - chrome;
    const availH = innerHeight - 340;
    const s = Math.floor(Math.min(availW, (availH * 16) / 9) / 192);
    if (s >= 3) root.style.setProperty("--game-w", `${s * 192 + chrome}px`);
    else root.style.removeProperty("--game-w");
  }

  // ---- title screen ----------------------------------------------------------
  const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
  let skipping = false, titling = false;

  function buildTitle() {
    const logo = document.getElementById("title-logo");
    logo.textContent = "";
    logo.appendChild(PX.text("agent-eval-loop", "#f5c542", "#8c1f2a"));
    const sub = document.getElementById("title-sub");
    sub.textContent = "";
    sub.appendChild(PX.text("A local quest to improve LLM agents", "#ffffff", "#4b2f8c"));
    const castRow = document.getElementById("title-cast");
    castRow.textContent = "";
    for (const [name, big] of [["wizard", false], ["knight", false], ["orc", false], ["dragon", true]]) {
      const el = PX.sprite(name);
      if (name === "orc") el.style.transform = "scaleX(-1)";
      if (big) el.classList.add("big");
      castRow.appendChild(el);
    }
    const press = document.getElementById("title-press");
    press.textContent = "";
    press.appendChild(PX.text("Press any key", "#ffffff", "#2f6fd6"));
  }

  async function runTitle(done) {
    if (titling) return;
    titling = true; skipping = false;
    root.classList.remove("booted");
    buildTitle();
    const reduce = matchMedia("(prefers-reduced-motion: reduce)").matches;
    const press = document.getElementById("title-press");
    press.classList.toggle("blink", !reduce);
    const log = document.getElementById("title-log");
    log.textContent = "";
    const lines = [
      ["Loading 13 free checks", "ok"],
      ["Sealing the judge's rubric by hash", "ok"],
      ["Redacting [EMAIL] [CPF] [CNPJ] [CARD] [SECRET]", "ok"],
      ["Network", "not required"],
    ];
    for (const [what, res] of lines) {
      const div = document.createElement("div");
      div.append(what + "... ");
      const s = document.createElement("span");
      s.className = res === "ok" ? "ok" : "y";
      s.textContent = res;
      div.appendChild(s);
      log.appendChild(div);
      if (!skipping && !reduce) await sleep(260);
    }
    for (let i = 0; i < 14 && !skipping; i++) await sleep(100);
    root.classList.add("booted");
    sessionStorage.setItem("ael-booted", "1");
    titling = false;
    done();
  }

  // ---- windows ----------------------------------------------------------------
  let z = 10, cascade = 0;
  const openers = new Map();

  function openWin(id, opener) {
    const win = document.getElementById(id);
    if (!win || !win.classList.contains("doc")) return;
    if (opener) openers.set(id, opener);
    if (!win.classList.contains("open")) {
      const w = Math.min(700, innerWidth - 24);
      const left = Math.max(8, Math.min(innerWidth - w - 8, (innerWidth - w) / 2 + (cascade % 5) * 28 - 56));
      win.style.left = left + "px";
      win.style.top = Math.max(8, 40 + (cascade % 5) * 26) + "px";
      cascade++;
      win.classList.add("open");
    }
    win.style.zIndex = String(++z);
    const h = win.querySelector("h2");
    h.setAttribute("tabindex", "-1");
    h.focus({ preventScroll: true });
    history.replaceState(null, "", "#" + id);
  }

  function topWin() {
    return [...document.querySelectorAll(".doc.open")].sort((a, b) => b.style.zIndex - a.style.zIndex)[0];
  }

  function closeWin(win) {
    win.classList.remove("open");
    const rest = topWin();
    history.replaceState(null, "", rest ? "#" + rest.id : location.pathname);
    const opener = openers.get(win.id);
    if (opener && document.contains(opener)) opener.focus();
  }

  function setup() {
    // pixel text and sprites
    document.querySelectorAll("[data-px]").forEach((el) => PX.label(el, null, "#ffffff"));
    document.querySelectorAll(".cmd .px").forEach((el) => PX.label(el, null, "#3b2414", "#d8bf85"));
    PX.label(document.querySelector(".quest-h .px"), null, "#f5c542");
    document.querySelectorAll("[data-sprite]").forEach((el) => {
      if (el.classList.contains("doc")) return;
      el.prepend(PX.sprite(el.dataset.sprite));
    });
    document.querySelectorAll(".doc").forEach((win) => {
      win.querySelector(".win-box").appendChild(PX.sprite(win.dataset.sprite));
      const h = win.querySelector("h2");
      const span = document.createElement("span");
      span.className = "px";
      h.textContent.trim() && (span.textContent = h.textContent.trim());
      h.textContent = "";
      h.appendChild(span);
      PX.label(span, null, "#ffffff");
    });

    showRound();
    document.getElementById("next-round").addEventListener("click", () => {
      round = (round + 1) % ROUNDS.length;
      showRound();
    });

    document.addEventListener("click", (e) => {
      const a = e.target.closest("[data-open]");
      if (a) { e.preventDefault(); openWin(a.dataset.open, a); return; }
      const x = e.target.closest(".win-close");
      if (x) closeWin(x.closest(".doc"));
    });

    // the quest log moves like a game menu
    const cmds = [...document.querySelectorAll(".cmd")];
    document.getElementById("cmds").addEventListener("keydown", (e) => {
      const i = cmds.indexOf(document.activeElement);
      if (i < 0) return;
      const cols = getComputedStyle(document.getElementById("cmds")).gridTemplateColumns.split(" ").length;
      const step = { ArrowRight: 1, ArrowLeft: -1, ArrowDown: cols, ArrowUp: -cols }[e.key];
      if (!step) return;
      e.preventDefault();
      cmds[(i + step + cmds.length) % cmds.length].focus();
    });

    document.querySelectorAll(".doc").forEach((win) => {
      win.addEventListener("pointerdown", () => { win.style.zIndex = String(++z); });
      const bar = win.querySelector(".win-title");
      bar.addEventListener("pointerdown", (e) => {
        if (e.target.closest(".win-close") || innerWidth <= 520) return;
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
      if (e.key === "Escape") { const t = topWin(); if (t) closeWin(t); }
    });

    const crt = document.getElementById("crt");
    const syncCrt = () => {
      const on = root.classList.contains("crt");
      crt.setAttribute("aria-checked", String(on));
      crt.textContent = `Scanlines: ${on ? "on" : "off"}`;
    };
    syncCrt();
    crt.addEventListener("click", () => {
      const on = root.classList.toggle("crt");
      localStorage.setItem("ael-screen", on ? "crt" : "lcd");
      syncCrt();
    });

    document.getElementById("reboot").addEventListener("click", () => {
      document.querySelectorAll(".doc.open").forEach((w) => w.classList.remove("open"));
      runTitle(afterTitle);
    });

    fit();
    addEventListener("resize", fit);
  }

  function afterTitle() {
    const id = location.hash.slice(1);
    if (id && document.getElementById(id)?.classList.contains("doc")) openWin(id);
  }

  function start() {
    setup();
    const skip = () => { skipping = true; };
    document.getElementById("title").addEventListener("pointerdown", skip);
    document.addEventListener("keydown", () => { if (titling) skip(); });
    if (sessionStorage.getItem("ael-booted")) {
      root.classList.add("booted");
      afterTitle();
    } else {
      runTitle(afterTitle);
    }
  }

  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", start);
  else start();
})();
