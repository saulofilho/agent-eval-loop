// Shared pixel art: palette, sprites, item icons and a 5×7 pixel font.
// Everything is hand-drawn here as text maps; nothing is loaded from the network.
(() => {
  "use strict";

  const PAL = {
    k: "#140f1c", // outline
    w: "#ffffff",
    g: "#c3c3d6", // light grey
    s: "#c9cdd6", // steel light
    S: "#8a90a0", // steel mid
    t: "#565c6e", // steel dark
    r: "#d93a3a", R: "#8c1f2a",
    y: "#f5c542", Y: "#b07d1e",
    o: "#f08a24",
    e: "#ffe14a",
    v: "#5fbf3a", V: "#2f7a24",
    n: "#8a5a2b", N: "#5a3418",
    f: "#f2c79b", // skin
    p: "#8a6bd1", P: "#4b2f8c",
    c: "#5fd3f3", b: "#2f6fd6", B: "#1d3f8f",
    q: "#ecd9a8", Q: "#b8975a", // parchment
  };

  const S = {};

  S.knight = [
    ".k......RRr.........",
    "kwk....RrrR.........",
    "kwsk..kkkkkR........",
    "kwsk.kssssSk........",
    "kwsk.kswsssSk.......",
    "kwsk.kswssSSk.......",
    "kwsk.kkkkkkkk.......",
    "kwsk.ksSkSkSk.......",
    "kwsk..kSSSSk..kkkk..",
    "kwsk.kkkkkkkkkbbbbk.",
    "kwskkswsksssskbyybbk",
    "kyyykSSkkswsskbyyyBk",
    "kkykkkSkksssSkbbyBBk",
    ".kNkssk.kssSSkbbyBBk",
    ".kNkkk.kkyyykkkbBBk.",
    ".kyk...ksSkSSk.kkk..",
    "..k....ksSkSSk......",
    ".......ksSkSSk......",
    "......kssk.kSSk.....",
    "......ksSk.kSSk.....",
    ".....kkkkk.kkkkk....",
  ];

  S.wizard = [
    "..kk.......k....",
    ".kcck.....kPk...",
    ".kcwk....kPpk...",
    "..kk....kPppk...",
    "..kN...kPpypk...",
    "..kN..kPppppk...",
    "..kN.kPPppppPk..",
    "..kNkkkkkkkkkkk.",
    "..kN..kffffffk..",
    "..kN..kfkffkfk..",
    "..kN..kwwffwwk..",
    "..kNkkwwwwwwwwk.",
    "..kfkPwwwwwwwPk.",
    "..kNkPPwwwwwPPk.",
    "..kN.kPPwwwPPk..",
    "..kN.kPppppPPk..",
    "..kN.kPpyypPPk..",
    "..kN.kPppppPPk..",
    "..kNkPPppppPPPk.",
    "..kNkPpppppPPPk.",
    "..kNkPPpppPPPPk.",
    "..kNkkkkkkkkkkk.",
    "..kk..kNk.kNk...",
    ".....kkk.kkk....",
  ];

  S.orc = [
    "....kkkkk.......",
    "...kvvvvvk..kk..",
    "..kvvvvvvvkkgsk.",
    "..kvrkvvrkvkgssk",
    "..kvvvvvvvvkgsk.",
    "..kvwkkkwvk.kNk.",
    "...kVVVVVk..kNk.",
    ".kkkkkkkkkkkkNk.",
    "kvvknnnnnkvvvNk.",
    "kvvknNnnnkvvkNk.",
    "kvkknnnnnkkVVNk.",
    "kvk.kyyyk..kkNk.",
    "kk..knnnk....Nk.",
    "...knnknnk...kk.",
    "...kVVkVVk......",
    "...kVVkVVk......",
    "..kkkk.kkkk.....",
  ];

  S.dragon = [
    "....................kk..............",
    "...k..k.............kVk......kk.....",
    "..kYkkYk............kVVk....kVVk....",
    "...kvvvkk...........kVoVk..kVoVk....",
    "..kvvvvvvk..........kVooVkkVooVk....",
    ".kvevvvvvvk.........kVoooVVoooVk....",
    "kvvkvvvvvvvk........kVooooooooVk....",
    "kvvvvvvvvvvvk.......kVoooooooooVk...",
    "kkkkkkvvvvvvvk......kVooooooooooVk..",
    "wkwkwkkvvvvvvvk.....kVoooooooooooVk.",
    "kkkkkkkvvvvvvvvk....kVVVVVVVVVVVVVVk",
    ".....kVvvvvvvvvvk...kkkkkkkkkkkkkkkk",
    "......kVvvvvvvvvvkkkvvvvvvvvk.......",
    ".......kVvvvvvvvvvvvvvvvvvvvvk......",
    "........kVvvvvvvvvvvvvvvvvvvvvk.....",
    ".........kVvvooooovvvvvvvvvvvvk.....",
    ".........kVvooooooovvvvvvvvvvvvk....",
    "........kVvoooooooovvvvvvvvvvvvk....",
    "........kVvoooooooovvvvvvvvvvvVk....",
    "........kVvooooooovvvvvvvvvvvVVkk...",
    ".........kVoooooovvvvvvvvvvvVVkvvk..",
    ".........kVVoooovvvvvvvvvvvVVk.kvvk.",
    "..........kVVvvvvvvvvvvvvVVVk...kvk.",
    "...........kVVVkkkkkkkVVVVk.....kvk.",
    "...........kVVk.......kVVk.....kvvk.",
    "..........kVVk.........kVVk...kvvk..",
    "..........kVk..........kVVk..kvvk...",
    ".........kwkwk........kwkwk.kvk.....",
    ".........kkkkk........kkkkk..k......",
  ];

  // 12×12 item icons for the quest menu
  const I = {};
  I.scroll = [
    ".kkkkkkkkkk.", "kYyyyyyyyyYk", ".kkkkkkkkkk.", "..kqqqqqqk..", "..kqNNNNqk..", "..kqqqqqqk..",
    "..kqNNNqqk..", "..kqqqqqqk..", "..kqNNNNqk..", ".kkkkkkkkkk.", "kYyyyyyyyyYk", ".kkkkkkkkkk.",
  ];
  I.tome = [
    "..kkkkkkkkk.", ".kRrrrrrrrrk", "kRrrrrrrrrrk", "kRrryyyyrrrk", "kRrrykkyrrrk", "kRrryyyyrrrk",
    "kRrrrrrrrrrk", "kRrrrrrrrrrk", "kRrrrrrrrrrk", "kRwwwwwwwwwk", "kkkkkkkkkkk.", "............",
  ];
  I.map = [
    "kkkkkkkkkkkk", "kqqqqQqqqqqk", "kqNqqQqqqqqk", "kqqqqQqqqqqk", "kqqNqQqqqqqk", "kqqqqQNqqqqk",
    "kqqqqQqNqqqk", "kqqqqQqqqqqk", "kqqqqQqrqrqk", "kqqqqQqqrqqk", "kqqqqQqrqrqk", "kkkkkkkkkkkk",
  ];
  I.orb = [
    "...kkkkkk...", "..kpcwpppk..", ".kpcwpppppk.", ".kpwppppppk.", ".kppppppPPk.", ".kpppppPPPk.",
    "..kppPPPPk..", "...kkkkkk...", "..kyyyyyyk..", ".kYyyyyyyYk.", ".kYYYYYYYYk.", ".kkkkkkkkkk.",
  ];
  I.chest = [
    "............", ".kkkkkkkkkk.", "knnnnnnnnnnk", "knNnnnnnnNnk", "kyyyyyyyyyyk", "kkkkkkkkkkkk",
    "knNnnyynnNnk", "knNnnkknnNnk", "knNnnnnnnNnk", "knNnnnnnnNnk", "kyyyyyyyyyyk", "kkkkkkkkkkkk",
  ];
  I.sword = [
    ".........kkk", "........kwsk", ".......kwsk.", "......kwsk..", ".....kwsk...", "..k.kwsk....",
    "..kykwsk....", "...kyk......", "..kNkyk.....", ".kNk.kk.....", "kyk.........", "kk..........",
  ];
  I.banner = [
    "kk..........", "kYkkkkkkkkk.", "kykrrrrrrrk.", "kykrryyrrrk.", "kykryyyyrrk.", "kykrryyrrrk.",
    "kykrrrrrrrk.", "kykrrrkrrrk.", "kykrrk.krrk.", "kykrk...krk.", "kykk.....kk.", "kk..........",
  ];
  I.gem = [
    "............", "...kkkkkk...", "..kwcccbbk..", ".kwccccbbBk.", "kkkkkkkkkkkk", ".kcccccbbBk.",
    "..kcccbbBk..", "...kccbBk...", "....kcBk....", ".....kk.....", "............", "............",
  ];
  I.key = [
    "............", "............", "............", ".kkkk.......", "kyyyykkkkkkk", "kykkyyyyyyyk",
    "kyyyykkykkyk", ".kkkk.kk.kk.", "............", "............", "............", "............",
  ];
  I.skull = [
    "............", "...kkkkkk...", "..kwwwwwwk..", ".kwwwwwwwgk.", ".kwkkwwkkgk.", ".kwkkwwkkgk.",
    ".kwwwkkwwgk.", "..kwwwwwgk..", "...kwkwkk...", "...kkkkkk...", "............", "............",
  ];
  I.knightface = [
    "....kkkk.rr.", "...kssssrRr.", "..ksswsssk..", ".ksswssssSk.", ".kkkkkkkkkk.", ".ksSkSSkSSk.",
    ".ksssssssSk.", ".ksSkkkkSSk.", ".ksssssssSk.", "..kSSSSSSk..", "...kkkkkk...", "............",
  ];
  I.dragonface = [
    ".k.....k....", "kYk...kYk...", ".kvkkkkvk...", ".kvvvvvvvk..", "kvvekvvvvvk.", "kvvkkvvvvvvk",
    "kvvvvvvvvvvk", ".kvvvvkkkkkk", ".kvvvkwkwkwk", ".kVvvvkkkkkk", "..kVVVVk....", "...kkkk.....",
  ];

  // 5×7 font
  const F = {
    A: ".###.#...##...#######...##...##...#", B: "####.#...##...#####.#...##...#####.",
    C: ".###.#...##....#....#....#...#.###.", D: "####.#...##...##...##...##...#####.",
    E: "######....#....####.#....#....#####", F: "######....#....####.#....#....#....",
    G: ".###.#...##....#.####...##...#.####", H: "#...##...##...#######...##...##...#",
    I: ".###...#....#....#....#....#...###.", J: "..###...#....#....#.#..#.#..#..##..",
    K: "#...##..#.#.#..##...#.#..#..#.#...#", L: "#....#....#....#....#....#....#####",
    M: "#...###.###.#.##.#.##...##...##...#", N: "#...###..##.#.##..###...##...##...#",
    O: ".###.#...##...##...##...##...#.###.", P: "####.#...##...#####.#....#....#....",
    Q: ".###.#...##...##...##.#.##..#..##.#", R: "####.#...##...#####.#.#..#..#.#...#",
    S: ".#####....#.....###.....#....#####.", T: "#####..#....#....#....#....#....#..",
    U: "#...##...##...##...##...##...#.###.", V: "#...##...##...##...##...#.#.#...#..",
    W: "#...##...##...##.#.##.#.###.###...#", X: "#...##...#.#.#...#...#.#.#...##...#",
    Y: "#...##...#.#.#...#....#....#....#..", Z: "#####....#...#...#...#...#....#####",
    0: ".###.#...##..###.#.###..##...#.###.", 1: "..#...##....#....#....#....#...###.",
    2: ".###.#...#....#...#...#...#...#####", 3: "####.....#....#.###.....#....#####.",
    4: "...#...##..#.#.#..#.#####...#....#.", 5: "######....####.....#....##...#.###.",
    6: ".###.#....#....####.#...##...#.###.", 7: "#####....#...#...#...#....#....#...",
    8: ".###.#...##...#.###.#...##...#.###.", 9: ".###.#...##...#.####....#....#.###.",
    " ": "...................................",
    ".": ".........................##...##...", ",": "....................##....#...#....",
    ":": ".....##...##.........##...##.......", "/": "....#....#...#...#...#...#....#....",
    "-": "...............#####...............", "!": "..#....#....#....#....#.........#..",
    "?": ".###.#...#....#...#...#.........#..", "'": "..#....#...#.......................",
    "%": "##..###..#...#...#...#...#..###..##", "&": ".##..#..#.#.#...#...#.#.##..#..##.#",
    "(": "...#...#...#....#....#.....#.....#.", ")": ".#.....#.....#....#....#...#...#...",
    "+": ".......#....#..#####..#....#.......", "×": ".....#...#.#.#...#...#.#.#...#.....",
    "▶": "#....##...###..####.###..##...#....", "·": "...............##...##.............",
    "→": ".......#.....#.#####...#...#.......", "–": "...............#####...............",
  };

  const NS = "http://www.w3.org/2000/svg";

  function pad(rows) {
    const w = Math.max(...rows.map((r) => r.length));
    return rows.map((r) => r.padEnd(w, "."));
  }

  // one <path> per colour, merging horizontal runs
  function pathsFor(rows, ox = 0, oy = 0, only = null) {
    const byColour = {};
    rows.forEach((row, y) => {
      let x = 0;
      while (x < row.length) {
        const ch = row[x];
        if (ch === ".") { x++; continue; }
        let len = 1;
        while (row[x + len] === ch) len++;
        const key = only || ch;
        (byColour[key] ||= []).push(`M${x + ox} ${y + oy}h${len}v1h-${len}z`);
        x += len;
      }
    });
    return byColour;
  }

  function svg(w, h) {
    const el = document.createElementNS(NS, "svg");
    el.setAttribute("viewBox", `0 0 ${w} ${h}`);
    el.setAttribute("width", w);
    el.setAttribute("height", h);
    el.setAttribute("shape-rendering", "crispEdges");
    el.setAttribute("aria-hidden", "true");
    el.setAttribute("focusable", "false");
    return el;
  }

  function addPaths(el, byColour, colourOf) {
    for (const [key, parts] of Object.entries(byColour)) {
      const p = document.createElementNS(NS, "path");
      p.setAttribute("d", parts.join(""));
      p.setAttribute("fill", colourOf(key));
      el.appendChild(p);
    }
  }

  function sprite(name) {
    const rows = pad(S[name] || I[name]);
    const el = svg(rows[0].length, rows.length);
    addPaths(el, pathsFor(rows), (k) => PAL[k]);
    return el;
  }

  // pixel text: returns an <svg>; colour + optional drop shadow
  function text(str, colour = "#fff", shadow = "#140f1c") {
    const chars = [...String(str).toUpperCase()];
    const rows = Array.from({ length: 7 }, () => "");
    chars.forEach((ch, i) => {
      const g = F[ch] || F["?"];
      for (let y = 0; y < 7; y++) rows[y] += g.slice(y * 5, y * 5 + 5).replace(/#/g, "x") + (i < chars.length - 1 ? "." : "");
    });
    const w = rows[0].length + (shadow ? 1 : 0);
    const el = svg(w, 7 + (shadow ? 1 : 0));
    if (shadow) addPaths(el, pathsFor(rows, 1, 1, "sh"), () => shadow);
    addPaths(el, pathsFor(rows, 0, 0, "fg"), () => colour);
    return el;
  }

  // replace an element's text with pixel text, keeping the words for screen readers
  function label(el, str, colour, shadow) {
    const words = str ?? el.textContent.trim();
    el.textContent = "";
    const sr = document.createElement("span");
    sr.className = "sr";
    sr.textContent = words;
    el.append(sr, text(words, colour, shadow));
  }

  // draw a sprite onto a 2D canvas context
  function blit(ctx, name, x, y, flip = false) {
    const rows = pad(S[name] || I[name]);
    const w = rows[0].length;
    rows.forEach((row, j) => {
      for (let i = 0; i < w; i++) {
        const ch = row[i];
        if (ch === ".") continue;
        ctx.fillStyle = PAL[ch];
        ctx.fillRect(Math.round(x + (flip ? w - 1 - i : i)), Math.round(y + j), 1, 1);
      }
    });
  }

  const size = (name) => { const r = pad(S[name] || I[name]); return [r[0].length, r.length]; };

  window.PX = { PAL, sprite, text, label, blit, size };
})();
