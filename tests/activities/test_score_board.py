"""The score board's score line: what parses, how a refused line says why, the cumulative result
and the CSV's cells. The grammar's examples are the two-lanes judge's own."""

from __future__ import annotations

from typing import Any

import pytest

from src.activities.registry import parser, preview, slot_for
from src.live.capture import select_messages
from src.results.scores import _text
from tests.quiz.test_quiz_language import PHONE_WORDS

board = parser("score_board")

PRINTED = "STEP 4  A 9/22 · page 3✗ · 1,180 loc · 6 statuses\n        B 22/22 · page ✓ · 540 loc · 1 status"


def line(step: int, a: str = "1/4", b: str = "4/4") -> str:
    return f"STEP {step} A {a} · page ✓ · 100 loc · 1 status B {b} · page ✓ · 90 loc · 1 status"


def test_a_printed_line_parses_in_two_lines_or_joined() -> None:
    got = board.parse_line(PRINTED)
    assert got == board.parse_line(" ".join(PRINTED.split()))
    assert got == {"step": 4,
                   "a": {"passed": 9, "total": 22, "started": True, "page_errors": 3, "loc": 1180, "statuses": 6},
                   "b": {"passed": 22, "total": 22, "started": True, "page_errors": 0, "loc": 540, "statuses": 1}}


@pytest.mark.parametrize("loc", ["1,180", "1.180", "1 180", "1 180", "1180"])
def test_thousands_separators(loc: str) -> None:
    assert board.parse_line(PRINTED.replace("1,180", loc))["a"]["loc"] == 1180


def test_an_unknown_page_stays_unknown_and_an_app_that_did_not_start_has_no_page() -> None:
    got = board.parse_line(PRINTED.replace("page 3✗", "page unknown"))
    assert got["a"]["page_errors"] is None and got["b"]["page_errors"] == 0
    down = board.parse_line("STEP 2 A 0/14 · app did not start B 14/14 · page ✓ · 300 loc · 1 status")["a"]
    assert (down["passed"], down["started"], down["page_errors"], down["loc"]) == (0, False, None, None)
    with_shape = "STEP 2 A 0/14 · app did not start · 800 loc · 3 statuses B 14/14 · page ✓ · 300 loc · 1 status"
    assert board.parse_line(with_shape)["a"]["loc"] == 800


@pytest.mark.parametrize(("text", "code"), [
    ("", "empty"),
    ("x" * 600, "too_long"),
    ("A 9/22 · page ✓ · 540 loc · 1 status", "no_step"),
    (PRINTED.replace("STEP 4", "STEP 0"), "bad_step"),
    (PRINTED.replace("STEP 4", "STEP 8"), "bad_step"),
    ("STEP 4 B 22/22 · page ✓ · 540 loc · 1 status", "no_lane_a"),
    (PRINTED.split("\n")[0], "no_lane_b"),
    (PRINTED.replace("9/22", "9 of 22"), "bad_tests"),
    (PRINTED.replace("9/22", "23/22"), "passed_over_total"),
    (PRINTED.replace("page 3✗", "page 3"), "bad_page"),
    (PRINTED.replace("1,180 loc", "1,180 lines"), "bad_loc"),
    (PRINTED.replace("6 statuses", "six statuses"), "bad_statuses"),
    (PRINTED.replace(" · 6 statuses", ""), "missing_part"),
    (PRINTED + "\nLane A: the waitlist test fails", "extra_text"),
])
def test_a_refused_line_says_which_part(text: str, code: str) -> None:
    with pytest.raises(board.ScoreLineError) as refused:
        board.parse_line(text)
    assert refused.value.code == code
    assert board.parse({"text": text, "sender": "Ana"}, {}) is None


def test_the_phone_has_words_for_every_reason_in_both_languages() -> None:
    code = PHONE_WORDS.read_text(encoding="utf-8")
    for key in board.REASONS:
        assert code.count(f"      {key}: ") == 2, key
    assert len(set(board.REASONS.values())) == len(board.REASONS)  # no two reasons read alike


def messages(*rows: tuple[str, str]) -> list[dict[str, Any]]:
    return [{"id": i + 1, "sender": who, "player_id": f"p-{who}", "text": text, "received_at": i}
            for i, (who, text) in enumerate(rows)]


def test_a_later_line_replaces_the_same_step_and_another_step_adds() -> None:
    msgs = messages(("Ana", line(1, "1/4")), ("Ana", line(2, "2/4")), ("Ana", line(1, "3/4")), ("Bo", line(1, "1/4")))
    kept = select_messages(msgs, [[0, None]], hidden=set(), places={}, slot=slot_for("score_board"))
    assert [m["id"] for m in kept] == [2, 3, 4]
    result = board.aggregate([board.parse(m, {}) for m in kept], {})
    assert [(s["step"], s["submissions"], s["a"]) for s in result["steps"][:3]] == [(1, 2, 0.5), (2, 1, 0.5), (3, 0, None)]
    assert (result["current"], result["submitted"], result["answers"], result["people"]) == (2, 1, 3, 2)
    # Any other type keeps one answer per phone.
    assert [m["id"] for m in select_messages(msgs, [[0, None]], hidden=set(), places={})] == [3, 4]


def test_the_plan_preview_draws_every_step_from_the_samples() -> None:
    result = preview("score_board", {})
    assert result is not None and [s["submissions"] for s in result["steps"]] == [3] * board.STEPS


def test_a_nickname_is_never_a_spreadsheet_formula() -> None:
    assert _text("=HYPERLINK(1)") == "'=HYPERLINK(1)" and _text("Ana") == "Ana"
