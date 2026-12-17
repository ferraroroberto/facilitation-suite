"""Score board: one score line per person per step, charted lane A against lane B.

A score line is what the Two Lanes judge prints after a step (its grammar is
owned by the two-lanes-workshop repository): the word STEP and the step's
number, then one part per lane::

    A <passed>/<total> · page <✓ | N✗ | unknown> · <lines> loc · <N> status(es)

The two lines may arrive joined by spaces (a phone or a chat flattens them), and
numbers may carry thousands separators. ``page ✓`` is no page error,
``page unknown`` stays unknown (never zero). A lane whose app did not start reads
``A 0/22 · app did not start``, with or without its loc and statuses.

The board is cumulative: a person's later line for the same step replaces the
earlier one, a line for another step adds to it (``slot``). The result is, per
step, the room's average share of tests passed for each lane, and for the
current step (the highest anyone has sent) how many have submitted and each
lane's median lines and status spellings.
"""

from __future__ import annotations

import re
from statistics import mean, median
from typing import Any, Optional

from src.activities.answers import LANES

STEPS = 7  # the workshop's steps; step 0 only checks the setup and is not charted
MAX_LINE = 500  # a score line is about 110 characters: anything near this is more than the line

# One number, thousands separated by ",", "." or a space of any width, or not separated at all.
NUMBER = r"(?:\d{1,3}(?:[,.    ]\d{3})+|\d+)"

_STEP = re.compile(r"^STEP\s*(\S+)\s*(.*)$", re.IGNORECASE)
_LANE_B = re.compile(r"(?:^|(?<=\s))B(?=\s+\S)", re.IGNORECASE)
_TESTS = re.compile(rf"^({NUMBER})\s*/\s*({NUMBER})$")
_PAGE = re.compile(rf"^page\s*(?:(✓)|({NUMBER})\s*✗|(unknown))$", re.IGNORECASE)
_LOC = re.compile(rf"^({NUMBER})\s*loc$", re.IGNORECASE)
_STATUSES = re.compile(rf"^({NUMBER})\s*status(?:es)?$", re.IGNORECASE)
_NOT_STARTED = "app did not start"

# Every way a line can be refused: its code (the phone says it in the session's language) → English.
REASONS = {
    "empty": "paste your score line",
    "too_long": "that is more than the score line: paste only the two lines that start with STEP",
    "no_step": "the line must start with STEP and its number, as the judge prints it",
    "bad_step": f"the step must be a number from 1 to {STEPS}",
    "no_lane_a": "lane A is missing after the step",
    "no_lane_b": "lane B is missing: paste both lines",
    "bad_tests": "lane {lane}: the tests must read passed/total, like 9/22",
    "passed_over_total": "lane {lane}: more tests passed than there are",
    "bad_page": "lane {lane}: the page part must read page ✓, page 3✗ or page unknown",
    "bad_loc": "lane {lane}: the lines part must read like 540 loc",
    "bad_statuses": "lane {lane}: the statuses part must read like 1 status or 6 statuses",
    "missing_part": "lane {lane}: a part is missing (tests · page · loc · statuses)",
    "extra_text": "lane {lane}: there is text after the statuses: paste only the score line",
}


class ScoreLineError(ValueError):
    """A line that is not a score line: ``code`` names the reason, ``lane`` the lane it is about."""

    def __init__(self, code: str, lane: str = "") -> None:
        super().__init__(REASONS[code].format(lane=lane.upper()))
        self.code, self.lane = code, lane.upper()


LineError = ScoreLineError  # the name the phone control (src/room/controls.py) catches for a type with parse_line


def _number(text: str) -> int:
    return int(re.sub(r"\D", "", text))


def _lane(text: str, lane: str) -> dict[str, Any]:
    """One lane's part of the line, after its letter."""
    parts = [p.strip() for p in text.split("·")]
    tests = _TESTS.match(parts[0])
    if tests is None:
        raise ScoreLineError("bad_tests", lane)
    passed, total = _number(tests[1]), _number(tests[2])
    if total == 0:
        raise ScoreLineError("bad_tests", lane)
    if passed > total:
        raise ScoreLineError("passed_over_total", lane)
    out: dict[str, Any] = {"passed": passed, "total": total, "started": True,
                           "page_errors": None, "loc": None, "statuses": None}
    rest = parts[1:]
    if rest and rest[0].lower() == _NOT_STARTED:
        out["started"] = False
        rest = rest[1:]
        if not rest:
            return out
    else:
        if not rest:
            raise ScoreLineError("missing_part", lane)
        page = _PAGE.match(rest[0])
        if page is None:
            raise ScoreLineError("bad_page", lane)
        out["page_errors"] = 0 if page[1] else _number(page[2]) if page[2] else None
        rest = rest[1:]
    if len(rest) < 2:
        raise ScoreLineError("missing_part", lane)
    loc, statuses = _LOC.match(rest[0]), _STATUSES.match(rest[1])
    if loc is None:
        raise ScoreLineError("bad_loc", lane)
    if statuses is None:
        extra = re.match(rf"^{NUMBER}\s*status(?:es)?\b", rest[1], re.IGNORECASE)
        raise ScoreLineError("extra_text" if extra else "bad_statuses", lane)
    if len(rest) > 2:
        raise ScoreLineError("extra_text", lane)
    out["loc"], out["statuses"] = _number(loc[1]), _number(statuses[1])
    return out


