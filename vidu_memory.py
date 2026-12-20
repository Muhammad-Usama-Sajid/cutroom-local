"""Vidu's memory (owner's Build Addendum r3 section 2.4; order of work step 10, Phase A): Cutroom remembers what
the owner taught it, so the same correction is never needed twice.

    store       <data>/vidu/memory.json, per user, with optional per-channel and per-project scopes
    kinds       name spellings (Urdu and English), people and their titles for lower thirds, recurring terms, the
                channel's intro and outro, the preferred caption style, dislikes ("never zoom on Arabic quotations"),
                notes
    sources     the owner's corrections (saved only after the owner confirms them), the explicit "remember this"
                command (memory.remember), Learn profiles, imports
    retrieval   relevant memories go into planning by tags and by similarity of meaning to the project's words
                (character trigrams, which work for Urdu, Arabic and English alike, until a local embedding model
                is added), with a small fixed LIMIT so prompts stay short
    effects     a remembered spelling corrects every later auto caption, lower third and planned text
                (spell / spell_cues); deleting it removes its effect from the next run
    control     the Memory tab lists everything with its source and date; edit, switch off, delete (each change
                keeps the previous version), export and import as a file; nothing leaves the PC
"""

from __future__ import annotations

from collections import Counter
from copy import deepcopy
from dataclasses import asdict, dataclass, field
import json
import math
import os
from pathlib import Path
import re
import threading
import time
import uuid

FORMAT = 1
KINDS = ("spelling", "person", "term", "dislike", "preference", "intro_outro", "caption_style", "note")
KIND_TITLES = {"spelling": "Spelling", "person": "Person", "term": "Term", "dislike": "Never", "preference":
               "Preference", "intro_outro": "Intro / outro", "caption_style": "Caption style", "note": "Note"}
SOURCES = ("correction", "remember", "learn", "import")
SCOPE_TYPES = ("user", "channel", "project")
LIMIT = 8  # Memories added to one plan.


class MemoryError_(ValueError):
    """A memory that cannot be stored (shown like any refusal)."""


def _now() -> str:
    return time.strftime("%Y-%m-%d %H:%M:%S")


@dataclass
class Memory:
    id: str
    kind: str
    text: str
    data: dict = field(default_factory=dict)
    tags: list = field(default_factory=list)
    scope: dict = field(default_factory=lambda: {"type": "user"})
    source: str = "remember"
    enabled: bool = True
    version: int = 1
    created: str = ""
    updated: str = ""
    uses: int = 0
    last_used: str = ""

    def to_dict(self) -> dict:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict) -> "Memory":
        return cls(**{key: deepcopy(value) for key, value in data.items() if key in cls.__dataclass_fields__})

    def in_scope(self, project_id: str = "", channel: str = "") -> bool:
        kind, value = self.scope.get("type", "user"), self.scope.get("value", "")
        return kind == "user" or (kind == "channel" and value == channel) or (kind == "project" and value == project_id)

    def scope_text(self) -> str:
        kind, value = self.scope.get("type", "user"), self.scope.get("value", "")
        return {"user": "everywhere", "channel": f"channel '{value}'", "project": "this project"}.get(kind, "everywhere")


def spelling_text(wrong: list[str], right: str) -> str:
    return f"Spell {', '.join(repr(item) for item in wrong)} as '{right}'."


def validate_memory(memory: Memory) -> Memory:
    if memory.kind not in KINDS:
        raise MemoryError_(f"Unknown kind of memory '{memory.kind}'.")
    if memory.source not in SOURCES:
        raise MemoryError_(f"Unknown source '{memory.source}'.")
    if memory.scope.get("type", "user") not in SCOPE_TYPES:
        raise MemoryError_("A memory applies everywhere, to one channel or to one project.")
    if memory.scope.get("type", "user") != "user" and not str(memory.scope.get("value", "")).strip():
        raise MemoryError_("Name the channel or project the memory applies to.")
    if not memory.text.strip() or len(memory.text) > 600:
        raise MemoryError_("A memory needs a sentence of at most 600 characters.")
    if memory.kind == "spelling":
        right = str(memory.data.get("right", "")).strip()
        wrong = [str(item).strip() for item in memory.data.get("wrong", []) if str(item).strip()]
        if not right or not wrong:
            raise MemoryError_("A spelling needs the right spelling and at least one wrong one.")
        if any(item.casefold() == right.casefold() for item in wrong):
            raise MemoryError_("The wrong spelling is the same as the right one.")
        memory.data = {**memory.data, "right": right, "wrong": wrong}
    if memory.kind == "person" and not str(memory.data.get("name", "")).strip():
        raise MemoryError_("A person needs a name.")
    if not isinstance(memory.tags, list) or not all(isinstance(tag, str) for tag in memory.tags):
        raise MemoryError_("Tags are a list of words.")
    return memory


