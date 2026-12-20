"""Vidu makes a NEW animation when no ready piece fits a moment of the video (the owner, 17 Nov 2026): Claude writes
one Remotion component in the owner's b1v03 look, Cutroom checks it, type-checks it, renders it once and keeps it
in a library for later edits.

  The project   D:\\projects\\CutroomEngines\\remotion\\vidu-made on this PC (found like every engine project:
                "<engine folder>/remotion/vidu-made", engines.default_folders). It is a copy of b1v03's setup: the same
                Remotion, React and TypeScript, b1v03's src/lib helpers (keyframes with Cutroom's easing, the font gate,
                the text component with Urdu, the shapes) and public/fonts. Each made piece is src/made/<Name>.tsx;
                src/Root.tsx is WRITTEN BY THIS MODULE from the library index (made.json), one <Composition/> per
                piece, so it always stays valid and an old piece is never broken by a new one.
  make()        1. asks the model (complete_json, text only - no media is ever sent, no tools) for ONE component: a
                   name, the whole .tsx file, flat default settings, a length and a reason. The system text teaches
                   the house rules (HOUSE_RULES), the helpers' exports (LIB_GUIDE) and one example file;
                2. checks the answer before anything is written (check_answer): the name, the imports (only react,
                   remotion and ../lib/*), no network, no files, no timers, no GSAP, flat settings with x, y, size,
                   accent, fontFamily and fontFile. A wrong answer gets ONE correction round with what was wrong;
                3. writes the file and Root.tsx, runs TypeScript (tsc --noEmit, through proc_guard, with a time cap);
                   an error in the new file gets ONE correction round with the errors;
                4. renders it once through engines.EngineRunner (ProRes 4444 with alpha, engines' own check) and
                   looks at three frames (frame_facts): the middle one must show something, and the background must
                   stay transparent. A render that fails on the component's own code, or looks empty, gets ONE
                   correction round;
                5. records it in made.json. A failure at any step removes the file and its Root entry and raises a
                   MakerError in plain words.
  find()        A made piece whose description shares enough words with a new description (simple word overlap),
                so a later edit reuses it with render_made() instead of asking Claude again.

The provider is any ai_providers Provider; Vidu uses Claude through the Claude Code CLI (claude_cli.ClaudeCliProvider,
the owner's subscription - it finds Claude Code itself and never uses an API key). Tests use a fake provider, a fake
type check and a fake runner (no Node, no network).
"""

from __future__ import annotations

from dataclasses import dataclass
import json
import math
import os
from pathlib import Path
import re
import subprocess
import threading
import time

import proc_guard

PROJECT = "vidu-made"
INDEX = "made.json"
MADE_DIR = ("src", "made")
ENGINE = "remotion"
ACCENT = "#2f7bf6"
ASK_TIMEOUT_S = 600.0
TSC_TIMEOUT_S = 180.0
RENDER_TIMEOUT_S = 240.0     # The first render on this PC bundles the project first.
MAX_TSX = 60000
MAX_PROPS = 48
MAX_TEXT = 500
MIN_SECONDS, MAX_SECONDS = 0.5, 20.0
VISIBLE_SHARE = 0.002        # At least 0.2 % of the middle frame's pixels must show something.
OPAQUE_SHARE = 0.6           # More than 60 % solid pixels: the background was filled.
NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
REQUIRED_PROPS = {"x": "number", "y": "number", "size": "number", "accent": "color", "fontFamily": "text",
                  "fontFile": "text"}
RESERVED = {"Root", "RemotionRoot", "Composition", "React", "Box", "Txt", "Person", "Play", "FontGate", "Body",
            "Sequence", "AbsoluteFill", "Easing", "Fragment"}
_NAME = re.compile(r"[A-Z][A-Za-z0-9]{2,39}")
_PROP = re.compile(r"[a-z][A-Za-z0-9]{0,39}")
_COLOUR = re.compile(r"#[0-9A-Fa-f]{6}")
_LOCK = threading.Lock()

# What a made piece may import, by module: None = any name.
ALLOWED_IMPORTS = {
    "react": None,
    "remotion": {"AbsoluteFill", "useCurrentFrame", "useVideoConfig", "interpolate", "interpolateColors", "spring",
                 "Easing", "Sequence", "random"},
    "../lib/anim": {"Ease", "Key", "ease", "keys", "kv", "fadeKeys", "fade", "clamp01", "useClock", "local",
                    "seeded"},
    "../lib/fonts": {"SANS", "SERIF", "NASTALIQ", "FontGate", "FontProps", "FontContext", "urduStack"},
    "../lib/shapes": {"Box", "BoxProps", "Person", "Play"},
    "../lib/text": {"isUrdu", "items", "nth", "upper", "numberText", "rolling", "Look", "measure", "useMeasure",
                    "TxtProps", "Txt", "rgba", "mix"},
}
# (pattern, why it is refused) - checked on the file without its comments.
FORBIDDEN = (
    (r"\bfetch\s*\(|XMLHttpRequest|WebSocket|EventSource|navigator\.|sendBeacon", "it uses the network"),
    (r"https?://(?!www\.w3\.org/)", "it names a web address (no network: draw everything in the file)"),
    (r"\brequire\s*\(|\bimport\s*\(", "it loads code at run time"),
    (r"gsap", "it uses GSAP (its licence is not allowed)"),
    (r"\bstaticFile\b|<\s*(Img|img|Video|video|OffthreadVideo|Audio|audio|IFrame|iframe)\b",
     "it loads a file or media (draw shapes and words only)"),
    (r"Math\.random", "it uses Math.random (use seeded() from ../lib/anim so every render is the same)"),
    (r"\bDate\b|performance\.now", "it reads the clock (time comes only from useClock())"),
    (r"\buse(Layout)?Effect\b|setTimeout|setInterval|requestAnimationFrame",
     "it uses effects or timers (every frame must follow from the frame number alone)"),
    (r"\b(delayRender|continueRender|cancelRender)\b", "it holds the render itself (FontGate does that)"),
    (r"\beval\s*\(|new\s+Function\b|dangerouslySetInnerHTML", "it runs or injects code from text"),
    (r"localStorage|sessionStorage|indexedDB|document\.cookie|\bprocess\.|\bwindow\.",
     "it reaches outside the component"),
    (r"\bregisterRoot\b|<\s*Composition\b", "it registers compositions (Cutroom writes Root.tsx)"),
)

