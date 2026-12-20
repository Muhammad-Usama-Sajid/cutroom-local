"""Vidu makes a NEW animation as a HyperFrames page (the owner, 20 Nov 2026, decision 83: "Connect HyperFrames now,
not last. An edit that could use it and never does is a fail."). Claude writes a small HTML page part - the markup,
its CSS and a plain JavaScript draw(t) function, no GSAP (its licence, docs/RENDER_ENGINES.md section 4) - Cutroom
builds the page around it, checks it, renders it once with the installed HyperFrames and keeps it for later edits.
HyperFrames suits words, typography, lists, simple drawn shapes and data cards: quick to write, few tokens. The
Remotion maker (animation_maker.py) stays for complex motion and the b1v03 helpers; the edit design chooses the
engine for each new animation (edit_design MAKE_TEXT, the "engine" of a "make" item).

  The project   "<engine folder>/hyperframes/vidu-made" (D:\\projects\\CutroomEngines\\hyperframes\\vidu-made on this
                PC): a HyperFrames collection (engines.find_projects: made.json marks it). Each piece is
                <Name>/index.html; fonts/ holds Cutroom's own OFL fonts (Noto Sans, Instrument Serif italic, Noto
                Nastaliq Urdu), copied into every render job, so HyperFrames never fetches a font from the web.
                ensure_project() makes the folder, its made.json and its fonts.
  The page      page_text(): Cutroom writes the whole index.html - the root with data-composition-id,
                data-no-timeline, the length and size, the settings as data-composition-variables, the fonts as
                @font-face, the transparent background, Claude's markup and CSS, Claude's script, then KIT_JS:
                Cutroom's small kit that calls Claude's draw(t, v, k) on every frame HyperFrames seeks to (its
                "hf-seek" event), with the settings (v) and the helpers (k: keys and easing, fade, text that fits
                and never gets smaller than readable at phone size, glass boxes, numbers, colours).
  make()        1. asks the model (complete_json, text only, no tools) for ONE piece: name, html, css, js, flat
                   default settings (x, y, size, accent, fontFamily and words: the key words said), a length, why;
                2. checks it before anything is written (check_answer): no network, no files or media, no GSAP,
                   no timers or clock, no Math.random, no CSS animation or transition (every frame follows from
                   t alone), no code from text, no tiny fixed font sizes; a wrong answer gets ONE correction round;
                3. writes <Name>/index.html and renders it once through engines.EngineRunner (ProRes 4444 with
                   alpha, engines' own check) and looks at three frames (animation_maker.frame_facts): the middle
                   one must show something and the background must stay transparent. A render that fails on the
                   page's own code, or looks empty or filled, gets ONE correction round;
                4. records it in made.json (engine "hyperframes"). A failure removes the page and raises a
                   MakerError in plain words.
  find()        A made page whose description shares enough words with a new one; reuse() gives its
                engine.render_layer name and settings with the new words, so a later edit renders it again
                without asking Claude.

Tests use a fake provider, a fake runner and fake frame facts (no Node, no network).
"""

from __future__ import annotations

from dataclasses import dataclass
import html
import json
import math
from pathlib import Path
import re
import shutil
import threading
import time

import animation_maker as _maker
from animation_maker import ACCENT, MakerError

PROJECT = "vidu-made"
ENGINE = "hyperframes"
INDEX = "made.json"            # engines.COLLECTION_INDEX: it marks the folder as a collection of pages.
FONTS = "fonts"
MAX_HTML, MAX_CSS, MAX_JS = 20000, 20000, 40000
MIN_TEXT_SHARE = 0.028         # The kit never draws words smaller than this share of the frame's short side.
MIN_CSS_PX = 24                # A fixed CSS font size under this is refused (sizes come from W through the kit).
REUSE_SCORE = 0.6
REQUIRED_PROPS = {"x": "number", "y": "number", "size": "number", "accent": "color", "fontFamily": "text",
                  "words": "text"}
RESERVED = {"Fonts", "Renders", "Cutroom", "Kit"}
# (font-family name, file in fonts/, the Cutroom family folder and file it is copied from, descriptors)
FONT_FILES = (("Cutroom Sans", "NotoSans-Variable.ttf", "NotoSans", "NotoSans[wdth,wght].ttf",
               "font-weight: 100 900; font-stretch: 62.5% 100%;"),
              ("Cutroom Serif", "InstrumentSerif-Italic.ttf", "InstrumentSerif", "InstrumentSerif-Italic.ttf",
               "font-style: italic; font-weight: 400;"),
              ("Cutroom Nastaliq", "NotoNastaliqUrdu-Variable.ttf", "NotoNastaliqUrdu", "NotoNastaliqUrdu[wght].ttf",
               "font-weight: 400 700;"))
_LOCK = threading.Lock()

# (pattern, why it is refused) - checked on the markup, the CSS and the script together, without comments.
FORBIDDEN = (
    (r"gsap", "it uses GSAP (its licence is not allowed)"),
    (r"\bfetch\s*\(|XMLHttpRequest|WebSocket|EventSource|navigator\s*\.|sendBeacon|\bWorker\b",
     "it uses the network or a worker"),
    (r"https?:(?!//www\.w3\.org/)", "it names a web address (no network: draw everything in the page)"),
    (r"\bimport\b|\brequire\s*\(", "it loads code (only the kit and your own script run)"),
    (r"<\s*/?\s*(script|link|iframe|img|image|video|audio|object|embed|source|base|meta|html|head|body|style|"
     r"foreignObject)\b", "it adds a script, a file, media or page parts (Cutroom writes the page around your "
                          "markup; draw with elements and inline SVG only)"),
    (r"@import|@font-face|url\(\s*['\"]?(?!#)", "it loads a file from CSS (only url(#id) of your own SVG is allowed)"),
    (r"javascript\s*:|\beval\s*\(|new\s+Function\b|\bFunction\s*\(|innerHTML|outerHTML|insertAdjacentHTML|"
     r"document\s*\.\s*write", "it runs or injects code from text (set words with k.text or textContent)"),
    (r"Math\s*\.\s*random", "it uses Math.random (use k.seeded(n) so every render is the same)"),
    (r"\bDate\b|performance\s*\.\s*now", "it reads the clock (time comes only from t)"),
    (r"setTimeout|setInterval|requestAnimationFrame|requestIdleCallback|queueMicrotask",
     "it uses timers (every frame must follow from t alone)"),
    (r"@keyframes|\banimation\s*[:-]|\btransition\b|\.animate\s*\(",
     "it animates with CSS or the browser (every frame must follow from t in draw)"),
    (r"localStorage|sessionStorage|indexedDB|cookie|\bwindow\b|globalThis|\bparent\s*\.|\btop\s*\.|\bopener\b",
     "it reaches outside the page part"),
    (r"data-composition-|data-start\b|data-duration\b|data-track-index\b|data-var-",
     "it sets HyperFrames' own attributes (Cutroom writes them)"),
)

