"""What a heavy agent job will do, how long it may take on this PC and what AI it uses - shown once, before the job
starts (the owner's answer R46 of 14 November 2026, decision 55: "agents: free and local first; a heavy job shows a
one-time summary with the time and the AI credit estimate, he approves once, then it runs").

  The job     Complete Edit is the window's heavy agent job: the talk's pauses, an offline transcript, a plan by one
              planner or by the team (agent_runtime.run_team), the check and the edit, and with Direct Final Export
              the video file. Its summary is part of the Preview First / Direct Final Export question
              (auto_edit_ui.FinishChoiceDialog), so the owner answers once and nothing is asked in the middle of the
              chain. Resume Complete Edit asks its own question; the command line, MCP and the headless jobs
              (headless.JOB_KINDS) never ask - they write their own reports.
  The time    From what this PC measured (SpeedRecord, <data>/ai/job_speeds.json: the last KEEP runs of each kind -
              the pauses and the transcript per minute of sound, a plan per provider, model and team or not);
              without a measure, from simple rules and the length of the sound (the ROUGH_ numbers), and then the
              words say "rough guess".
  The AI      Local: free, nothing leaves the PC. Paid or Mixed: the plan's paid requests (one planner, or the
              team's members that the video's mode sends to the paid AI), priced by ai_budget.estimate_requests,
              beside what is left of the video's budget. The prompt's size: the median of this video's earlier paid
              plan requests (VideoLedger), otherwise a rough size from the transcript. Nothing paid is added here
              (decision 57: no new paid AI work until the owner decides about one shared AI brain) - it only shows.
  Not again   "Do not show this summary again" is kept per kind of job (SummaryChoice, <data>/ai/job_summaries.json).
"""

from __future__ import annotations

from dataclasses import dataclass, field
import json
import math
from pathlib import Path
import statistics
import threading

SPEEDS_FILE = "job_speeds.json"
CHOICES_FILE = "job_summaries.json"
KEEP = 5  # Measured runs kept per kind; the median is used.

# Rough rules, used only when this PC has not measured the kind yet (the words then say "rough guess").
ROUGH_PROBE_S_PER_MIN = 3.0       # FFmpeg reads the sound for its pauses much faster than it plays.
# Offline transcription, seconds of work per minute of speech, by the Whisper model's size. transcription.py's
# measures (30 s, base model, processor / RTX 2060): English 35 / 13 s a minute, Urdu 142 / 42 s a minute.
ROUGH_TRANSCRIBE_S_PER_MIN = {"tiny": 40.0, "base": 90.0, "small": 180.0, "turbo": 240.0, "medium": 360.0,
                              "large": 600.0}
ROUGH_TRANSCRIBE_DEFAULT = 180.0
# One plan: Cutroom's own model on the processor (9-13 tokens a second measured, ai_local.py), another model server
# on this PC (Ollama, LM Studio), a paid service.
ROUGH_PLAN_S = {"local": 480.0, "server": 180.0, "paid": 60.0}
ROUGH_TEAM_FACTOR = 4.0           # The Director, then up to four members.
ROUGH_APPLY_S = 10.0              # The check, the music of an Islamic video, the edit and its checkpoint.
ROUGH_EXPORT_S_PER_MIN = 60.0     # A final export in best quality (software encoding).
ROUGH_PROMPT_TOKENS = 5000        # A plan's instructions, commands, rules and project summary, without the words.
ROUGH_WORD_TOKENS_PER_MIN = 700   # The transcript of a minute of talk (Urdu: every letter is counted as a token).
MOST_TRANSCRIPT_TOKENS = 60000    # A paid plan sends at most 60 000 characters of transcript (CLOUD_TRANSCRIPT).


