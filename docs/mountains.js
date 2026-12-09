// Desktop wallpaper: pixel-art mountains, drawn once at low resolution and scaled
// up with hard edges. A small CGA-like palette, ordered dithering in the sky and
// stipple dithering on the rock. Seeded, so the picture is the same every visit.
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
    [C.black, C.black, C.night, C.blue, C.plum, C.orange],      // foreground grass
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

  function paint(canvas) {
    const vw = window.innerWidth, vh = window.innerHeight;
    const W = vw < 700 ? 180 : 300;
    const H = Math.max(120, Math.round((W * vh) / vw));
    canvas.width = W;
    canvas.height = H;
    const ctx = canvas.getContext("2d");
    const img = ctx.createImageData(W, H);
    const px = img.data;

    const HR = 101;                      // horizon in a 174-tall reference picture
    const horizon = HR * (H / 174);
    // ridge heights (screen y of the top of each layer at x), using x as a fraction of a 300-wide picture
    const u = (x) => (x / W) * 300;
    const R = H / 174;                   // reference units → pixels
    const ridged = (x, seed, oct = 4) => {
      let v = 0, amp = 0.55, f = 1;
      for (let o = 0; o < oct; o++) {
        const n = 1 - Math.abs(2 * noise1(x * f, seed + o * 13) - 1);
        v += amp * n * n; amp *= 0.5; f *= 2.2;
      }
      return v;
    };
    const ridges = [
      (x) => HR - 8 - 58 * ridged(u(x) / 42, 11),
      (x) => {
        const d = Math.abs(u(x) - 64);
        const spire = Math.max(0, 76 - d * 2.6) + Math.max(0, 40 - Math.abs(u(x) - 44) * 2.2);
        return HR + 6 - 34 * ridged(u(x) / 28, 23) - spire;
      },
      (x) => HR + 36 - 16 * fbm1(u(x) / 16, 37),
      (x) => HR + 60 - 9 * fbm1(u(x) / 6, 41, 6),
    ].map((f) => Float32Array.from({ length: W + 2 }, (_, i) => f(i - 1) * R));
    const ridgeAt = (L, x) => ridges[L][x + 1];

    function put(x, y, c) {
      const i = (y * W + x) * 4;
      px[i] = c[0]; px[i + 1] = c[1]; px[i + 2] = c[2]; px[i + 3] = 255;
    }

    for (let y = 0; y < H; y++) {
      for (let x = 0; x < W; x++) {
        // frontmost layer that covers this pixel
        let layer = -1;
        for (let L = 3; L >= 0; L--) if (y >= ridgeAt(L, x)) { layer = L; break; }

        if (layer < 0) {
          // sky: magenta to white towards the horizon, with dashed rows of light
          const t = Math.min(1, y / (ridgeAt(0, x) + 4));
          const dash = (y & 1) === 0 && hash(x >> 1, y, 5) < 0.25 + t * 0.6;
          let c = bayer(x, y) < t * t ? C.white : C.magenta;
          if (dash) c = C.white;
          if ((y & 1) === 1 && bayer(x, y) > 0.35 + t * 0.6) c = C.magenta;
          // clouds: violet and blue banks
          const cl = fbm2(u(x) / 34, y / (H * 0.07), 7) - 0.18 * (y / horizon);
          if (y < horizon * 0.8 && cl > 0.52) c = bayer(x, y) < (cl - 0.52) * 6 ? C.blue : C.violet;
          if (y < horizon * 0.8 && cl > 0.49 && cl <= 0.52 && bayer(x, y) < 0.5) c = C.violet;
          // a warm glow on the horizon
          if (y > ridgeAt(0, x) - 5 && hash(x, y, 9) < 0.5) c = hash(x, y, 13) < 0.3 ? C.yellow : C.white;
          put(x, y, c);
          continue;
        }

        const ramp = RAMPS[layer];
        const top = ridgeAt(layer, x);
        const depth = (y - top) / R;                       // reference units below the ridge
        // faces: compare the ridge left and right of x over a window that widens with depth,
        // so the light follows whole slopes instead of single columns
        const d = Math.max(1, Math.round(1 + depth * 0.9 * R));
        const xl = Math.max(-1, x - d), xr = Math.min(W, x + d);
        const slope = (ridgeAt(layer, xr) - ridgeAt(layer, xl)) / ((xr - xl) * R) * (300 / W);
        let light = [0.6, 0.46, 0.4, 0.3][layer];
        light += Math.max(-0.42, Math.min(0.42, -slope * 0.9));
        light += 0.3 * Math.exp(-depth / 2.5);             // rim light on the ridge
        light -= depth * [0.004, 0.008, 0.016, 0.012][layer];
        if (layer < 2) light += Math.max(0, (y / R - (HR - 4)) / 18) * 0.7;   // mist at the foot
        if (layer === 3) {
          light += (fbm2(u(x) / 3, y / (R * 7), 51) - 0.5) * 0.9;          // grass strands
        } else {
          // gullies running down the faces, slanted away from the peak
          const g = fbm2((u(x) + (slope > 0 ? -1 : 1) * depth * 0.7) / 3.5, depth / 14, 61 + layer);
          light += (g - 0.5) * 0.45;
        }
        // stipple: random threshold, like ink dots
        const k = light * (ramp.length - 1) + (hash(x, y, 71 + layer) - 0.5) * 0.95;
        const idx = Math.max(0, Math.min(ramp.length - 1, Math.round(k)));
        put(x, y, ramp[idx]);
      }
    }
    ctx.putImageData(img, 0, 0);
  }

  function start() {
    const canvas = document.getElementById("wallpaper");
    if (!canvas) return;
    let w = 0, h = 0, t = 0;
    const redraw = () => {
      // only repaint when the aspect ratio changes noticeably
      if (Math.abs(innerWidth - w) < 40 && Math.abs(innerHeight - h) < 40) return;
      w = innerWidth; h = innerHeight;
      paint(canvas);
    };
    redraw();
    window.addEventListener("resize", () => { clearTimeout(t); t = setTimeout(redraw, 150); });
  }

  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", start);
  else start();
})();