KIT_GUIDE = """THE KIT (Cutroom writes it into the page; your draw gets it as k - nothing to import):
  k.W, k.H          the frame in px (any size: 720x1280, 1080x1920, 1920x1080) - every length is a share of k.W
  k.t, k.D          now and the piece's length, in ms (draw also gets t)
  k.minPx           the smallest readable word size at phone size; k.text and k.fit never go below it
  k.kv(t, keys)     the value at t ms of keys [[ms, value, ease], ...]; a key's ease shapes the way to the NEXT key.
                    Eases: "linear", "hold", "Ease Out", "Ease In", "ease_in_out", "Back Out", "Enter", "Exit",
                    "Move". Before the first key: its value; after the last: its value.
  k.fade(t, life, enter = 250, leave = 200)   0..1: in, hold, out over the last ms
  k.ease(name, x), k.clamp01(v), k.local(t, start, life) (a layer's own time or null), k.seeded(seed) (-> () => 0..1)
  k.text(el, words, { px, x, y, color, align: "center" | "left" | "right", room, weight, serif, opacity, scale,
                      blur, shadow: [radius px, strength 0..1], spacing: "0.04em" })
                    ONE line placed at x (by align) with y its middle; room = the width it must fit (the size
                    shrinks to fit, never under k.minPx). Urdu / Arabic script gets Nastaliq, a little larger, right
                    to left, by itself. Returns the size used.
  k.box(el, { x, y, w, h, radius, fill, border: [colour, width px], glow: [radius px, strength, colour?], opacity,
              scale, rotate, blur })    a box placed by its MIDDLE x, y (only the options given are set)
  k.width(words, px, { weight, serif }), k.fit(words, px, room, { weight, serif })
  k.numberText(value, decimals = 0, prefix = "", suffix = ""), k.rolling(from, to, share, decimals = 0) (a count:
                    fast first, then settling), k.items("a|b|c") -> ["a", "b", "c"], k.nth(list, i), k.upper(words)
                    (capitals, Urdu kept), k.isUrdu(words), k.rgba(hex, alpha), k.mix(hexA, hexB, share)
  k.$(selector), k.$$(selector)   your elements (querySelector / querySelectorAll as a list)
  k.SANS = "Cutroom Sans" (Noto Sans 100-900), k.SERIF = "Cutroom Serif" (Instrument Serif italic),
  k.NASTALIQ = "Cutroom Nastaliq" - the page's only fonts (k.text chooses them for you)."""

EXAMPLE = {
    "name": "StepChecklist",
    "html": ('<div class="card"></div>\n<div class="label"></div>\n'
             '<div class="row"><div class="dot"></div><svg class="tick" viewBox="0 0 24 24"><path d="M5 12.5l4.2 '
             '4.2L19 7" /></svg><div class="item"></div></div>\n'
             '<div class="row"><div class="dot"></div><svg class="tick" viewBox="0 0 24 24"><path d="M5 12.5l4.2 '
             '4.2L19 7" /></svg><div class="item"></div></div>\n'
             '<div class="row"><div class="dot"></div><svg class="tick" viewBox="0 0 24 24"><path d="M5 12.5l4.2 '
             '4.2L19 7" /></svg><div class="item"></div></div>'),
    "css": (".row { position: absolute; inset: 0; }\n"
            ".tick { position: absolute; overflow: visible; }\n"
            ".tick path { fill: none; stroke: #ffffff; stroke-linecap: round; stroke-linejoin: round; "
            "stroke-dasharray: 24; }"),
    "js": r'''// A glass card: a muted label, then three steps that tick on one by one.
const MUTED = "#9aa3ae";

function draw(t, v, k) {
  const { W, H, D } = k;
  const steps = k.items(v.words);
  const cw = v.size * W;
  const pad = 0.07 * cw;
  const rowH = 0.15 * cw;
  const head = 0.19 * cw;
  const foot = 0.04 * cw;
  const onAt = (i) => 350 + i * Number(v.staggerMs);
  // The card grows as each row comes in (no empty waiting space); its top stays put.
  const grown = steps.reduce((sum, _s, i) =>
    sum + k.kv(t, [[onAt(i) - 120, 0, "Ease Out"], [onAt(i) + 160, 1, "hold"]]), 0);
  const ch = head + foot + rowH * grown;
  const rise = k.kv(t, [[0, 0.02 * W, "Ease Out"], [320, 0, "hold"]]);
  const cx = v.x * W;
  const top = v.y * H - (head + foot + rowH * steps.length) / 2 + rise;
  const left = cx - cw / 2;
  const alpha = k.fade(t, D, 280, 240);
  k.box(k.$(".card"), { x: cx, y: top + ch / 2, w: cw, h: ch, radius: 0.035 * cw, fill: k.rgba("#0f1013", 0.86),
    border: [k.rgba("#ffffff", 0.13), Math.max(1, 0.0018 * W)], glow: [0.02 * W, 0.35], opacity: alpha });
  k.text(k.$(".label"), k.upper(v.label), { px: 0.05 * cw, x: left + pad, y: top + 0.1 * cw, color: MUTED,
    weight: 500, align: "left", room: cw - 2 * pad, spacing: "0.04em", opacity: alpha });
  k.$$(".row").forEach((row, i) => {
    const on = onAt(i);
    const y = top + head + rowH * (i + 0.5);
    const enter = k.clamp01(k.kv(t, [[on, 0, "Ease Out"], [on + 260, 1, "hold"]]));
    const done = k.clamp01(k.kv(t, [[on + 160, 0, "Ease Out"], [on + 460, 1, "hold"]]));
    const side = 0.075 * cw;
    const dx = left + pad + side / 2;
    k.box(row.querySelector(".dot"), { x: dx, y, w: side, h: side, radius: side,
      fill: done > 0.5 ? v.accent : k.rgba("#ffffff", 0.1), border: [k.rgba("#ffffff", 0.18), Math.max(1, 0.0018 * W)],
      scale: 0.6 + 0.4 * k.ease("Back Out", enter), opacity: alpha * enter });
    const tick = row.querySelector(".tick");
    k.box(tick, { x: dx, y, w: side * 0.62, h: side * 0.62, opacity: alpha * enter });
    tick.querySelector("path").style.strokeDashoffset = String(24 * (1 - done));
    tick.querySelector("path").style.strokeWidth = "3";
    k.text(row.querySelector(".item"), k.nth(steps, i), { px: 0.062 * cw, x: dx + side * 0.9, y, color: "#ffffff",
      weight: 700, align: "left", room: cw - 2 * pad - side * 1.4, opacity: alpha * enter,
      scale: 0.96 + 0.04 * enter });
  });
}
''',
    "props": {"label": "Three steps", "words": "Plan the video|Film it once|Post every day", "staggerMs": 180,
              "size": 0.66, "x": 0.5, "y": 0.66, "accent": ACCENT, "fontFamily": ""},
}

