"""One dated table of the paid models Cutroom knows: their kind, their prices, when they stop working and what
replaces them (the deep research of 13 November 2026, docs/research/deep-2026-11-13, reports 03 and 07; combined
report rank 3).

  The table  CATALOG: one row (Model) per model id and provider, with its kind (KINDS: text, vision, image, video,
             speech = speech to text, voice = text to speech), its token prices (US dollars per million tokens) and
             its unit prices (UNITS: a picture, a second of video, an hour of audio, 1 000 characters, a minute), the
             date the price was read and where (``read``, ``source``), the date it stops working with its
             replacement (``retired``, ``replacement``) and the price changes the provider announced (``changes``).
             A price that can change lives ONLY here: ai_budget builds its PRICES from this table.
  Lookups    find() (an exact id, else the longest listed id the name starts with - a dated snapshot such as
             "claude-opus-4-6-20260101" or "imagen-4.0-generate-001" - else None); current() (the row, or its
             replacement with one plain sentence when the model has stopped working); price() (a dated price,
             None for a model that no longer works).
  Choosing   pick_newest(kind, available_ids): the newest working model of a kind among the ids a key lists; a
             retired id is never chosen. The Asset Hub uses it (it took the first image model the key listed).
  Settings   migrate_choices() / migrate_settings_file(): a retired model id in the owner's saved choices
             (<data>/ai/settings.json, AISettings) is replaced by its replacement, with a sentence that says so.

"Unverified" in a row's note means the research could not confirm it (a third-party page, a reported date, or a
model id spelled from the price page's name). Update a row when a price page changes: change ``read`` too.
"""

from __future__ import annotations

from dataclasses import dataclass
import json
import os
from pathlib import Path
import re
import time

KINDS = ("text", "vision", "image", "video", "speech", "voice")
UNITS = {
    "image": "a picture (1K, or the provider's standard size)",
    "image_2k": "a 2K picture",
    "image_4k": "a 4K picture",
    "image_low": "a low-quality picture",
    "image_high": "a high-quality picture",
    "second": "a second of video (720p)",
    "second_360p": "a second of 360p draft video",
    "audio_hour": "an hour of audio",
    "1k_chars": "1 000 characters",
    "minute": "a minute of audio",
}
TOKEN_UNITS = ("input", "output")   # US dollars per million tokens.
CHECKED = "2026-11-13"              # The newest date a row of this table was read.


@dataclass(frozen=True)
class Change:
    """A price change the provider announced: from ``date`` ("YYYY-MM-DD") these prices apply (None: unchanged)."""
    date: str
    input: float | None = None
    output: float | None = None
    units: tuple = ()               # ((unit, US dollars), ...)


@dataclass(frozen=True)
class Model:
    provider: str
    id: str
    kind: str
    read: str                       # The date the price (or the shutdown) was read, "YYYY-MM-DD".
    source: str                     # Where it was read.
    input: float = 0.0              # US dollars per million input tokens (0: not billed by tokens).
    output: float = 0.0             # US dollars per million output tokens.
    cache_read: float | None = None
    long_above: int = 0             # Input tokens above which the long prices apply.
    long_input: float = 0.0
    long_output: float = 0.0
    units: tuple = ()               # ((unit, US dollars), ...) - UNITS.
    changes: tuple = ()             # (Change, ...) in date order.
    released: str = ""              # The date the provider released it, when known (pick_newest).
    retired: str = ""               # The date it stops (stopped) working, "" when none is announced.
    replacement: str = ""           # The id that replaces it.
    note: str = ""

    def unit_prices(self) -> dict:
        return dict(self.units)


# ----------------------------------------------------------------------------- sources
SOURCES = {
    "claude": ("Anthropic's model price table (platform.claude.com pricing), as of 3 November 2026",
               "https://platform.claude.com/docs/en/about-claude/pricing"),
    "openai": ("developers.openai.com/api/docs/pricing (standard tier), read 12 November 2026",
               "https://developers.openai.com/api/docs/pricing"),
    "gemini": ("aistudio.google.com/docs/pricing (paid tier), read 12 and 13 November 2026",
               "https://aistudio.google.com/docs/pricing"),
    "elevenlabs": ("elevenlabs.io/pricing/api, read 13 November 2026", "https://elevenlabs.io/pricing/api"),
    "groq": ("groq.com/pricing (an October 2026 snapshot)", "https://groq.com/pricing"),
    "deepgram": ("deepgram.com/pricing (reported)", "https://deepgram.com/pricing"),
}
CLAUDE = SOURCES["claude"][1]
OPENAI = SOURCES["openai"][1]
GEMINI = SOURCES["gemini"][1]
GEMINI_SHUTDOWNS = "https://aistudio.google.com/docs/deprecations"
ELEVENLABS = SOURCES["elevenlabs"][1]
SORA_SHUTDOWN = "https://techjacksolutions.com/ai-brief/openai-videos-api-sora-2-deprecated-september-2026/"
OPENAI_SPEECH = "https://diyai.io/ai-tools/speech-to-text/openai-whisper-api-pricing-2026/"
GPT_IMAGE = ("https://dev.to/tokenmixai/gpt-image-2-api-developer-guide-pricing-thinking-mode-and-production-"
             "integration-2026-28p5")
