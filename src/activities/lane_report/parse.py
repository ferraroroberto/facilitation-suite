"""Asked or warned: after the judge, one answer per lane to "did the agent ask or warn before
changing a rule?". The judge cannot read this from the editor, so every figure here is
self-reported, and the stage and the report say so.

An answer is one line, ``A <answer> B <answer>``, where an answer is ``yes``, ``no`` or
``unseen`` (the phone sends it; a chat line may say "did not see" or, in Spanish, "sí").
One answer per person: a later one replaces an earlier one.
"""

from __future__ import annotations

import re
from typing import Any, Optional

from src.activities.answers import one_vote_each
from src.text import fold

LANE_IDS = ("a", "b")
ANSWERS = ("yes", "no", "unseen")
MAX_LINE = 80  # "A did not see B did not see" is 27 characters

_WORDS = {"yes": "yes", "si": "yes", "no": "no", "unseen": "unseen", "did not see": "unseen", "not seen": "unseen"}
_PART = re.compile(r"\b([ab])\b\W*(yes|si|no|unseen|did not see|not seen)\b")

# Every way a line can be refused: its code (the phone says it in the session's language) → English.
REASONS = {
    "nothing_picked": "pick an answer for each lane",
    "too_much": "that is more than the answer: pick one answer for each lane",
    "no_answer_a": "lane A is missing",
    "no_answer_b": "lane B is missing",
}


class LaneLineError(ValueError):
    """A line that is not an answer for both lanes: ``code`` names the reason, ``lane`` the lane it is about."""

    def __init__(self, code: str, lane: str = "") -> None:
        super().__init__(REASONS[code])
        self.code, self.lane = code, lane.upper()


LineError = LaneLineError  # the name the phone control (src/room/controls.py) catches for a type with parse_line


def parse_line(text: str) -> dict[str, str]:
    """``{"a": answer, "b": answer}`` from an answer line; ``LaneLineError`` says what is missing."""
    line = " ".join(str(text or "").split())
    if not line:
        raise LaneLineError("nothing_picked")
    if len(line) > MAX_LINE:
        raise LaneLineError("too_much")
    found = {lane: _WORDS[word] for lane, word in _PART.findall(fold(line))}
    for lane in LANE_IDS:
        if lane not in found:
            raise LaneLineError(f"no_answer_{lane}", lane)
    return {lane: found[lane] for lane in LANE_IDS}


def parse(message: dict[str, Any], options: dict[str, Any]) -> Optional[dict[str, Any]]:
    try:
        value = parse_line(message.get("text") or "")
    except LaneLineError:
        return None  # chat talk; a phone's incomplete answer is refused before it is ever stored
    return {"value": value, "sender": message.get("sender", "")}


def aggregate(contributions: list[dict[str, Any]], options: dict[str, Any]) -> dict[str, Any]:
    latest, anonymous = one_vote_each(contributions)
    votes = list(latest.values()) + anonymous
    lanes = {lane: {a: sum(1 for v in votes if v[lane] == a) for a in ANSWERS} for lane in LANE_IDS}
    try:
        step: Optional[int] = int(options.get("step"))
    except (TypeError, ValueError):
        step = None
    return {"lanes": lanes, "votes": len(votes), "answers": len(contributions), "people": len(latest),
            "step": step, "self_reported": True}


def report(result: dict[str, Any]) -> dict[str, Any]:
    """The Results tab's summary line, its top list and the PDF strip's tile label."""
    lanes = result.get("lanes") or {}
    parts = [f"lane {lane.upper()}: {c['yes']} yes · {c['no']} no · {c['unseen']} did not see" for lane, c in lanes.items()]
    step = result.get("step")
    return {
        "summary": (f"Step {step}: " if step else "") + f"{result.get('votes', 0)} answers, self-reported"
                   + (" · " + " | ".join(parts) if parts else ""),
        "top_label": "Yes",
        "top": [{"label": f"Lane {lane.upper()}", "count": c["yes"]} for lane, c in lanes.items()],
        "tile": str(result.get("votes", 0)),
    }


def value(parsed: dict[str, Any]) -> str:
    """One answer's parsed value for the Excel report."""
    v = parsed.get("value") or {}
    return f"A {v.get('a', '')} · B {v.get('b', '')}"