HOUSE_RULES = """You are a senior motion designer who writes HTML, CSS and plain JavaScript animation for
HyperFrames (an HTML-to-video renderer). You make ONE animated overlay piece for Cutroom Local, an offline video
editor: a transparent layer rendered to ProRes 4444 with alpha and laid over a talking-head video (mostly 9:16 phone
video) at the moment the speaker says the given words. It must look like the work of a top editor of viral
talking-head Shorts, in the owner's "b1v03" look (Glass Blue), never like clip-art or a web page.

THE PAGE PART (Cutroom writes the page around it: the root, the size and length, the fonts, the settings, the kit):
- html: only the piece's elements (div, span and inline svg with path, rect, circle, line, polyline, g, defs,
  linearGradient, radialGradient, stop, clipPath, mask, text). No script, style, img, video, link or iframe tags, no
  inline event handlers, no HyperFrames data- attributes. Give elements classes or ids for your script.
- css: static styling only (fills, strokes, radii, letter spacing). No @keyframes, no animation, no transition, no
  @import, no @font-face, no url() except url(#id) of your own SVG gradients, no fixed font sizes under 24px.
  Sizes and places that depend on the frame are set in draw.
- js: plain JavaScript (no imports, no libraries, no GSAP). It must define `function draw(t, v, k)`: t = now in ms,
  v = the settings, k = the kit below. draw sets every element's place, size, opacity and words for that moment;
  it may also define `function setup(v, k)` that runs once before the first frame. Every frame follows from t alone:
  no state carried between frames, no timers, no Math.random (k.seeded), no Date, no window, no network, no
  innerHTML (words go in with k.text or textContent). It must work at ANY length k.D and ANY size k.W x k.H: every
  length is a share of k.W (or k.H), never a fixed pixel number.
- Settings ("props"): flat values only - words, numbers, "#rrggbb" colours, true / false; a list is ONE text with
  "|" between the items (read it with k.items()). Always: x, y (the piece's middle as shares of W and H), size (its
  width as a share of W), accent (the colour of the one thing that matters), fontFamily: "" and words (the key
  words said that the piece shows - its main text). Give the other words, numbers and timings (ms) an editor would
  want to change their own settings.

THE LOOK (b1v03, Glass Blue):
- Dark glass cards: fill k.rgba("#0f1013", 0.86) (or "#15171c"), a thin light border
  [k.rgba("#ffffff", 0.13), Math.max(1, 0.0018 * W)], corners 0.016-0.035 of the card's width, a soft dark glow
  [0.02 * W, 0.35]. Inner wells or tracks: k.rgba("#ffffff", 0.08-0.14).
- Words: white, bold (weight 700-800) for what matters; small muted labels in capitals (k.upper, colour #9aa3ae,
  weight 500, spacing "0.04em"). At most ONE key word in the cream italic serif (serif: true, colour #f3e3bd).
  Numbers big, with k.numberText. Every line goes through k.text with a room, so it never leaves its card.
- Colour: the accent (default app blue #2f7bf6) for the ONE thing the eye should follow (a bar that fills, a dot,
  a tick, a badge, a highlight); gold or green only when it is about money and only as a small detail; red only
  for a warning or a loss. Everything else white, greys and glass.
- Drawn things (ticks, bars, arrows, icons, simple charts) are boxes and simple inline SVG paths with gradients you
  write yourself - clean, consistent line widths, like a polished app interface.
- Readable on bright footage: every word sits on a glass card, or carries shadow: [0.012 * W, 0.6].
- Size and place: the speaker's face fills the upper half of a 9:16 frame and the captions sit at the bottom, so
  the WHOLE piece stays between 0.52 and 0.80 of H (work out its height in px from W and choose the default y so
  that its top edge is at or below 0.52 * H and its bottom edge at most 0.80 * H), inside 6 %-94 % of W, x 0.5,
  size 0.55-0.75. On a wide frame (W > H) keep it in the lower third. A compact unit (a card, a list, a chart).
- No empty waiting space: a card is only as big as what is on it at that moment; a part that comes later grows
  the card smoothly (k.kv on its height), or is there from the start and only its value animates.

THE MOTION (quick and purposeful): in over 250-350 ms (a small rise of 0.02 * W plus a fade, "Ease Out"; small
badges may pop with "Back Out"), then the main action (a count, a fill, a list ticking on, a line drawing) with
items staggered by 80-180 ms, then a still hold of at least 600 ms, then out over the last 200-260 ms with
k.fade(t, k.D, ...). No spinning, no wobble, no bouncing everything, no endless loops.

THE WORDS: the key part of the words said (at most about 6 words, copied exactly, the same language) as the
piece's title or items - never the whole sentence as a caption (Cutroom draws captions separately). Never invent
facts, names, brands, prices or numbers the description and the words do not give. Urdu / Arabic script: k.text
gives it Nastaliq and runs it right to left; for an Urdu row start the layout from the right. Never translate.

THE ANSWER: name (PascalCase, what it shows, e.g. StepChecklist), html, css, js (start the js with a one-line
comment of what it shows; keep it focused - about 40-160 lines), props (the flat defaults, using the words said),
duration_frames (the length in frames at the given rate) and why (one sentence)."""

SCHEMA = {
    "type": "object", "additionalProperties": False,
    "required": ["name", "html", "css", "js", "props", "duration_frames", "why"],
    "properties": {
        "name": {"type": "string"}, "html": {"type": "string"}, "css": {"type": "string"},
        "js": {"type": "string"}, "props": {"type": "object"}, "duration_frames": {"type": "integer"},
        "why": {"type": "string"},
    },
}