UNVERIFIED_ID = "The id is spelled from the price page's name (unverified)."


def _m(provider, id_, kind, read, source, *args, **kwargs) -> Model:
    return Model(provider, id_, kind, read, source, *args, **kwargs)


def _claude(id_, *args, **kwargs) -> Model:
    return _m("claude", id_, "text", "2026-11-03", CLAUDE, *args, **kwargs)


def _openai(id_, *args, **kwargs) -> Model:
    return _m("openai", id_, "text", "2026-11-12", OPENAI, *args, **kwargs)


def _gemini(id_, *args, read="2026-11-12", **kwargs) -> Model:
    return _m("gemini", id_, kwargs.pop("kind", "text"), read, kwargs.pop("source", GEMINI), *args, **kwargs)


DOUBLE_2027 = "2027-01-01"
CATALOG = (
    # --- Claude (language models; they also see pictures)
    _claude("claude-fable-5-2", 8.00, 40.00, 0.20),
    _claude("claude-mythos-5-2", 8.00, 40.00, 0.20),
    _claude("claude-fable-5-1", 10.00, 50.00),
    _claude("claude-fable-5", 10.00, 50.00),
    _claude("claude-opus-5-5", 4.00, 20.00, 0.20),
    _claude("claude-opus-5", 5.00, 25.00),
    _claude("claude-opus-4-8", 5.00, 25.00),
    _claude("claude-opus-4-7", 5.00, 25.00),
    _claude("claude-opus-4-6", 5.00, 25.00),
    _claude("claude-sonnet-5-5", 2.00, 10.00, 0.10),
    _claude("claude-sonnet-5", 2.00, 10.00),
    _claude("claude-sonnet-4-6", 3.00, 15.00),
    _claude("claude-haiku-5-5", 0.10, 0.50, long_above=100_000, long_input=0.50, long_output=2.50),
    _claude("claude-haiku-4-5", 1.00, 5.00),
    # --- OpenAI. Above 272,000 input tokens these models cost more; the page does not give the long prices in its
    # table, so Cutroom counts such a request at twice the price (owner to confirm; a plan stays far below that).
    _openai("gpt-5-mini", 0.25, 2.00, 0.025),
    _openai("gpt-5", 1.25, 10.00, 0.125),
    _openai("gpt-5-nano", 0.05, 0.40, 0.005),
    _openai("gpt-5.1", 1.25, 10.00, 0.125),
    _openai("gpt-5.2", 1.75, 14.00, 0.175),
    _openai("gpt-5.2-pro", 21.00, 168.00),
    _openai("gpt-5.4", 2.50, 15.00, 0.25, 272_000, 5.00, 30.00),
    _openai("gpt-5.4-mini", 0.75, 4.50, 0.075),
    _openai("gpt-5.4-nano", 0.20, 1.25, 0.02),
    _openai("gpt-5.4-pro", 30.00, 180.00, None, 272_000, 60.00, 360.00),
    _openai("gpt-5.5", 5.00, 30.00, 0.50, 272_000, 10.00, 60.00),
    _openai("gpt-5.5-pro", 30.00, 180.00, None, 272_000, 60.00, 360.00),
    _openai("gpt-5.6-sol", 4.00, 20.00, 0.40, note="A promotional price until 30 November 2026 (the page)."),
    _openai("gpt-5.6-terra", 2.00, 12.00, 0.20),
    _openai("gpt-5.6-luna", 0.20, 1.20, 0.02),
    _m("openai", "gpt-image-2", "image", "2026-11-13", GPT_IMAGE,
       units=(("image", 0.053), ("image_low", 0.006), ("image_high", 0.211)), released="2026-04-21",
       note="Billed by tokens; these are about the prices of one 1024 x 1024 picture (a third-party page, "
            "unverified)."),
    _m("openai", "gpt-transcribe", "speech", "2026-11-13", OPENAI_SPEECH, units=(("audio_hour", 0.27),),
       note="$0.0045 a minute (reported, unverified)."),
    _m("openai", "whisper-1", "speech", "2026-11-13", OPENAI_SPEECH, units=(("audio_hour", 0.36),),
       retired="2027-02-26", replacement="gpt-transcribe",
       note="The removal date is reported, not read on OpenAI's own page (unverified)."),
    _m("openai", "gpt-4o-transcribe", "speech", "2026-11-13", OPENAI_SPEECH, retired="2027-02-26",
       replacement="gpt-transcribe", note="The removal date is reported (unverified)."),
    _m("openai", "sora-2", "video", "2026-11-13", SORA_SHUTDOWN, retired="2026-09-24",
       replacement="gemini-omni-1.2-flash",
       note="OpenAI shut the Sora 2 API (Sora 2 Pro too); its replacement is Google's video model, on a Gemini "
            "key."),
    # --- Gemini (Google): language models. The 13 November rows were read again by the research (report 07).
    _gemini("gemini-3.8-flash", 0.75, 3.75, read="2026-11-13", changes=(Change(DOUBLE_2027, 1.50, 7.50),)),
    _gemini("gemini-3.6-flash", 0.75, 3.75, changes=(Change(DOUBLE_2027, 1.50, 7.50),)),
    _gemini("gemini-3-flash-preview", 0.50, 3.00),
    _gemini("gemini-2.5-flash", 0.30, 2.50),
    _gemini("gemini-3.1-pro-preview", 2.00, 12.00, None, 200_000, 4.00, 18.00, read="2026-11-13"),
    _gemini("gemini-2.5-pro", 1.25, 10.00, None, 200_000, 2.50, 15.00),
    _gemini("gemini-3.5-flash-lite", 0.30, 2.50, read="2026-11-13"),
    _gemini("gemini-3.1-flash-lite", 0.25, 1.50, read="2026-11-13"),
    _gemini("gemini-2.5-flash-lite", 0.10, 0.40),
    _gemini("gemini-4-hydrogen", 1.50, 7.50, read="2026-11-13", note=UNVERIFIED_ID),
    _gemini("gemini-4-carbon", 2.00, 10.00, read="2026-11-13", changes=(Change("2026-12-01", 4.00, 20.00),),
            note="Doubles on 1 December 2026. " + UNVERIFIED_ID),
    _gemini("gemini-4-argon", 2.00, 10.00, read="2026-11-13", changes=(Change("2026-12-01", 4.00, 20.00),),
            note="Doubles on 1 December 2026. " + UNVERIFIED_ID),
    # Gemini voices (text to speech): token prices of the text in and the audio out, and the hour of audio.
    _gemini("gemini-3.8-flash-tts", 0.50, 9.00, kind="voice", read="2026-11-13", units=(("audio_hour", 0.81),),
            changes=(Change(DOUBLE_2027, 1.00, 18.00, (("audio_hour", 1.62),)),),
            note="About $0.00225 for 10 s of speech; doubles from 1 January 2027 (counted for the text too, to "
                 "count high). Urdu support not confirmed."),
    _gemini("gemini-3.8-flash-lite-tts", 0.50, 6.00, kind="voice", read="2026-11-13",
            units=(("audio_hour", 0.54),), changes=(Change(DOUBLE_2027, 1.00, 12.00, (("audio_hour", 1.08),)),),
            note="About $0.0015 for 10 s; 'doubles in 2027' - the date 1 January 2027 is assumed."),
    _gemini("gemini-2.5-flash-preview-tts", kind="voice", read="2026-11-13", source=GEMINI_SHUTDOWNS,
            retired="2026-11-17", replacement="gemini-3.8-flash-tts",
            note="'The older preview TTS ids shut 17 Nov 2026' (report 03); the ids themselves are unverified."),
    _gemini("gemini-2.5-pro-preview-tts", kind="voice", read="2026-11-13", source=GEMINI_SHUTDOWNS,
            retired="2026-11-17", replacement="gemini-3.8-flash-tts",
            note="As gemini-2.5-flash-preview-tts (the id is unverified)."),
    # Gemini pictures (per picture).
    _gemini("gemini-nano-banana-2.1", kind="image", read="2026-11-13", released="2026-10-06",
            units=(("image", 0.034), ("image_2k", 0.050), ("image_4k", 0.113)),
            note="Nano Banana 2.1, Google's replacement for Imagen 4; half price in batch."),
    _gemini("gemini-3.1-flash-image", kind="image", read="2026-11-13",
            units=(("image", 0.067), ("image_2k", 0.101), ("image_4k", 0.151)),
            note="Nano Banana 2 in report 07. " + UNVERIFIED_ID),
    _gemini("gemini-3.1-flash-lite-image", kind="image", read="2026-11-13", units=(("image", 0.034),),
            note="Nano Banana 2 Lite in report 07. " + UNVERIFIED_ID),
    _gemini("gemini-3-pro-image", kind="image", read="2026-11-13",
            units=(("image", 0.134), ("image_2k", 0.134), ("image_4k", 0.24)),
            note="Nano Banana Pro: the best text in pictures. " + UNVERIFIED_ID),
    _gemini("gemini-2.5-flash-image", kind="image", read="2026-11-13", source=GEMINI_SHUTDOWNS,
            units=(("image", 0.039),), retired="2027-03-15", replacement="gemini-nano-banana-2.1",
            note="The first 'Nano Banana'."),
    _gemini("imagen-4", kind="image", read="2026-11-13", source=GEMINI_SHUTDOWNS, retired="2026-08-17",
            replacement="gemini-nano-banana-2.1", note="Imagen 4, Ultra and Fast (every imagen-4 id)."),
    # Gemini video.
    _gemini("gemini-omni-1.2-flash", 0.0, 12.00, kind="video", read="2026-11-13", released="2026-11-05",
            units=(("second", 0.07), ("second_360p", 0.02)),
            note="3 to 15 s clips with sound. The 360p price is Runway's (Google's own 360p price unverified)."),
    _gemini("gemini-omni-1.1-flash", kind="video", read="2026-11-13", source=GEMINI_SHUTDOWNS,
            retired="2026-12-03", replacement="gemini-omni-1.2-flash"),
    _gemini("veo-3.1", kind="video", read="2026-11-13", source=GEMINI_SHUTDOWNS, retired="2026-10-22",
            replacement="gemini-omni-1.2-flash",
            note="The Veo 3.1, Fast and Lite preview ids on the Gemini API (Vertex and Runway still sell Veo)."),
    # --- ElevenLabs (voice per 1 000 characters, speech to text per hour).
    _m("elevenlabs", "eleven_v3", "voice", "2026-11-13", ELEVENLABS, units=(("1k_chars", 0.08),),
       note="Lists Urdu and Arabic. The Free plan is not for commercial use."),
    _m("elevenlabs", "eleven_v4", "voice", "2026-11-13", ELEVENLABS, units=(("1k_chars", 0.08),),
       note="ElevenLabs' newest; its languages are unverified. " + UNVERIFIED_ID),
    _m("elevenlabs", "eleven_multilingual_v2", "voice", "2026-11-13", ELEVENLABS, units=(("1k_chars", 0.08),),
       note="No Urdu."),
    _m("elevenlabs", "eleven_v4_turbo", "voice", "2026-11-13", ELEVENLABS, units=(("1k_chars", 0.04),),
       note=UNVERIFIED_ID),
    _m("elevenlabs", "eleven_flash_v2_5", "voice", "2026-11-13", ELEVENLABS, units=(("1k_chars", 0.04),)),
    _m("elevenlabs", "eleven_turbo_v2_5", "voice", "2026-11-13", ELEVENLABS, units=(("1k_chars", 0.04),)),
    _m("elevenlabs", "scribe_v3", "speech", "2026-11-13", ELEVENLABS, units=(("audio_hour", 0.20),),
       note=UNVERIFIED_ID),
    # --- Speech to text elsewhere.
    _m("groq", "whisper-large-v3-turbo", "speech", "2026-10-31", SOURCES["groq"][1], units=(("audio_hour", 0.04),),
       note="The same model as local Whisper, about 200 times real time."),
    _m("deepgram", "nova-3", "speech", "2026-11-13", SOURCES["deepgram"][1], units=(("audio_hour", 0.26),),
       note="$0.0043 a minute (reported, unverified); $200 of free credit at sign-up."),
)

