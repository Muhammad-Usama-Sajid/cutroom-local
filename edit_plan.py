"""Validated Auto Edit review data, independent of Qt and media processing.

An approved plan records source-time decisions at approval. It is provenance,
not a live lock on later manual timeline edits. No recognition or rendering is
rerun when this data is reopened.
"""

from copy import deepcopy
from dataclasses import dataclass, fields
import re


MAX_REVIEW_RANGES = 5000
MAX_PLAN_TIME_MS = 7 * 24 * 60 * 60 * 1000
ANALYZER_ID = "ffmpeg-audio-activity-v1"


def _intervals(ranges, total_ms):
    if not isinstance(ranges, (list, tuple)) or len(ranges) > MAX_REVIEW_RANGES:
        raise ValueError("Too many or invalid source ranges.")
    checked = []
    for interval in ranges:
        if not isinstance(interval, (list, tuple)) or len(interval) != 2:
            raise ValueError("Each range must contain a start and an end in milliseconds.")
        start, end = interval
        if type(start) is not int or type(end) is not int or not 0 <= start < end <= total_ms:
            raise ValueError("A range is outside the source duration or has invalid timing.")
        checked.append((start, end))
    return checked


def validate_protected_ranges(protected, total_ms):
    if type(total_ms) is not int or not 0 < total_ms <= MAX_PLAN_TIME_MS:
        raise ValueError("The source duration must be positive and within the supported limit.")
    return _intervals(protected, total_ms)


def validate_draft_ranges(plan, total_ms, *, protected=()):
    """Validate half-open source ms; adjacent selections may jointly protect time."""
    protected = validate_protected_ranges(protected, total_ms)
    selections = _intervals(plan, total_ms)
    if not selections:
        raise ValueError("There are no accepted ranges to draft.")
    if any(start < previous_end for (_, previous_end), (start, _) in zip(selections, selections[1:])):
        raise ValueError("Draft ranges must be ordered and must not overlap.")
    for start, end in protected:
        cursor = start
        for selected_start, selected_end in selections:
            if selected_end <= cursor:
                continue
            if selected_start > cursor:
                break
            cursor = max(cursor, selected_end)
            if cursor >= end:
                break
        if cursor < end:
            raise ValueError("The draft would omit part of a protected source range.")


@dataclass
class RangeDecision:
    start_ms: int
    end_ms: int
    accepted: bool = True
    reason: str = "Audio activity heuristic; content review required."


@dataclass
class AutoEditPlan:
    source_id: str
    source_duration_ms: int
    decisions: list[RangeDecision]
    protected_ranges: list[list[int]]
    schema_version: int = 1
    task: str = "short"
    analyzer: str = ANALYZER_ID

    def accepted_ranges(self):
        return [(item.start_ms, item.end_ms) for item in self.decisions if item.accepted]

    def validate(self):
        if type(self.schema_version) is not int or self.schema_version != 1:
            raise ValueError("Unsupported Auto Edit plan version.")
        if not isinstance(self.source_id, str) or not re.fullmatch(r"[A-Za-z0-9_-]{1,128}", self.source_id):
            raise ValueError("Invalid Auto Edit source ID.")
        if self.task != "short" or self.analyzer != ANALYZER_ID:
            raise ValueError("Unsupported Auto Edit task or analyzer.")
        validate_protected_ranges(self.protected_ranges, self.source_duration_ms)
        if not isinstance(self.decisions, list) or not 0 < len(self.decisions) <= MAX_REVIEW_RANGES:
            raise ValueError("Invalid Auto Edit decisions list.")
        for decision in self.decisions:
            if not isinstance(decision, RangeDecision) or type(decision.accepted) is not bool:
                raise ValueError("Invalid Auto Edit decision.")
            _intervals([(decision.start_ms, decision.end_ms)], self.source_duration_ms)
            if (not isinstance(decision.reason, str) or not decision.reason.strip()
                    or len(decision.reason) > 2000 or "\0" in decision.reason):
                raise ValueError("Each decision needs a valid review reason.")
        validate_draft_ranges(self.accepted_ranges(), self.source_duration_ms,
                              protected=self.protected_ranges)


def plan_from_dict(data):
    if not isinstance(data, dict) or set(data) != {field.name for field in fields(AutoEditPlan)}:
        raise ValueError("Invalid Auto Edit plan data.")
    record = deepcopy(data)
    decisions = record.get("decisions")
    if not isinstance(decisions, list) or len(decisions) > MAX_REVIEW_RANGES:
        raise ValueError("Invalid Auto Edit decisions list.")
    if any(not isinstance(item, dict) or set(item) != {field.name for field in fields(RangeDecision)}
           for item in decisions):
        raise ValueError("Invalid Auto Edit decision data.")
    record["decisions"] = [RangeDecision(**item) for item in decisions]
    plan = AutoEditPlan(**record)
    plan.validate()
    return plan