KIT_JS = r'''/* Cutroom's HyperFrames kit, written by Cutroom (hyperframes_maker.py), the same on every made page: it calls the
   piece's draw(t, v, k) on every frame HyperFrames seeks to. No library, no network. */
(function () {
  "use strict";
  var root = document.querySelector("[data-composition-id]");
  var CURVES = { "Ease Out": [0, 0, 0.58, 1], "Ease In": [0.42, 0, 1, 1], "ease_in_out": [0.42, 0, 0.58, 1],
    "Back Out": [0.34, 1.56, 0.64, 1], "Enter": [0.22, 1.2, 0.36, 1], "Exit": [0.6, -0.28, 0.74, 0.05],
    "Move": [0.65, 0, 0.35, 1] };
  function curve(p1, p2) {
    var c = 3 * p1, b = 3 * (p2 - p1) - c, a = 1 - c - b;
    return { f: function (t) { return ((a * t + b) * t + c) * t; },
             d: function (t) { return (3 * a * t + 2 * b) * t + c; } };
  }
  function bezier(x1, y1, x2, y2) {
    var X = curve(x1, x2), Y = curve(y1, y2);
    return function (x) {
      if (x <= 0) return 0;
      if (x >= 1) return 1;
      var t = x, i;
      for (i = 0; i < 8; i++) {
        var e = X.f(t) - x;
        if (Math.abs(e) < 1e-6) return Y.f(t);
        var d = X.d(t);
        if (Math.abs(d) < 1e-6) break;
        t -= e / d;
      }
      var lo = 0, hi = 1;
      t = x;
      for (i = 0; i < 50; i++) {
        var value = X.f(t);
        if (Math.abs(value - x) < 1e-6) break;
        if (value < x) lo = t; else hi = t;
        t = (lo + hi) / 2;
      }
      return Y.f(t);
    };
  }
  var FUNCS = {};
  Object.keys(CURVES).forEach(function (name) { var c = CURVES[name]; FUNCS[name] = bezier(c[0], c[1], c[2], c[3]); });
  var K = { SANS: "Cutroom Sans", SERIF: "Cutroom Serif", NASTALIQ: "Cutroom Nastaliq", minPx: 12 };
  K.clamp01 = function (v) { return Math.max(0, Math.min(1, v)); };
  K.ease = function (name, x) {
    var s = K.clamp01(x);
    if (name === "linear") return s;
    if (name === "hold") return 0;
    return FUNCS[name] ? FUNCS[name](s) : s;
  };
  K.kv = function (t, points) {
    var list = [], last = -1;
    (points || []).forEach(function (p) {
      var time = Math.round(p[0]);
      if (time > last) { list.push([time, p[1], p[2] || "linear"]); last = time; }
    });
    if (!list.length) return 0;
    if (t <= list[0][0]) return list[0][1];
    for (var i = 0; i < list.length - 1; i++) {
      var a = list[i], b = list[i + 1];
      if (t < b[0]) return a[1] + (b[1] - a[1]) * K.ease(a[2], (t - a[0]) / Math.max(1, b[0] - a[0]));
    }
    return list[list.length - 1][1];
  };
  K.fade = function (t, life, enter, leave) {
    enter = enter == null ? 250 : enter;
    leave = leave == null ? 200 : leave;
    var l = Math.max(3, Math.round(life));
    var a = Math.max(1, Math.min(enter, Math.floor(l / 3))), b = Math.max(1, Math.min(leave, Math.floor(l / 3)));
    return K.clamp01(K.kv(t, [[0, 0, "Ease Out"], [a, 1, "hold"], [l - b, 1, "Exit"], [l, 0, "linear"]]));
  };
  K.local = function (t, start, life) { var s = t - start; return s >= 0 && s < life ? s : null; };
  K.seeded = function (seed) {
    var a = (Math.floor(seed) + 0x6d2b79f5) >>> 0;
    return function () {
      a = (a + 0x6d2b79f5) >>> 0;
      var r = Math.imul(a ^ (a >>> 15), 1 | a);
      r = (r + Math.imul(r ^ (r >>> 7), 61 | r)) ^ r;
      return ((r ^ (r >>> 14)) >>> 0) / 4294967296;
    };
  };
  var ARABIC = /[\u0600-\u06ff\u0750-\u077f\u08a0-\u08ff\ufb50-\ufdff\ufe70-\ufeff]/;
  K.isUrdu = function (text) { return ARABIC.test(String(text == null ? "" : text)); };
  K.upper = function (text) { text = String(text == null ? "" : text); return K.isUrdu(text) ? text : text.toUpperCase(); };
  K.items = function (text) {
    var all = String(text == null ? "" : text).split("|").map(function (item) { return item.trim(); });
    return all.filter(function (item) { return item !== "" || all.length > 1; });
  };
  K.nth = function (list, index) { return list.length ? list[Math.min(index, list.length - 1)] : ""; };
  K.numberText = function (value, decimals, prefix, suffix) {
    var d = Math.max(0, Math.min(3, Math.round(decimals || 0)));
    return (prefix || "") + Number(value).toLocaleString("en-US", { minimumFractionDigits: d,
      maximumFractionDigits: d }) + (suffix || "");
  };
  K.rolling = function (from, to, share, decimals) {
    var s = K.clamp01(share), value = from + (to - from) * (1 - Math.pow(1 - s, 3));
    var k = Math.pow(10, Math.max(0, Math.round(decimals || 0)));
    return Math.round(value * k) / k;
  };
  K.rgba = function (hex, alpha) {
    var h = /^#[0-9a-fA-F]{6}$/.test(hex) ? hex : "#ffffff";
    return "rgba(" + parseInt(h.slice(1, 3), 16) + "," + parseInt(h.slice(3, 5), 16) + "," +
      parseInt(h.slice(5, 7), 16) + "," + K.clamp01(alpha == null ? 1 : alpha) + ")";
  };
  K.mix = function (a, b, share) {
    var out = "#";
    for (var i = 1; i < 7; i += 2) {
      var x = parseInt(a.slice(i, i + 2), 16), y = parseInt(b.slice(i, i + 2), 16);
      out += ("0" + Math.round(x + (y - x) * share).toString(16)).slice(-2);
    }
    return out;
  };
  K.$ = function (selector) { return root.querySelector(selector); };
  K.$$ = function (selector) { return Array.prototype.slice.call(root.querySelectorAll(selector)); };
  var canvas = null;
  function cssFont(text, px, look) {
    look = look || {};
    if (K.isUrdu(text)) return ((look.weight || 700) >= 600 ? 700 : 400) + " " + px * 1.1 + 'px "' + K.NASTALIQ + '"';
    if (look.serif) return "italic 400 " + px + 'px "' + K.SERIF + '"';
    return (look.weight || 700) + " " + px + 'px "' + K.sans + '"';
  }
  K.width = function (text, px, look) {
    if (!canvas) canvas = document.createElement("canvas");
    var context = canvas.getContext("2d");
    context.font = cssFont(String(text), px, look);
    return context.measureText(String(text)).width;
  };
  K.fit = function (text, px, room, look) {
    var w = K.width(text, px, look);
    return Math.max(K.minPx, w > room && w > 0 ? px * room / w * 0.98 : px);
  };
  K.box = function (el, o) {
    if (!el) return;
    var s = el.style, w = Math.max(0, o.w || 0), h = Math.max(0, o.h || 0);
    s.position = "absolute";
    s.boxSizing = "border-box";
    s.left = (o.x - w / 2) + "px";
    s.top = (o.y - h / 2) + "px";
    s.width = w + "px";
    s.height = h + "px";
    if (o.radius != null) s.borderRadius = Math.min(o.radius, w / 2, h / 2) + "px";
    if (o.fill != null) s.background = o.fill;
    if (o.border) s.border = o.border[1] + "px solid " + o.border[0];
    if (o.glow) s.boxShadow = "0 0 " + o.glow[0] + "px " + (o.glow[2] || "rgba(0,0,0," + o.glow[1] + ")");
    var opacity = o.opacity == null ? 1 : o.opacity;
    s.opacity = String(opacity);
    s.visibility = opacity <= 0.001 ? "hidden" : "visible";
    var turn = [];
    if (o.scale != null && o.scale !== 1) turn.push("scale(" + o.scale + ")");
    if (o.rotate) turn.push("rotate(" + o.rotate + "deg)");
    s.transform = turn.join(" ") || "none";
    if (o.blur != null) s.filter = o.blur > 0 ? "blur(" + o.blur + "px)" : "none";
  };
  K.text = function (el, text, o) {
    if (!el) return 0;
    o = o || {};
    text = String(text == null ? "" : text);
    var look = { serif: o.serif, weight: o.weight };
    var px = Math.max(K.minPx, o.px || K.minPx);
    if (o.room) px = K.fit(text, px, o.room, look);
    var urdu = K.isUrdu(text), size = urdu ? px * 1.1 : px, s = el.style;
    var align = o.align || "center";
    if (el.textContent !== text) el.textContent = text;
    s.position = "absolute";
    s.margin = "0";
    s.left = (o.x || 0) + "px";
    s.top = (o.y || 0) + "px";
    s.transform = "translate(" + (align === "center" ? "-50%" : align === "left" ? "0%" : "-100%") + ", -50%) scale(" +
      (o.scale == null ? 1 : o.scale) + ")";
    s.transformOrigin = align === "center" ? "50% 50%" : align === "left" ? "0% 50%" : "100% 50%";
    s.whiteSpace = "pre";
    s.fontFamily = urdu ? '"' + K.NASTALIQ + '", serif' : o.serif ? '"' + K.SERIF + '", serif' :
      '"' + K.sans + '", sans-serif';
    s.fontStyle = o.serif && !urdu ? "italic" : "normal";
    s.fontWeight = String(urdu ? ((o.weight || 700) >= 600 ? 700 : 400) : o.serif ? 400 : (o.weight || 700));
    s.fontSize = size + "px";
    s.lineHeight = urdu ? "1.9" : "1.2";
    if (o.color) s.color = o.color;
    var opacity = o.opacity == null ? 1 : o.opacity;
    s.opacity = String(opacity);
    s.visibility = opacity <= 0.001 ? "hidden" : "visible";
    s.direction = urdu ? "rtl" : "ltr";
    s.unicodeBidi = "plaintext";
    s.fontVariantNumeric = "tabular-nums";
    s.letterSpacing = o.spacing || "normal";
    s.filter = o.blur > 0 ? "blur(" + o.blur + "px)" : "none";
    s.textShadow = o.shadow ? "0 0 " + o.shadow[0] + "px rgba(0,0,0," + o.shadow[1] + "), 0 0 " + o.shadow[0] / 2.5 +
      "px rgba(0,0,0," + o.shadow[1] * 0.6 + ")" : "none";
    s.webkitTextStroke = urdu ? Math.max(0.6, size / 60) + "px " + (o.color || "#ffffff") : "0px transparent";
    s.paintOrder = urdu ? "stroke fill" : "normal";
    return px;
  };
  var FAMILIES = [K.SANS, K.SERIF, K.NASTALIQ];
  function variables() {
    var v = {};
    try {
      (JSON.parse(document.documentElement.getAttribute("data-composition-variables") || "[]") || [])
        .forEach(function (item) { if (item && typeof item.id === "string") v[item.id] = item["default"]; });
    } catch (error) { /* the defaults stay empty */ }
    try {
      var hf = window.__hyperframes;
      var given = hf && typeof hf.getVariables === "function" ? hf.getVariables() : null;
      if (given && typeof given === "object") Object.keys(given).forEach(function (key) { v[key] = given[key]; });
    } catch (error) { /* the defaults stand */ }
    return v;
  }
  var ready = null, started = false, failed = false;
  function fonts() {
    if (!ready) {
      ready = Promise.all([document.fonts.load('700 40px "' + K.SANS + '"', "Aa1"),
                           document.fonts.load('italic 400 40px "' + K.SERIF + '"', "Aa"),
                           document.fonts.load('400 40px "' + K.NASTALIQ + '"', "\u0627\u0628")])
        .then(function () { return document.fonts.ready; }, function () { return null; });
    }
    return ready;
  }
  function frame(seconds) {
    K.W = Number(root.getAttribute("data-width")) || root.clientWidth || 1080;
    K.H = Number(root.getAttribute("data-height")) || root.clientHeight || 1920;
    K.D = Math.max(1, Number(root.getAttribute("data-duration") || 0) * 1000);
    K.t = Math.max(0, Math.min(K.D, (Number(seconds) || 0) * 1000));
    K.minPx = __MIN_SHARE__ * Math.min(K.W, K.H);
    try {
      if (!started) {
        started = true;
        K.v = variables();
        K.sans = FAMILIES.indexOf(K.v.fontFamily) >= 0 ? K.v.fontFamily : K.SANS;
        if (typeof window.setup === "function") window.setup(K.v, K);
      }
      window.draw(K.t, K.v, K);
    } catch (error) {
      if (!failed) { failed = true; console.error("Cutroom piece error: " + (error && error.stack || error)); }
    }
  }
  window.addEventListener("hf-seek", function (event) {
    var detail = event.detail || {};
    var job = fonts().then(function () { frame(detail.time); });
    if (typeof detail.waitUntil === "function") detail.waitUntil(job);
  });
  fonts().then(function () { if (!started) frame(0); });
})();
'''.replace("__MIN_SHARE__", repr(MIN_TEXT_SHARE))


