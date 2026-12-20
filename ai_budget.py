"""Local / Paid / Mixed AI for each video, with a budget in US dollars (the owner's decisions X7, R18, P01 and P02
of 12 November 2026).

  The mode   Every video (a project) has its own: "local" (only models on this PC), "paid" (the chosen paid
             provider for every AI task) or "mixed" (the paid provider for the heavy thinking, this PC for the
             rest). Auto Edit asks it at the first action on a project that has none, with "Use this every time"
             (AISettings.mode_default); Auto Edit > Model Settings > Advanced changes it later. With no paid provider
             connected there is nothing to choose: the video uses Local AI and nothing is asked (P01: "limited to
             connected choices").
  Where      <data>/ai/budgets/<project id>.json (VideoLedger), not the project file: money spent is a fact, not an
             edit - an undo, Revert or "do not save" must not erase it, and a project sent to someone else must not
             carry the owner's spending or budget. No schema change is needed.
  Routing    routed_side(task, mode), the one table (MIXED_PAID): in Mixed the plans ("plan", which includes the
             Daily Short - Cutroom's Shorts selection), vision ("vision"), Shorts ranking ("rank", kept for the
             ranker that is still to come) and the team's Director, Editor and Graphics members go to the paid
             provider; the Captions and Audio members (simple edits from the transcript and the sound
             measurements) and every other task stay on this PC. Transcription, pauses and loudness never use a
             language model at all: they always run on this PC.
  Prices     PRICES, built from the one dated model table model_catalog.CATALOG (each row: its date read, its
             source, its stop date and replacement, its announced price changes) - PRICES_CHECKED, PRICE_SOURCES.
             A model that is not in it is counted at the provider's highest listed price, and the estimate says so
             in words - never a silent guess. A model that has stopped working is counted as its replacement, with
             one plain sentence. Unit prices (a picture, a second of video, an hour of audio, 1 000 characters):
             Price.units, unit_price(), unit_cost(), estimate_units() - one Estimate the Guard checks the same way.
  Estimate   estimate() before every paid request, from its size: the characters of the system text, the prompt
             and the schema (count_tokens: about 3 English characters a token, every other character a token of
             its own - Urdu and Arabic cost more), IMAGE_TOKENS per picture, and two answers - a likely one
             (LIKELY_OUTPUT) and the longest Cutroom allows (ai_providers.PAID_OUTPUT_CAP). estimate_requests():
             a whole job's requests before any prompt is written (the summary before a heavy job, R46).
  Budget     Guard.before(): when what was spent plus the request's LONGEST possible cost would pass the video's
             budget, it stops before anything is sent and asks the owner - approve this one, raise the budget,
             switch this video to Local, or cancel; without anyone to ask (a background job) it stops. So Cutroom
             never spends past the budget by itself. Guard.after() adds what the request really cost, from the
             tokens the provider reports (cache reads at their price), or from the estimate when it reports none.
  Languages  The owner's answer R14 (decision 52): the languages of a video's titles and of its captions are asked
             with the mode, in the same one-time question. VideoLedger keeps them beside the mode
             ("title_languages", "caption_languages"; file version 2 - an older file loads with none chosen) and
             languages() gives them, or until they are chosen the defaults (default_languages: the spoken language
             first, then the owner's usual Urdu and English). Quran verse captions keep their own verified sources
             whatever is chosen: they are never machine-translated (caption_translate.py).
"""

from __future__ import annotations

from dataclasses import dataclass
import hashlib
import json
import math
import os
from pathlib import Path
import re
import threading
import time

import model_catalog

MODES =("local", "paid", "mixed")
MODE_TITLES = {"local": "Local", "paid": "Paid", "mixed": "Mixed"}
MODE_WORDS = {
    "local": "Local: only AI on this PC. Nothing leaves the PC and nothing costs money.",
    "paid": "Paid: the paid AI does every AI task of this video, within the budget.",
    "mixed": ("Mixed: the paid AI plans the edit, chooses the Shorts and looks at the pictures; this PC does the "
              "transcript, the pauses, the sound and the simple edits (captions and audio)."),
}
DEFAULT_BUDGET_USD = 1.00
MAX_BUDGET_USD = 1000.0

# Mixed: the tasks that go to the paid provider; every other task stays on this PC.
MIXED_PAID = frozenset({"plan", "vision", "rank", "role:director", "role:editor", "role:graphics"})