LIB_GUIDE = """THE HELPERS (src/lib, copied from the b1v03 pieces; import them as "../lib/<file>"):
../lib/anim
  type Ease = "linear" | "hold" | "Ease Out" | "Ease In" | "ease_in_out" | "Back Out" | "Enter" | "Exit" | "Move"
  type Key = [number, number, Ease]   // [time ms, value, ease]; a key's ease shapes the way to the NEXT key
  kv(t: number, points: Key[]): number          // the value at t ms (before the first key: its value; after the
                                                 // last key: its value)
  fade(t: number, life: number, enter = 250, leave = 200): number   // 0..1: in, hold, out over the last ms
  clamp01(v: number): number
  useClock(): { t: number; D: number; W: number; H: number; frame: number; fps: number }
             // t = now in ms, D = the piece's length in ms, W x H = the frame in px (any size)
  local(t: number, start: number, life: number): number | null   // a layer's own time, null when it is not shown
  seeded(seed: number): () => number   // a seeded random 0..1 (the same every render)
../lib/fonts
  FontGate: React.FC<{ fontFamily: string; fontFile: string; children: React.ReactNode }>
            // wrap the whole piece in it: it waits for the fonts and gives Urdu its Nastaliq font
  SANS = "B1 Sans" (Noto Sans, weight 100-900), SERIF = "B1 Serif" (Instrument Serif italic),
  NASTALIQ = "B1 Nastaliq" (Noto Nastaliq Urdu) - CSS font-family names, quote them: `"${SANS}"`
../lib/shapes
  Box: React.FC<{ x: number; y: number; w: number; h: number;   // x, y = the box's MIDDLE in px
                  radius?: number; fill?: string;                 // fill: a CSS colour or gradient
                  border?: [string, number];                      // [colour, width px]
                  glow?: [number, number, string?];               // a soft shadow: [radius px, strength 0..1, colour]
                  opacity?: number; scale?: number; rotate?: number; blur?: number;
                  extra?: React.CSSProperties; children?: React.ReactNode }>
  Person: React.FC<{ x: number; y: number; side: number; fill: string; opacity?: number; scale?: number }>
          // a head-and-shoulders glyph centred at x, y
  Play: React.FC<{ x: number; y: number; side: number; fill: string; opacity?: number; scale?: number }>
../lib/text
  Txt: React.FC<{ text: string; px: number; x: number; y: number; color: string;   // y = the line's middle
                  align?: "center" | "left" | "right";   // where x is
                  serif?: boolean; weight?: number; opacity?: number; scale?: number; blur?: number;
                  shadow?: [number, number];             // [radius px, strength 0..1] round the words
                  suffix?: string; suffixColor?: string; extra?: React.CSSProperties }>
       // ONE line (no wrapping). Urdu / Arabic script gets Nastaliq and runs right to left by itself.
  useMeasure(): { width(text, px, look?: { serif?: boolean; weight?: number }): number;
                  fit(text, px, room, look?): number }   // fit: the size that keeps the line within room px
  items(text: string): string[]   // "a|b|c" -> ["a", "b", "c"]
  nth(list: string[], index: number): string   // the item, or the last one
  isUrdu(text: string): boolean;  upper(text: string): string   // capitals, Urdu kept as it is
  numberText(value: number, decimals = 0, prefix = "", suffix = "", digits = "western"): string
             // 12,345 with separators; digits "urdu" / "eastern" for Urdu digits
  rolling(from: number, to: number, share: number, decimals = 0): number   // a count: fast first, then settling
  rgba(hex: string, alpha = 1): string;  mix(a: string, b: string, share: number): string
From "remotion" you may also use: AbsoluteFill, useCurrentFrame, useVideoConfig, interpolate, interpolateColors,
spring, Easing, Sequence, random (seeded). From "react": React and its pure hooks (useMemo, useContext)."""

EXAMPLE_TSX = '''// A glass stat card: a small muted label, a number that counts up and an accent bar that fills under it.
import React from "react";
import { fade, kv, useClock } from "../lib/anim";
import { FontGate } from "../lib/fonts";
import { Box } from "../lib/shapes";
import { numberText, rgba, rolling, Txt, upper, useMeasure } from "../lib/text";

export type StatCardExampleProps = {
  label: string;
  from: number;
  to: number;
  prefix: string;
  countMs: number;
  size: number;
  x: number;
  y: number;
  accent: string;
  fontFamily: string;
  fontFile: string;
};

const MUTED = "#9aa3ae";

const Body: React.FC<StatCardExampleProps> = (a) => {
  const { t, D, W, H } = useClock();
  const { fit } = useMeasure();
  const cw = a.size * W;
  const ch = 0.42 * cw;
  const cx = a.x * W;
  const rise = kv(t, [[0, 0.02 * W, "Ease Out"], [320, 0, "hold"]]);
  const cy = a.y * H + rise;
  const top = cy - ch / 2;
  const left = cx - cw / 2;
  const pad = 0.07 * cw;
  const share = Math.max(0, Math.min(1, (t - 250) / Math.max(1, a.countMs)));
  const value = numberText(rolling(a.from, a.to, share), 0, a.prefix);
  const label = upper(a.label);
  return (
    <div style={{ position: "absolute", inset: 0, opacity: fade(t, D, 280, 240) }}>
      <Box x={cx} y={cy} w={cw} h={ch} radius={0.035 * cw} fill={rgba("#0f1013", 0.86)}
        border={[rgba("#ffffff", 0.13), Math.max(1, 0.0018 * W)]} glow={[0.02 * W, 0.35]} />
      <Txt text={label} px={fit(label, 0.05 * cw, cw - 2 * pad, { weight: 500 })} x={left + pad} y={top + 0.11 * cw}
        color={MUTED} weight={500} align="left" extra={{ letterSpacing: "0.04em" }} />
      <Txt text={value} px={fit(value, 0.16 * cw, cw - 2 * pad)} x={left + pad} y={top + 0.24 * cw} color="#ffffff"
        align="left" />
      <Box x={cx} y={top + 0.35 * cw} w={cw - 2 * pad} h={0.014 * cw} radius={cw} fill={rgba("#ffffff", 0.12)} />
      <Box x={left + pad + ((cw - 2 * pad) * share) / 2} y={top + 0.35 * cw} w={Math.max(1, (cw - 2 * pad) * share)}
        h={0.014 * cw} radius={cw} fill={a.accent} />
    </div>
  );
};

export const StatCardExample: React.FC<StatCardExampleProps> = (props) => (
  <FontGate fontFamily={props.fontFamily} fontFile={props.fontFile}>
    <Body {...props} />
  </FontGate>
);
'''