@dataclass
class Piece:
    """A checked answer: what is written to <Name>/index.html."""
    name: str
    html: str
    css: str
    js: str
    props: dict
    frames: int
    why: str


# ----------------------------------------------------------------------------- the project
def default_folder(data_dir=None, environ=None) -> Path:
    """The made pages' collection "<engine folder>/hyperframes/vidu-made" in the engine folders Cutroom searches
    (engines.default_folders), in the first folder with HyperFrames installed; MakerError when there is none."""
    import engines
    for root in engines.default_folders(data_dir, environ):
        hyper = Path(root) / "hyperframes"
        if (hyper / "node_modules" / "hyperframes" / "bin" / "hyperframes.mjs").is_file():
            return hyper / PROJECT
    raise MakerError("HyperFrames was not found in the engine folders, so no new HyperFrames animation can be made. "
                     "Add D:\\projects\\CutroomEngines in engines.json, or set CUTROOM_ENGINES.")


def ensure_project(folder) -> Path:
    """The collection folder with its made.json and its fonts (copied once from Cutroom's own fonts)."""
    import fonts
    folder = Path(folder)
    (folder / FONTS).mkdir(parents=True, exist_ok=True)
    if not (folder / INDEX).is_file():
        save_index(folder, {"pieces": []})
    for _family, name, source_folder, source_name, _descriptors in FONT_FILES:
        target = folder / FONTS / name
        source = fonts.FONTS_DIR / source_folder / source_name
        if not target.is_file() and source.is_file():
            shutil.copy2(source, target)
        licence = fonts.FONTS_DIR / source_folder / "OFL.txt"
        if licence.is_file() and not (folder / FONTS / f"{source_folder}-OFL.txt").is_file():
            shutil.copy2(licence, folder / FONTS / f"{source_folder}-OFL.txt")
    return folder


