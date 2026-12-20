"""The story maker (decision 84): Claude writes the whole animation of one edited video as one HTML page, in ONE
style of the owner's Style Library, and Cutroom checks, looks, renders and places it.

The owner (21 Nov 2026): "use his things as they are". So the request to Claude IS the style's own saved prompt
(style_library.prompt_text, the voiceover / build-directly variant, read from his folder at run time - never copied
into Cutroom), with its "MY CONTENT" and "VOICEOVER TIMING" parts filled from the edited video, and a short
CUTROOM NOTE at the end (the size, the duration, Urdu, his face, Islamic rules, footage, "the whole file only").
The page contract is the library's own (window.seek, DURATION, scoreSound, SFX, footage()); Cutroom adds
window.SPANS itself (where the page is rendered): the whole video for a style drawn over his footage, else the beats.

make_story(card, words, *, duration, ...) -> Story
    1. the request (request_text), Claude writes the page (ask_text: the whole HTML as plain text);
    2. the checks: story_render.check_page + our own (page_problems); problems go back to Claude ONCE;
    3. the look: stills of every span (start, middle, end) on one contact sheet; Claude looks with its Read tool and
       answers OK or the whole fixed page (LOOK_ROUNDS rounds);
    4. the render (story_render.render): clips with their times, the score.
Story.args() -> the arguments of story.apply (Editor.apply_story, place()), which puts it on the timeline in one undo.

Wave 2 (docs/research/nafay3d-study.md): ``storyboard=True`` uses his storyboard-first prompt - Claude gives the
storyboard first (plain lines; Cutroom reads the beats and shows them), then the build goes on WITHOUT waiting (the
owner's rule: AI edits apply directly). ``images=[screenshots]`` clones a look: his CLONE prompt of the closest style
(its engine) with the screenshots attached; Claude writes the new style's card and storyboard, then the page, and
its reusable prompt for the new style is kept beside the story (new-style-prompt.txt).
"""

from __future__ import annotations

from dataclasses import dataclass, field
import json
from pathlib import Path
import re

VARIANT = "voiceover"   # His voiceover / build-directly prompt (style_library.prompt_text, PROMPT_VARIANTS).
STORYBOARD_VARIANT = "voiceover-storyboard"   # His voiceover / storyboard-first prompt (make_story storyboard=True)
CLONE_VARIANT = "clone"                       # His clone-from-a-screenshot prompt (make_story images=...)
MAX_CLONE_IMAGES = 4                          # Screenshots sent with a clone request (the owner picks 1 to 4)
MAX_STORY_BEATS = 12                          # Beats read from a storyboard (as edit_design.MAX_BEATS)
ASK_TIMEOUT_S = 1800.0                 # A whole page (often 60 kB) from Opus.
LOOK_ROUNDS = 1                        # Fix rounds after the stills (the owner: one).
MAX_STILLS = 24
MIN_SPAN_S = 0.6                       # A span shorter than this is not rendered.
MIN_HTML = 400
FACE_SLACK = 5                         # Face places this near (in % of the frame) are joined into one time range.
# Library styles that ARE captions: Cutroom's own captions are not made for a video in one of them.
CAPTION_STYLES = ("punch-captions", "karaoke-subs")
TRACK_NAME = "Story"
SOUND_TRACK_NAME = "Story sound"
SCORE_DB = -16.0                       # The score under his voice, like the bed (and ducked under it).
DUCK_RATIO = 6.0
STORY_FADE_MS = 200                    # Each story clip dissolves in and out over this (a soft edge, not a cut).
SYSTEM = ("You are a senior motion designer who writes animated videos as one HTML page. Follow the request "
          "exactly. Your answer is the whole HTML file and nothing else.")
_NETWORK = re.compile(r"\bfetch\s*\(|XMLHttpRequest|WebSocket\s*\(|navigator\.sendBeacon|EventSource\s*\(")
_SERVED = ("fonts.googleapis.com", "fonts.gstatic.com", "cdnjs.cloudflare.com")  # The renderer serves these locally.
_URL = re.compile(r"""(?:src|href)\s*=\s*["'](https?://[^"']+)["']|import\s*\(\s*["'](https?://[^"']+)["']""")


class StoryError(RuntimeError):
    """The story could not be made; the message says why in plain words."""


@dataclass
class Beat:
    start: float          # Seconds on the edited timeline
    end: float
    words: str = ""
    what: str = ""

    def to_dict(self) -> dict:
        return {"start": round(self.start, 2), "end": round(self.end, 2), "words": self.words, "what": self.what}


@dataclass
class Story:
    style_id: str
    style_name: str
    clips: list = field(default_factory=list)   # [{"start_ms", "end_ms", "path", "has_alpha", "words"}]
    score: str = ""
    score_ms: int = 0
    beats: list = field(default_factory=list)   # [Beat] as rendered
    full: bool = False                           # Drawn over the whole video (a footage style)
    captions_off: bool = False                   # The style is itself a caption style
    rounds: int = 0                              # Pages Claude wrote after the first (fixes)
    tokens: dict = field(default_factory=dict)
    notes: list = field(default_factory=list)
    page: str = ""                               # The final page's file
    storyboard: list = field(default_factory=list)   # Claude's storyboard, one plain line per beat (when asked)
    style_prompt: str = ""                       # A cloned style's reusable prompt (its file), when Claude wrote one

    def args(self, *, islamic: bool = False) -> dict:
        """story.apply's arguments. Full-screen beats that cover the speaker go over Cutroom's captions (the beat
        shows the words itself; IMG_7232, 21 Nov 2026: white captions lay over the pale Isotype pictograms); a style
        drawn over his footage or a transparent beat keeps the captions on top."""
        over = not self.full and bool(self.clips) and not any(item.get("has_alpha") for item in self.clips)
        return {"style": self.style_name, "clips": [dict(item) for item in self.clips], "score": self.score,
                "score_ms": int(self.score_ms), "islamic": bool(islamic), "over_captions": over}

    def used(self) -> dict:
        """For "What Vidu used"."""
        return {"style": self.style_name, "style_id": self.style_id, "full": self.full,
                "beats": [beat.to_dict() for beat in self.beats], "fix_rounds": self.rounds,
                "tokens": dict(self.tokens), "captions_off": self.captions_off, "notes": list(self.notes),
                "page": self.page, "storyboard": list(self.storyboard), "style_prompt": self.style_prompt}