EXAMPLE_PROPS = {"label": "Income", "from": 0, "to": 6000, "prefix": "$", "countMs": 1400, "size": 0.62, "x": 0.5,
                 "y": 0.66, "accent": ACCENT, "fontFamily": "", "fontFile": ""}

HOUSE_RULES = """You are a senior motion designer who writes Remotion code. You make ONE animated overlay piece for
Cutroom Local, an offline video editor: a transparent layer rendered to ProRes 4444 with alpha and laid over a
talking-head video (mostly 9:16 phone video) at the moment the speaker says the given words. It must look like the
work of a top editor of viral talking-head Shorts, in the owner's "b1v03" look (Glass Blue), never like clip-art.

THE FILE (Remotion 4, React 19, TypeScript strict):
- Imports only from "react", "remotion" and the helpers in ../lib (listed below). Nothing else: no other packages,
  no network, no files or media (no staticFile, Img, Video, Audio), no GSAP, no CSS files, no emoji.
- Shape, exactly as the example: `export type <Name>Props = { ... }`, a `Body` component that draws everything, and
  `export const <Name>: React.FC<<Name>Props> = (props) => (<FontGate fontFamily={props.fontFamily}
  fontFile={props.fontFile}><Body {...props} /></FontGate>)`. At the top level only imports, types, constants and
  small pure functions - nothing runs outside the component.
- Every frame follows from the time alone: `const { t, D, W, H } = useClock()` (t and D in ms). No state, no
  effects, no timers, no Math.random (use seeded(n)), no Date. The piece must work at ANY length D and ANY size
  W x H (720x1280, 1080x1920, 1920x1080): every length is a share of W (or H), never a fixed pixel number.
- Settings ("props"): flat values only - words, numbers, "#rrggbb" colours, true / false; a list is ONE text with
  "|" between the items (read it with items()). Always: x, y (the piece's middle as shares of W and H), size (its
  width as a share of W), accent (the colour of the one thing that matters), fontFamily: "" and fontFile: "".
  Every setting in the type has a default in "props", and every default is in the type. Give the words, numbers
  and timings (ms) that an editor would want to change their own settings.

THE LOOK (b1v03, Glass Blue):
- Dark glass cards: fill rgba("#0f1013", 0.86) (or rgba("#15171c", 0.86)), a thin light border
  [rgba("#ffffff", 0.13), Math.max(1, 0.0018 * W)], corners 0.016-0.035 of the card's width, a soft dark glow
  [0.02 * W, 0.35]. Inner wells or tracks: rgba("#ffffff", 0.08-0.14).
- Words: white, bold Noto Sans (Txt weight 700-800) for what matters; small muted labels in capitals (upper(),
  colour #9aa3ae, weight 500, letterSpacing "0.04em"). At most ONE key word in the cream italic serif (Txt serif,
  colour #f3e3bd). Numbers big, with numberText(). Every line goes through fit(text, px, room) so it never leaves
  its card.
- Colour: the accent (default app blue #2f7bf6) for the ONE thing the eye should follow (a bar that fills, a dot,
  a badge, a rising line, a highlight); gold or green only when the description is about money and only as a
  small detail; red only for a warning or a loss. Everything else white, greys and glass.
- Drawn things (coins, bars, charts, icons, devices, arrows) are made from Box shapes and simple inline <svg> paths
  with gradients you write yourself - clean, flat-to-soft, consistent line widths, like a polished app interface.
  Coins look like coins (a rim, an inner ring, a "$" or a mark, a light top edge), bars like real progress bars.
- It must stay readable on bright footage: every word sits on a glass card, or carries shadow={[0.012 * W, 0.6]}.
- Size and place: the speaker's face and beard fill the upper half of a 9:16 talking-head frame and the captions
  sit at the bottom, so the WHOLE piece stays between 0.52 and 0.80 of H (work out its height in px from W and
  choose the default y so that its top edge is at or below 0.52 * H and its bottom edge at most 0.80 * H), inside 6 %-94 % of W, x 0.5, size 0.55-0.75. On a wide frame (W > H) keep it in the lower third. The
  piece is a compact unit (a card, a stack, a chart), not a full-screen scene.
- No empty waiting space: a card is only as big as what is on it at that moment. When a row or a part comes in
  later, the card grows smoothly to take it (animate its height with kv), or the part is there from the start and
  only its value animates.

THE MOTION (quick and purposeful, as a pro editor cuts it):
- In over 250-350 ms (a small rise of 0.02 * W plus a fade, "Ease Out"; small badges may pop with "Back Out"),
  then the main action (a count, a fill, a stack building, a line drawing) in the middle, items staggered by
  80-150 ms, then a still hold of at least 600 ms so it can be read, then out over the last 200-260 ms with
  fade(t, D, ...). Use kv() keys with these easing names. No spinning, no wobble, no bouncing everything, no
  endless loops.

THE WORDS:
- Put the words said (the video's own words) where they belong: their key part (at most about 6 words, copied
  exactly, the same language) as the card's title or label - never the whole sentence as a caption (captions are
  drawn by Cutroom separately).
- Never invent facts, names, brands, prices or numbers the description and the words do not give. A neutral
  illustrative number is fine only when the description asks for one, and then it is a setting.
- Urdu / Arabic script: Txt gives it the Nastaliq font and runs it right to left; for an Urdu row start the layout
  from the right. Never translate the words.

THE ANSWER: name (PascalCase, what the piece shows, e.g. CoinStackGrowth), tsx (the whole file, starting with a
one-line comment of what it shows; keep it focused - about 100-220 lines), props (the flat defaults, using the words said), duration_frames (the length in
frames at the given rate) and why (one sentence)."""