# ----------------------------------------------------------------------------- similarity
def _grams(text: str) -> Counter:
    folded = re.sub(r"[^\w]+", " ", text.casefold()).strip()
    padded = f" {folded} "
    return Counter(padded[index:index + 3] for index in range(max(0, len(padded) - 2)))


def similarity(a: Counter, b: Counter) -> float:
    if not a or not b:
        return 0.0
    dot = sum(count * b.get(gram, 0) for gram, count in a.items())
    return dot / (math.sqrt(sum(v * v for v in a.values())) * math.sqrt(sum(v * v for v in b.values())))


def _pattern(phrase: str) -> re.Pattern:
    words = [re.escape(word) for word in phrase.split()]
    return re.compile(r"(?<!\w)" + r"\s+".join(words) + r"(?!\w)", re.IGNORECASE)


# ----------------------------------------------------------------------------- the store
class MemoryStore:
    def __init__(self, folder: Path | str):
        self.folder = Path(folder)
        self.path = self.folder / "memory.json"
        self._lock = threading.RLock()

    def _read(self) -> dict:
        # A damaged file is moved aside and the last good backup restored, never read as empty and saved over
        # (safe_json_store; architecture audit 11 P-M1).
        import safe_json_store
        return safe_json_store.read_store(
            self.path, lambda data: isinstance(data, dict) and data.get("format") == FORMAT,
            lambda: {"format": FORMAT, "memories": [], "history": {}})

    def _write(self, data: dict) -> None:
        import safe_json_store
        safe_json_store.write_store(self.path, data)  # Atomic, with rolling .bak1-.bak3 copies.

    def items(self) -> list[Memory]:
        with self._lock:
            return [Memory.from_dict(item) for item in self._read()["memories"]]

    def get(self, memory_id: str) -> Memory:
        for memory in self.items():
            if memory.id == memory_id:
                return memory
        raise MemoryError_(f"There is no memory '{memory_id}'.")

    def add(self, memory: Memory | dict) -> Memory:
        with self._lock:
            memory = Memory.from_dict(memory if isinstance(memory, dict) else memory.to_dict())
            memory.id = memory.id or f"mem-{uuid.uuid4().hex[:10]}"
            memory.created = memory.updated = _now()
            memory.version, memory.uses, memory.last_used = 1, 0, ""
            validate_memory(memory)
            data = self._read()
            if memory.kind == "spelling":
                # One memory per right spelling: a new wrong spelling joins it (no duplicates to manage).
                for index, item in enumerate(data["memories"]):
                    if (item.get("kind") == "spelling" and item.get("scope") == memory.scope
                            and str(item.get("data", {}).get("right", "")).casefold() == memory.data["right"].casefold()):
                        merged = Memory.from_dict(item)
                        known = {word.casefold() for word in merged.data.get("wrong", [])}
                        added = [word for word in memory.data["wrong"] if word.casefold() not in known]
                        if not added and merged.enabled:
                            return merged
                        data.setdefault("history", {}).setdefault(merged.id, []).append(deepcopy(item))
                        merged.data["wrong"] = merged.data.get("wrong", []) + added
                        merged.text = spelling_text(merged.data["wrong"], merged.data["right"])
                        merged.enabled, merged.version, merged.updated = True, merged.version + 1, _now()
                        data["memories"][index] = merged.to_dict()
                        self._write(data)
                        return merged
            if any(item.get("id") == memory.id for item in data["memories"]):
                raise MemoryError_(f"A memory '{memory.id}' already exists.")
            data["memories"].append(memory.to_dict())
            self._write(data)
            return memory

    def remember_spelling(self, wrong: str, right: str, *, source: str = "correction", scope: dict | None = None,
                          evidence: str = "") -> Memory:
        return self.add({"id": "", "kind": "spelling", "text": spelling_text([wrong], right), "source": source,
                         "data": {"right": right, "wrong": [wrong], **({"evidence": evidence} if evidence else {})},
                         "tags": ["captions", "lower thirds", "names"], "scope": scope or {"type": "user"}})

    def update(self, memory_id: str, changes: dict) -> Memory:
        allowed = {"kind", "text", "data", "tags", "scope", "enabled"}
        unknown = sorted(set(changes) - allowed)
        if unknown:
            raise MemoryError_(f"A memory's {', '.join(unknown)} cannot be changed.")
        with self._lock:
            data = self._read()
            for index, item in enumerate(data["memories"]):
                if item.get("id") != memory_id:
                    continue
                updated = Memory.from_dict({**item, **deepcopy(changes)})
                if updated.to_dict() == item:
                    return updated
                validate_memory(updated)
                updated.version, updated.updated = int(item.get("version", 1)) + 1, _now()
                data.setdefault("history", {}).setdefault(memory_id, []).append(deepcopy(item))
                data["memories"][index] = updated.to_dict()
                self._write(data)
                return updated
        raise MemoryError_(f"There is no memory '{memory_id}'.")

    def delete(self, memory_id: str) -> Memory:
        with self._lock:
            data = self._read()
            item = next((entry for entry in data["memories"] if entry.get("id") == memory_id), None)
            if item is None:
                raise MemoryError_(f"There is no memory '{memory_id}'.")
            data["memories"] = [entry for entry in data["memories"] if entry.get("id") != memory_id]
            data.setdefault("history", {}).setdefault(memory_id, []).append({**item, "deleted": _now()})
            self._write(data)
            return Memory.from_dict(item)

    def history(self, memory_id: str) -> list[Memory]:
        return [Memory.from_dict(item) for item in self._read().get("history", {}).get(memory_id, [])]

    def rollback(self, memory_id: str, version: int) -> Memory:
        """Bring back an older version (also of a deleted memory) as the newest version."""
        older = next((memory for memory in self.history(memory_id) if memory.version == version), None)
        if older is None:
            raise MemoryError_(f"Memory '{memory_id}' has no version {version}.")
        with self._lock:
            data = self._read()
            current = next((item for item in data["memories"] if item.get("id") == memory_id), None)
            restored = Memory.from_dict(older.to_dict())
            restored.updated = _now()
            if current is None:
                data["memories"].append(restored.to_dict())
            else:
                data.setdefault("history", {}).setdefault(memory_id, []).append(deepcopy(current))
                restored.version = int(current.get("version", 1)) + 1
                data["memories"] = [restored.to_dict() if item.get("id") == memory_id else item
                                    for item in data["memories"]]
            self._write(data)
            return restored

    def record_use(self, memory_ids) -> None:
        ids = set(memory_ids)
        if not ids:
            return
        with self._lock:
            data = self._read()
            stamp = _now()
            for item in data["memories"]:
                if item.get("id") in ids:
                    item["uses"] = int(item.get("uses", 0)) + 1
                    item["last_used"] = stamp
            self._write(data)

    # ----- export and import (a file the owner keeps; nothing is sent anywhere)
    def export(self, path: Path | str) -> int:
        items = [memory.to_dict() for memory in self.items()]
        Path(path).write_text(json.dumps({"format": FORMAT, "kind": "cutroom-vidu-memory", "memories": items},
                                         indent=1, ensure_ascii=False), encoding="utf-8")
        return len(items)

    def import_(self, path: Path | str) -> int:
        try:
            incoming = json.loads(Path(path).read_text(encoding="utf-8"))
        except (OSError, ValueError) as error:
            raise MemoryError_(f"This file cannot be read as Vidu memory: {error}") from error
        if not isinstance(incoming, dict) or incoming.get("kind") != "cutroom-vidu-memory":
            raise MemoryError_("This file is not an export of Vidu's memory.")
        count = 0
        with self._lock:
            data = self._read()
            current = {item.get("id"): index for index, item in enumerate(data["memories"])}
            for item in incoming.get("memories", []):
                try:
                    memory = validate_memory(Memory.from_dict(item))
                except (MemoryError_, TypeError):
                    continue
                if memory.id in current:
                    existing = data["memories"][current[memory.id]]
                    if str(existing.get("updated", "")) >= memory.updated:
                        continue
                    data.setdefault("history", {}).setdefault(memory.id, []).append(deepcopy(existing))
                    data["memories"][current[memory.id]] = memory.to_dict()
                else:
                    data["memories"].append(memory.to_dict())
                count += 1
            self._write(data)
        return count

    # ----- retrieval for planning
    def relevant(self, query: str, *, tags=(), project_id: str = "", channel: str = "",
                 limit: int = LIMIT) -> list[Memory]:
        """The memories that matter for a run: in scope, switched on, ranked by shared tags and by similarity of
        meaning to ``query`` (the goal and the project's words); spellings and people that occur in the words
        come first. At most ``limit``, each text once: of memories with the same words (the owner's run of 14
        November had eight copies of "Never zoom on Arabic quotations.") only the best is given."""
        folded = query.casefold()
        grams = _grams(query[:20000])
        wanted = {tag.casefold() for tag in tags}
        scored = []
        for memory in self.items():
            if not memory.enabled or not memory.in_scope(project_id, channel):
                continue
            score = 2.0 * len(wanted & {tag.casefold() for tag in memory.tags})
            words = " ".join([memory.text, *[str(value) for value in memory.data.values()
                                              if isinstance(value, (str, list))]])
            score += 4.0 * similarity(grams, _grams(words))
            if memory.kind == "spelling":
                if any(_pattern(item).search(query) for item in memory.data.get("wrong", [])):
                    score += 6.0  # It would correct something in this very project.
                elif str(memory.data.get("right", "")).casefold() in folded:
                    score += 2.0
            elif memory.kind == "person" and str(memory.data.get("name", "")).casefold() in folded:
                score += 4.0
            elif memory.kind in ("dislike", "preference", "caption_style", "intro_outro"):
                score += 1.0  # General wishes apply to most runs.
            if "guideline" in memory.tags:
                score += 50.0  # A mistake the owner pointed out: in every run, first (17 Nov 2026).
            scored.append((score, memory.updated, memory))
        scored.sort(key=lambda item: (item[0], item[1]), reverse=True)
        result, seen = [], set()
        for score, _updated, memory in scored:
            if score <= 0.15 or len(result) >= limit:
                break
            key = _same_words(memory)
            if key in seen:
                continue
            seen.add(key)
            result.append(memory)
        return result

    def spellings(self, project_id: str = "", channel: str = "") -> list[Memory]:
        return [memory for memory in self.items() if memory.kind == "spelling" and memory.enabled
                and memory.in_scope(project_id, channel)]

    def names(self, project_id: str = "", channel: str = "") -> list[str]:
        """Names Vidu knows (right spellings and people), for the line-break rule (never break inside a name)."""
        names = []
        for memory in self.items():
            if not memory.enabled or not memory.in_scope(project_id, channel):
                continue
            if memory.kind == "spelling":
                names.append(str(memory.data.get("right", "")))
            elif memory.kind == "person":
                names.append(str(memory.data.get("name", "")))
        return [name for name in names if name.strip()]

    def spell(self, text: str, *, project_id: str = "", channel: str = "", memories=None) -> tuple[str, list[str]]:
        """``text`` with every remembered spelling applied; (new text, ids of the memories that changed it)."""
        used = []
        for memory, wrong in _wrong_phrases(memories if memories is not None else self.spellings(project_id, channel)):
            changed = _pattern(wrong).sub(str(memory.data.get("right", "")), text)
            if changed != text:
                text = changed
                if memory.id not in used:
                    used.append(memory.id)
        return text, used

    def spell_cues(self, cues, *, project_id: str = "", channel: str = "") -> tuple[list, list[str]]:
        """Caption cues (start, end, text[, words]) with remembered spellings applied. Word timings stay aligned: a
        corrected name keeps its words' time span, shared evenly when the number of words changes."""
        memories = self.spellings(project_id, channel)
        if not memories:
            return list(cues), []
        result, used = [], []
        for cue in cues:
            start, end, text = cue[0], cue[1], cue[2]
            words = list(cue[3]) if len(cue) > 3 and cue[3] else []
            if words and len(words) == len(text.split()):
                tokens, words, ids = _spell_tokens(text.split(), words, memories)
                new_text = " ".join(tokens)
            else:
                new_text, ids = self.spell(text, memories=memories)
            used += [ident for ident in ids if ident not in used]
            result.append((start, end, new_text, words) if len(cue) > 3 else (start, end, new_text))
        return result, used