# ----------------------------------------------------------------------------- the request
def card_value(card, name: str, default=None):
    """A style card's field (a StyleCard or a dict)."""
    if isinstance(card, dict):
        return card.get(name, default)
    return getattr(card, name, default)


def draws_on_footage(card) -> bool:
    """A style drawn over his footage (Edit Overlay, Podcast Clip, Breaking Desk ...): rendered over the whole video."""
    return bool(card_value(card, "footage", False))


def is_caption_style(card) -> bool:
    return str(card_value(card, "id", "")) in CAPTION_STYLES


def page_size(card) -> tuple[int, int]:
    width, height = int(card_value(card, "width", 0) or 0), int(card_value(card, "height", 0) or 0)
    return (width, height) if width > 0 and height > 0 else (720, 1280)


def timing_text(words) -> str:
    """The edited video's words with their times, one per line: "start end word" in seconds."""
    return "\n".join(f"{float(start):.2f} {float(end):.2f} {str(text).strip()}" for start, end, text in words
                     if str(text).strip())


def _clock(seconds: float) -> str:
    return f"{seconds:.2f}"


def content_text(card, words, *, duration: float, beats=(), brief: str = "", language: str = "en",
                 kind: str = "", idea: str = "") -> str:
    """The "MY CONTENT" part: what the video is, what he asked for and where the animation goes. ``idea``: the
    edit's design - its title and what the editor saw and planned (proof run 7, 4 Dec 2026: without it a classroom
    with no talk was told only "a family moment video" and became a page about "Picking The Best Frame")."""
    said = " ".join(str(text).strip() for _start, _end, text in words if str(text).strip())
    kind = str(kind or "talking-head").replace("_", " ")
    lines = [f"My own recorded {kind} video, already edited: {duration:.2f} seconds long, in "
             f"{'Urdu' if language == 'ur' else 'English' if language == 'en' else language}. "
             + ("Every word below is really said in it." if said else "Nobody speaks in it.")]
    if idea.strip():
        lines.append(f"What the video shows and the editor's plan for it (build the story around THIS): "
                     f"{' '.join(idea.split())}")
    if brief.strip():
        lines.append(f"What I want (my words): \"{brief.strip()}\"")
    if draws_on_footage(card):
        lines.append(f"Draw this style over my footage for the WHOLE video, from 0 to {duration:.2f} s.")
    else:
        lines.append("The animation takes the screen ONLY in these beats; between them my plain video is shown. "
                     "Build one scene for each beat, from its start to its end, timed to the words in it:")
    lines += [f"- {_clock(beat.start)}-{_clock(beat.end)} s: \"{beat.words}\"" + (f" - show: {beat.what}"
                                                                                 if beat.what else "")
              for beat in beats]
    if said:
        lines.append(f"What I say (the whole transcript): {said}")
    return "\n".join(lines)


def _face_lines(faces, width: int, height: int, duration: float) -> list[str]:
    """Where his face is, as shares of the frame, joined over time ranges where it stays about the same."""
    items = sorted((float(at), box) for at, box in (faces or ()) if box)
    found, last = [], None
    for at, (x, y, w, h) in items:
        if at > duration:
            break
        shares = (round(x / width * 100), round((x + w) / width * 100), round(y / height * 100),
                  round((y + h) / height * 100))
        if last is not None and all(abs(a - b) <= FACE_SLACK for a, b in zip(last[2], shares)):
            last[1] = at
            continue
        last = [at, at, shares]
        found.append(last)
    lines = []
    for start, end, (left, right, top, bottom) in found[:12]:
        lines.append(f"  {start:.1f}-{end:.1f} s: x {left}%-{right}%, y {top}%-{bottom}%")
    return lines


BEAT_START_LINE = ("- Only the beats are shown, each cut out of the page at its start and end time (Cutroom mixes them "
                   "in and out itself): at each beat's start its own scene is already fully on screen - no change "
                   "from another scene runs at that moment.")
HTML_ONLY = ("- Answer with the whole HTML file only, from <!DOCTYPE html> to </html>, with no words before or after "
             "it.")
# The storyboard step (storyboard=True): his storyboard-first prompt asks Claude to show the storyboard and WAIT for his
# OK; the owner's rule is that AI edits apply directly and never stop to wait, so Claude gives the storyboard as plain
# lines (Cutroom reads the beats from them and shows them to him) and Cutroom asks for the build right after.
STORYBOARD_ANSWER = (
    "- STORYBOARD NOW: this time answer with the storyboard only, as plain text (no HTML page, no artifact), and do "
    "not wait for my OK - Cutroom asks you to build it right after. One line per beat, in time order, exactly so: "
    "\"start-end | the exact on-screen words | what it shows and how it moves\", the times in seconds on my edited "
    "video at whole words (for example \"2.40-5.10 | THREE STEPS | three cards stack up\"). {where} Then one line "
    "\"Assumed: ...\" for any fact or number you had to assume.")
WHERE_BEATS = ("Give 2 to 10 beats, only where a picture explains what I say (a list, a number, a comparison, a "
               "process, a key term, a before / after); my personal and emotional lines stay on my plain video.")
WHERE_GIVEN = "Keep to the beats listed under MY CONTENT."
WHERE_FOOTAGE = "The style covers my whole video: give its main moments as beats."
# The clone (images=...): his clone prompt's steps 1-3 (learn, the style card, prove the match) are done in the
# first answer as plain text without waiting; step 4 (the build) is the second request; step 5 (a reusable prompt for
# the new style) goes into one HTML comment at the end of the page, which Cutroom keeps beside the story.
CLONE_ANSWER = (
    "- My {count} screenshot(s) are attached. Do steps 1 to 3 now, in this answer, as plain text and without waiting "
    "for my OK (no test page; describe the 3 biggest differences you would fix and fix them in your plan): first the "
    "style card of step 2, then a line \"STORYBOARD\" and the beats, one line per beat in time order, exactly so: "
    "\"start-end | the exact on-screen words | what it shows and how it moves\", the times in seconds on my edited "
    "video at whole words. {where} Cutroom asks you for the full build (step 4) right after.")
STYLE_PROMPT_MARK = "STYLE PROMPT"
_STYLE_PROMPT = re.compile(r"<!--\s*" + STYLE_PROMPT_MARK + r"\b(.*?)-->", re.S)


