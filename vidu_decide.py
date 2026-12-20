"""Vidu decides its own start questions (the owner's decision 70, 17 Nov 2026: "an automatic video editor asking
me does not make sense"; what Vidu is unsure about it asks the model - Qwen, or Claude through the CLI - not him).

finish_from_rules(words)  "preview" / "export" when the words say it plainly (English, Roman Urdu, Urdu), else ""
ask_finish(provider, words)  the model's choice for words the rules could not read, with its reason
mode_for_engine(engine)  the video's AI mode that the chat's AI choice answers: a model on this PC -> Local,
                         Claude (CLI) -> Paid at $0 (the subscription pays); None for a provider that bills each
                         request (a money question: the owner still answers it, CLAUDE.md "Cloud AI only ...")

Nothing here shows a dialog; the caller runs ask_finish on a worker (a model may take seconds).
"""

from __future__ import annotations

import re

DEFAULT_FINISH = "preview"  # Nothing said about the finish: the edit waits on the timeline for him to look.
FINISHES = ("preview", "export")

_EXPORT = re.compile(
    r"\b(export|render|final\s+(video|file|export)|save\s+(it\s+)?as\s+(an?\s+)?(video|mp4|file)|mp4|direct(ly)?\s+"
    r"(export|final)|ready\s+to\s+(upload|post|publish)|export\s+kar(o|do|dein|den)?|file\s+bana\s*(o|do|dein|den)|"
    r"video\s+bana\s+ke\s+(de|do)|final\s+bana\s*(o|do|dein|den))\b|ایکسپورٹ|فائنل", re.IGNORECASE)
_PREVIEW = re.compile(
    r"\b(preview|let\s+me\s+(see|look|check)|show\s+me\s+first|(i|we)('ll| will)\s+(check|look)|do\s+not\s+export|"
    r"don'?t\s+export|no\s+export|export\s+(mat|na)\s+kar\w*|pehle\s+dikha(o|do|na)?|dikha\s+(do|dein)|"
    r"main\s+dekh\s+(lun|loon|leta))\b|"
    r"پہلے\s+دکھا", re.IGNORECASE)

SCHEMA = {"type": "object", "additionalProperties": False, "required": ["finish", "why"],
          "properties": {"finish": {"type": "string", "enum": list(FINISHES)},
                         "why": {"type": "string", "maxLength": 200}}}
SYSTEM = ("You help an automatic video editor decide one thing without asking its owner. Answer only with the JSON "
          "object asked for.")


def finish_from_rules(words: str) -> str:
    """ "export" or "preview" when the owner's words say it plainly; "" when they say nothing about it. A "do not
    export" wins over the word "export" inside it."""
    text = " ".join(str(words or "").split())
    if not text:
        return ""
    if _PREVIEW.search(text):
        return "preview"
    if _EXPORT.search(text):
        return "export"
    return ""


def needs_model(words: str) -> bool:
    """Words that name a finish in a way the rules may misread (a "save", "upload", "post", "done" ...) are the only
    ones worth a model's time; words about the style, length or captions alone get the default."""
    return bool(re.search(r"\b(save|upload|post|publish|share|send|done|finish|khatam|tayyar|ready|output)\b",
                          str(words or ""), re.IGNORECASE))


def prompt(words: str) -> str:
    return ("The owner told the editor what to make, in his words (English, Urdu or Roman Urdu):\n"
            f"<words>{words}</words>\n\nWhen the edit is finished, should the editor (a) leave it on the timeline "
            "for him to look at first (\"preview\"), or (b) export the final video file at once (\"export\")? Choose "
            "\"export\" only when his words ask for the finished file now; when unsure, choose \"preview\". Give "
            "the reason in one short plain sentence.")


def ask_finish(provider, words: str, *, timeout: float = 90.0, cancel_event=None) -> tuple[str, str]:
    """(finish, reason) from the model; DEFAULT_FINISH with the reason in words when it fails or answers wrongly."""
    try:
        options = {"name": "finish", "timeout": timeout}
        if cancel_event is not None and getattr(provider, "reports_progress", False):
            options["cancel_event"] = cancel_event
        answer = provider.complete_json(SYSTEM, prompt(words), SCHEMA, **options)
    except InterruptedError:
        raise
    except Exception as error:  # noqa: BLE001 - any model failure: the safe default, said in words
        return DEFAULT_FINISH, f"The AI could not be asked ({str(error)[:120]}), so the edit waits for you to look."
    finish = answer.get("finish") if isinstance(answer, dict) else None
    if finish not in FINISHES:
        return DEFAULT_FINISH, "The AI's answer was not clear, so the edit waits for you to look."
    return finish, " ".join(str(answer.get("why") or "").split())[:200]


def mode_for_engine(engine: str) -> tuple[str, float] | None:
    """The video's (mode, budget) that the chat's AI choice answers; None when the owner must still answer the money
    question (a provider that bills each request)."""
    from ai_providers import PROVIDERS, SUBSCRIPTION
    info = PROVIDERS.get(engine)
    if info is None:
        return None
    if not info.leaves_pc:
        return "local", 0.0
    if engine in SUBSCRIPTION:
        return "paid", 0.0
    return None


__all__ = ["DEFAULT_FINISH", "FINISHES", "SCHEMA", "ask_finish", "finish_from_rules", "mode_for_engine",
           "needs_model", "prompt"]