def routed_side(task: str, mode: str) -> str:
    """ "local" or "paid": where ``task`` runs for a video in ``mode`` (see the table above)."""
    if mode == "paid":
        return "paid"
    if mode == "mixed" and task in MIXED_PAID:
        return "paid"
    return "local"


# ----------------------------------------------------------------------------- prices
@dataclass(frozen=True)
class Price:
    input: float                 # US dollars per million input tokens
    output: float                # US dollars per million output tokens (thinking included)
    cache_read: float | None = None   # per million input tokens read from the provider's cache (None: 10 % of input)
    long_above: int = 0          # input tokens above which the long prices apply (0: no long prices)
    long_input: float = 0.0
    long_output: float = 0.0
    later: tuple = ()            # (from "YYYY-MM-DD", input, output): a price change the provider announced
    units: tuple = ()            # ((unit, US dollars), ...): model_catalog.UNITS prices as listed (no date applied)


# The token prices' check (the 13 November research re-read some Gemini rows; each row keeps its own date).
PRICES_CHECKED = "2026-11-12"
PRICE_SOURCES = {provider: words for provider, (words, _url) in model_catalog.SOURCES.items()}
CACHE_WRITE = 1.25  # Anthropic charges a cache write at 1.25 times the input price (Cutroom asks for no caching).


def _price_of(row) -> Price:
    later = next(((change.date, change.input if change.input is not None else row.input,
                   change.output if change.output is not None else row.output)
                  for change in row.changes if change.input is not None or change.output is not None), ())
    return Price(row.input, row.output, row.cache_read, row.long_above, row.long_input, row.long_output, later,
                 tuple(row.units))


def _token_prices() -> dict:
    """{provider: {model: Price}} for every row billed by tokens (pictures and video seconds alone are not)."""
    table: dict[str, dict] = {}
    for row in model_catalog.CATALOG:
        if row.input or row.output:
            table.setdefault(row.provider, {})[row.id] = _price_of(row)
    return table


PRICES = _token_prices()
# Names the price pages do not list, counted as the model they most likely are (owner to confirm).
ALIASES = model_catalog.ALIASES


def _retired_note(provider_id: str, name: str, when: str) -> tuple[str, str]:
    """(the name to price, a sentence) for a model that stopped working on ``when``; (name, "") otherwise."""
    row = model_catalog.find(name, provider_id)
    if not model_catalog.is_retired(row, when):
        return name, ""
    use, words = model_catalog.current(name, when, provider_id)
    if use is not None and use.provider == provider_id:
        return use.id, words + " Its price is counted."
    return name, words


def price_for(provider_id: str, model: str, when: str | None = None) -> tuple[Price, str]:
    """(the price of ``model`` at ``provider_id`` on the date ``when`` (today when not given), a sentence when the
    price is not the listed one: an alias, a model that stopped working, a model the table does not know, a long
    request, a price change)."""
    table = PRICES.get(provider_id)
    if not table:
        return Price(0.0, 0.0), ""  # A provider on this PC costs nothing.
    name = (model or "").strip().lower()
    note = ""
    if name in ALIASES:
        name, note = ALIASES[name]
    today = when or time.strftime("%Y-%m-%d")
    name, retired = _retired_note(provider_id, name, today)
    note = " ".join(part for part in (note, retired) if part)
    price = table.get(name)
    if price is None:
        # Dated snapshot names ("claude-opus-4-5-20251101", "gemini-2.5-flash-002"): the longest known prefix.
        known = sorted((key for key in table if name.startswith(key)), key=len, reverse=True)
        if known:
            price = table[known[0]]
    if price is None:
        price = max(table.values(), key=lambda entry: (entry.output, entry.input))
        note = (f"'{model or '(no model)'}' is not in Cutroom's price table (checked {PRICES_CHECKED}), so it is "
                f"counted at the highest listed price of this provider (${price.input:g} / ${price.output:g} a "
                "million tokens). Check the price on the provider's page.")
    if price.later and today >= price.later[0]:
        price = Price(price.later[1], price.later[2], price.cache_read)
    return price, note