# Names the price pages do not list, counted as the model they most likely are (owner to confirm).
ALIASES = {
    "gemini-flash-latest": ("gemini-3.8-flash", "Google's price page does not list 'gemini-flash-latest'; Cutroom "
                                                "counts it as the newest Flash, gemini-3.8-flash (owner to confirm)."),
}


# ----------------------------------------------------------------------------- helpers
def _today(today: str | None) -> str:
    return str(today or time.strftime("%Y-%m-%d"))


MONTHS = ("January", "February", "March", "April", "May", "June", "July", "August", "September", "October",
          "November", "December")


def date_words(date: str) -> str:
    """"2026-10-22" -> "22 October 2026"."""
    try:
        year, month, day = (int(part) for part in str(date).split("-"))
        return f"{day} {MONTHS[month - 1]} {year}"
    except (ValueError, IndexError):
        return str(date)


def rows(provider: str | None = None, kind: str | None = None) -> list:
    return [row for row in CATALOG if (provider is None or row.provider == provider)
            and (kind is None or row.kind == kind)]


def find(model_id: str, provider: str | None = None) -> Model | None:
    """The row of ``model_id`` (case does not matter, "models/" dropped): the exact id, else the longest listed id
    the name starts with (a dated snapshot, "-preview", "imagen-4.0-generate-001"), else None."""
    name = str(model_id or "").strip().lower().removeprefix("models/")
    if not name:
        return None
    candidates = rows(provider)
    for row in candidates:
        if row.id == name:
            return row
    known = sorted((row for row in candidates if name.startswith(row.id)), key=lambda row: len(row.id),
                   reverse=True)
    return known[0] if known else None


