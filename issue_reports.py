"""Automatic issue reports (owner's Continue Build Instructions, section 9).

Every failure - a command that fails, an FFmpeg or model process that exits with an error, a silent problem found
after an Auto Edit step, a fallback to another path - writes an issue report the owner can hand to Claude Code: one
readable Markdown file and one JSON file per issue in <data>/ISSUES, with what ran, what happened, the context, how
to reproduce it, a likely cause (clearly labelled as a guess) and what happened next. Repeats of the same problem
update one report (count, first and last seen) instead of creating new files; ISSUES/INDEX.md lists open issues by
severity and frequency. Nothing leaves the PC.

If writing a report fails, a tiny independent writer appends one plain line to <data>/emergency.log (the separate
emergency log the owner asked for). Command-layer failures are their own category ("command-layer").
"""

from __future__ import annotations

from datetime import datetime
import hashlib
import json
import os
from pathlib import Path
import platform
import re
import tempfile
import threading

SEVERITIES = ("critical", "error", "warning", "info")
CATEGORIES = ("command", "command-layer", "render", "model", "silent", "fallback", "validator", "self-test", "app")
_LOCK = threading.Lock()


def emergency(data_dir: Path | str, message: str) -> None:
    """Append one plain line; never raises (the last resort when reports cannot be written)."""
    try:
        with open(Path(data_dir) / "emergency.log", "a", encoding="utf-8") as stream:
            stream.write(f"{datetime.now().isoformat(timespec='seconds')} {message.replace(chr(10), ' | ')[:2000]}\n")
    except Exception:  # noqa: BLE001 - truly the last resort
        pass


def _atomic_write(path: Path, text: str) -> None:
    descriptor, name = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".tmp", dir=path.parent)
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8", newline="\n") as stream:
            stream.write(text)
        os.replace(name, path)
    finally:
        Path(name).unlink(missing_ok=True)


def _signature(category: str, title: str, where: str) -> str:
    # Numbers, ids and paths vary between repeats of the same problem.
    stable = re.sub(r"[0-9a-f]{8,}|\d+(\.\d+)?|[A-Za-z]:[\\/][^ ]*", "#", f"{category}|{where}|{title}")
    return hashlib.sha1(stable.encode("utf-8")).hexdigest()[:12]


def context() -> dict:
    """App version, commit, PC details (no personal data)."""
    info = {"python": platform.python_version(), "os": platform.platform(), "processor": platform.processor(),
            "cores": os.cpu_count()}
    try:
        from version import APP_VERSION  # type: ignore
        info["app_version"] = APP_VERSION
    except Exception:  # noqa: BLE001
        pass
    return info


class IssueReports:
    def __init__(self, data_dir: Path | str):
        self.data_dir = Path(data_dir)
        self.folder = self.data_dir / "ISSUES"

    def report(self, *, category: str, title: str, severity: str = "error", where: str = "", what_ran: dict | None = None,
               what_happened: dict | None = None, reproduce: dict | None = None, likely_cause: str = "",
               next_step: str = "", context_extra: dict | None = None) -> Path | None:
        """Write or update one issue; returns its JSON path (None if even that failed: see emergency.log)."""
        category = category if category in CATEGORIES else "app"
        severity = severity if severity in SEVERITIES else "error"
        signature = _signature(category, title, where)
        now = datetime.now().isoformat(timespec="seconds")
        try:
            with _LOCK:
                self.folder.mkdir(parents=True, exist_ok=True)
                path = self.folder / f"issue-{signature}.json"
                if path.exists():
                    data = json.loads(path.read_text(encoding="utf-8"))
                    data["count"] = int(data.get("count", 1)) + 1
                    data["last_seen"] = now
                    data["latest"] = {"what_ran": what_ran or {}, "what_happened": what_happened or {}}
                else:
                    data = {"format": "cutroom-issue", "version": 1, "id": signature, "status": "open",
                            "category": category, "severity": severity, "title": title[:300], "where": where,
                            "first_seen": now, "last_seen": now, "count": 1, "what_ran": what_ran or {},
                            "what_happened": what_happened or {}, "context": {**context(), **(context_extra or {})},
                            "reproduce": reproduce or {}, "likely_cause_guess": likely_cause,
                            "next_step": next_step, "resolved_by": ""}
                _atomic_write(path, json.dumps(data, indent=1, ensure_ascii=False, default=str))
                _atomic_write(path.with_suffix(".md"), self._markdown(data))
                self._write_index()
                return path
        except Exception as error:  # noqa: BLE001 - the report system itself failed
            emergency(self.data_dir, f"[issue-report-failed] {category}: {title} ({type(error).__name__}: {error})")
            return None

    def resolve(self, issue_id: str, commit: str) -> None:
        with _LOCK:
            path = self.folder / f"issue-{issue_id}.json"
            data = json.loads(path.read_text(encoding="utf-8"))
            data["status"], data["resolved_by"] = "resolved", commit
            _atomic_write(path, json.dumps(data, indent=1, ensure_ascii=False, default=str))
            _atomic_write(path.with_suffix(".md"), self._markdown(data))
            self._write_index()

    def issues(self) -> list[dict]:
        if not self.folder.is_dir():
            return []
        items = []
        for path in sorted(self.folder.glob("issue-*.json")):
            try:
                items.append(json.loads(path.read_text(encoding="utf-8")))
            except (OSError, ValueError):
                continue
        return items

    @staticmethod
    def _markdown(data: dict) -> str:
        def block(title, values):
            if not values:
                return []
            lines = [f"## {title}", ""]
            for key, value in values.items():
                text = json.dumps(value, ensure_ascii=False, default=str) if not isinstance(value, str) else value
                lines.append(f"- **{key}**: {text}")
            return lines + [""]

        lines = [f"# {data['title']}", "",
                 f"Status: {data['status']}{' (' + data['resolved_by'] + ')' if data.get('resolved_by') else ''} · "
                 f"Severity: {data['severity']} · Category: {data['category']} · Seen {data['count']} time(s), "
                 f"first {data['first_seen']}, last {data['last_seen']}", ""]
        lines += block("What ran", data.get("what_ran"))
        lines += block("What happened", data.get("what_happened"))
        lines += block("How to reproduce", data.get("reproduce"))
        lines += block("Context", data.get("context"))
        if data.get("likely_cause_guess"):
            lines += ["## Likely cause (a guess, not a recorded fact)", "", data["likely_cause_guess"], ""]
        if data.get("next_step"):
            lines += ["## What happened next", "", data["next_step"], ""]
        return "\n".join(lines)

    def _write_index(self) -> None:
        issues = self.issues()
        order = {name: index for index, name in enumerate(SEVERITIES)}
        open_ = sorted((i for i in issues if i.get("status") == "open"),
                       key=lambda i: (order.get(i.get("severity"), 9), -int(i.get("count", 1))))
        lines = ["# Cutroom issue reports", "",
                 f"{len(open_)} open, {len(issues) - len(open_)} resolved. Hand this folder to Claude Code to fix them.",
                 "", "| Severity | Seen | Category | Issue | Last seen |", "| --- | --- | --- | --- | --- |"]
        for issue in open_:
            lines.append(f"| {issue['severity']} | {issue['count']} | {issue['category']} | "
                         f"[{issue['title'][:90]}](issue-{issue['id']}.md) | {issue['last_seen']} |")
        _atomic_write(self.folder / "INDEX.md", "\n".join(lines) + "\n")


__all__ = ["IssueReports", "emergency", "context", "SEVERITIES", "CATEGORIES"]