def unit_price(provider_id: str, model: str, unit: str, when: str | None = None) -> tuple[float, str]:
    """(US dollars for one ``unit`` of ``model`` on the date ``when`` - model_catalog.UNITS: "image", "second",
    "audio_hour", "1k_chars"... - a sentence when it is not the listed price). A model that stopped working is
    counted as its replacement; a model or unit the table does not know at the highest price this provider lists
    for that unit (said in words); a provider on this PC costs nothing."""
    if unit not in model_catalog.UNITS:
        raise ValueError(f"Unknown price unit '{unit}': one of {', '.join(model_catalog.UNITS)}.")
    listed = [row for row in model_catalog.rows(provider_id) if unit in row.unit_prices()]
    if not model_catalog.rows(provider_id):
        return 0.0, ""
    today = when or time.strftime("%Y-%m-%d")
    name, note = _retired_note(provider_id, (model or "").strip().lower(), today)
    value = model_catalog.price(name, unit, today, provider_id)
    if value is not None:
        return value, note
    if not listed:
        raise ValueError(f"Cutroom's price table has no price for {model_catalog.UNITS[unit]} at '{provider_id}'.")
    highest = max(listed, key=lambda row: row.unit_prices()[unit])
    value = model_catalog.price(highest.id, unit, today, provider_id) or highest.unit_prices()[unit]
    words = (f"'{model or '(no model)'}' has no price for {model_catalog.UNITS[unit]} in Cutroom's table (checked "
             f"{model_catalog.CHECKED}), so it is counted at the highest listed price of this provider "
             f"({usd(value)}). Check the price on the provider's page.")
    return value, " ".join(part for part in (note, words) if part)


def unit_cost(provider_id: str, model: str, unit: str, amount: float, when: str | None = None) -> float:
    """US dollars for ``amount`` units (6 pictures, 8 seconds, 0.5 hours of audio, 12.4 thousand characters)."""
    value, _note = unit_price(provider_id, model, unit, when)
    return value * max(0.0, float(amount or 0.0))


def cost(provider_id: str, model: str, input_tokens: int, output_tokens: int, *, cache_read: int = 0,
         cache_write: int = 0) -> float:
    """US dollars for one request. ``input_tokens`` counts every input token (cache reads and writes included)."""
    price, _note = price_for(provider_id, model)
    rate_in, rate_out = price.input, price.output
    if price.long_above and input_tokens > price.long_above:
        rate_in, rate_out = price.long_input, price.long_output
    cached = max(0, min(int(cache_read), int(input_tokens)))
    written = max(0, min(int(cache_write), int(input_tokens) - cached))
    plain = max(0, int(input_tokens) - cached - written)
    read_rate = price.cache_read if price.cache_read is not None else rate_in * 0.1
    total = (plain * rate_in + cached * read_rate + written * rate_in * CACHE_WRITE
             + max(0, int(output_tokens)) * rate_out)
    return total / 1_000_000


# ----------------------------------------------------------------------------- estimates
IMAGE_TOKENS = 1800      # A picture of at most 1024 pixels on the long side, counted high for every provider.
REQUEST_TOKENS = 50      # The framing of a request (roles, the request's own fields).
LIKELY_OUTPUT = 4000     # A plan's answer, its thinking included, as it usually is.


def count_tokens(text: str) -> int:
    """Tokens of ``text``, counted high: about 3 English (ASCII) characters a token and every other character -
    Urdu, Arabic, Hindi - a token of its own."""
    text = text or ""
    plain = len(text.encode("ascii", "ignore"))
    return math.ceil(plain / 3) + (len(text) - plain)


@dataclass(frozen=True)
class Estimate:
    provider: str
    model: str
    task: str
    input_tokens: int
    likely_output: int
    most_output: int
    likely_usd: float
    most_usd: float
    note: str = ""
    unit: str = ""           # A unit-priced request (estimate_units): the unit and how many; exact, not a guess.
    amount: float = 0.0

    def words(self) -> str:
        if self.unit:
            return f"about {usd(self.likely_usd)} ({self.amount:g} x {model_catalog.UNITS[self.unit]})"
        return f"about {usd(self.likely_usd)} (at most {usd(self.most_usd)} if the answer is as long as allowed)"


def usd(value: float) -> str:
    """Dollars in words for the owner: $0.0042 -> "$0.004", $0.153 -> "$0.15", 0 -> "$0.00"."""
    value = float(value or 0.0)
    if 0 < value < 0.01:
        return f"${value:.3f}"
    return f"${value:.2f}"