def is_retired(row: Model | None, today: str | None = None) -> bool:
    return bool(row is not None and row.retired and _today(today) >= row.retired)


def current(model_id: str, today: str | None = None, provider: str | None = None) -> tuple:
    """(the row to use, a plain sentence or ""): the model's own row while it works; the replacement's row (followed
    to one that works) once it has stopped, with a sentence saying so; a warning when a stop date is announced;
    (None, a sentence) for a model the table does not know."""
    today = _today(today)
    row = find(model_id, provider)
    if row is None:
        return None, f"'{model_id}' is not in Cutroom's model table (checked {CHECKED})."
    if not row.retired:
        return row, ""
    if today < row.retired:
        return row, (f"{model_id} stops working on {date_words(row.retired)}; "
                     f"{row.replacement or 'no replacement is named'} replaces it.")
    seen, use = {row.id}, row
    while is_retired(use, today) and use.replacement and use.replacement not in seen:
        seen.add(use.replacement)
        follow = find(use.replacement)
        if follow is None:
            break
        use = follow
    if is_retired(use, today) or use is row:
        return None, f"{model_id} stopped working on {date_words(row.retired)} and has no working replacement."
    return use, (f"{model_id} stopped working on {date_words(row.retired)}; Cutroom uses {use.id} instead.")