def cutroom_note(card, *, duration: float, width: int, height: int, language: str = "en", faces=(),
                 protected=(), islamic: bool = False, answer: str = "", beats: bool = False) -> str:
    """The short CUTROOM NOTE at the end of the request (the owner: a few lines, his prompt does the rest).
    ``answer``: the last line (what to answer with); default HTML_ONLY. ``beats``: only the beats are shown."""
    page_w, page_h = page_size(card)
    lines = ["", "CUTROOM NOTE (the editor that renders this page for my video):",
             f"- Keep the canvas at {page_w}x{page_h} as the style says; Cutroom renders it sharp at {width}x{height}.",
             f"- Set the duration to exactly {duration:.2f} s (my edited video's length).",
             "- Keep window.seek(t), window.DURATION, window.scoreSound and window.SFX, and the footage() / "
             "window.loadFootage(url) path: Cutroom loads my edited video there."]
    if language == "ur":
        lines.append("- My words are Urdu: draw them in the font \"Noto Nastaliq Urdu\" (Cutroom adds this font to "
                     "the page itself: do not link it; load it before the first draw like the style's other fonts, "
                     "e.g. document.fonts.load('80px \"Noto Nastaliq Urdu\"')), right to left (ctx.direction = "
                     "\"rtl\"), spelled exactly as in the timing. Nastaliq is tall: give its lines room. Never a Latin "
                     "font for Urdu; the style's Latin fonts are for numbers and English words only.")
    if beats:  # Proof run 8 (4 Dec 2026): a beat began in the page's own change from an earlier scene - 0.15 s of a
        # big, cut-off "THE REAL SECRET" flashed as the beat mixed in.
        lines.append(BEAT_START_LINE)
    face = _face_lines(faces, width, height, duration)
    if face:
        lines += ["- My face is here (shares of the frame); keep text and shapes off it:", *face]
    for start, end in protected or ():
        lines.append(f"- {start:.2f}-{end:.2f} s is Quran recitation: draw nothing over it and give it no sound.")
    if islamic:
        lines.append("- This is an Islamic video: no music bed and no beat under my speech - only quiet effects. "
                     "Never write a Quran verse, a translation or a hadith yourself.")
    lines += ["- Never invent names, numbers or facts that I do not say.",
              "- No network use and no Math.random (the style's seeded helpers).",
              answer or HTML_ONLY]
    return "\n".join(lines)


_PLACEHOLDER = r"(?:\[[^\]\n]*\][ \t]*\n?)?"


def fill_prompt(prompt: str, content: str, timing: str) -> str:
    """The style's prompt with "MY CONTENT" and "VOICEOVER TIMING" filled (their [placeholder] lines replaced);
    when a heading is missing, the part goes first."""
    filled, missing = str(prompt or ""), []
    for heading, value in (("MY CONTENT", content), ("VOICEOVER TIMING", timing)):
        pattern = re.compile(rf"(^{heading}[ \t]*\n){_PLACEHOLDER}", re.MULTILINE)
        if pattern.search(filled):
            filled = pattern.sub(lambda match, value=value: f"{match.group(1)}{value}\n", filled, count=1)
        else:
            missing.append(f"{heading}\n{value}\n\n")
    return "".join(missing) + filled


_TOPIC = re.compile(r"^MY TOPIC:[^\n]*$", re.MULTILINE)


def fill_clone(prompt: str, content: str, timing: str) -> str:
    """His clone prompt with its "MY TOPIC:" line (the first one; the library prompt below it is only the reference,
    its own MY CONTENT is left as it is) replaced by the video's content and its voiceover timing; when the line is
    missing, they go first."""
    part = f"MY TOPIC: {content}\n\nVOICEOVER TIMING (my edited video's words: start and end in seconds, then the word)\n" \
           f"{timing}"
    prompt = str(prompt or "")
    if _TOPIC.search(prompt):
        return _TOPIC.sub(lambda _match: part, prompt, count=1)
    return f"{part}\n\n{prompt}"


def request_text(prompt: str, card, words, *, duration: float, width: int, height: int, beats=(), brief: str = "",
                 language: str = "en", faces=(), protected=(), islamic: bool = False, kind: str = "",
                 answer: str = "", clone: bool = False, idea: str = "") -> str:
    """The whole request: his saved prompt, filled, and the CUTROOM NOTE (``answer``: its last line; ``clone``: his
    clone prompt, filled at its MY TOPIC line)."""
    content = content_text(card, words, duration=duration, beats=beats, brief=brief, language=language, kind=kind,
                           idea=idea)
    filled = (fill_clone if clone else fill_prompt)(prompt, content, timing_text(words))
    return filled + "\n" + cutroom_note(
        card, duration=duration, width=width, height=height, language=language, faces=faces, protected=protected,
        islamic=islamic, answer=answer, beats=bool(beats))


# ----------------------------------------------------------------------------- the storyboard (and a clone's plan)
_BEAT_LINE = re.compile(r"(\d+(?::\d+)?(?:\.\d+)?)\s*s?\s*(?:-|–|—|to)\s*(\d+(?::\d+)?(?:\.\d+)?)\s*s?\s*\|"
                        r"\s*([^|\n]*?)\s*(?:\|\s*([^|\n]*?)\s*)?\|?\s*$")


def _seconds(text: str) -> float:
    minutes, _, seconds = str(text).rpartition(":")
    return (int(minutes) * 60 if minutes else 0) + float(seconds)


def storyboard_beats(text: str, duration: float) -> list[Beat]:
    """The beats of Claude's storyboard: every line "start-end | words | what" (seconds or m:ss), inside the video,
    in time order, not overlapping, at most MAX_STORY_BEATS."""
    beats = []
    for line in str(text or "").splitlines():
        found = _BEAT_LINE.search(line.strip().strip("`*"))
        if not found:
            continue
        try:
            start, end = _seconds(found.group(1)), _seconds(found.group(2))
        except ValueError:
            continue
        start, end = max(0.0, start), min(float(duration), end)
        if end - start < MIN_SPAN_S:
            continue
        words = " ".join(found.group(3).strip("\"' ").split())[:200]
        what = " ".join(str(found.group(4) or "").split())[:300]
        beats.append(Beat(round(start, 2), round(end, 2), words, what))
    beats.sort(key=lambda beat: beat.start)
    kept = []
    for beat in beats:
        if kept and beat.start < kept[-1].end:
            continue
        kept.append(beat)
    return kept[:MAX_STORY_BEATS]


def storyboard_lines(beats) -> list[str]:
    """The storyboard as the owner reads it: one plain line per beat."""
    return [f"{beat.start:.1f}-{beat.end:.1f} s: \"{beat.words}\"" + (f" - {beat.what}" if beat.what else "")
            for beat in beats]