def estimate(provider_id: str, model: str, system: str, prompt: str, schema=None, *, images=None,
             task: str = "plan") -> Estimate:
    """The cost of one request before it is sent (see the module's text)."""
    from ai_providers import PAID_OUTPUT_CAP
    schema_text = json.dumps(schema, ensure_ascii=False) if schema else ""
    tokens = (count_tokens(system) + count_tokens(prompt) + count_tokens(schema_text) + REQUEST_TOKENS
              + IMAGE_TOKENS * len(list(images or [])))
    _price, note = price_for(provider_id, model)
    likely = min(LIKELY_OUTPUT, PAID_OUTPUT_CAP)
    return Estimate(provider_id, model, task, tokens, likely, PAID_OUTPUT_CAP,
                    cost(provider_id, model, tokens, likely), cost(provider_id, model, tokens, PAID_OUTPUT_CAP),
                    note)


def estimate_requests(provider_id: str, model: str, input_tokens, *, tries: int = 1, task: str = "plan") -> Estimate:
    """The cost of a job's requests to one model before any prompt is written (the summary before a heavy job, R46):
    ``input_tokens`` holds each request's expected size. Likely: each request once with a usual answer
    (LIKELY_OUTPUT). At most: each request ``tries`` times (the first answer and its correction rounds), every
    answer as long as allowed (ai_providers.PAID_OUTPUT_CAP). A model on this PC costs nothing."""
    from ai_providers import PAID_OUTPUT_CAP
    sizes = [max(0, int(size)) for size in input_tokens]
    tries = max(1, int(tries))
    _price, note = price_for(provider_id, model)
    likely = min(LIKELY_OUTPUT, PAID_OUTPUT_CAP)
    return Estimate(provider_id, model, task, sum(sizes), likely * len(sizes), PAID_OUTPUT_CAP * len(sizes) * tries,
                    sum(cost(provider_id, model, size, likely) for size in sizes),
                    tries * sum(cost(provider_id, model, size, PAID_OUTPUT_CAP) for size in sizes), note)


def estimate_units(provider_id: str, model: str, unit: str, amount: float, *, task: str = "generate",
                   when: str | None = None) -> Estimate:
    """The cost of a unit-priced request (pictures, seconds of video, hours of audio, characters) before it is
    sent: the work is known, so the likely and the longest cost are the same. Guard.before / Guard.after take it
    like a token estimate."""
    value, note = unit_price(provider_id, model, unit, when)
    amount = max(0.0, float(amount or 0.0))
    return Estimate(provider_id, model, task, 0, 0, 0, value * amount, value * amount, note, unit, amount)


# ----------------------------------------------------------------------------- the video's languages (R14)
# The languages of titles and captions: YouTube's codes for the three the owner uses (owner question 14: Urdu,
# English, Arabic; no Hindi until he says). The order is the order of choice: the first is the main one.
LANGUAGES = {"ur": "Urdu", "en": "English", "ar": "Arabic"}
USUAL_LANGUAGES = ("ur", "en")   # The owner's usual pair: Urdu, then English.
LANGUAGE_KINDS = {"title": "title_languages", "caption": "caption_languages"}
# The ledger file's version. 1 (no "version"): the mode, the budget and the spending. 2 (14 November 2026): the
# title and caption languages (R14). An older file loads: its languages are not chosen yet.
LEDGER_VERSION = 2


def clean_languages(codes) -> list[str]:
    """``codes`` as a list of known language codes, in order, each once. ValueError for an unknown code or none."""
    if isinstance(codes, str):
        codes = [codes]
    if not isinstance(codes, (list, tuple)):
        raise ValueError("Give the languages as a list of codes: ur, en or ar.")
    found = []
    for code in codes:
        code = str(code or "").strip().lower()
        if code not in LANGUAGES:
            raise ValueError(f"Unknown language '{code}': one of {', '.join(LANGUAGES)} "
                             f"({', '.join(LANGUAGES.values())}).")
        if code not in found:
            found.append(code)
    if not found:
        raise ValueError("Choose at least one language.")
    return found


def _stored_languages(value) -> list[str] | None:
    try:
        return clean_languages(value) if value else None
    except ValueError:
        return None  # A damaged entry counts as not chosen: the video is asked again.


def default_languages(spoken: str | None = None) -> dict:
    """{"title": [...], "caption": [...]} before the owner chose: the spoken language first (the transcript's or the
    captions', when Cutroom knows it), then his usual Urdu and English."""
    first = [spoken] if spoken in LANGUAGES else []
    codes = list(dict.fromkeys(first + list(USUAL_LANGUAGES)))
    return {"title": list(codes), "caption": list(codes)}