# ----------------------------------------------------------------------------- words
def time_words(seconds: float) -> str:
    """ "less than a minute", "about 1 minute", "about 25 minutes", "about 1 hour 10 minutes"."""
    seconds = max(0.0, float(seconds or 0.0))
    if seconds < 60:
        return "less than a minute"
    minutes = math.ceil(seconds / 60)
    if minutes < 60:
        return f"about {minutes} minute{'' if minutes == 1 else 's'}"
    hours, rest = divmod(int(5 * math.ceil(minutes / 5)), 60)
    return f"about {hours} hour{'' if hours == 1 else 's'}" + (f" {rest} minutes" if rest else "")


def _usd(value: float) -> str:
    from ai_budget import usd
    return usd(value)


# ----------------------------------------------------------------------------- measured speeds
class SpeedRecord:
    """What this PC measured: for each kind (probe, transcribe:<model>, plan:<provider>:<model>:<one|team>) the
    seconds per unit (a minute of sound, one plan) of its last KEEP runs. A file that cannot be read counts as
    nothing measured; one that cannot be written is left as it is (the estimate stays rough)."""

    def __init__(self, data_dir):
        self.path = Path(data_dir) / "ai" / SPEEDS_FILE
        self._lock = threading.Lock()

    def _read(self) -> dict:
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}
        return data if isinstance(data, dict) else {}

    def add(self, key: str, seconds: float, amount: float = 1.0) -> None:
        """One run of ``key``: ``seconds`` of work for ``amount`` units. Runs of no length are not counted."""
        try:
            seconds, amount = float(seconds), float(amount)
        except (TypeError, ValueError):
            return
        if not (seconds > 0 and amount > 0) or math.isinf(seconds) or math.isinf(amount):
            return
        with self._lock:
            data = self._read()
            rates = [value for value in data.get(key, []) if isinstance(value, (int, float)) and value > 0]
            data[key] = (rates + [round(seconds / amount, 3)])[-KEEP:]
            try:
                self.path.parent.mkdir(parents=True, exist_ok=True)
                temporary = self.path.with_suffix(".tmp")
                temporary.write_text(json.dumps(data, indent=1), encoding="utf-8")
                temporary.replace(self.path)
            except OSError:
                pass

    def rate(self, key: str) -> float | None:
        """The median seconds per unit of ``key``'s last runs; None when it was never measured."""
        rates = [value for value in self._read().get(key, []) if isinstance(value, (int, float)) and value > 0]
        return float(statistics.median(rates)) if rates else None


def plan_key(provider_id: str, model: str, team: bool) -> str:
    return f"plan:{provider_id}:{model}:{'team' if team else 'one'}"


def transcribe_key(model_name: str) -> str:
    return f"transcribe:{Path(str(model_name or '')).name}"


def rough_transcribe(model_name: str) -> float:
    """Rough seconds of offline transcription per minute of speech for the Whisper model file ``model_name``."""
    name = Path(str(model_name or "")).name.lower()
    if "turbo" in name:
        return ROUGH_TRANSCRIBE_S_PER_MIN["turbo"]
    return next((value for size, value in ROUGH_TRANSCRIBE_S_PER_MIN.items() if size in name),
                ROUGH_TRANSCRIBE_DEFAULT)


def rough_plan(provider_id: str, leaves_pc: bool, team: bool) -> float:
    """Rough seconds of one plan (a team's: ROUGH_TEAM_FACTOR plans)."""
    side = "paid" if leaves_pc else "local" if provider_id == "local" else "server"
    return ROUGH_PLAN_S[side] * (ROUGH_TEAM_FACTOR if team else 1.0)


# ----------------------------------------------------------------------------- the summary
@dataclass
class Part:
    words: str          # What runs, in words: "Make the transcript on this PC (12 minutes of speech)".
    seconds: float
    measured: bool | None  # From this PC's own runs; False: a rough guess; None: short and certain (no label).

    def line(self) -> str:
        label = {True: " (measured on this PC)", False: " (rough guess)"}.get(self.measured, "")
        return f"{self.words}: {time_words(self.seconds)}{label}."