BUILD_TEXT = ("\n\nYOUR {what} (your last answer, kept as it is):\n{plan}\n\nGood - no changes; you do not need my OK. "
              "Now build the full animation{how}, timed to my words. Answer with the whole HTML file only, from "
              "<!DOCTYPE html> to </html>, with no words before or after it.")
CLONE_BUILD = (" in the new style you described (step 4 of my request: keep the reference's CM, SFX and player blocks "
               "and replace only the style part). At the end of <body>, put the reusable prompt for this new style "
               "(step 5) inside one HTML comment that starts with <!-- " + STYLE_PROMPT_MARK)


def build_request(request: str, plan: str, *, clone: bool = False) -> str:
    """The build request after the storyboard (or a clone's plan): the first request, Claude's answer, then "build"."""
    return request + BUILD_TEXT.format(what="STYLE CARD AND STORYBOARD" if clone else "STORYBOARD",
                                       plan=str(plan or "").strip(),
                                       how=CLONE_BUILD if clone else " from this storyboard")


def style_prompt(html: str) -> str:
    """A cloned style's reusable prompt, from the page's <!-- STYLE PROMPT ... --> comment ("" when there is none)."""
    found = _STYLE_PROMPT.search(str(html or ""))
    return found.group(1).strip() if found else ""


# ----------------------------------------------------------------------------- the spans (where it is rendered)
def _cut_out(spans, protected) -> list[tuple[float, float]]:
    """``spans`` without the protected ranges (a span is split around one)."""
    result = []
    for start, end in spans:
        pieces = [(float(start), float(end))]
        for low, high in protected or ():
            pieces = [part for a, b in pieces for part in ((a, min(b, low)), (max(a, high), b))]
        result += [(a, b) for a, b in pieces if b - a >= MIN_SPAN_S]
    return result


def spans_for(card, beats, duration: float, protected=()) -> list[tuple[float, float]]:
    """Where the page is rendered: the whole video for a footage style, else each beat; never inside a protected
    range (recitation); in order, inside the length, not overlapping."""
    if draws_on_footage(card):
        wanted = [(0.0, float(duration))]
    else:
        wanted = [(max(0.0, beat.start), min(float(duration), beat.end)) for beat in beats]
    spans = []
    for start, end in sorted(_cut_out(wanted, protected)):
        if spans and start < spans[-1][1]:
            start = spans[-1][1]
        if end - start >= MIN_SPAN_S:
            spans.append((round(start, 3), round(end, 3)))
    return spans


def with_spans(html: str, spans) -> str:
    """The page with Cutroom's window.SPANS set last (before </body>, or at the end)."""
    script = f"<script>window.SPANS = {json.dumps([[a, b] for a, b in spans])};</script>"
    at = html.lower().rfind("</body>")
    return f"{html[:at]}{script}\n{html[at:]}" if at >= 0 else f"{html}\n{script}"


URDU_FONT = Path(__file__).resolve().parent / "resources" / "fonts" / "NotoNastaliqUrdu" / "NotoNastaliqUrdu[wght].ttf"
URDU_FAMILY = "Noto Nastaliq Urdu"


URDU_LINK = ('<link rel="stylesheet" href="https://fonts.googleapis.com/css2?family=Noto+Nastaliq+Urdu:wght@400..700'
             '&display=block">')


def with_urdu_font(html: str, font: Path = URDU_FONT) -> str:
    """The page with Cutroom's own Noto Nastaliq Urdu (OFL, bundled) named at the start of <head>, as a Google
    Fonts address: the renderer serves it from the story assets like the style's other fonts
    (style_library.use_bundled_font puts Cutroom's copy there once), so the page stays small and offline. Only when
    it cannot be put there (the data folder is not known) is the font inlined as a data address. The page as it is
    when the font is missing."""
    if Path(font) == URDU_FONT and _library().use_bundled_font(URDU_FAMILY):
        style = URDU_LINK
    else:
        import base64
        try:
            data = base64.b64encode(Path(font).read_bytes()).decode("ascii")
        except OSError:
            return html
        style = (f"<style>@font-face{{font-family:'{URDU_FAMILY}';src:url(data:font/ttf;base64,{data}) "
                 "format('truetype');font-weight:400 700;}</style>")
    found = re.search(r"<head[^>]*>", html, re.I)
    return f"{html[:found.end()]}{style}{html[found.end():]}" if found else f"{style}{html}"


# ----------------------------------------------------------------------------- the answer and the checks
def extract_html(answer) -> str:
    """The HTML page in Claude's answer (a code fence, or <!DOCTYPE html> / <html> to </html>); "" when none."""
    if isinstance(answer, dict):
        answer = answer.get("html") or ""
    text = str(answer or "")
    fence = re.search(r"```(?:html)?\s*\n(.*?)```", text, re.S | re.I)
    if fence and "</html>" in fence.group(1).lower():
        text = fence.group(1)
    lower = text.lower()
    start = lower.find("<!doctype html")
    if start < 0:
        start = lower.find("<html")
    end = lower.rfind("</html>")
    if start < 0 or end < start:
        return ""
    return text[start:end + len("</html>")]


def page_problems(html: str, *, duration: float) -> list[str]:
    """Cutroom's own checks of a page (story_render.check_page does the running ones)."""
    if not html or len(html) < MIN_HTML:
        return ["The answer has no whole HTML page (from <!DOCTYPE html> to </html>). Send the whole file."]
    problems = []
    if "window.seek" not in html:
        problems.append("The page does not set window.seek(t).")
    if "DURATION" not in html:
        problems.append("The page does not set window.DURATION.")
    if re.search(r"\bMath\.random\s*\(", html):
        problems.append("The page uses Math.random; use the style's seeded helpers (CM.rng / noise) so every frame "
                        "is a pure function of t.")
    if _NETWORK.search(html):
        problems.append("The page asks the network (fetch / XMLHttpRequest / WebSocket); it must work offline.")
    for match in _URL.finditer(html):
        url = match.group(1) or match.group(2)
        if not any(host in url for host in _SERVED):
            problems.append(f"The page loads {url[:80]}; only the style's fonts and libraries may be loaded.")
            break
    return problems