def language_words(codes) -> str:
    """ "Urdu and English", "Urdu, English and Arabic" (the names of ``codes``, in order)."""
    names = [LANGUAGES[code] for code in codes if code in LANGUAGES]
    if len(names) < 2:
        return "".join(names)
    return ", ".join(names[:-1]) + " and " + names[-1]


# ----------------------------------------------------------------------------- the video's ledger
def _file_key(project_id: str) -> str:
    key = str(project_id or "")
    if re.fullmatch(r"[A-Za-z0-9_-]{1,80}", key):
        return key
    return "id-" + hashlib.sha256(key.encode("utf-8")).hexdigest()[:32]


def _budget(value, fallback: float = DEFAULT_BUDGET_USD) -> float:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return fallback
    if not math.isfinite(number) or number < 0:
        return fallback
    return round(min(number, MAX_BUDGET_USD), 2)


class VideoLedger:
    """<data>/ai/budgets/<project id>.json: a video's mode, its budget and what its paid requests cost. Written
    from the worker thread of a plan and read by the window, so every change is made under a lock and the file
    replaced whole."""
    KEEP = 500  # Requests kept in the file (the total is kept apart, so nothing is lost when old ones go).

    def __init__(self, data_dir):
        self.folder = Path(data_dir) / "ai" / "budgets"
        self._lock = threading.RLock()

    def _path(self, project_id: str) -> Path:
        return self.folder / f"{_file_key(project_id)}.json"

    def read(self, project_id: str) -> dict:
        """{"mode": "local" / "paid" / "mixed" or None (not chosen yet), "budget_usd", "spent_usd", "requests",
        "title_languages" / "caption_languages": [codes] or None (not chosen yet)}."""
        with self._lock:
            try:
                data = json.loads(self._path(project_id).read_text(encoding="utf-8"))
            except (OSError, ValueError):
                data = {}
        data = data if isinstance(data, dict) else {}
        mode = data.get("mode") if data.get("mode") in MODES else None
        requests = data.get("requests") if isinstance(data.get("requests"), list) else []
        return {"mode": mode, "budget_usd": _budget(data.get("budget_usd")),
                "spent_usd": max(0.0, float(data.get("spent_usd") or 0.0)), "requests": requests,
                "name": str(data.get("name") or ""), "chosen": str(data.get("chosen") or ""),
                **{key: _stored_languages(data.get(key)) for key in LANGUAGE_KINDS.values()}}

    def _write(self, project_id: str, data: dict) -> None:
        self.folder.mkdir(parents=True, exist_ok=True)
        path = self._path(project_id)
        temporary = path.with_suffix(".json.tmp")
        temporary.write_text(json.dumps({"version": LEDGER_VERSION, **data}, indent=1), encoding="utf-8")
        os.replace(temporary, path)

    def set_mode(self, project_id: str, mode: str, budget_usd=None, *, name: str = "",
                 languages: dict | None = None) -> dict:
        """Keep the video's mode (and its budget; ``languages``: {"title": [...], "caption": [...]} chosen in the
        same question, R14)."""
        if mode not in MODES:
            raise ValueError(f"Unknown AI mode '{mode}': one of {', '.join(MODES)}.")
        chosen = self._languages_given(languages)
        with self._lock:
            data = self.read(project_id)
            data["mode"] = mode
            if budget_usd is not None:
                data["budget_usd"] = _budget(budget_usd, data["budget_usd"])
            if name:
                data["name"] = name
            data.update(chosen)
            data["chosen"] = time.strftime("%Y-%m-%d %H:%M:%S")
            self._write(project_id, data)
            return data

    @staticmethod
    def _languages_given(languages: dict | None) -> dict:
        if languages is None:
            return {}
        if not isinstance(languages, dict) or not set(languages) <= set(LANGUAGE_KINDS):
            raise ValueError('Give the languages as {"title": [codes], "caption": [codes]}.')
        return {LANGUAGE_KINDS[kind]: clean_languages(codes) for kind, codes in languages.items()}

    def set_languages(self, project_id: str, titles=None, captions=None) -> dict:
        """Keep the languages of this video's titles and / or captions (lists of codes, the first is the main one);
        None keeps that kind as it is."""
        given = {kind: codes for kind, codes in (("title", titles), ("caption", captions)) if codes is not None}
        chosen = self._languages_given(given)
        with self._lock:
            data = self.read(project_id)
            data.update(chosen)
            self._write(project_id, data)
            return data

    def languages(self, project_id: str, spoken: str | None = None) -> dict:
        """{"title": [codes], "caption": [codes], "chosen": True when the owner chose both}: this video's languages,
        or the defaults (default_languages(spoken)) for a kind not chosen yet."""
        data = self.read(project_id)
        defaults = default_languages(spoken)
        found = {kind: data[key] or defaults[kind] for kind, key in LANGUAGE_KINDS.items()}
        found["chosen"] = all(data[key] for key in LANGUAGE_KINDS.values())
        return found

    def languages_summary(self, project_id: str, spoken: str | None = None) -> str:
        """The video's languages in words: "Titles in Urdu and English; captions in Urdu and English." """
        found = self.languages(project_id, spoken)
        words = f"Titles in {language_words(found['title'])}; captions in {language_words(found['caption'])}."
        return words if found["chosen"] else words + " (Not chosen yet: these are the usual ones.)"

    def set_budget(self, project_id: str, budget_usd) -> dict:
        with self._lock:
            data = self.read(project_id)
            data["budget_usd"] = _budget(budget_usd, data["budget_usd"])
            self._write(project_id, data)
            return data

    def record(self, project_id: str, entry: dict) -> float:
        """Add one paid request ({"usd", "provider", "model", "task", "input", "output", "measured"}); returns the
        video's new total."""
        with self._lock:
            data = self.read(project_id)
            data["spent_usd"] = round(data["spent_usd"] + max(0.0, float(entry.get("usd") or 0.0)), 6)
            data["requests"] = (data["requests"] + [{"at": time.strftime("%Y-%m-%d %H:%M:%S"), **entry}])[-self.KEEP:]
            self._write(project_id, data)
            return data["spent_usd"]

    def summary(self, project_id: str) -> str:
        """What was spent on this video, in words."""
        data = self.read(project_id)
        count = len(data["requests"])
        return (f"Spent on this video: {usd(data['spent_usd'])} of its {usd(data['budget_usd'])} budget"
                f" ({count} paid request{'' if count == 1 else 's'}).")