@dataclass
class JobSummary:
    """A heavy job before it starts: its parts with their times, the AI it uses, and ``after`` - a part that runs
    only for one of the start question's answers (Direct Final Export's video file)."""
    kind: str
    parts: list = field(default_factory=list)
    ai: str = ""
    after: Part | None = None
    paid: bool = False

    @property
    def seconds(self) -> float:
        return sum(part.seconds for part in self.parts)

    @property
    def rough(self) -> bool:
        return any(part.measured is False for part in self.parts)

    def lines(self) -> list[str]:
        lines = [part.line() for part in self.parts]
        lines.append(f"In all: {time_words(self.seconds)} on this PC" + (" (a rough guess)." if self.rough else "."))
        if self.after is not None:
            lines.append(f"{self.after.words}: {time_words(self.after.seconds)} more"
                         + ("." if self.after.measured else " (rough guess)."))
        if self.ai:
            lines.append(self.ai)
        return lines

    def text(self) -> str:
        return "\n".join(self.lines())


def transcript_tokens(texts, talk_ms: int) -> tuple[int, bool]:
    """(tokens of the transcript a plan would read, measured): counted from ``texts`` (the talk's transcript lines)
    when there are any, else a rough size from the length of the talk."""
    from ai_budget import count_tokens
    text = " ".join(str(part) for part in texts or () if part)
    if text.strip():
        return min(count_tokens(text[:MOST_TRANSCRIPT_TOKENS]), MOST_TRANSCRIPT_TOKENS), True
    minutes = max(0, int(talk_ms or 0)) / 60000
    return min(int(ROUGH_WORD_TOKENS_PER_MIN * minutes), MOST_TRANSCRIPT_TOKENS), False


def prompt_tokens(ledger_requests, words: int) -> int:
    """The tokens of one plan request: the median size of this video's earlier paid plan requests (the ledger's
    "input" of tasks "plan" and "role:..."), else ROUGH_PROMPT_TOKENS and the transcript's ``words``."""
    sizes = [int(entry.get("input") or 0) for entry in ledger_requests or ()
             if isinstance(entry, dict) and str(entry.get("task", "")).startswith(("plan", "role:"))
             and int(entry.get("input") or 0) > 0]
    return int(statistics.median(sizes)) if sizes else ROUGH_PROMPT_TOKENS + int(words)


def paid_requests(choices: dict, *, team: bool, prompt: int, words: int, paid) -> list[tuple[str, str, int]]:
    """[(provider, model, input tokens)] of the plan's paid requests. ``choices``: {"plan": choice} and, for a team,
    {"role:<name>": choice} of the Director and each member (AISettings.routed_choice for the video's mode).
    ``paid(provider_id)``: whether that provider leaves the PC. A team: the Director (the transcript's beginning
    only), then each member; one planner: one request."""
    from agent_runtime import DIRECTOR_TRANSCRIPT, PLANNERS
    roles = (("plan", prompt),) if not team else (
        ("role:director", prompt - words + min(words, DIRECTOR_TRANSCRIPT)),
        *((f"role:{name}", prompt) for name in PLANNERS))
    found = []
    for task, size in roles:
        choice = choices.get(task) or choices.get("plan")
        if choice and paid(choice["provider"]):
            found.append((choice["provider"], choice.get("model", ""), max(0, int(size))))
    return found


def ai_words(requests, *, tries: int, local_title: str, titles: dict, spent: float, budget: float) -> tuple[str, bool]:
    """(the AI part of the summary, whether it uses paid AI). ``requests`` from paid_requests; ``tries``: a paid
    request's most tries (the first answer and its correction rounds); ``local_title``: the AI on this PC that
    plans; ``titles``: {provider id: title}."""
    if not requests:
        return f"AI: free. The AI works on this PC ({local_title}). Nothing leaves this PC.", False
    from ai_budget import estimate_requests
    grouped: dict[tuple[str, str], list[int]] = {}
    for provider_id, model, size in requests:
        grouped.setdefault((provider_id, model), []).append(size)
    likely = most = 0.0
    names, notes = [], []
    for (provider_id, model), sizes in grouped.items():
        guess = estimate_requests(provider_id, model, sizes, tries=tries)
        likely += guess.likely_usd
        most += guess.most_usd
        title = titles.get(provider_id, provider_id)
        names.append(f"{title}, model {model}" if model else title)
        if guess.note and guess.note not in notes:
            notes.append(guess.note)  # The price is not the listed one (an unknown model is counted at the highest).
    count = len(requests)
    left = max(0.0, float(budget) - float(spent))
    words = (f"AI: {count} paid request{'' if count == 1 else 's'} to {' and '.join(names)}: about {_usd(likely)}, "
             f"at most {_usd(most)}. This video has {_usd(left)} left of its {_usd(budget)} budget.")
    if most > left:
        words += " Cutroom stops and asks you before it could pass the budget."
    words += " The pauses, the transcript and the export run on this PC for free."
    return " ".join([words, *notes]), True


