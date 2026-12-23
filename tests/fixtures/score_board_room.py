"""A synthetic room for the score board: its session plan and 20 phones' score lines over 7 steps.

The numbers are made up and deterministic, so a test and the simulated-room
script (``scripts/demos/score_board_demo.py``) can say what the board must show:
:func:`expected` works it out from the same figures the lines are written from.
"""

from __future__ import annotations

from statistics import mean, median
from typing import Any

PHONES = 20
STEPS = 7
ITEM_ID = "demo-score-board"
TITLE = "Score board demo"
QUESTION = "Paste your score line"
BAD_LINE = "STEP 1  A 8/8 · page ✓ · 240 loc · 1 status"  # only lane A: refused on the phone

TOTALS = (6, 12, 18, 22, 28, 34, 40)  # tests to pass at each step
_SHARE_A = (0.95, 0.85, 0.70, 0.55, 0.45, 0.35, 0.30)
_SHARE_B = (1.00, 0.98, 0.95, 1.00, 0.93, 0.96, 0.95)


def plan() -> dict[str, Any]:
    """The demo's sections and the settings the room needs."""
    return {"title": TITLE, "duration_minutes": 30, "language": "en", "answer_via": "room",
            "sections": [{"id": "sec-board", "name": "Score board", "minutes": 30, "items": [
                {"kind": "activity", "id": ITEM_ID, "type": "score_board", "question": QUESTION}]}]}


def figures(phone: int, step: int) -> dict[str, dict[str, int]]:
    """Both lanes' numbers for one phone (0-based) at one step (1-based)."""
    total = TOTALS[step - 1]
    spread = phone % 4
    return {
        "a": {"passed": max(0, round(total * _SHARE_A[step - 1]) - spread), "total": total,
              "page": 0 if step < 3 else spread, "loc": 230 + 190 * (step - 1) + 17 * phone,
              "statuses": min(6, step) + phone % 2},
        "b": {"passed": max(0, round(total * _SHARE_B[step - 1]) - (1 if spread == 3 else 0)), "total": total,
              "page": 0, "loc": 215 + 55 * (step - 1) + 3 * phone, "statuses": 1},
    }


def _part(f: dict[str, int]) -> str:
    page = "page ✓" if f["page"] == 0 else f"page {f['page']}✗"
    word = "status" if f["statuses"] == 1 else "statuses"
    return f"{f['passed']}/{f['total']} · {page} · {f['loc']:,} loc · {f['statuses']} {word}"


def score_line(phone: int, step: int) -> str:
    """The two lines as the judge prints them."""
    f = figures(phone, step)
    return f"STEP {step}  A {_part(f['a'])}\n        B {_part(f['b'])}"


def expected(step: int, phones: int = PHONES) -> dict[str, Any]:
    """What the board shows for ``step`` once every phone has sent it."""
    rows = [figures(p, step) for p in range(phones)]
    return {
        **{lane: round(mean(r[lane]["passed"] / r[lane]["total"] for r in rows), 4) for lane in ("a", "b")},
        "medians": {lane: {k: median(r[lane][k] for r in rows) for k in ("loc", "statuses")} for lane in ("a", "b")},
    }