# ----------------------------------------------------------------------------- the stop at the budget
class BudgetStop(InterruptedError):
    """A paid request was not sent because it could pass the video's budget. An InterruptedError, so a running job
    ends as stopped (nothing more is sent, nothing is applied) rather than as a model failure, and a team member's
    own error handling does not swallow it. ``decision``: "cancel", "local" (the owner switched this video to
    Local) or "paused" (nobody to ask: a background job)."""

    def __init__(self, message: str, decision: str = "cancel"):
        super().__init__(message)
        self.decision = decision


ANSWERS = ("once", "raise", "local", "cancel")


class Guard:
    """The budget of one video for the paid requests of one Auto Edit action. ``ask(estimate, spent, budget) ->
    (answer, new budget or None)`` is the owner's answer (ANSWERS); None: nobody to ask (stop). ``token()``: the
    running job - after a stop, every later request of the same job stops at once without asking again."""

    def __init__(self, ledger: VideoLedger, project_id: str, *, ask=None, token=None, name: str = ""):
        self.ledger = ledger
        self.project_id = project_id
        self.ask = ask
        self.token = token or (lambda: None)
        self.name = name
        self._stopped = None   # (token, BudgetStop) after a stop
        self._lock = threading.Lock()

    def before(self, guess: Estimate) -> None:
        """Return when the request may be sent; raise BudgetStop otherwise (nothing is sent)."""
        with self._lock:  # Members of a team ask one at a time.
            if self._stopped is not None and self._stopped[0] is self.token():
                raise BudgetStop(str(self._stopped[1]), self._stopped[1].decision)
            while True:
                data = self.ledger.read(self.project_id)
                budget, spent = data["budget_usd"], data["spent_usd"]
                if spent + guess.most_usd <= budget + 1e-9:
                    return
                if self.ask is None:
                    self._stop(BudgetStop(
                        f"Paused at this video's budget: the next paid request ({guess.words()}) could pass "
                        f"{usd(budget)} ({usd(spent)} spent). Nothing was sent. Open the video and run the step "
                        "again to approve it, or raise the budget in Auto Edit > Model Settings.", "paused"))
                answer, value = self.ask(guess, spent, budget)
                if answer == "once":
                    return
                if answer == "raise" and value is not None and _budget(value, budget) > budget:
                    self.ledger.set_budget(self.project_id, value)
                    continue  # Checked again against the new budget.
                if answer == "local":
                    self.ledger.set_mode(self.project_id, "local", name=self.name)
                    self._stop(BudgetStop("This video now uses Local AI only; nothing more was sent to the paid "
                                          "service. Run the step again to continue on this PC.", "local"))
                self._stop(BudgetStop(f"Stopped at this video's budget of {usd(budget)} ({usd(spent)} spent); "
                                      "nothing more was sent and nothing was changed.", "cancel"))

    def _stop(self, error: BudgetStop):
        self._stopped = (self.token(), error)
        raise error

    def after(self, guess: Estimate, usage, answer=None) -> float:
        """Add what the request cost: the provider's own token counts when it gave them (``usage``: {"input",
        "output", optional "cache_read", "cache_write", "model"}), else the estimate with the answer's length."""
        measured = isinstance(usage, dict) and bool(usage.get("input") or usage.get("output"))
        model = guess.model
        if guess.unit and not measured:
            # Unit-priced work (pictures, seconds, hours, characters) costs what was estimated.
            return self.ledger.record(self.project_id, {
                "usd": round(guess.likely_usd, 6), "provider": guess.provider, "model": model, "task": guess.task,
                "unit": guess.unit, "amount": guess.amount, "measured": False,
                "estimate_usd": round(guess.likely_usd, 6)})
        if measured:
            model = str(usage.get("model") or guess.model)  # A server-side fallback bills its own model.
            spent = cost(guess.provider, model, int(usage.get("input") or 0), int(usage.get("output") or 0),
                         cache_read=int(usage.get("cache_read") or 0), cache_write=int(usage.get("cache_write") or 0))
            tokens_in, tokens_out = int(usage.get("input") or 0), int(usage.get("output") or 0)
        else:
            tokens_in = guess.input_tokens
            tokens_out = count_tokens(json.dumps(answer, ensure_ascii=False)) if answer is not None else 0
            spent = cost(guess.provider, guess.model, tokens_in, tokens_out)
        return self.ledger.record(self.project_id, {
            "usd": round(spent, 6), "provider": guess.provider, "model": model, "task": guess.task,
            "input": tokens_in, "output": tokens_out, "measured": measured,
            "estimate_usd": round(guess.likely_usd, 6)})