# ----------------------------------------------------------------------------- asking Claude
def ask_text(provider, system: str, request: str, *, images=(), timeout: float = ASK_TIMEOUT_S, progress=None,
             cancel_event=None) -> tuple[str, dict]:
    """(Claude's answer as plain text, its tokens). A provider with complete_text (Claude Code: claude_cli) answers
    with it, with no JSON form (a 60 kB page in a JSON string costs more and breaks more often); its tokens are
    ``last_tokens`` (with the cached ones) or ``last_usage``. Any other provider gets a {"html"} form."""
    images = [str(path) for path in images or ()]
    if callable(getattr(provider, "complete_text", None)):
        def heard(*said):  # The provider's progress (stage, done, total, elapsed_ms) or a line, in words.
            if progress is None:
                return
            if len(said) >= 4 and isinstance(said[3], (int, float)):
                progress(f"Claude is writing ({said[3] / 1000:.0f} s)...")
            elif said and isinstance(said[0], str):
                progress(said[0])
        answer = provider.complete_text(system, request, images=images, timeout=timeout, progress=heard,
                                        cancel_event=cancel_event)
        tokens = getattr(provider, "last_tokens", None) or getattr(provider, "last_usage", None) or {}
        return str(answer or ""), dict(tokens)
    schema = {"type": "object", "additionalProperties": False, "required": ["html"],
              "properties": {"html": {"type": "string"}}}
    pictures = {"images": images} if images else {}
    answer = provider.complete_json(system, request, schema, name="page", **pictures)
    return str((answer or {}).get("html") or ""), dict(getattr(provider, "last_usage", None) or {})


def cut_off(answer) -> bool:
    """Claude's answer holds a page that was cut off - only its end (</html> with no start: Claude Code gave back the
    last part, 28 Nov 2026, Storybook) or only its start (no </html>). Not a fault of the page to fix."""
    lower = str(answer or "").lower()
    start = "<!doctype html" in lower or "<html" in lower
    end = "</html>" in lower
    return start != end


CUT_OFF_TEXT = ("\n\nYour last answer was cut off before the end: the page was too long for one answer. Send the "
                "whole page again, from <!DOCTYPE html> to </html>, shorter - well under 60 kB: no comments, shared "
                "helper functions instead of repeated code, the same look and the same scenes.")


def fetch_page_fonts(html: str, families, say=None) -> None:
    """Cutroom's own job, never a fix for Claude: download the fonts ``families`` the page asks for (free Google
    Fonts, OFL; style_library.fetch_assets - the owner's decision 82: free assets are fetched by Cutroom itself)
    into the local cache. StoryError (plain words, nothing sent to Claude) when they cannot be fetched."""
    library = _library()
    wanted = library.font_requests(html)
    fonts = {family: wanted.get(family) or {(0, 400)} for family in families}
    what = f"{'fonts' if len(fonts) > 1 else 'font'} {', '.join(sorted(fonts))}"
    if say:
        say(f"Getting the {what} once (free Google Fonts)...")
    try:
        result = library.fetch_assets(fonts=fonts, three=False)
    except library.StyleError as error:
        raise StoryError(f"The page needs the {what}, not on this PC yet: {error}") from error
    if result.get("problems"):
        raise StoryError(f"The page needs the {what}, which could not be downloaded ({result['problems'][0]}). "
                         "Connect to the internet once and try again - nothing was sent to Claude for it.")


def fix_text(request: str, problems) -> str:
    listed = "\n".join(f"- {problem}" for problem in list(problems)[:20])
    return (f"{request}\n\nYour page has these problems (Cutroom checked it):\n{listed}\n\nFix every one and send "
            "the whole HTML file again, from <!DOCTYPE html> to </html>, with no words before or after it.")


LOOK_TEXT = ("Here is your page again, and a contact sheet of stills Cutroom drew from it ({count} stills: the start, "
             "the middle and the end of each rendered part, each labelled with its time). Look at the sheet as a "
             "professional motion designer before it goes to the owner: text cut off or too small for a phone, text "
             "or shapes over his face, wrong or misspelled words (they must be exactly what he says; Urdu right to "
             "left in Noto Nastaliq Urdu), empty or broken frames, clashing colours, nothing happening. If it is good, "
             "answer with the one word OK. Otherwise answer with the whole fixed HTML file only, from <!DOCTYPE "
             "html> to </html>.\n\nTHE PAGE:\n{html}")


def _says_ok(answer: str) -> bool:
    head = str(answer or "").strip().strip("`*\"'. ").upper()
    return head == "OK" or (head.startswith("OK") and "<html" not in str(answer).lower() and len(head) < 400)


def _add(tokens: dict, more: dict) -> None:
    for key, value in (more or {}).items():
        if isinstance(value, (int, float)):
            tokens[key] = tokens.get(key, 0) + value


# ----------------------------------------------------------------------------- the whole job
def _renderer():
    import story_render
    return story_render


def _library():
    import style_library
    return style_library


def _still_times(spans) -> tuple[list[float], list[str]]:
    times = []
    for start, end in spans:
        inside = 0.25 if end - start > 1.0 else 0.0
        times += [start + inside, (start + end) / 2, max(start, end - inside - 0.05)]
    if len(times) > MAX_STILLS:  # Spread over the video.
        step = len(times) / MAX_STILLS
        times = [times[int(index * step)] for index in range(MAX_STILLS)]
    times = [round(value, 2) for value in times]
    return times, [f"{int(value // 60)}:{value % 60:04.1f}" for value in times]