def price(model_id: str, unit: str, today: str | None = None, provider: str | None = None) -> float | None:
    """The price of ``unit`` for ``model_id`` on ``today``: "input" / "output" in US dollars per million tokens,
    or a UNITS name in US dollars per unit. None when the model is unknown, has stopped working on that date, or
    has no price for the unit. Announced changes apply from their date."""
    today = _today(today)
    row = find(model_id, provider)
    if row is None or is_retired(row, today):
        return None
    values = {"input": row.input, "output": row.output, **row.unit_prices()}
    for change in sorted(row.changes, key=lambda item: item.date):
        if today >= change.date:
            if change.input is not None:
                values["input"] = change.input
            if change.output is not None:
                values["output"] = change.output
            values.update(dict(change.units))
    value = values.get(unit)
    if value is None or (unit in TOKEN_UNITS and not value):
        return None
    return float(value)


def next_change(model_id: str, today: str | None = None, provider: str | None = None) -> Change | None:
    """The next announced price change after ``today`` ("Gemini 3.8 Flash doubles on 1 January 2027")."""
    today = _today(today)
    row = find(model_id, provider)
    if row is None:
        return None
    later = [change for change in row.changes if change.date > today]
    return min(later, key=lambda change: change.date) if later else None


# ----------------------------------------------------------------------------- choosing
_KIND_WORDS = {"image": ("image", "imagen", "banana"), "video": ("veo", "omni", "video", "sora"),
               "voice": ("tts",), "speech": ("transcribe", "whisper", "scribe", "nova")}


def _guess_kind(name: str) -> str:
    for kind, words in _KIND_WORDS.items():
        if any(word in name for word in words):
            return kind
    return "text"


def _version(name: str) -> tuple:
    """The numbers in an id, for ordering ids the table does not know: "gemini-3.1-flash-image" -> (3, 1)."""
    return tuple(int(part) for part in re.findall(r"\d+", name)[:4])


