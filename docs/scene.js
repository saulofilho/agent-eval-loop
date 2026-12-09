// Title scene: pixel-art mountains at dusk, a castle, and a battle that follows the
// example agent's rounds (13/20 → 14/20 → 20/20). Drawn at 192×108, scaled up in CSS.
(() => {
  "use strict";

  const C = {
    black: [0, 0, 0],
    night: [24, 8, 92],
    blue: [43, 30, 232],
    violet: [122, 31, 209],
    plum: [106, 15, 74],
    magenta: [255, 26, 255],
    pink: [255, 128, 245],
    white: [255, 255, 255],
    orange: [255, 138, 26],
    yellow: [255, 225, 74],
  };

  // ramps from dark to light, one per layer (back → front)
  const RAMPS = [
    [C.violet, C.magenta, C.pink, C.white],                    // far range
    [C.night, C.blue, C.violet, C.magenta, C.pink],             // middle range + spire
    [C.black, C.night, C.blue, C.violet, C.orange, C.yellow],   // near ridge
  ];

  const BAYER = [0, 8, 2, 10, 12, 4, 14, 6, 3, 11, 1, 9, 15, 7, 13, 5].map((v) => (v + 0.5) / 16);
  const bayer = (x, y) => BAYER[(y & 3) * 4 + (x & 3)];

  function hash(x, y, s) {
    let h = (x * 374761393 + y * 668265263 + s * 2147483647) | 0;
    h = Math.imul(h ^ (h >>> 13), 1274126177);
    return ((h ^ (h >>> 16)) >>> 0) / 4294967296;
  }
  const smooth = (t) => t * t * (3 - 2 * t);
  function noise1(x, s) {
    const i = Math.floor(x), f = smooth(x - i);
    return hash(i, 0, s) * (1 - f) + hash(i + 1, 0, s) * f;
  }
  function noise2(x, y, s) {
    const ix = Math.floor(x), iy = Math.floor(y);
    const fx = smooth(x - ix), fy = smooth(y - iy);
    const a = hash(ix, iy, s), b = hash(ix + 1, iy, s), c = hash(ix, iy + 1, s), d = hash(ix + 1, iy + 1, s);
    return (a * (1 - fx) + b * fx) * (1 - fy) + (c * (1 - fx) + d * fx) * fy;
  }
  function fbm1(x, s, oct = 5) {
    let v = 0, a = 0.5, f = 1;
    for (let o = 0; o < oct; o++) { v += a * noise1(x * f, s + o * 17); a *= 0.5; f *= 2.1; }
    return v;
  }
  function fbm2(x, y, s, oct = 4) {
    let v = 0, a = 0.5, f = 1;
    for (let o = 0; o < oct; o++) { v += a * noise2(x * f, y * f, s + o * 31); a *= 0.5; f *= 2.03; }
    return v;
  }


  // ---- the scene: 192×108 pixels, scaled up by whole numbers in CSS ----------
  const W = 192, H = 108;
  const R = H / 174;                     // reference units → pixels
  const HR = 101;                        // horizon, reference units
  const u = (x) => (x / W) * 300;
  const GROUND = 84;                    // top of the battlefield, pixels

  const ridged = (x, seed, oct = 4) => {
    let v = 0, amp = 0.55, f = 1;
    for (let o = 0; o < oct; o++) {
      const n = 1 - Math.abs(2 * noise1(x * f, seed + o * 13) - 1);
      v += amp * n * n; amp *= 0.5; f *= 2.2;
    }
    return v;
  };

  function paintLand(ctx) {
    const img = ctx.createImageData(W, H);
    const px = img.data;
    const horizon = HR * R;
    const ridges = [
      (x) => HR - 8 - 58 * ridged(u(x) / 42, 11),
      (x) => {
        const spire = Math.max(0, 70 - Math.abs(u(x) - 150) * 2.4) + Math.max(0, 36 - Math.abs(u(x) - 128) * 2.2);
        return HR + 6 - 34 * ridged(u(x) / 28, 23) - spire;
      },
      (x) => HR + 30 - 16 * fbm1(u(x) / 16, 37),
      (x) => (GROUND - 1.6 * fbm1(x / 7, 41, 3)) / R,
    ].map((f) => Float32Array.from({ length: W + 2 }, (_, i) => f(i - 1) * R));
    const ridgeAt = (L, x) => ridges[L][x + 1];
    const put = (x, y, c) => { const i = (y * W + x) * 4; px[i] = c[0]; px[i + 1] = c[1]; px[i + 2] = c[2]; px[i + 3] = 255; };
    const GR = { dark: [47, 122, 36], light: [95, 191, 58], dirt: [138, 90, 43], dirtD: [90, 52, 24], dirtL: [186, 132, 74], stone: [86, 92, 110] };

    for (let y = 0; y < H; y++) {
      for (let x = 0; x < W; x++) {
        let layer = -1;
        for (let L = 3; L >= 0; L--) if (y >= ridgeAt(L, x)) { layer = L; break; }

        if (layer < 0) {
          const t = Math.min(1, y / (ridgeAt(0, x) + 4));
          const dash = (y & 1) === 0 && hash(x >> 1, y, 5) < 0.25 + t * 0.6;
          let c = bayer(x, y) < t * t ? C.white : C.magenta;
          if (dash) c = C.white;
          if ((y & 1) === 1 && bayer(x, y) > 0.35 + t * 0.6) c = C.magenta;
          const cl = fbm2(u(x) / 34, y / (H * 0.07), 7) - 0.18 * (y / horizon);
          if (y < horizon * 0.8 && cl > 0.52) c = bayer(x, y) < (cl - 0.52) * 6 ? C.blue : C.violet;
          if (y < horizon * 0.8 && cl > 0.49 && cl <= 0.52 && bayer(x, y) < 0.5) c = C.violet;
          if (y > ridgeAt(0, x) - 5 && hash(x, y, 9) < 0.5) c = hash(x, y, 13) < 0.3 ? C.yellow : C.white;
          put(x, y, c);
          continue;
        }

        if (layer === 3) {
          // the battlefield: a grass edge, then a dirt track with pebbles
          const d = y - ridgeAt(3, x);
          let c;
          if (d < 2) c = bayer(x, y) < 0.6 ? GR.light : GR.dark;
          else if (d < 4) c = hash(x, y, 3) < 0.5 ? GR.dark : GR.dirtD;
          else {
            const n = fbm2(x / 6, y / 3, 77) + (hash(x, y, 79) - 0.5) * 0.35;
            c = n > 0.62 ? GR.dirtL : n > 0.4 ? GR.dirt : GR.dirtD;
            if (hash(x >> 1, y >> 1, 83) < 0.025) c = GR.stone;
            if (y > H - 10 && bayer(x, y) < (y - (H - 10)) / 14) c = GR.dirtD;
          }
          if (d < 6 && hash(x, 0, 87) < 0.12 && d < 1 + hash(x, 1, 89) * 5) c = GR.light; // tufts
          put(x, y, c);
          continue;
        }

        const ramp = RAMPS[layer];
        const depth = (y - ridgeAt(layer, x)) / R;
        const d = Math.max(1, Math.round(1 + depth * 0.9 * R));
        const xl = Math.max(-1, x - d), xr = Math.min(W, x + d);
        const slope = (ridgeAt(layer, xr) - ridgeAt(layer, xl)) / ((xr - xl) * R) * (300 / W);
        let light = [0.6, 0.46, 0.4][layer];
        light += Math.max(-0.42, Math.min(0.42, -slope * 0.9));
        light += 0.3 * Math.exp(-depth / 2.5);
        light -= depth * [0.004, 0.008, 0.016][layer];
        if (layer < 2) light += Math.max(0, (y / R - (HR - 4)) / 18) * 0.7;
        const g = fbm2((u(x) + (slope > 0 ? -1 : 1) * depth * 0.7) / 3.5, depth / 14, 61 + layer);
        light += (g - 0.5) * 0.45;
        const k = light * (ramp.length - 1) + (hash(x, y, 71 + layer) - 0.5) * 0.95;
        put(x, y, ramp[Math.max(0, Math.min(ramp.length - 1, Math.round(k)))]);
      }
    }
    ctx.putImageData(img, 0, 0);
  }

  // ---- castle ----------------------------------------------------------------
  const STONE = ["#3a3446", "#6b6478", "#9a93a8", "#c7c1d2"];
  function stoneRect(ctx, x0, y0, w, h, seed) {
    for (let y = y0; y < y0 + h; y++) {
      for (let x = x0; x < x0 + w; x++) {
        const edgeL = x === x0, edgeR = x === x0 + w - 1;
        const brick = ((y - y0) % 4 === 3) || ((x - x0 + ((((y - y0) >> 2) & 1) * 3)) % 6 === 5);
        let i = edgeL ? 3 : edgeR ? 0 : brick ? 1 : 2;
        if (!edgeL && !edgeR && hash(x, y, seed) < 0.12) i = Math.max(1, i - 1);
        ctx.fillStyle = STONE[i];
        ctx.fillRect(x, y, 1, 1);
      }
    }
    ctx.fillStyle = "#140f1c";
    ctx.fillRect(x0 - 1, y0, 1, h); ctx.fillRect(x0 + w, y0, 1, h);
  }
  function battlements(ctx, x0, y, w) {
    for (let x = x0; x < x0 + w; x += 3) {
      ctx.fillStyle = "#140f1c"; ctx.fillRect(x - 1, y - 3, 4, 1);
      ctx.fillStyle = STONE[2]; ctx.fillRect(x, y - 2, 2, 2);
    }
  }
  function roof(ctx, cx, y, half, colour, dark) {
    for (let j = 0; j <= half * 2; j++) {
      const hw = Math.floor(j / 2);
      ctx.fillStyle = "#140f1c"; ctx.fillRect(cx - hw - 1, y - half * 2 + j, hw * 2 + 3, 1);
      ctx.fillStyle = colour; ctx.fillRect(cx - hw, y - half * 2 + j, hw + 1, 1);
      ctx.fillStyle = dark; ctx.fillRect(cx + 1, y - half * 2 + j, hw, 1);
    }
  }
  function windowSlit(ctx, x, y) { ctx.fillStyle = "#140f1c"; ctx.fillRect(x, y, 2, 4); ctx.fillStyle = "#f5c542"; ctx.fillRect(x, y + 1, 1, 2); }

  function paintCastle(ctx) {
    const base = GROUND + 1;
    stoneRect(ctx, 10, base - 20, 38, 20, 101);               // curtain wall
    battlements(ctx, 10, base - 20, 38);
    stoneRect(ctx, 21, base - 36, 16, 36, 103);               // keep
    battlements(ctx, 21, base - 36, 16);
    stoneRect(ctx, 4, base - 30, 10, 30, 105);                // left tower
    stoneRect(ctx, 44, base - 28, 10, 28, 107);               // right tower
    roof(ctx, 8, base - 30, 6, "#d93a3a", "#8c1f2a");
    roof(ctx, 48, base - 28, 6, "#2f6fd6", "#1d3f8f");
    roof(ctx, 28, base - 36, 5, "#d93a3a", "#8c1f2a");
    windowSlit(ctx, 8, base - 24); windowSlit(ctx, 48, base - 22);
    windowSlit(ctx, 24, base - 30); windowSlit(ctx, 32, base - 30);
    // gate
    ctx.fillStyle = "#140f1c"; ctx.fillRect(25, base - 10, 8, 10); ctx.fillRect(26, base - 11, 6, 1);
    ctx.fillStyle = "#5a3418"; ctx.fillRect(26, base - 9, 6, 9);
    ctx.fillStyle = "#3a2412"; for (let x = 27; x < 32; x += 2) ctx.fillRect(x, base - 9, 1, 9);
  }
  const FLAGS = [[8, GROUND + 1 - 48, "#f5c542"], [48, GROUND + 1 - 46, "#d93a3a"], [28, GROUND + 1 - 52, "#2f6fd6"]];
  function paintFlags(ctx, frame) {
    for (const [x, y, col] of FLAGS) {
      ctx.fillStyle = "#140f1c"; ctx.fillRect(x, y, 1, 6);
      const wave = (frame >> 1) & 1;
      ctx.fillStyle = col;
      ctx.fillRect(x + 1, y, 4, 1); ctx.fillRect(x + 1, y + 1, 5 - wave, 1); ctx.fillRect(x + 1, y + 2, 4 + wave, 1);
    }
  }

  // ---- the battle ------------------------------------------------------------
  // round 1–3 come from the example agent: 13/20 → 14/20 → 20/20 passing
  let round = 1;
  let frame = 0;
  let land = null;

  const cast = () => {
    const feet = GROUND + 16;
    const [, kh] = PX.size("knight"), [, wh] = PX.size("wizard"), [, oh] = PX.size("orc"), [, dh] = PX.size("dragon");
    return {
      wizard: [60, feet - wh], knight: [78, feet - kh],
      orc1: [108, feet + 1 - oh], orc2: [124, feet + 3 - oh],
      dragon: [152, feet - dh],
    };
  };

  function fire(ctx, from, to, t) {
    // t: 0..1 over the burst. a cone of squares from the mouth towards the shield
    const reach = Math.min(1, t * 2.2);
    const fade = t > 0.75 ? (1 - t) / 0.25 : 1;
    const n = 70;
    for (let i = 0; i < n; i++) {
      const a = (i / n) * reach;
      const r1 = hash(i, frame, 3), r2 = hash(i, frame, 5);
      if (r2 > fade) continue;
      const x = from[0] + (to[0] - from[0]) * a;
      const y = from[1] + (to[1] - from[1]) * a + (r1 - 0.5) * (2 + a * 14);
      const sz = a < 0.2 ? 1 : a < 0.6 ? 2 : 3;
      ctx.fillStyle = a < 0.15 ? "#ffffff" : a < 0.35 ? "#ffe14a" : r1 < 0.6 ? "#f08a24" : "#d93a3a";
      ctx.fillRect(Math.round(x), Math.round(y), sz, sz);
    }
  }

  function draw(ctx) {
    ctx.drawImage(land, 0, 0);
    paintFlags(ctx, frame);
    const c = cast();
    const bob = (p) => ((frame + p) >> 2) & 1;
    PX.blit(ctx, "wizard", c.wizard[0], c.wizard[1] + bob(2));
    // the wizard's staff gem glows
    if ((frame >> 1) % 3 === 0) { ctx.fillStyle = "#ffffff"; ctx.fillRect(c.wizard[0] + 2, c.wizard[1] + bob(2) + 1, 1, 1); }
    PX.blit(ctx, "knight", c.knight[0], c.knight[1] + bob(0));

    if (round < 3) {
      PX.blit(ctx, "orc", c.orc1[0], c.orc1[1] + bob(1), true);
      if (round < 2) PX.blit(ctx, "orc", c.orc2[0], c.orc2[1] + bob(3), true);
      const dy = ((frame >> 2) % 2);
      PX.blit(ctx, "dragon", c.dragon[0], c.dragon[1] + dy);
      const cycle = frame % 40;
      if (cycle >= 24) fire(ctx, [c.dragon[0] - 1, c.dragon[1] + dy + 9], [c.knight[0] + 17, c.knight[1] + 12], (cycle - 24) / 16);
    } else {
      // victory: smoke where the dragon stood, the party cheers
      for (let i = 0; i < 26; i++) {
        const x = 166 + (hash(i, 1, 9) - 0.5) * 30, y = GROUND + 8 - ((hash(i, 2, 9) * 30 + frame * 0.6) % 34);
        ctx.fillStyle = hash(i, 3, 9) < 0.5 ? "#c3c3d6" : "#8a90a0";
        ctx.fillRect(Math.round(x), Math.round(y), 2, 2);
      }
      if ((frame >> 2) & 1) {
        for (let i = 0; i < 6; i++) { ctx.fillStyle = "#f5c542"; ctx.fillRect(c.knight[0] + 2 + i * 3, c.knight[1] - 6 - (i % 2) * 2, 1, 1); }
      }
    }
  }

  function start() {
    const canvas = document.getElementById("scene");
    if (!canvas) return;
    canvas.width = W; canvas.height = H;
    const ctx = canvas.getContext("2d");
    land = document.createElement("canvas");
    land.width = W; land.height = H;
    const lctx = land.getContext("2d");
    paintLand(lctx);
    paintCastle(lctx);
    const still = matchMedia("(prefers-reduced-motion: reduce)").matches;
    draw(ctx);
    if (still) return;
    setInterval(() => { if (!document.hidden) { frame++; draw(ctx); } }, 110);
    window.SCENE.redraw = () => draw(ctx);
  }

  window.SCENE = {
    setRound(n) { round = n; frame = 0; if (window.SCENE.redraw) window.SCENE.redraw(); else { const cv = document.getElementById("scene"); if (cv && land) draw(cv.getContext("2d")); } },
    W, H,
  };

  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", start);
  else start();
})();
