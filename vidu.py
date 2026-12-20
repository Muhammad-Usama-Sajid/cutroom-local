"""The Auto Edit agent's name and display strings (owner's Build Addendum r3 section 12.1).

"Vidu" is a working name: AGENT_NAME is the one place it is set, and every display string (resources/
vidu_strings.json) says {agent} instead of the name, so renaming is one change here and no code edits elsewhere.
The name must be chosen before the commercial launch: "Vidu" is already ShengShu Technology's AI video generator,
which has also launched a "Vidu Agent" (OWNER_REQUESTS item 67).

The three learning principles (section 12.2) hold everywhere Vidu learns:
  1. the AI model never retrains itself - what Vidu learns lives in rules, memory, Learn profiles, skills and
     approved example plans, as versioned local files that stay when the owner switches models;
  2. nothing becomes a rule without the owner's approval - Vidu proposes, the owner approves, edits or rejects, and
     a rejected suggestion is not proposed again unless much stronger evidence appears;
  3. everything learned is visible and editable - each rule and memory shows its source, date, use and effect, and
     can be edited, switched off or deleted, with history and rollback.
"""

from __future__ import annotations

import json
from pathlib import Path
import sys

AGENT_NAME = "Vidu"
STRINGS_FILE = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent)) / "resources" / "vidu_strings.json"
_STRINGS: dict | None = None


def strings() -> dict:
    global _STRINGS
    if _STRINGS is None:
        try:
            _STRINGS = json.loads(STRINGS_FILE.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            _STRINGS = {}
    return _STRINGS


def text(key: str, **values) -> str:
    """The display string ``key`` with the agent's name and ``values`` filled in (the key itself if missing)."""
    template = strings().get(key, key)
    try:
        return template.format(agent=AGENT_NAME, **values)
    except (KeyError, IndexError, ValueError):
        return template.replace("{agent}", AGENT_NAME)


__all__ = ["AGENT_NAME", "strings", "text"]