def spell_words(words, memories) -> tuple[list, list[str]]:
    """Per-word timings [start, end, word, ...] with the remembered spellings applied, timings kept (a corrected
    name's words share its span, as in spell_cues); (new list, ids of the memories used)."""
    if not words or not memories:
        return [list(item) for item in words or []], []
    timed = [list(item) for item in words]
    tokens = [str(item[2]) for item in timed]
    _tokens, timed, used = _spell_tokens(tokens, timed, memories)
    return [list(item) for item in timed], used


def _wrong_phrases(memories) -> list:
    """(memory, wrong spelling) pairs, the longest phrases first: 'Mohammad Ali Jinah' is corrected as a whole
    before 'Jinah' alone could change it into something the longer phrase no longer matches."""
    pairs = [(memory, str(wrong)) for memory in memories for wrong in memory.data.get("wrong", []) if str(wrong).strip()]
    return sorted(pairs, key=lambda pair: (-len(pair[1].split()), -len(pair[1])))


def _strip(token: str) -> tuple[str, str, str]:
    match = re.match(r"^(\W*)(.*?)(\W*)$", token, re.DOTALL)
    return (match.group(1), match.group(2), match.group(3)) if match else ("", token, "")


def _spell_tokens(tokens: list[str], words: list, memories) -> tuple[list[str], list, list[str]]:
    """Token-level replacement keeping per-word timings aligned with the tokens."""
    used = []
    for memory, wrong_phrase in _wrong_phrases(memories):
        right = str(memory.data.get("right", "")).split()
        wrong = [word.casefold() for word in wrong_phrase.split()]
        if not wrong or not right:
            continue
        index = 0
        while index + len(wrong) <= len(tokens):
            core = [_strip(token)[1].casefold() for token in tokens[index:index + len(wrong)]]
            if core != wrong:
                index += 1
                continue
            lead, _first, _tail = _strip(tokens[index])
            _lead, _last, trail = _strip(tokens[index + len(wrong) - 1])
            replacement = list(right)
            replacement[0] = lead + replacement[0]
            replacement[-1] = replacement[-1] + trail
            span = words[index:index + len(wrong)]
            first, last = int(span[0][0]), int(span[-1][1])
            step = (last - first) / len(replacement)
            timed = [[round(first + step * k), round(first + step * (k + 1)), word]
                     for k, word in enumerate(replacement)] if len(replacement) != len(wrong) else \
                [[item[0], item[1], word] for item, word in zip(span, replacement)]
            tokens[index:index + len(wrong)] = replacement
            words[index:index + len(wrong)] = timed
            index += len(replacement)
            if memory.id not in used:
                used.append(memory.id)
    return tokens, words, used