def make_story(card, words, *, duration: float, provider, out_dir, width: int = 1080, height: int = 1920,
               fps: float = 30.0, language: str = "en", faces=(), protected=(), islamic: bool = False,
               brief: str = "", beats=(), footage: str = "", kind: str = "", prompt: str | None = None,
               renderer=None, progress=None, cancel_event=None, storyboard: bool = False, images=(),
               on_storyboard=None, idea: str = "") -> Story:
    """Claude writes the page for this video in ``card``'s style, Cutroom checks it, Claude looks at its stills,
    Cutroom renders it (see the module's text). ``words``: [(start s, end s, word)] on the EDITED timeline;
    ``beats``: [Beat] (a full-screen style is rendered only there); ``protected``: [(start s, end s)] of recitation;
    ``faces``: [(t s, (x, y, w, h) on the frame)]; ``footage``: the edited video's file for footage() and the stills.
    ``storyboard``: his storyboard-first prompt - Claude first gives the storyboard (its beats; reported through
    ``on_storyboard(lines)``, else ``progress``, and used as the beats when none are given), then builds without
    waiting. ``images``: 1-4 screenshots - his CLONE prompt of ``card`` (the closest style, the engine it builds
    on) with the screenshots attached; Claude writes the new style's card and storyboard, then the page.
    ``idea``: the edit design's title and plan (content_text).
    Raises StoryError (plain words) when no usable page or render comes out."""
    renderer = renderer or _renderer()
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    say = progress or (lambda _words: None)
    pictures = [str(path) for path in images or ()][:MAX_CLONE_IMAGES]
    plan_first = bool(storyboard or pictures)
    name = str(card_value(card, "name", "") or card_value(card, "id", "the style"))
    beats = [beat if isinstance(beat, Beat) else Beat(**beat) for beat in beats or ()]
    protected = [(float(low), float(high)) for low, high in protected or ()]
    spans = spans_for(card, beats, duration, protected)
    if not spans and (beats or not plan_first):
        raise StoryError("No part of the video is left for the animation (no beats outside the recitation).")
    if prompt is None:
        prompt = _library().prompt_text(card, CLONE_VARIANT if pictures else STORYBOARD_VARIANT if storyboard
                                        else VARIANT)
    shown_beats = [] if draws_on_footage(card) else beats
    if plan_first:
        where = WHERE_FOOTAGE if draws_on_footage(card) else WHERE_GIVEN if beats else WHERE_BEATS
        answer_line = (CLONE_ANSWER.format(count=len(pictures), where=where) if pictures
                       else STORYBOARD_ANSWER.format(where=where))
    else:
        answer_line = ""
    request = request_text(prompt, card, words, duration=duration, width=width, height=height,
                           beats=shown_beats, brief=brief, language=language, faces=faces, protected=protected,
                           islamic=islamic, kind=kind, answer=answer_line, clone=bool(pictures), idea=idea)
    (out / "request.txt").write_text(request, encoding="utf-8")
    if pictures:
        name = f"Cloned look ({name})"[:60]
    story = Story(("clone-" if pictures else "") + str(card_value(card, "id", "")), name, beats=beats,
                  full=draws_on_footage(card), captions_off=is_caption_style(card) and not pictures)
    tokens: dict = {}

    def stop():
        if cancel_event is not None and cancel_event.is_set():
            raise InterruptedError("Stopped.")

    if plan_first:  # The storyboard (or the clone's style card and storyboard) first; the build goes on at once.
        say("Claude is planning the beats (the storyboard)..." if not pictures
            else f"Claude is studying your {len(pictures)} screenshot(s) and planning the new style...")
        plan, used = ask_text(provider, SYSTEM, request, images=pictures, progress=progress,
                              cancel_event=cancel_event)
        _add(tokens, used)
        (out / "storyboard.txt").write_text(plan, encoding="utf-8")
        stop()
        planned = storyboard_beats(plan, duration)
        story.storyboard = storyboard_lines(planned)
        if pictures and "STORYBOARD" in plan:
            (out / "style-card.txt").write_text(plan.split("STORYBOARD")[0].strip(), encoding="utf-8")
        shown = ("The storyboard (Claude's plan of the beats):\n" + "\n".join(story.storyboard)
                 if story.storyboard else "Claude's storyboard named no beats with times.")
        if on_storyboard is not None:
            on_storyboard(list(story.storyboard))
        else:
            say(shown)
        if not beats and not draws_on_footage(card):
            beats = planned
            story.beats = beats
            spans = spans_for(card, beats, duration, protected)
        if not spans:
            story.tokens = tokens
            raise StoryError("Claude's storyboard left no part of the video for the animation (no beats with times "
                             "outside the recitation).")
        request = build_request(request, plan, clone=bool(pictures))
        (out / "request-build.txt").write_text(request, encoding="utf-8")

    def prepared(html: str) -> str:  # Cutroom's own parts: the Urdu font, the spans
        return with_spans(with_urdu_font(html) if language == "ur" else html, spans)

    def shot():  # The edited video's file; a LaterFootage is waited for here, the first time it is needed.
        return footage.path() if isinstance(footage, LaterFootage) else (footage or None)

    def checked(html: str) -> list[str]:
        return [str(item) for item in renderer.check_page(prepared(html), footage=shot(), width=width,
                                                           height=height) or ()]

    def problems_of(html: str) -> list[str]:
        found = page_problems(html, duration=duration)
        if found:
            return found
        found = checked(html)
        fonts = [family for family in map(_renderer().missing_font, found) if family]
        if fonts:  # Cutroom's own job: a missing font is fetched, never sent to Claude as a fix (28 Nov 2026).
            fetch_page_fonts(html, fonts, say)
            found = checked(html)
            still = [family for family in map(_renderer().missing_font, found) if family]
            if still:
                raise StoryError(f"The font {', '.join(still)} is still not in Cutroom's local cache after the "
                                 "download - nothing was sent to Claude for it.")
        return found

    say(f"Writing the animation in {name}...")
    answer, used = ask_text(provider, SYSTEM, request, images=pictures, progress=progress, cancel_event=cancel_event)
    _add(tokens, used)
    (out / "answer-1.txt").write_text(answer, encoding="utf-8")
    stop()
    if cut_off(answer):  # Too long for one answer: the whole page again, shorter - not a list of faults to fix.
        say("Claude's page was cut off (too long for one answer); it writes it again, shorter...")
        story.notes.append("The first answer was cut off (too long); Claude wrote the page again, shorter.")
        answer, used = ask_text(provider, SYSTEM, request + CUT_OFF_TEXT, images=pictures, progress=progress,
                                cancel_event=cancel_event)
        _add(tokens, used)
        story.rounds += 1
        (out / "answer-1-again.txt").write_text(answer, encoding="utf-8")
        stop()
        if cut_off(answer):
            story.tokens = tokens
            raise StoryError("Claude's page was cut off twice: it is too long for one answer. Try a shorter video "
                             "or a simpler style.")
    html = extract_html(answer)
    problems = problems_of(html)
    if problems:  # Back to Claude once with the exact messages (decision 83).
        say(f"The page has {len(problems)} problem(s); Claude fixes them...")
        story.notes.append("The first page had problems: " + "; ".join(problems[:3]))
        answer, used = ask_text(provider, SYSTEM, fix_text(request, problems), images=pictures, progress=progress,
                                cancel_event=cancel_event)
        _add(tokens, used)
        story.rounds += 1
        (out / "answer-2.txt").write_text(answer, encoding="utf-8")
        html = extract_html(answer)
        stop()
        if cut_off(answer):
            story.tokens = tokens
            raise StoryError("Claude's fixed page was cut off: it is too long for one answer. Try a shorter video "
                             "or a simpler style.")
        problems = problems_of(html)
        if problems:
            story.tokens = tokens
            raise StoryError("Claude's page still has problems after one fix: " + "; ".join(problems[:3]))
    new_style = style_prompt(html) if pictures else ""  # Kept even when the look round's fix leaves it out
    times, labels = _still_times(spans)
    for look in range(LOOK_ROUNDS):
        say("Checking the stills...")
        try:
            pngs = renderer.stills(prepared(html), times, footage=shot(), width=width, height=height,
                                   out_dir=str(out / f"stills-{look + 1}"))
            sheet = renderer.contact_sheet(pngs, labels, out / f"sheet-{look + 1}.jpg")
        except Exception as error:  # noqa: BLE001 - without stills the page is rendered as it passed the checks
            if cancel_event is not None and cancel_event.is_set():
                raise
            story.notes.append(f"The stills could not be drawn ({str(error)[:160]}); not looked at.")
            break
        stop()
        answer, used = ask_text(provider, SYSTEM, LOOK_TEXT.format(count=len(times), html=html), images=[sheet],
                                progress=progress, cancel_event=cancel_event)
        _add(tokens, used)
        (out / f"look-{look + 1}.txt").write_text(answer, encoding="utf-8")
        stop()
        if _says_ok(answer):
            story.notes.append("Claude looked at the stills: OK.")
            break
        fixed = extract_html(answer)
        if fixed and not problems_of(fixed):
            html = fixed
            story.rounds += 1
            story.notes.append("Claude looked at the stills and fixed the page.")
        else:
            story.notes.append("Claude's fix after the stills did not pass the checks; the checked page was kept.")
            break
    final = prepared(html)
    (out / "story-as-written.html").write_text(html, encoding="utf-8")
    page = out / "story.html"
    page.write_text(final, encoding="utf-8")
    story.page = str(page)
    new_style = (style_prompt(html) if pictures else "") or new_style
    if new_style:  # The cloned style's reusable prompt (his clone prompt's step 5), beside the story
        kept = out / "new-style-prompt.txt"
        kept.write_text(new_style, encoding="utf-8")
        story.style_prompt = str(kept)
        story.notes.append(f"The new style's reusable prompt is in {kept}.")
    say(f"Rendering the animation ({sum(end - start for start, end in spans):.0f} s)...")
    told = [-1]

    def rendering(fraction, _line=""):
        tenth = int(float(fraction or 0) * 10)
        if tenth > told[0]:
            told[0] = tenth
            say(f"Rendering the animation... {tenth * 10}%")
    made = renderer.render(final, footage=shot(), duration=float(duration), width=width, height=height,
                           fps=fps, out_dir=str(out / "render"), spans=spans, progress=rendering,
                           cancel=cancel_event)
    clips = []
    for start, end, path, alpha in getattr(made, "clips", None) or ():
        shown = " ".join(str(text) for low, high, text in words if low < end and high > start)
        beat = next((item for item in beats if item.start < end and item.end > start), None)
        clips.append({"start_ms": int(round(start * 1000)), "end_ms": int(round(end * 1000)), "path": str(path),
                      "has_alpha": bool(alpha), "words": ((beat.words if beat and beat.words else shown)[:60])})
    if not clips:
        raise StoryError("The render made no clips.")
    story.clips = clips
    score = getattr(made, "score", None)
    story.score = str(score) if score else ""
    story.score_ms = int(round(float(duration) * 1000)) if score else 0
    story.tokens = tokens
    if story.full:
        story.beats = [Beat(start, end, "the whole video") for start, end in spans]
    return story