SCHEMA = {
    "type": "object", "additionalProperties": False,
    "required": ["name", "tsx", "props", "duration_frames", "why"],
    "properties": {
        "name": {"type": "string"},
        "tsx": {"type": "string"},
        "props": {"type": "object"},
        "duration_frames": {"type": "integer"},
        "why": {"type": "string"},
    },
}


class MakerError(ValueError):
    """A plain sentence the owner reads."""


@dataclass
class Piece:
    """A checked answer: what is written to src/made/<name>.tsx and Root.tsx."""
    name: str
    tsx: str
    props: dict
    frames: int
    why: str


# ----------------------------------------------------------------------------- the project
def default_folder(data_dir=None, environ=None) -> Path:
    """The vidu-made project: "<engine folder>/remotion/vidu-made" in the engine folders Cutroom searches
    (engines.default_folders); MakerError when there is none."""
    import engines
    for root in engines.default_folders(data_dir, environ):
        folder = Path(root) / "remotion" / PROJECT
        if (folder / "src" / "lib").is_dir():
            return folder
    raise MakerError("The project for new animations (remotion\\vidu-made) was not found in the engine folders. "
                     "Add D:\\projects\\CutroomEngines in engines.json, or set CUTROOM_ENGINES.")


def made_dir(folder) -> Path:
    return Path(folder).joinpath(*MADE_DIR)