def pick_newest(kind: str, available_ids, today: str | None = None) -> str:
    """The id to use for ``kind`` among ``available_ids`` (what a key lists, "models/" allowed): never a model that
    has stopped working. Rows of this table come first - one with no stop date before one that stops later, then
    the newest release - so its price is known; an id the table does not know (or knows as another kind) is
    taken only when no listed one fits, the highest version number first. "" when nothing fits."""
    today = _today(today)
    known, unknown = [], []
    for raw in available_ids or ():
        listed = str(raw or "").strip().removeprefix("models/")
        if not listed:
            continue
        row = find(listed)
        if row is not None and is_retired(row, today):
            continue
        if row is not None and row.kind == kind:
            known.append((listed, row))
        elif _guess_kind(listed.lower()) == kind:
            unknown.append(listed)
    if known:
        # No stop date first, then the newest release (an unknown release date last), then the version number.
        best_retiring = min(bool(item[1].retired) for item in known)
        pool = [item for item in known if bool(item[1].retired) == best_retiring]
        pool.sort(key=lambda item: (item[1].released or "0000", _version(item[1].id), -len(item[0])), reverse=True)
        return pool[0][0]
    if unknown:
        return max(unknown, key=lambda name: (_version(name), -len(name)))
    return ""


def retirements(today: str | None = None) -> list:
    """Every model with a stop date, the stopped ones first: [{"id", "provider", "kind", "retired", "replacement",
    "stopped", "words"}]."""
    today = _today(today)
    listed = []
    for row in sorted((row for row in CATALOG if row.retired), key=lambda row: row.retired):
        stopped = today >= row.retired
        verb = "stopped working on" if stopped else "stops working on"
        listed.append({"id": row.id, "provider": row.provider, "kind": row.kind, "retired": row.retired,
                       "replacement": row.replacement, "stopped": stopped,
                       "words": f"{row.id} {verb} {date_words(row.retired)}"
                                + (f"; {row.replacement} replaces it." if row.replacement else ".")})
    return listed


# ----------------------------------------------------------------------------- the owner's saved choices
def migrate_choices(settings: dict, today: str | None = None) -> tuple:
    """(settings with every retired model id replaced, [a sentence per replacement]) for the shape of
    <data>/ai/settings.json: {"tasks": {task: {"provider", "model", "endpoint"}}, "sides": {side: {...}}}. A model
    the table does not know, or one still working, is left as it was. The input is not changed."""
    today = _today(today)
    data = json.loads(json.dumps(settings if isinstance(settings, dict) else {}))
    messages = []
    for group in ("tasks", "sides"):
        entries = data.get(group)
        if not isinstance(entries, dict):
            continue
        for name, choice in entries.items():
            if not isinstance(choice, dict) or not str(choice.get("model") or "").strip():
                continue
            model = str(choice["model"]).strip()
            # Only the provider's own rows: a local model's name is never taken for a paid one.
            row = find(model, str(choice.get("provider") or "")) if choice.get("provider") else None
            if not is_retired(row, today):
                continue
            use, _words = current(model, today)
            if use is None or use.provider != row.provider:
                messages.append(f"The model {model} saved for '{name}' stopped working on "
                                f"{date_words(row.retired)}; choose another one in Model Settings.")
                continue
            choice["model"] = use.id
            if group == "tasks":
                messages.append(f"The model {model} saved for '{name}' stopped working on "
                                f"{date_words(row.retired)}; Cutroom now uses {use.id}.")
    return data, messages


def migrate_settings_file(data_dir, today: str | None = None) -> list:
    """Replace retired model ids in <data_dir>/ai/settings.json (written whole, only when something changed);
    the sentences to show in the status line. A missing or unreadable file changes nothing."""
    path = Path(data_dir) / "ai" / "settings.json"
    try:
        settings = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    if not isinstance(settings, dict):
        return []
    changed, messages = migrate_choices(settings, today)
    if changed != settings:
        temporary = path.with_name("settings.json.tmp")
        temporary.write_text(json.dumps(changed, indent=1), encoding="utf-8")
        os.replace(temporary, path)
    return messages


__all__ = ["ALIASES", "CATALOG", "CHECKED", "Change", "KINDS", "Model", "SOURCES", "UNITS", "current",
           "date_words", "find", "is_retired", "migrate_choices", "migrate_settings_file", "next_change",
           "pick_newest", "price", "retirements", "rows"]