def complete_edit_summary(speeds: SpeedRecord, *, talk_ms: int, transcribe_ms: int, whisper_model: str,
                          plan_title: str, plan_key_: str, plan_rough_s: float, team: bool, timeline_ms: int,
                          ai: str = "", paid: bool = False) -> JobSummary:
    """Complete Edit's summary: the pauses (``talk_ms`` of talk), the offline transcript (``transcribe_ms`` of
    speech without one, with ``whisper_model``; none when 0), the plan (``plan_title``: who plans; measured under
    ``plan_key_``, else ``plan_rough_s``), the check and the edit; Direct Final Export's video file (``timeline_ms``)
    as the part that runs only for that answer."""
    parts = []
    talk_min = max(0, int(talk_ms or 0)) / 60000
    if talk_min:
        rate = speeds.rate("probe")
        parts.append(Part("Find the pauses in the talk", (rate or ROUGH_PROBE_S_PER_MIN) * talk_min, rate is not None))
    speech_min = max(0, int(transcribe_ms or 0)) / 60000
    if speech_min:
        rate = speeds.rate(transcribe_key(whisper_model))
        parts.append(Part(f"Make the transcript on this PC ({time_words(speech_min * 60).replace('about ', '')} of "
                          "speech)", (rate or rough_transcribe(whisper_model)) * speech_min, rate is not None))
    rate = speeds.rate(plan_key_)
    parts.append(Part(f"Plan the edit with {'a team on ' if team else ''}{plan_title}",
                      rate if rate is not None else plan_rough_s, rate is not None))
    parts.append(Part("Check the plan and apply it", ROUGH_APPLY_S, None))  # No model: seconds.
    video_min = max(0, int(timeline_ms or 0)) / 60000
    # No export speed is recorded anywhere yet (Export Media keeps none): always the rough rule.
    after = Part("Direct Final Export makes the video file", ROUGH_EXPORT_S_PER_MIN * video_min,
                 False) if video_min else None
    return JobSummary("complete_edit", parts, ai, after, paid)


# ----------------------------------------------------------------------------- "do not show again"
class SummaryChoice:
    """The kinds of job whose summary the owner does not want to see again (<data>/ai/job_summaries.json)."""

    def __init__(self, data_dir):
        self.path = Path(data_dir) / "ai" / CHOICES_FILE

    def hidden(self, kind: str) -> bool:
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return False
        return isinstance(data, dict) and data.get(kind) is False

    def hide(self, kind: str) -> bool:
        """Remember "do not show again" for ``kind``. False when it could not be written."""
        try:
            data = json.loads(self.path.read_text(encoding="utf-8")) if self.path.is_file() else {}
        except (OSError, ValueError):
            data = {}
        data = data if isinstance(data, dict) else {}
        data[kind] = False
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            self.path.write_text(json.dumps(data, indent=1), encoding="utf-8")
        except OSError:
            return False
        return True


__all__ = ["CHOICES_FILE", "JobSummary", "KEEP", "Part", "SPEEDS_FILE", "SpeedRecord", "SummaryChoice", "ai_words",
           "complete_edit_summary", "paid_requests", "plan_key", "prompt_tokens", "rough_plan", "rough_transcribe",
           "time_words", "transcribe_key", "transcript_tokens"]