class GuardedProvider:
    """A paid provider with its video's budget: every complete_json is estimated and checked first (Guard.before)
    and counted after (Guard.after). Everything else is the provider's own (id, model, supports_images...)."""

    def __init__(self, provider, guard: Guard, provider_id: str, model: str, task: str = "plan"):
        self._provider = provider
        self._guard = guard
        self._provider_id = provider_id
        self._model = model
        self._task = task

    def __getattr__(self, name):
        if name == "_provider":
            raise AttributeError(name)
        return getattr(self._provider, name)

    @property
    def guard(self) -> Guard:
        return self._guard

    def complete_json(self, system, prompt, schema, **options):
        guess = estimate(self._provider_id, self._model, system, prompt, schema, images=options.get("images"),
                         task=self._task)
        self._guard.before(guess)
        try:
            self._provider.last_usage = None  # Only this request's usage is counted.
        except AttributeError:
            pass
        try:
            answer = self._provider.complete_json(system, prompt, schema, **options)
        except Exception:
            usage = getattr(self._provider, "last_usage", None)
            if isinstance(usage, dict) and (usage.get("input") or usage.get("output")):
                self._guard.after(guess, usage)  # Billed even though the answer could not be used.
            raise
        self._guard.after(guess, getattr(self._provider, "last_usage", None), answer)
        return answer


__all__ = ["ALIASES", "ANSWERS", "BudgetStop", "DEFAULT_BUDGET_USD", "Estimate", "Guard", "GuardedProvider",
           "IMAGE_TOKENS", "LANGUAGES", "LANGUAGE_KINDS", "LEDGER_VERSION", "LIKELY_OUTPUT", "MIXED_PAID", "MODES",
           "MODE_TITLES", "MODE_WORDS", "PRICES", "PRICES_CHECKED", "PRICE_SOURCES", "Price", "USUAL_LANGUAGES",
           "VideoLedger", "clean_languages", "cost", "count_tokens", "default_languages", "estimate",
           "estimate_requests", "estimate_units", "language_words", "price_for", "routed_side", "unit_cost",
           "unit_price", "usd"]