def load_index(folder) -> dict:
    """made.json: {"pieces": [{name, engine, description, said, props, frames, fps, width, height, why, created,
    renders}]}."""
    return _maker.load_index(folder)


def save_index(folder, index: dict) -> None:
    Path(folder).mkdir(parents=True, exist_ok=True)
    _maker.save_index(folder, index)


def page_dir(folder, name: str) -> Path:
    return Path(folder) / name


# ----------------------------------------------------------------------------- the page
def _variable_type(value) -> str:
    if isinstance(value, bool):
        return "boolean"
    if isinstance(value, (int, float)):
        return "number"
    if isinstance(value, str) and re.fullmatch(r"#[0-9A-Fa-f]{6}", value):
        return "color"
    return "string"


def _safe_block(text: str, closing: str) -> str:
    """A block of the model's text that cannot close the tag it sits in."""
    return re.sub(rf"</\s*{closing}", f"<\\\\/{closing}", text, flags=re.I)


def page_text(piece: Piece, *, width: int, height: int, fps: float) -> str:
    """The whole index.html of ``piece`` (see the module's text)."""
    seconds = piece.frames / float(fps)
    variables = [{"id": key, "type": _variable_type(value), "label": key, "default": value}
                 for key, value in piece.props.items()]
    faces = "\n".join(f'@font-face {{ font-family: "{family}"; src: url("{FONTS}/{name}"); {descriptors} '
                      "font-display: block; }" for family, name, _folder, _source, descriptors in FONT_FILES)
    duration = f"{seconds:.6f}".rstrip("0").rstrip(".")
    return "\n".join([
        "<!doctype html>",
        f"<!-- {piece.name}: made by Claude for Cutroom Local (hyperframes_maker.py). {html.escape(piece.why)} -->",
        f'<html lang="en" data-composition-variables="{html.escape(json.dumps(variables, ensure_ascii=False))}">',
        "<head>", '<meta charset="UTF-8" />', f'<meta name="viewport" content="width={width}, height={height}" />',
        "<style>", faces,
        "* { margin: 0; padding: 0; box-sizing: border-box; }",
        f"html, body {{ width: {width}px; height: {height}px; overflow: hidden; background: transparent; }}",
        "#root { position: relative; width: 100%; height: 100%; overflow: hidden; }",
        "#piece { position: absolute; inset: 0; }",
        "</style>",
        "<style>/* the piece */", _safe_block(piece.css, "style"), "</style>",
        "</head>", "<body>",
        f'<div id="root" data-composition-id="{piece.name}" data-no-timeline data-start="0" '
        f'data-duration="{duration}" data-width="{width}" data-height="{height}">',
        f'<div id="piece" class="clip" data-start="0" data-duration="{duration}" data-track-index="0">',
        piece.html, "</div>", "</div>",
        "<script>", _safe_block(piece.js, "script"), "</script>",
        "<script>", KIT_JS, "</script>",
        "</body>", "</html>", ""])


# ----------------------------------------------------------------------------- checking an answer
def _without_comments(text: str) -> str:
    text = re.sub(r"<!--.*?-->", " ", text, flags=re.S)
    text = re.sub(r"/\*.*?\*/", " ", text, flags=re.S)
    return re.sub(r"(?m)(^|[^:\"'\\])//.*$", r"\1", text)


def code_problems(markup: str, css: str, js: str) -> list[str]:
    """What in the page part breaks the house rules, in words ([]: none)."""
    problems = []
    for label, text, limit in (("html", markup, MAX_HTML), ("css", css, MAX_CSS), ("js", js, MAX_JS)):
        if len(text) > limit:
            problems.append(f"the {label} is too long (at most {limit} characters)")
    if problems:
        return problems
    if not js.strip():
        return ["the js is empty: it must define function draw(t, v, k)"]
    code = "\n".join(_without_comments(part) for part in (markup, css, js))
    for pattern, why in FORBIDDEN:
        if re.search(pattern, code, flags=re.I if pattern == "gsap" else 0):
            problems.append(f"refused: {why}")
    if re.search(r"<[^>]*\son[a-z]+\s*=", _without_comments(markup), flags=re.I):
        problems.append("refused: the html has an inline event handler")
    if not re.search(r"\bfunction\s+draw\s*\(", _without_comments(js)):
        problems.append("the js must define `function draw(t, v, k)` (Cutroom's kit calls it on every frame)")
    for found in re.finditer(r"font-size\s*:\s*(\d+(?:\.\d+)?)px", _without_comments(css)):
        if float(found.group(1)) < MIN_CSS_PX:
            problems.append(f"a fixed font size of {found.group(1)}px is too small to read on a phone; set word "
                            "sizes in draw with k.text (a share of k.W)")
            break
    return problems