def _same_words(memory: Memory) -> tuple:
    """What makes two memories the same for a plan: their kind, their words (case and spacing aside) and their
    exact data (a spelling's right and wrong forms, a person's name and title)."""
    return (memory.kind, " ".join(memory.text.casefold().split()),
            json.dumps(memory.data, sort_keys=True, ensure_ascii=False, default=str))


def prompt_text(memories: list[Memory]) -> str:
    """What a plan is told: the memories in plain words (with exact spellings and names), each text once."""
    lines, seen = [], set()
    for memory in memories:
        if _same_words(memory) in seen:
            continue
        seen.add(_same_words(memory))
        if memory.kind == "spelling":
            lines.append(f"- [{memory.id}] Always write '{memory.data.get('right')}' (never "
                         f"{', '.join(repr(item) for item in memory.data.get('wrong', []))}).")
        elif memory.kind == "person":
            title = memory.data.get("title", "")
            lines.append(f"- [{memory.id}] {memory.data.get('name')}" + (f" - {title}" if title else "")
                         + " (for lower thirds).")
        else:
            lines.append(f"- [{memory.id}] {memory.text}")
    return ("What the editor taught Cutroom (follow it):\n" + "\n".join(lines)) if lines else ""


def find_spelling_correction(old: str, new: str) -> tuple[str, str] | None:
    """A caption or title edit that replaces one short run of words (a name's spelling) -> (wrong, right).
    Whole rewrites, added or removed words elsewhere, and changes of case or punctuation only are not spellings."""
    import difflib
    before, after = old.split(), new.split()
    if not before or not after or before == after:
        return None
    matcher = difflib.SequenceMatcher(a=[_strip(t)[1].casefold() for t in before],
                                      b=[_strip(t)[1].casefold() for t in after], autojunk=False)
    changes = [op for op in matcher.get_opcodes() if op[0] != "equal"]
    if not changes or any(op[0] != "replace" for op in changes):
        return None
    # Several replaced words close together are one name ("Mohammad Ali Jinah" -> "Muhammad Ali Jinnah").
    a1, a2, b1, b2 = changes[0][1], changes[-1][2], changes[0][3], changes[-1][4]
    if a2 - a1 > 4 or b2 - b1 > 4:
        return None
    wrong = " ".join(_strip(token)[1] for token in before[a1:a2]).strip()
    right = " ".join(_strip(token)[1] for token in after[b1:b2]).strip()
    if not wrong or not right or wrong.casefold() == right.casefold():
        return None
    if not re.search(r"[^\W\d_]", right) or difflib.SequenceMatcher(a=wrong.casefold(), b=right.casefold()).ratio() < 0.5:
        return None  # A different word, not a spelling of the same one.
    return wrong, right


__all__ = ["KINDS", "KIND_TITLES", "LIMIT", "Memory", "MemoryError_", "MemoryStore", "SCOPE_TYPES", "SOURCES",
           "find_spelling_correction", "prompt_text", "similarity", "spell_words", "spelling_text",
           "validate_memory"]