def parse_line(text: str) -> dict[str, Any]:
    """``{"step", "a", "b"}`` from a score line; ``ScoreLineError`` says what is wrong with it."""
    line = " ".join(str(text or "").split())
    if not line:
        raise ScoreLineError("empty")
    if len(line) > MAX_LINE:
        raise ScoreLineError("too_long")
    head = _STEP.match(line)
    if head is None:
        raise ScoreLineError("no_step")
    if not head[1].isdecimal() or not 1 <= int(head[1]) <= STEPS:
        raise ScoreLineError("bad_step")
    body = head[2]
    if not re.match(r"A\s+\S", body, re.IGNORECASE):
        raise ScoreLineError("no_lane_a")
    split = _LANE_B.search(body)
    if split is None:
        raise ScoreLineError("no_lane_b")
    return {"step": int(head[1]),
            "a": _lane(body[1:split.start()].strip(), "a"),
            "b": _lane(body[split.end():].strip(), "b")}


def parse(message: dict[str, Any], options: dict[str, Any]) -> Optional[dict[str, Any]]:
    try:
        line = parse_line(message.get("text") or "")
    except ScoreLineError:
        return None  # chat talk; a phone's malformed line is refused before it is ever stored
    # ``who`` is the phone, so two people with one nickname stay two; a chat line has only its sender.
    return {**line, "sender": message.get("sender", ""), "who": message.get("player_id") or ""}


def slot(message: dict[str, Any]) -> str:
    """What a phone's later line replaces: its own earlier line for the same step."""
    try:
        return str(parse_line(message.get("text") or "")["step"])
    except ScoreLineError:
        return ""


def latest(contributions: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """One contribution per person and step, the newest."""
    return list({(c.get("who") or c.get("sender") or f"#{i}", c["step"]): c
                 for i, c in enumerate(contributions)}.values())


def _median(values: list[int]) -> Optional[float]:
    return median(values) if values else None


def _share(rows: list[dict[str, Any]], lane: str) -> Optional[float]:
    return round(mean(r[lane]["passed"] / r[lane]["total"] for r in rows), 4) if rows else None


def aggregate(contributions: list[dict[str, Any]], options: dict[str, Any]) -> dict[str, Any]:
    rows = latest(contributions)
    by_step = {n: [r for r in rows if r["step"] == n] for n in range(1, STEPS + 1)}
    current = max((r["step"] for r in rows), default=None)
    now = by_step.get(current, []) if current else []
    return {
        "steps": [{"step": n, "submissions": len(rs), "a": _share(rs, "a"), "b": _share(rs, "b")}
                  for n, rs in by_step.items()],
        "current": current,
        "submitted": len(now),
        "medians": {lane: {key: _median([r[lane][key] for r in now if r[lane][key] is not None])
                           for key in ("loc", "statuses")} for lane in LANES},
        "answers": len(rows),
        "people": len({r.get("who") or r.get("sender") for r in rows}),
    }


def _percent(share: Optional[float]) -> str:
    return "–" if share is None else f"{share * 100:.0f}%"


def report(result: dict[str, Any]) -> dict[str, Any]:
    """The Results tab's summary line, its top list and the PDF strip's tile label."""
    done = [s for s in result.get("steps") or [] if s["submissions"]]
    last = done[-1] if done else None
    summary = f"{result.get('people', 0)} people · {result.get('answers', 0)} score lines"
    if last:
        summary += f" · step {last['step']}: A {_percent(last['a'])}, B {_percent(last['b'])}"
    return {
        "summary": summary,
        "top_label": "Score lines per step",
        "top": [{"label": f"Step {s['step']}: A {_percent(s['a'])} · B {_percent(s['b'])}", "count": s["submissions"]}
                for s in done],
        "tile": str(result.get("answers", 0)),  # the PDF strip's tile is narrow: a count, as the text types show
    }


def value(parsed: dict[str, Any]) -> str:
    """One answer's parsed value for the Excel report."""
    a, b = parsed["a"], parsed["b"]
    return f"step {parsed['step']} · A {a['passed']}/{a['total']} · B {b['passed']}/{b['total']}"