def check_answer(answer, taken=(), *, accent: str = ACCENT, frames: int = 75) -> tuple[Piece | None, list[str]]:
    """(the piece, []) for a good answer, else (None, what is wrong). A taken name gets a number (Name2 ...); the
    accent default is the one asked for; the length stays within half and one and a half times the asked one."""
    if not isinstance(answer, dict):
        return None, ["the answer must be one JSON object"]
    name = str(answer.get("name") or "").strip()
    problems = []
    if not _maker._NAME.fullmatch(name):
        problems.append(f"the name {name!r} must be PascalCase letters and digits, 3 to 40 long, starting with a "
                        "capital (e.g. StepChecklist)")
    elif name in RESERVED:
        problems.append(f"the name {name} is taken by Cutroom; choose another")
    markup, css, js = (str(answer.get(key) or "") for key in ("html", "css", "js"))
    problems += code_problems(markup, css, js)
    props = answer.get("props")
    problems += _maker.prop_problems(props, REQUIRED_PROPS)
    if problems:
        return None, problems
    taken_lower = {item.lower() for item in taken}
    if name.lower() in taken_lower:
        number = 2
        while f"{name}{number}".lower() in taken_lower:
            number += 1
        name = f"{name}{number}"
    props = dict(props)
    props["accent"] = accent
    asked = max(1, int(frames))
    try:
        length = int(answer.get("duration_frames") or asked)
    except (TypeError, ValueError):
        length = asked
    length = min(max(length, max(1, round(asked * 0.5))), round(asked * 1.5))
    return Piece(name, markup.strip(), css.strip(), js.strip() + "\n", props, length,
                 " ".join(str(answer.get("why") or "").split())[:300]), []


# ----------------------------------------------------------------------------- the request
def request_text(description: str, said: str, *, width: int, height: int, fps: float, frames: int, accent: str,
                 taken=()) -> str:
    """What is asked for this moment (the house rules are the system text)."""
    lines = [f"THE MOMENT: {description.strip()}",
             f"THE WORDS SAID (the video's own words at this moment): \"{said.strip()}\"" if said.strip()
             else "THE WORDS SAID: none (show the moment without quoting words)",
             f"THE FRAME: {width}x{height} at {fps:g} frames per second; the piece lasts {frames} frames "
             f"({frames / fps:.2f} s) - give duration_frames {frames}.",
             f"THE ACCENT: {accent} (the default of the accent setting)."]
    if taken:
        lines.append("NAMES ALREADY USED (choose another): " + ", ".join(sorted(taken)))
    example = {key: EXAMPLE[key] for key in ("name", "html", "css", "props")}
    lines += ["", KIT_GUIDE, "", "AN EXAMPLE ANSWER in this house style (its js follows):",
              json.dumps(example, ensure_ascii=False), EXAMPLE["js"],
              "Make a NEW piece for THE MOMENT above - richer than the example where the moment needs it (drawn "
              "icons, a chart, bars, several staged parts), always in this look and this answer shape."]
    return "\n".join(lines)


def fix_text(request: str, answer, problems) -> str:
    """The one correction round: the request, the answer that failed and what was wrong."""
    shown = answer if isinstance(answer, dict) else {"answer": str(answer)}
    parts = {key: str(shown.get(key) or "")[:MAX_JS] for key in ("html", "css", "js")}
    rest = {key: value for key, value in shown.items() if key not in parts}
    listed = "\n".join(f"- {problem}" for problem in list(problems)[:25])
    return (f"{request}\n\nYOUR EARLIER ANSWER:\n{json.dumps(rest, ensure_ascii=False)[:4000]}\n"
            f"Its html:\n{parts['html']}\nIts css:\n{parts['css']}\nIts js:\n{parts['js']}\n\n"
            f"WHAT WAS WRONG:\n{listed}\n\nWrite the whole answer again (all of html, css and js), with these put "
            "right and everything else kept as good as it was.")


# ----------------------------------------------------------------------------- make
def make_runner(folder, *, node: str | None = None):
    """An engines.EngineRunner that finds ``folder``'s pages and keeps renders in its renders/ folder."""
    import engines
    folder = Path(folder)
    return engines.EngineRunner([folder.parent.parent], node=node or engines.find_node(),
                                output_dir=folder / "renders", timeout_s=_maker.RENDER_TIMEOUT_S)


def _render(runner, folder: Path, name: str, props, width, height, fps, progress, cancel_event,
            start: float = 0.4, end: float = 0.97) -> dict:
    found, request = runner.request(ENGINE, f"{folder.name}/{name}", props or {}, int(width), int(height), fps)

    def report(fraction, text):
        if progress is not None:
            progress(start + (end - start) * max(0.0, min(1.0, float(fraction))), f"Rendering: {text}")
    return runner.render(request, found, progress=report, cancel_event=cancel_event)


def engine_name(folder, name: str) -> str:
    """The engine.render_layer composition of a made page, with its engine first (engines.split_engine)."""
    return f"{ENGINE}:{Path(folder).name}/{name}"