# ----------------------------------------------------------------------------- placing it (story.apply)
def _speech_track(project) -> str:
    """The track of his voice (a clip with a transcript and its sound on), "" when none."""
    for clip in project.clips:
        if getattr(clip, "is_group", False) or not getattr(clip, "sound", True):
            continue
        try:
            source = project.source(clip.source_id)
        except (KeyError, ValueError):
            continue
        if getattr(source, "transcript", None) and getattr(source, "has_audio", True):
            return clip.track_id
    return ""


def _story_track_index(project, over_captions: bool = False) -> int:
    """Where the story's video track goes: above every picture track, below the caption tracks (``over_captions``:
    on top of every video track)."""
    videos = [index for index, track in enumerate(project.tracks) if track.kind == "Video"]
    if over_captions:
        return (videos[-1] + 1) if videos else 0
    captions = [index for index in videos if "caption" in str(project.tracks[index].name).casefold()]
    others = [index for index in videos if index not in captions]
    if captions and (not others or min(captions) > max(others)):
        return min(captions)
    return (videos[-1] + 1) if videos else 0


def _new_name(project, base: str) -> str:
    taken = {track.name for track in project.tracks}
    number, title = 1, base
    while title in taken:
        number += 1
        title = f"{base} {number}"
    return title


def place(project, *, style: str, clips, score: str = "", score_ms: int = 0, islamic: bool = False,
          score_db: float = SCORE_DB, over_captions: bool = False) -> dict:
    """Put a rendered story on ``project`` (a copy inside one Editor change): each clip at its time on a new
    "Story" video track over the pictures (an opaque one covers the speaker, a transparent one lies over him), below
    the captions or - ``over_captions``: full-screen beats that show the words themselves - over them; the
    score on a new "Story sound" track, quiet and ducked under his voice; in an Islamic video the score leaves out
    every protected part (recitation). Names: "Story: <style> - <words>". Refused (ValueError) over a protected
    part."""
    from broll import protected_spans
    from effects import new_effect
    from project import MAX_TIME_MS, Clip, Source, Track, new_id, refuse_protected_cover
    style = " ".join(str(style or "").split())[:60]
    if not style:
        raise ValueError("Name the story's style.")
    if not isinstance(clips, list) or not clips:
        raise ValueError("Give the story's rendered clips (start_ms, end_ms, path, has_alpha).")
    checked, last = [], -1
    for item in sorted(clips, key=lambda value: int(value.get("start_ms", -1)) if isinstance(value, dict) else -1):
        if not isinstance(item, dict) or not str(item.get("path") or "").strip():
            raise ValueError("Each story clip has a path, start_ms and end_ms.")
        start, end = item.get("start_ms"), item.get("end_ms")
        if type(start) is not int or type(end) is not int or not 0 <= start < end <= MAX_TIME_MS:
            raise ValueError("A story clip's start_ms and end_ms are whole milliseconds, start before end.")
        if start < last:
            raise ValueError("Story clips must not overlap.")
        last = end
        refuse_protected_cover(project, start, end, f"The story clip at {start / 1000:g} s")
        checked.append(item)
    if type(score_ms) is not int or score_ms < 0:
        raise ValueError("score_ms is whole milliseconds (0 or more).")
    if type(score_db) not in (int, float) or not -60 <= score_db <= 0:
        raise ValueError("score_db is between -60 and 0.")
    track = Track(new_id(), _new_name(project, TRACK_NAME), "Video")
    project.tracks.insert(_story_track_index(project, bool(over_captions)), track)
    clip_ids, source_ids = [], []
    for item in checked:
        length = item["end_ms"] - item["start_ms"]
        words = " ".join(str(item.get("words") or "").split())[:60]
        label = f"Story: {style}" + (f" - {words}" if words else "")
        source = Source(new_id(), str(item["path"]), label[:120], "Video", length, True, False, int(project.width),
                        int(project.height), float(project.frame_rate))  # "60000/1001" is no float() text.
        project.sources.append(source)
        clip = Clip(new_id(), source.id, track.id, item["start_ms"], 0, length)
        clip.sound = False
        clip.label = label[:80]
        # A short dissolve in and out, not a hard cut: the beat comes over the speaker smoothly, and a caption that
        # ends near its edge does not flicker (rules_engine "Captions and shot changes" counts only hard cuts).
        fade = new_effect("fade")
        soft = min(STORY_FADE_MS, length // 3)
        fade.params.update(in_ms=soft if item["start_ms"] > 0 else 0,
                           out_ms=soft if item["end_ms"] < int(project.duration_ms) else 0, end_ms=length)
        clip.effects.append(fade)
        project.clips.append(clip)
        clip_ids.append(clip.id)
        source_ids.append(source.id)
    placed = {"track_id": track.id, "clip_ids": clip_ids, "source_ids": source_ids, "score_clip_ids": [],
              "sound_track_id": ""}
    if score and score_ms > 0:
        speech = _speech_track(project)
        sound = Track(new_id(), _new_name(project, SOUND_TRACK_NAME), "Audio", gain_db=float(score_db),
                      duck_under=speech, duck_ratio=DUCK_RATIO if speech else 0.0)
        project.tracks.append(sound)
        source = Source(new_id(), str(score), f"Story sound: {style}"[:120], "Audio", score_ms, False, True)
        project.sources.append(source)
        parts = [(0, score_ms)]
        if islamic:  # No sound over recitation.
            for low, high in protected_spans(project):
                parts = [part for a, b in parts for part in ((a, min(b, low)), (max(a, high), b)) if part[1] > part[0]]
        for low, high in parts:
            clip = Clip(new_id(), source.id, sound.id, low, low, high - low)
            clip.label = f"Story sound: {style}"[:80]
            project.clips.append(clip)
            placed["score_clip_ids"].append(clip.id)
        placed["sound_track_id"] = sound.id
        placed["score_source_id"] = source.id
    return placed


# ----------------------------------------------------------------------------- from the edit to the maker
def timeline_words(project) -> list[tuple[float, float, str]]:
    """Every word heard on the (edited) timeline with its time there, in seconds."""
    from motion_templates import spoken_words
    return [(start / 1000, end / 1000, text) for start, end, text in spoken_words(project)]


def footage_view(project):
    """A copy of ``project`` with only the pictures of real media (no titles, captions, graphics or sound): what
    the story draws over."""
    from project import clone_data
    view = clone_data(project)
    keep = set()
    for clip in view.clips:
        if getattr(clip, "is_group", False):
            continue
        try:
            source = view.source(clip.source_id)
        except (KeyError, ValueError):
            continue
        if source.media_type in ("Video", "Image") and getattr(source, "graphic", None) is None \
                and not str(getattr(clip, "label", "")).startswith("Story"):
            keep.add(clip.id)
    view.clips = [clip for clip in view.clips if clip.id in keep]
    return view


def render_footage(project, out: Path, *, cancel=None) -> Path:
    """The edited video's pictures (footage_view) as one file at the sequence's size, for footage() and stills."""
    import media_engine
    import hardware
    return hardware.render_unattended(footage_view(project), out, fast=True, quality="Small File",
                                       cancel_event=cancel, overwrite=True)


class LaterFootage:
    """render_footage in the background, started before Claude is asked: the page needs the file only once it is
    written (its check, its stills, its render). The proof run of 1 Dec 2026 waited 17 and 33 minutes for this file
    BEFORE the request, then 8-10 minutes for Claude. ``path()`` waits for the file (an error of the render is
    raised there); ``stop()`` ends a render no longer needed. ``cancel``: the edit's Cancel stops it too."""

    def __init__(self, project, out: Path, *, cancel=None):
        import threading
        self._stop = threading.Event()
        self._cancel = cancel
        self._result: dict = {}
        self._thread = threading.Thread(target=self._render, args=(project, Path(out)), name="cutroom-footage",
                                        daemon=True)
        self._thread.start()

    def _render(self, project, out: Path) -> None:
        import threading
        watching = threading.Event()  # The edit's Cancel reaches the render through this one event.

        def watch():
            while not watching.wait(0.5):
                if self._cancel is not None and self._cancel.is_set():
                    self._stop.set()
                    return
        threading.Thread(target=watch, name="cutroom-footage-cancel", daemon=True).start()
        try:
            self._result["path"] = render_footage(project, out, cancel=self._stop)
        except BaseException as error:  # noqa: BLE001 - raised in path(), in the thread that waits for it
            self._result["error"] = error
        finally:
            watching.set()

    def path(self) -> str:
        self._thread.join()
        if "error" in self._result:
            raise self._result["error"]
        return str(self._result["path"])

    def stop(self) -> None:
        self._stop.set()


__all__ = ["Beat", "CAPTION_STYLES", "CLONE_VARIANT", "LaterFootage", "STORYBOARD_VARIANT", "Story", "StoryError",
           "VARIANT",
           "build_request", "content_text", "cutroom_note", "draws_on_footage", "extract_html", "fill_clone",
           "fill_prompt", "footage_view", "is_caption_style", "make_story", "page_problems", "place",
           "render_footage", "request_text", "spans_for", "storyboard_beats", "storyboard_lines", "style_prompt",
           "timeline_words", "timing_text", "with_spans"]
