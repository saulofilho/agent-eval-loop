// Living bitmap maps: organic fields drawn at low resolution, scaled up with hard
// edges, moving in a seamless loop. Every <canvas data-map="kind"> on the page gets one.
// Each motion is a circle in noise space, so the last frame meets the first.
(() => {
  "use strict";

  // the palette: paper and ink, plus six bright inks
  const COL = {
    paper: [236, 233, 225],
    ink: [26, 26, 26],
    grey: [212, 209, 202],
    tangerine: [255, 153, 102],  // #FF9966
    lime: [204, 255, 102],       // #CCFF66
    spring: [102, 255, 153],     // #66FF99
    sky: [102, 204, 255],        // #66CCFF
    lavender: [153, 102, 255],   // #9966FF
    pink: [255, 102, 204],       // #FF66CC
  };
  // negative print: paper and ink trade places, the six inks stay bright
  const BASE = {
    pos: { paper: [236, 233, 225], ink: [26, 26, 26], grey: [212, 209, 202] },
    neg: { paper: [20, 20, 19], ink: [236, 233, 225], grey: [48, 47, 44] },
  };
  function applyTheme() {
    const src = BASE[document.documentElement.classList.contains("neg") ? "neg" : "pos"];
    for (const k in src) for (let c = 0; c < 3; c++) COL[k][c] = src[k][c];
  }
  const LOOP = 16;          // seconds per loop
  const FPS = 8;            // a little choppy, on purpose

  // ---- seeded gradient noise --------------------------------------------------
  const perm = new Uint8Array(512);
  {
    const p = Array.from({ length: 256 }, (_, i) => i);
    let s = 2026;
    for (let i = 255; i > 0; i--) {
      s = (s * 1664525 + 1013904223) >>> 0;
      const j = s % (i + 1);
      [p[i], p[j]] = [p[j], p[i]];
    }
    for (let i = 0; i < 512; i++) perm[i] = p[i & 255];
  }
  const GX = [1, -1, 1, -1, 1, -1, 0, 0], GY = [1, 1, -1, -1, 0, 0, 1, -1];
  function noise(x, y) {
    const xi = Math.floor(x), yi = Math.floor(y);
    const xf = x - xi, yf = y - yi;
    const X = xi & 255, Y = yi & 255;
    const pa = perm[X] + Y, pb = perm[X + 1] + Y;
    const h00 = perm[pa] & 7, h10 = perm[pb] & 7, h01 = perm[pa + 1] & 7, h11 = perm[pb + 1] & 7;
    const a = GX[h00] * xf + GY[h00] * yf;
    const b = GX[h10] * (xf - 1) + GY[h10] * yf;
    const c = GX[h01] * xf + GY[h01] * (yf - 1);
    const d = GX[h11] * (xf - 1) + GY[h11] * (yf - 1);
    const u = xf * xf * xf * (xf * (xf * 6 - 15) + 10), v = yf * yf * yf * (yf * (yf * 6 - 15) + 10);
    const top = a + u * (b - a);
    return top + v * ((c + u * (d - c)) - top);   // about -1..1
  }
  function fbm(x, y, oct) {
    let v = 0, a = 0.5, f = 1;
    for (let o = 0; o < oct; o++) { v += a * noise(x * f + o * 17.3, y * f - o * 9.1); a *= 0.5; f *= 2.02; }
    return v;
  }
  const hash = (i, j) => { let h = (i * 374761393 + j * 668265263) | 0; h = Math.imul(h ^ (h >>> 13), 1274126177); return ((h ^ (h >>> 16)) >>> 0) / 4294967296; };

  // A warped plane, swirling along two circles so it returns to the start.
  // The warp is slow, so it is computed every STEP pixels and interpolated.
  const STEP = 4;
  function warpField(w, h, s, th, amt, ox = 0) {
    const c = Math.cos(th), sn = Math.sin(th);
    const gw = Math.ceil(w / STEP) + 2, gh = Math.ceil(h / STEP) + 2;
    const gx = new Float32Array(gw * gh), gy = new Float32Array(gw * gh);
    for (let j = 0; j < gh; j++) for (let i = 0; i < gw; i++) {
      const x = (i * STEP + ox) * s, y = j * STEP * s;
      gx[j * gw + i] = fbm(x + 0.8 * c, y + 0.8 * sn, 2) * amt;
      gy[j * gw + i] = fbm(x + 5.2 - 0.8 * sn, y + 1.3 + 0.8 * c, 2) * amt;
    }
    const U = new Float32Array(w * h), V = new Float32Array(w * h);
    for (let y = 0; y < h; y++) {
      const j = Math.floor(y / STEP), fy = (y % STEP) / STEP;
      for (let x = 0; x < w; x++) {
        const i = Math.floor(x / STEP), fx = (x % STEP) / STEP;
        const k = j * gw + i;
        const wx = (gx[k] * (1 - fx) + gx[k + 1] * fx) * (1 - fy) + (gx[k + gw] * (1 - fx) + gx[k + gw + 1] * fx) * fy;
        const wy = (gy[k] * (1 - fx) + gy[k + 1] * fx) * (1 - fy) + (gy[k + gw] * (1 - fx) + gy[k + gw + 1] * fx) * fy;
        U[y * w + x] = (x + ox) * s + wx;
        V[y * w + x] = y * s + wy;
      }
    }
    return [U, V];
  }

  // ---- kinds: each fills an RGBA buffer ---------------------------------------
  const KINDS = {
    // zebra marble: bands of a warped height field
    marble(w, h, th, put) {
      const [U, V] = warpField(w, h, 0.014, th, 2.6);
      for (let i = 0, y = 0; y < h; y++) for (let x = 0; x < w; x++, i++) {
        const f = fbm(U[i] * 1.3, V[i] * 1.3, 2);
        put(i, Math.sin(f * 22) > 0.1 ? COL.ink : COL.paper);
      }
    },

    // contour lines over soft grey shapes
    contour(w, h, th, put, opt) {
      const [U, V] = warpField(w, h, 0.012, th, 2);
      const [A, B] = warpField(w, h, 0.02, -th, 1.6, 300);
      const q = new Int16Array(w * h), shade = new Uint8Array(w * h);
      for (let i = 0; i < w * h; i++) {
        q[i] = Math.floor((fbm(U[i], V[i], 3) + 1) * 5);
        shade[i] = noise(A[i], B[i]) > 0.12 ? 1 : 0;
      }
      const ink = COL[opt.ink || "ink"];
      for (let i = 0, y = 0; y < h; y++) for (let x = 0; x < w; x++, i++) {
        const line = (x + 1 < w && q[i] !== q[i + 1]) || (y + 1 < h && q[i] !== q[i + w]);
        put(i, line ? ink : shade[i] ? COL[opt.shade || "grey"] : COL.paper);
      }
    },

    // dense spots with orange veins running through them
    spots(w, h, th, put, opt) {
      const c = Math.cos(th), s = Math.sin(th);
      const veins = opt.veins !== "off";
      const vein = COL[opt.vein || "pink"];
      const invert = opt.invert !== undefined;
      const [U, V] = veins ? warpField(w, h, 0.02, th, 1.8) : [null, null];
      for (let i = 0, y = 0; y < h; y++) for (let x = 0; x < w; x++, i++) {
        let col = COL.paper;
        const d = noise(x * 0.24 + 1.4 * c, y * 0.24 + 1.4 * s) + 0.25 * noise(x * 0.6, y * 0.6 + 3 * s);
        if (d > 0.3) col = COL.ink;
        if (invert) col = col === COL.ink ? COL.paper : COL.ink;
        if (veins) {
          const r = 1 - Math.abs(fbm(U[i], V[i], 3));
          if (r > 0.9 || noise(U[i] * 0.7 + 9, V[i] * 0.7) > 0.3) col = vein;
        }
        put(i, col);
      }
    },

    // cells: a moving Voronoi with black borders, optionally clipped to a blob
    cells(w, h, th, put, opt) {
      const G = +(opt.size || 9);
      const fill = COL[opt.fill || "spring"];
      const mask = opt.mask === "blob";
      // one seed per grid cell, each circling on its own phase
      const cw = Math.ceil(w / G) + 2, ch = Math.ceil(h / G) + 2;
      const PX = new Float32Array(cw * ch), PY = new Float32Array(cw * ch);
      for (let b = -1; b < ch - 1; b++) for (let a = -1; a < cw - 1; a++) {
        const ph = hash(a, b) * 6.283, k = (b + 1) * cw + (a + 1);
        PX[k] = (a + 0.2 + 0.6 * hash(b, a) + 0.22 * Math.cos(th + ph)) * G;
        PY[k] = (b + 0.2 + 0.6 * hash(a + 7, b) + 0.22 * Math.sin(th + ph)) * G;
      }
      const [U, V] = mask ? warpField(w, h, 0.02, th, 1.2) : [null, null];
      for (let i = 0, y = 0; y < h; y++) for (let x = 0; x < w; x++, i++) {
        if (mask) {
          const dx = x / w - 0.5, dy = (y / h - 0.5) * 1.2;
          const m = fbm(U[i], V[i], 2) - 0.7 * (Math.sqrt(dx * dx + dy * dy) - 0.42);
          if (m < 0.05) { put(i, COL.paper); continue; }
          if (m < 0.09) { put(i, COL.ink); continue; }
        }
        const cx = Math.floor(x / G) + 1, cy = Math.floor(y / G) + 1;
        let f1 = 1e9, f2 = 1e9;
        for (let j = -1; j <= 1; j++) for (let k2 = -1; k2 <= 1; k2++) {
          const k = (cy + j) * cw + (cx + k2);
          const ex = x - PX[k], ey = y - PY[k];
          const dd = ex * ex + ey * ey;
          if (dd < f1) { f2 = f1; f1 = dd; } else if (dd < f2) f2 = dd;
        }
        put(i, Math.sqrt(f2) - Math.sqrt(f1) < 1.25 ? COL.ink : fill);
      }
    },

    // big flat blobs with stepped edges and a few dark flecks
    blobs(w, h, th, put, opt) {
      const fill = COL[opt.fill || "spring"];
      const flecks = opt.flecks !== undefined;
      const [U, V] = warpField(w, h, 0.014, th, 1.6);
      for (let i = 0; i < w * h; i++) {
        let col = fbm(U[i], V[i], 3) > -0.04 ? fill : COL.paper;
        if (flecks && col === fill && noise(U[i] * 5, V[i] * 5) > 0.3) col = COL.ink;
        put(i, col);
      }
    },
  };

  // ---- one living canvas ----------------------------------------------------
  function setup(canvas) {
    const opt = canvas.dataset;
    const kind = KINDS[opt.map];
    if (!kind) return null;
    const ctx = canvas.getContext("2d");
    let img = null, w = 0, h = 0;
    const size = () => {
      const px = +(opt.px || 6);
      const r = canvas.getBoundingClientRect();
      w = Math.max(8, Math.round(r.width / px));
      h = Math.max(8, Math.round(r.height / px));
      if (canvas.width !== w || canvas.height !== h) { canvas.width = w; canvas.height = h; }
      img = ctx.createImageData(w, h);
    };
    const offset = (+(opt.phase || 0)) * Math.PI * 2;
    const draw = (t) => {
      if (!img) size();
      const th = offset + (t / LOOP) * Math.PI * 2;
      const d = img.data;
      const put = (p, c) => { const i = p * 4; d[i] = c[0]; d[i + 1] = c[1]; d[i + 2] = c[2]; d[i + 3] = 255; };
      kind(w, h, th, put, opt);
      ctx.putImageData(img, 0, 0);
    };
    return { canvas, size, draw, visible: false };
  }

  function start() {
    const maps = [...document.querySelectorAll("canvas[data-map]")].map(setup).filter(Boolean);
    const still = matchMedia("(prefers-reduced-motion: reduce)").matches;
    applyTheme();
    maps.forEach((m) => { m.size(); m.draw(0); });
    addEventListener("themechange", () => {
      applyTheme();
      const t = still ? 0 : (performance.now() / 1000) % LOOP;
      maps.forEach((m) => m.draw(t));
    });
    if (still) return;

    const io = new IntersectionObserver((entries) => {
      for (const e of entries) { const m = maps.find((k) => k.canvas === e.target); if (m) m.visible = e.isIntersecting; }
    }, { rootMargin: "100px" });
    maps.forEach((m) => io.observe(m.canvas));

    let resizeT = 0;
    addEventListener("resize", () => { clearTimeout(resizeT); resizeT = setTimeout(() => maps.forEach((m) => { m.size(); m.draw(performance.now() / 1000); }), 150); });

    let last = 0;
    const tick = (ms) => {
      requestAnimationFrame(tick);
      if (ms - last < 1000 / FPS) return;
      last = ms;
      const t = (ms / 1000) % LOOP;
      for (const m of maps) if (m.visible) m.draw(t);
    };
    requestAnimationFrame(tick);
  }

  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", start);
  else start();
})();