def make(description: str, said: str = "", *, provider, width: int = 1080, height: int = 1920, fps: float = 30,
         seconds: float = 2.5, accent: str = ACCENT, folder=None, progress=None, cancel_event=None, runner=None,
         frames_of=None) -> dict:
    """Make, check, render and keep a NEW HyperFrames animation (see the module's text). Tests give ``runner`` (an
    engines runner) and ``frames_of(path, at_seconds) -> {"visible", "opaque"}``.

    Returns {"engine": "hyperframes", "composition": the page's name, "engine_name": "hyperframes:vidu-made/<name>"
    (for engine.render_layer), "props", "path" (the rendered .mov), "seconds", "width", "height", "fps",
    "render_seconds", "why", "calls" (model requests), "frames", "notes"}. MakerError in plain words when it could
    not be made; nothing is left behind then."""
    _maker._check_inputs(description, said, width, height, fps, seconds, accent)
    folder = ensure_project(Path(folder) if folder else default_folder())
    frames_of = frames_of or _maker.frame_facts
    runner = runner or make_runner(folder)
    frames = max(1, round(float(seconds) * _maker.rate_value(fps)))
    description, said = " ".join(str(description).split()), " ".join(str(said or "").split())
    notes: list[str] = []
    calls = 0
    with _LOCK:
        index = load_index(folder)
        taken = {item["name"] for item in index["pieces"]} | {path.name for path in folder.iterdir() if path.is_dir()}
        prompt = request_text(description, said, width=int(width), height=int(height), fps=_maker.rate_value(fps),
                              frames=frames, accent=accent, taken=taken)

        def answer_for(text, start, end):
            nonlocal calls
            calls += 1
            return _maker._ask(provider, HOUSE_RULES, text, start=start, end=end, schema=SCHEMA,
                               progress=progress, cancel_event=cancel_event)

        answer = answer_for(prompt, 0.02, 0.3)
        piece, problems = check_answer(answer, taken, accent=accent, frames=frames)
        if problems:  # One correction round for the form.
            notes.append("Claude's first page broke the house rules and was corrected once: " + "; ".join(problems[:3]))
            answer = answer_for(fix_text(prompt, answer, problems), 0.3, 0.4)
            piece, problems = check_answer(answer, taken, accent=accent, frames=frames)
            if problems:
                raise MakerError("Claude's HyperFrames page broke Cutroom's rules even after one correction ("
                                 + "; ".join(problems[:3]) + "). Nothing was kept.")
        assert piece is not None
        target = page_dir(folder, piece.name)
        corrected = False

        def write(item: Piece) -> None:
            target.mkdir(parents=True, exist_ok=True)
            (target / "index.html").write_text(
                page_text(item, width=int(width), height=int(height), fps=_maker.rate_value(fps)), encoding="utf-8")

        try:
            write(piece)
            while True:
                if cancel_event is not None and cancel_event.is_set():
                    raise InterruptedError("Stopped.")
                try:
                    made = _render(runner, folder, piece.name, {}, width, height, fps, progress, cancel_event)
                    length = made["duration_ms"] / 1000
                    facts = [frames_of(made["path"], length * share) for share in (0.3, 0.5, 0.85)]
                    wrong = _maker.look_problems(facts[1])
                except InterruptedError:
                    raise
                except Exception as error:  # noqa: BLE001 - the engine's own error, in its words
                    if not _maker._code_failure(error) or corrected:
                        raise
                    log = [line for line in getattr(runner, "last_log", [])[-25:] if line.strip()]
                    wrong = [f"the render failed: {error}"] + log[-12:]
                    made = None
                if not wrong:
                    break
                if corrected:
                    raise MakerError("Claude's HyperFrames page renders wrong even after one correction ("
                                     + "; ".join(wrong[:2])[:400] + "). Nothing was kept.")
                corrected = True
                if made is not None:
                    Path(made["path"]).unlink(missing_ok=True)
                notes.append("The render failed and Claude corrected it once: " + "; ".join(wrong[:2])[:400])
                again = answer_for(fix_text(prompt, {"name": piece.name, "html": piece.html, "css": piece.css,
                                                     "js": piece.js, "props": piece.props,
                                                     "duration_frames": piece.frames, "why": piece.why}, wrong),
                                   0.45, 0.5)
                better, refused = check_answer(again, (), accent=accent, frames=frames)
                if refused:
                    raise MakerError(f"Claude's corrected HyperFrames page broke Cutroom's rules "
                                     f"({'; '.join(refused[:3])}). Nothing was kept.")
                assert better is not None
                better.name = piece.name  # The folder is named by the first name.
                piece = better
                write(piece)
        except BaseException:
            shutil.rmtree(target, ignore_errors=True)
            raise
        record = {"name": piece.name, "engine": ENGINE, "description": description, "said": said,
                  "props": piece.props, "frames": piece.frames, "fps": fps, "width": int(width),
                  "height": int(height), "why": piece.why, "created": time.strftime("%Y-%m-%d %H:%M:%S"),
                  "renders": [_maker._render_record(made, facts)]}
        index["pieces"].append(record)
        save_index(folder, index)
    if progress is not None:
        progress(1.0, "Done")
    return {"engine": ENGINE, "composition": piece.name, "engine_name": engine_name(folder, piece.name),
            "props": dict(piece.props), "path": made["path"], "seconds": round(made["duration_ms"] / 1000, 3),
            "width": int(width), "height": int(height), "fps": fps, "render_seconds": made.get("render_seconds"),
            "why": piece.why, "calls": calls, "frames": [round(item.get("visible", 0.0), 4) for item in facts],
            "notes": notes + list(made.get("notes") or [])}


# ----------------------------------------------------------------------------- the library
def find(description: str, folder=None, *, min_score: float = REUSE_SCORE) -> dict | None:
    """The made page whose description shares the most meaning words with ``description`` (Dice overlap, at least
    ``min_score``), as its index record plus "score"; None when none is close enough."""
    folder = Path(folder) if folder else default_folder()
    wanted = _maker.words_of(description)
    if not wanted:
        return None
    best, best_score = None, 0.0
    for item in load_index(folder)["pieces"]:
        if not (page_dir(folder, item["name"]) / "index.html").is_file():
            continue
        have = _maker.words_of(item.get("description", ""))
        if not have:
            continue
        score = 2 * len(wanted & have) / (len(wanted) + len(have))
        if score > best_score:
            best, best_score = item, score
    if best is None or best_score < min_score:
        return None
    return {**best, "score": round(best_score, 3)}


def reuse(description: str, said: str = "", folder=None) -> dict | None:
    """A made page for a new moment without asking Claude: {"engine_name", "props", "composition", "score"} - the
    same line again keeps its settings; other words go into its "words" setting when they are short (at most 6
    words). None when no page fits."""
    found = find(description, folder)
    if found is None:
        return None
    said = " ".join(str(said or "").split())
    props: dict = {}
    if said and said != found.get("said", ""):
        if len(said.split()) > 6 or "words" not in (found.get("props") or {}):
            return None
        props = {"words": said}
    folder = Path(folder) if folder else default_folder()
    return {"engine_name": engine_name(folder, found["name"]), "composition": found["name"], "props": props,
            "score": found["score"]}


def render_made(name: str, props=None, *, width: int = 1080, height: int = 1920, fps: float = 30, folder=None,
                runner=None, progress=None, cancel_event=None) -> dict:
    """Render a made page again (new words or size) and add it to its renders in made.json. ``props``: settings over
    its defaults (engines.check_props refuses unknown ones). The engine's facts, plus "engine_name"."""
    folder = Path(folder) if folder else default_folder()
    runner = runner or make_runner(folder)
    with _LOCK:
        index = load_index(folder)
        record = next((item for item in index["pieces"] if item["name"] == name), None)
        if record is None or not (page_dir(folder, name) / "index.html").is_file():
            raise MakerError(f"No made HyperFrames animation is called {name}.")
        made = _render(runner, folder, name, props or {}, width, height, fps, progress, cancel_event, 0.0, 0.99)
        record.setdefault("renders", []).append(_maker._render_record(made))
        save_index(folder, index)
    return {**made, "engine_name": engine_name(folder, name)}


def example_piece() -> Piece:
    """The house example as a checked piece (for the request text's tests and the first page of the project)."""
    piece, problems = check_answer(dict(EXAMPLE, duration_frames=75, why="The house example: a checklist."))
    if problems or piece is None or not math.isfinite(piece.frames):
        raise MakerError("The house example breaks the house rules: " + "; ".join(problems))
    return piece


__all__ = ["EXAMPLE", "FORBIDDEN", "HOUSE_RULES", "KIT_GUIDE", "KIT_JS", "MakerError", "Piece", "SCHEMA",
           "check_answer", "code_problems", "default_folder", "engine_name", "ensure_project", "example_piece",
           "find", "fix_text", "load_index", "make", "make_runner", "page_text", "render_made", "request_text",
           "reuse", "save_index"]