def load_index(folder) -> dict:
    """made.json: {"pieces": [{name, description, said, props, frames, fps, why, created, renders: [...]}]}."""
    try:
        data = json.loads((Path(folder) / INDEX).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {"pieces": []}
    pieces = data.get("pieces") if isinstance(data, dict) else None
    return {"pieces": [item for item in pieces or [] if isinstance(item, dict) and isinstance(item.get("name"), str)]}


def save_index(folder, index: dict) -> None:
    path = Path(folder) / INDEX
    part = path.with_name(path.name + ".part")
    part.write_text(json.dumps(index, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")
    os.replace(part, path)


def _ts_value(value) -> str:
    """A default as TypeScript that engines.scan_remotion reads back (no "{" / "}" inside strings, no exponent)."""
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, int):
        return str(value)
    if isinstance(value, float):
        text = repr(value)
        if "e" in text or "E" in text:
            text = f"{value:.10f}".rstrip("0").rstrip(".")
        return text
    return json.dumps(str(value), ensure_ascii=False).replace("{", "\\u007b").replace("}", "\\u007d")


def root_text(entries) -> str:
    """src/Root.tsx for ``entries`` ([{"name", "props", "frames", "fps", "width", "height"}]): one import, one flat
    defaults object and one <Composition/> per piece."""
    lines = ["// Written by Cutroom's animation_maker.py from made.json: the animations Vidu made. Do not edit it by",
             "// hand - it is written again for every new piece. engines.py reads each Composition below without "
             "Node.",
             'import React from "react";', 'import { Composition } from "remotion";']
    lines += [f'import {{ {item["name"]}, {item["name"]}Props }} from "./made/{item["name"]}";' for item in entries]
    for item in entries:
        lines += ["", f'const {_defaults_name(item["name"])}: {item["name"]}Props = {{']
        lines += [f"  {key}: {_ts_value(value)}," for key, value in item["props"].items()]
        lines.append("};")
    lines += ["", "export const RemotionRoot: React.FC = () => {", "  return (", "    <>"]
    for item in entries:
        lines += ["      <Composition", f'        id="{item["name"]}"', f'        component={{{item["name"]}}}',
                  f'        durationInFrames={{{int(item["frames"])}}}', f'        fps={{{_ts_value(_root_rate(item["fps"]))}}}',
                  f'        width={{{int(item["width"])}}}', f'        height={{{int(item["height"])}}}',
                  f'        defaultProps={{{_defaults_name(item["name"])}}}', "      />"]
    lines += ["    </>", "  );", "};", ""]
    return "\n".join(lines)


def rate_value(fps) -> float:
    """30, 29.97 or "30000/1001" -> frames a second. A phone's sequence rate is an exact ratio text, and float()
    of it failed: on 1 Dec 2026 his 59.94 fps video got no new animation. MakerError for anything else."""
    top, _, bottom = str(fps).partition("/")
    try:
        return float(top) / float(bottom or 1)
    except (ValueError, ZeroDivisionError):
        raise MakerError("The frame rate must be a number or a ratio such as 30000/1001.") from None


def _root_rate(fps):
    """Root.tsx takes a number: a whole rate as it is, a ratio as its value (59.94...)."""
    value = rate_value(fps)
    return int(value) if value == int(value) else value


def _defaults_name(name: str) -> str:
    return name[0].lower() + name[1:] + "Defaults"


def _root_entry(item: dict) -> dict:
    return {"name": item["name"], "props": item.get("props") or {}, "frames": int(item.get("frames") or 75),
            "fps": _root_rate(item.get("fps") or 30), "width": int(item.get("width") or 1080),
            "height": int(item.get("height") or 1920)}


def write_root(folder, entries) -> None:
    """Root.tsx with ``entries`` whose files exist (a piece whose file is gone is left out, so Root stays valid)."""
    present = [item for item in entries if (made_dir(folder) / f"{item['name']}.tsx").is_file()]
    (Path(folder) / "src" / "Root.tsx").write_text(root_text(present), encoding="utf-8")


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
    lines += ["", LIB_GUIDE, "", "AN EXAMPLE FILE in this house style (its defaults: "
              + json.dumps(EXAMPLE_PROPS) + "):", EXAMPLE_TSX,
              "Make a NEW piece for THE MOMENT above - richer than the example where the moment needs it (drawn "
              "objects, a chart, a stack, several staged parts), always in this look and this file shape."]
    return "\n".join(lines)


def fix_text(request: str, answer, problems) -> str:
    """The one correction round of a stage: the request, the answer that failed and what was wrong."""
    shown = answer if isinstance(answer, dict) else {"answer": str(answer)}
    tsx = str(shown.get("tsx") or "")[:MAX_TSX]
    rest = {key: value for key, value in shown.items() if key != "tsx"}
    listed = "\n".join(f"- {problem}" for problem in list(problems)[:25])
    return (f"{request}\n\nYOUR EARLIER ANSWER:\n{json.dumps(rest, ensure_ascii=False)[:4000]}\nIts file:\n{tsx}\n\n"
            f"WHAT WAS WRONG:\n{listed}\n\nWrite the whole answer again (the whole file), with these put right and "
            "everything else kept as good as it was.")


# ----------------------------------------------------------------------------- checking an answer
def _code_only(text: str) -> str:
    """The file without its comments (string contents are kept)."""
    text = re.sub(r"/\*.*?\*/", " ", text, flags=re.S)
    return re.sub(r"(?m)(^|[^:\"'\\])//.*$", r"\1", text)


_IMPORT = re.compile(r"""\bimport\s+(?:type\s+)?(.*?)\s*\bfrom\s*["']([^"']+)["']""", re.S)
_BARE_IMPORT = re.compile(r"""\bimport\s*["']([^"']+)["']""")
_REEXPORT = re.compile(r"""\bexport\s+[^;]*?\bfrom\s*["']([^"']+)["']""", re.S)


def import_problems(tsx: str) -> list[str]:
    """Imports outside ALLOWED_IMPORTS, in words."""
    code = _code_only(tsx)
    problems = []
    for module in _BARE_IMPORT.findall(code) + _REEXPORT.findall(code):
        problems.append(f"it imports or re-exports \"{module}\" directly; only named imports from react, remotion "
                        "and ../lib are allowed")
    for names, module in _IMPORT.findall(code):
        if module not in ALLOWED_IMPORTS:
            problems.append(f"it imports from \"{module}\"; only react, remotion and ../lib/anim, ../lib/fonts, "
                            "../lib/shapes, ../lib/text are allowed")
            continue
        allowed = ALLOWED_IMPORTS[module]
        if allowed is None:
            continue
        inner = re.search(r"\{(.*?)\}", names, re.S)
        if not inner or re.sub(r"\{.*?\}", "", names, flags=re.S).strip(" ,"):
            problems.append(f"import only named helpers from \"{module}\" (import {{ a, b }} from \"{module}\")")
            continue
        for item in inner.group(1).split(","):
            item = re.sub(r"^\s*type\s+", "", item).strip()
            name = item.split(" as ")[0].strip()
            if name and name not in allowed:
                problems.append(f"\"{module}\" has no export {name} that a piece may use")
    return problems


def code_problems(tsx: str, name: str) -> list[str]:
    """What in the file breaks the house rules, in words ([]: none)."""
    if not tsx.strip():
        return ["the file is empty"]
    if len(tsx) > MAX_TSX:
        return [f"the file is too long (at most {MAX_TSX} characters)"]
    code = _code_only(tsx)
    problems = import_problems(tsx)
    for pattern, why in FORBIDDEN:
        if re.search(pattern, code, flags=re.I if pattern == "gsap" else 0):
            problems.append(f"refused: {why}")
    if name and not re.search(rf"\bexport\s+(const|function)\s+{re.escape(name)}\b", code):
        problems.append(f"the file must export the component as `export const {name}`")
    if name and not re.search(rf"\bexport\s+(type|interface)\s+{re.escape(name)}Props\b", code):
        problems.append(f"the file must export its settings type as `export type {name}Props`")
    if "FontGate" not in code:
        problems.append("the piece must be wrapped in FontGate from ../lib/fonts (it waits for the fonts)")
    return problems


def prop_problems(props, required=None) -> list[str]:
    """What in the default settings is not flat or misses a required setting (``required``: name -> kind, default
    REQUIRED_PROPS), in words."""
    required = REQUIRED_PROPS if required is None else required
    if not isinstance(props, dict):
        return ["props must be one object of flat settings"]
    problems = []
    if len(props) > MAX_PROPS:
        problems.append(f"too many settings (at most {MAX_PROPS})")
    for key, value in props.items():
        if not _PROP.fullmatch(str(key)):
            problems.append(f"the setting name {key!r} must be camelCase letters and digits")
        elif isinstance(value, bool):
            continue
        elif isinstance(value, (int, float)):
            if not math.isfinite(value):
                problems.append(f"{key} must be a finite number")
        elif isinstance(value, str):
            if len(value) > MAX_TEXT:
                problems.append(f"{key} is too long (at most {MAX_TEXT} letters)")
            if any(ord(letter) < 32 and letter != "\n" for letter in value):
                problems.append(f"{key} has a control character")
        else:
            problems.append(f"{key} must be words, a number, a \"#rrggbb\" colour or true / false - a list is one "
                            "text with \"|\" between the items")
    for key, kind in required.items():
        if key not in props:
            problems.append(f"the setting {key} is missing (always: {', '.join(required)})")
        elif kind == "number" and (isinstance(props[key], bool) or not isinstance(props[key], (int, float))):
            problems.append(f"{key} must be a number")
        elif kind == "color" and not (isinstance(props[key], str) and _COLOUR.fullmatch(props[key])):
            problems.append(f"{key} must be a \"#rrggbb\" colour")
        elif kind == "text" and not isinstance(props[key], str):
            problems.append(f"{key} must be words (\"\" by default)")
    return problems


def _rename(tsx: str, old: str, new: str) -> str:
    return re.sub(rf"\b{re.escape(old)}(Props)?\b", lambda found: new + (found.group(1) or ""), tsx)


def check_answer(answer, taken=(), *, accent: str = ACCENT, frames: int = 75) -> tuple[Piece | None, list[str]]:
    """(the piece, []) for a good answer, else (None, what is wrong). A name already taken gets a number added
    (Name2, Name3 ...) throughout the file; the accent default is the one asked for; the length stays within half and
    one and a half times the asked length."""
    if not isinstance(answer, dict):
        return None, ["the answer must be one JSON object"]
    name = str(answer.get("name") or "").strip()
    tsx = str(answer.get("tsx") or "")
    problems = []
    if not _NAME.fullmatch(name):
        problems.append(f"the name {name!r} must be PascalCase letters and digits, 3 to 40 long, starting with a "
                        "capital (e.g. CoinStackGrowth)")
    elif name in RESERVED:
        problems.append(f"the name {name} is taken by Remotion or the helpers; choose another")
    problems += code_problems(tsx, name if _NAME.fullmatch(name) else "")
    props = answer.get("props")
    problems += prop_problems(props)
    if problems:
        return None, problems
    taken_lower = {item.lower() for item in taken}
    if name.lower() in taken_lower:
        number = 2
        while f"{name}{number}".lower() in taken_lower:
            number += 1
        tsx, name = _rename(tsx, name, f"{name}{number}"), f"{name}{number}"
    props = dict(props)
    props["accent"] = accent
    asked = max(1, int(frames))
    try:
        length = int(answer.get("duration_frames") or asked)
    except (TypeError, ValueError):
        length = asked
    length = min(max(length, max(1, round(asked * 0.5))), round(asked * 1.5))
    return Piece(name, tsx if tsx.endswith("\n") else tsx + "\n", props, length,
                 " ".join(str(answer.get("why") or "").split())[:300]), []


# ----------------------------------------------------------------------------- TypeScript and the frames
def run_tsc(folder, node: str | None = None) -> list[str]:
    """TypeScript's errors for the project ([]: none), each "src/made/X.tsx(3,5): error TS2322: ..." with its
    following detail lines joined. MakerError when TypeScript cannot run."""
    import engines
    folder = Path(folder)
    node = node or engines.find_node()
    tsc = folder / "node_modules" / "typescript" / "bin" / "tsc"
    if not node:
        raise MakerError(engines.NO_NODE)
    if not tsc.is_file():
        raise MakerError(f"TypeScript is not installed in {folder}. Run npm ci in that folder once.")
    try:
        done = proc_guard.run([node, str(tsc), "--noEmit", "--pretty", "false", "-p", str(folder)], cwd=str(folder),
                              capture_output=True, timeout=TSC_TIMEOUT_S, creationflags=NO_WINDOW)
    except subprocess.TimeoutExpired as error:
        raise MakerError(f"The TypeScript check took longer than {TSC_TIMEOUT_S:g} seconds and was stopped.") \
            from error
    if done.returncode == 0:
        return []
    errors: list[str] = []
    text = (done.stdout or b"").decode("utf-8", "replace") + (done.stderr or b"").decode("utf-8", "replace")
    for line in text.splitlines():
        if re.search(r"\berror TS\d+", line) or not errors:
            errors.append(line.strip())
        elif line.strip():
            errors[-1] += " " + line.strip()
    return [line for line in errors if line] or [f"TypeScript stopped (exit code {done.returncode})"]


def own_errors(errors, name: str) -> list[str]:
    """The errors in the new piece's file or in Root.tsx (errors in older files are not the new piece's fault)."""
    wanted = (f"src/made/{name}.tsx", "src/Root.tsx")
    found = []
    for line in errors:
        path = line.replace("\\", "/")
        if path.startswith(wanted) or not re.match(r"[\w./-]+\.\w+\(\d+,\d+\)", path):
            found.append(line)
    return found


def frame_facts(path, at_seconds: float) -> dict:
    """{"visible": share of pixels that show something, "opaque": share that are solid} of one frame of a render,
    read with FFmpeg at a small size."""
    from media_engine import discover_tools
    ffmpeg, _ffprobe = discover_tools()
    done = proc_guard.run([ffmpeg, "-v", "error", "-ss", f"{max(0.0, at_seconds):.3f}", "-i", str(path),
                           "-frames:v", "1", "-vf", "scale=180:-2", "-f", "rawvideo", "-pix_fmt", "rgba", "pipe:1"],
                          capture_output=True, timeout=120, creationflags=NO_WINDOW)
    alpha = (done.stdout or b"")[3::4]
    if not alpha:
        return {"visible": 0.0, "opaque": 0.0}
    total = len(alpha)
    return {"visible": sum(1 for value in alpha if value > 24) / total,
            "opaque": sum(1 for value in alpha if value > 240) / total}


def look_problems(facts: dict) -> list[str]:
    """What the middle frame's facts say is wrong ([]: it shows something on a transparent background)."""
    if facts.get("visible", 0.0) < VISIBLE_SHARE:
        return ["the rendered middle frame is empty: nothing is drawn halfway through the piece (check the "
                "opacity keys, the positions inside the frame and that the shapes have a size)"]
    if facts.get("opaque", 0.0) > OPAQUE_SHARE:
        return [f"the background is not transparent: {facts['opaque']:.0%} of the middle frame is solid; draw only "
                "the piece, never a full-frame fill"]
    return []


# ----------------------------------------------------------------------------- make
def _check_inputs(description, said, width, height, fps, seconds, accent) -> None:
    if not str(description or "").strip():
        raise MakerError("Say what the animation should show.")
    if len(str(description)) > 600 or len(str(said or "")) > 600:
        raise MakerError("The description and the words are at most 600 letters each.")
    if not (16 <= int(width) <= 7680 and 16 <= int(height) <= 7680):
        raise MakerError("The size must be between 16 and 7680 pixels.")
    if not 1 <= rate_value(fps) <= 240:
        raise MakerError("The frame rate must be between 1 and 240.")
    if not MIN_SECONDS <= float(seconds) <= MAX_SECONDS:
        raise MakerError(f"An animation lasts {MIN_SECONDS:g} to {MAX_SECONDS:g} seconds.")
    if not _COLOUR.fullmatch(str(accent or "")):
        raise MakerError("The accent is a colour such as #2f7bf6.")


def _ask(provider, system: str, prompt: str, *, progress, cancel_event, start: float, end: float, schema=None):
    """One answer from the model (``schema``: SCHEMA); progress moves from ``start`` towards ``end`` while it
    writes."""
    schema = SCHEMA if schema is None else schema
    began = time.monotonic()

    def report(_stage=None, _done=0, _total=0, elapsed_ms=0, *_rest):
        if progress is not None:
            seconds = elapsed_ms / 1000 if elapsed_ms else time.monotonic() - began
            share = 1 - math.exp(-seconds / 90)
            progress(start + (end - start) * share, f"Claude is writing the animation ({seconds:.0f} s)")

    if cancel_event is not None and cancel_event.is_set():
        raise InterruptedError("Stopped.")
    if progress is not None:
        progress(start, "Asking Claude for the animation")
    if getattr(provider, "reports_progress", False):
        return provider.complete_json(system, prompt, schema, name="animation", timeout=ASK_TIMEOUT_S,
                                      progress=report, cancel_event=cancel_event)
    return provider.complete_json(system, prompt, schema, name="animation", timeout=ASK_TIMEOUT_S)


def _render(runner, folder: Path, name: str, props, width, height, fps, progress, cancel_event,
            start: float = 0.5, end: float = 0.97) -> dict:
    found, request = runner.request(ENGINE, f"{folder.name}/{name}", props or {}, int(width), int(height), fps)

    def report(fraction, text):
        if progress is not None:
            progress(start + (end - start) * max(0.0, min(1.0, float(fraction))), f"Rendering: {text}")
    return runner.render(request, found, progress=report, cancel_event=cancel_event)


def make_runner(folder, *, node: str | None = None):
    """An engines.EngineRunner that finds ``folder``'s project and keeps renders in its renders/ folder."""
    import engines
    folder = Path(folder)
    return engines.EngineRunner([folder.parent.parent], node=node or engines.find_node(),
                                output_dir=folder / "renders", timeout_s=RENDER_TIMEOUT_S)


def _code_failure(error: Exception) -> bool:
    """True when a render error looks like the component's own fault (worth one correction), not the PC's."""
    text = str(error)
    import engines
    if isinstance(error, engines.Cancelled) or "longer than" in text or "was not found" in text:
        return False
    return True


def make(description: str, said: str = "", *, provider, width: int = 1080, height: int = 1920, fps: float = 30,
         seconds: float = 2.5, accent: str = ACCENT, folder=None, progress=None, cancel_event=None, runner=None,
         tsc=None, frames_of=None) -> dict:
    """Make, check, render and keep a NEW animation (see the module's text). ``progress(fraction, words)``,
    ``cancel_event`` (InterruptedError / engines.Cancelled when set). Tests give ``runner`` (an engines runner),
    ``tsc(folder) -> [errors]`` and ``frames_of(path, at_seconds) -> {"visible", "opaque"}``.

    Returns {"composition": the piece's name, "engine_name": "vidu-made/<name>" (for engine.render_layer),
    "props", "path" (the rendered .mov), "seconds", "width", "height", "fps", "render_seconds", "why", "calls"
    (model requests), "notes"}. MakerError in plain words when it could not be made; nothing is left behind then."""
    _check_inputs(description, said, width, height, fps, seconds, accent)
    folder = Path(folder) if folder else default_folder()
    if not (folder / "src" / "lib").is_dir():
        raise MakerError(f"{folder} is not the project for new animations (it has no src\\lib).")
    tsc = tsc or run_tsc
    frames_of = frames_of or frame_facts
    runner = runner or make_runner(folder)
    frames = max(1, round(float(seconds) * rate_value(fps)))
    description, said = " ".join(str(description).split()), " ".join(str(said or "").split())
    notes: list[str] = []
    calls = 0
    with _LOCK:
        index = load_index(folder)
        made_dir(folder).mkdir(parents=True, exist_ok=True)
        taken = {item["name"] for item in index["pieces"]} | {path.stem for path in made_dir(folder).glob("*.tsx")}
        prompt = request_text(description, said, width=int(width), height=int(height), fps=rate_value(fps),
                              frames=frames, accent=accent, taken=taken)
        ask = {"progress": progress, "cancel_event": cancel_event}

        def answer_for(text, start, end):
            nonlocal calls
            calls += 1
            return _ask(provider, HOUSE_RULES, text, start=start, end=end, **ask)

        answer = answer_for(prompt, 0.02, 0.3)
        piece, problems = check_answer(answer, taken, accent=accent, frames=frames)
        if problems:  # One correction round for the form.
            notes.append("Claude's first answer broke the house rules and was corrected once: " + "; ".join(problems[:3]))
            answer = answer_for(fix_text(prompt, answer, problems), 0.3, 0.4)
            piece, problems = check_answer(answer, taken, accent=accent, frames=frames)
            if problems:
                raise MakerError("Claude's animation broke Cutroom's rules even after one correction ("
                                 + "; ".join(problems[:3]) + "). Nothing was kept.")
        assert piece is not None
        entries = [_root_entry(item) for item in index["pieces"]]
        fixed = set()
        path = made_dir(folder) / f"{piece.name}.tsx"

        def entry_of(item: Piece) -> dict:
            return {"name": item.name, "props": item.props, "frames": item.frames, "fps": fps, "width": int(width),
                    "height": int(height)}

        def retry(stage: str, problems_now, start, end) -> Piece:
            """One correction round for ``stage``; the new answer must keep its name."""
            fixed.add(stage)
            notes.append(f"The {stage} failed and Claude corrected it once: " + "; ".join(problems_now[:2])[:400])
            again = answer_for(fix_text(prompt, {"name": piece.name, "tsx": piece.tsx, "props": piece.props,
                                                 "duration_frames": piece.frames, "why": piece.why}, problems_now),
                               start, end)
            better, wrong = check_answer(again, (), accent=accent, frames=frames)
            if wrong:
                raise MakerError(f"Claude's corrected animation broke Cutroom's rules ({'; '.join(wrong[:3])}). "
                                 "Nothing was kept.")
            assert better is not None
            if better.name != piece.name:  # A renamed component keeps the first name (the file is named by it).
                better.tsx, better.name = _rename(better.tsx, better.name, piece.name), piece.name
            return better

        def write(item: Piece) -> None:
            path.write_text(item.tsx, encoding="utf-8")
            write_root(folder, entries + [entry_of(item)])

        def type_check(item: Piece) -> list[str]:
            if progress is not None:
                progress(0.42, "Checking the code (TypeScript)")
            errors = own_errors(tsc(folder), item.name)
            return errors

        try:
            write(piece)
            errors = type_check(piece)
            if errors:
                piece = retry("TypeScript check", errors, 0.43, 0.5)
                write(piece)
                errors = type_check(piece)
                if errors:
                    raise MakerError("Claude's animation still has code errors after one correction ("
                                     + "; ".join(errors[:2])[:400] + "). Nothing was kept.")
            while True:
                if cancel_event is not None and cancel_event.is_set():
                    raise InterruptedError("Stopped.")
                try:
                    made = _render(runner, folder, piece.name, {}, width, height, fps, progress, cancel_event)
                    length = made["duration_ms"] / 1000
                    facts = [frames_of(made["path"], length * share) for share in (0.3, 0.5, 0.85)]
                    wrong = look_problems(facts[1])
                except InterruptedError:
                    raise
                except Exception as error:  # noqa: BLE001 - the engine's own error, in its words
                    if not _code_failure(error) or "render" in fixed:
                        raise
                    log = [line for line in getattr(runner, "last_log", [])[-25:] if line.strip()]
                    wrong = [f"the render failed: {error}"] + log[-12:]
                    made = None
                if not wrong:
                    break
                if "render" in fixed:
                    raise MakerError("Claude's animation renders wrong even after one correction ("
                                     + "; ".join(wrong[:2])[:400] + "). Nothing was kept.")
                if made is not None:
                    Path(made["path"]).unlink(missing_ok=True)
                piece = retry("render", wrong, 0.45, 0.5)
                write(piece)
                errors = type_check(piece)
                if errors:
                    raise MakerError("Claude's corrected animation has code errors ("
                                     + "; ".join(errors[:2])[:400] + "). Nothing was kept.")
        except BaseException:
            path.unlink(missing_ok=True)
            write_root(folder, entries)
            raise
        record = {"name": piece.name, "description": description, "said": said, "props": piece.props,
                  "frames": piece.frames, "fps": fps, "width": int(width), "height": int(height), "why": piece.why,
                  "created": time.strftime("%Y-%m-%d %H:%M:%S"),
                  "renders": [_render_record(made, facts)]}
        index["pieces"].append(record)
        save_index(folder, index)
    if progress is not None:
        progress(1.0, "Done")
    return {"composition": piece.name, "engine_name": f"{folder.name}/{piece.name}", "props": dict(piece.props),
            "path": made["path"], "seconds": round(made["duration_ms"] / 1000, 3), "width": int(width),
            "height": int(height), "fps": fps, "render_seconds": made.get("render_seconds"), "why": piece.why,
            "calls": calls, "frames": [round(item.get("visible", 0.0), 4) for item in facts],
            "notes": notes + list(made.get("notes") or [])}


def _render_record(made: dict, facts=()) -> dict:
    return {"path": made["path"], "width": made.get("width"), "height": made.get("height"), "fps": made.get("fps"),
            "seconds": round(made["duration_ms"] / 1000, 3), "render_seconds": made.get("render_seconds"),
            "props": made.get("props") or {}, "visible": [round(item.get("visible", 0.0), 4) for item in facts],
            "at": time.strftime("%Y-%m-%d %H:%M:%S")}


# ----------------------------------------------------------------------------- the library
_STOP = {"the", "and", "for", "with", "that", "this", "from", "into", "onto", "over", "under", "when", "while", "its",
         "are", "was", "were", "has", "have", "your", "you", "our", "their", "then", "than", "but", "not", "who",
         "what", "how", "can", "make", "made", "show", "shows", "showing", "piece", "animation", "card"}


def words_of(text: str) -> set[str]:
    """The meaning words of a description (lower case, no small words, a plural's s dropped)."""
    found = set()
    for word in re.findall(r"[^\W_]+", str(text or "").lower()):
        if len(word) < 3 or word in _STOP:
            continue
        found.add(word[:-1] if len(word) > 4 and word.endswith("s") and not word.endswith("ss") else word)
    return found


def find(description: str, folder=None, *, min_score: float = 0.5) -> dict | None:
    """The made piece whose description shares the most words with ``description`` (Dice overlap of the meaning
    words, at least ``min_score``), as its index record plus "score"; None when none is close enough."""
    folder = Path(folder) if folder else default_folder()
    wanted = words_of(description)
    if not wanted:
        return None
    best, best_score = None, 0.0
    for item in load_index(folder)["pieces"]:
        if not (made_dir(folder) / f"{item['name']}.tsx").is_file():
            continue
        have = words_of(item.get("description", ""))
        if not have:
            continue
        score = 2 * len(wanted & have) / (len(wanted) + len(have))
        if score > best_score:
            best, best_score = item, score
    if best is None or best_score < min_score:
        return None
    return {**best, "score": round(best_score, 3)}


def render_made(name: str, props=None, *, width: int = 1080, height: int = 1920, fps: float = 30, folder=None,
                runner=None, progress=None, cancel_event=None) -> dict:
    """Render a made piece again (new words or size, e.g. after find()) and add it to its renders in made.json.
    ``props``: settings over its defaults (engines.check_props refuses unknown ones). The engine's facts as a dict
    (engines.BaseRunner.render), plus "engine_name"."""
    folder = Path(folder) if folder else default_folder()
    runner = runner or make_runner(folder)
    with _LOCK:
        index = load_index(folder)
        record = next((item for item in index["pieces"] if item["name"] == name), None)
        if record is None or not (made_dir(folder) / f"{name}.tsx").is_file():
            raise MakerError(f"No made animation is called {name}.")
        made = _render(runner, folder, name, props or {}, width, height, fps, progress, cancel_event, 0.0, 0.99)
        record.setdefault("renders", []).append(_render_record(made))
        save_index(folder, index)
    return {**made, "engine_name": f"{folder.name}/{name}"}


__all__ = ["ALLOWED_IMPORTS", "EXAMPLE_TSX", "HOUSE_RULES", "LIB_GUIDE", "MakerError", "Piece", "SCHEMA",
           "check_answer", "code_problems", "default_folder", "find", "fix_text", "frame_facts", "import_problems",
           "load_index", "look_problems", "make", "make_runner", "own_errors", "prop_problems", "render_made",
           "request_text", "root_text", "run_tsc", "words_of", "write_root"]
