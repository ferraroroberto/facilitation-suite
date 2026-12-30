"""Prediction and asked-or-warned: how an answer is read, how the room's split carries the judge's
verdict, what the phone control refuses, and that nothing in either type names a control step."""

from __future__ import annotations

import json
from typing import Any

import pytest

from src.activities.registry import (
    DATA_DIR,
    PARSERS_DIR,
    STAGE_DIR,
    editors,
    parser,
    preview,
    report_for,
    result_for,
)
from src.room.controls import PollError, clean_value, control_of, fields
from tests.conftest import REPO_ROOT

PREDICTION = {"id": "p4", "kind": "activity", "type": "prediction", "capture": True, "options": {"step": 4}}
LANES = {"id": "l4", "kind": "activity", "type": "lane_report", "capture": True, "options": {"step": 4}}


def say(text: str, sender: str) -> dict[str, Any]:
    return {"id": hash((text, sender)) & 0xFFFF, "sender": sender, "text": text, "time": "18:41", "received_at": 0}


def split(options: dict[str, Any] | None = None) -> dict[str, Any]:
    votes = [("A", "Ana"), ("B", "Ben"), ("B", "Cy"), ("b", "Di"), ("A tie", "Ed"), ("B", "Flo")]
    return result_for("prediction", {"step": 4, **(options or {})}, [say(t, s) for t, s in votes])


def test_the_three_answers_are_lane_a_lane_b_and_a_tie() -> None:
    result = split()
    assert [(b["key"], b["label"], b["count"]) for b in result["bars"]] == [
        ("A", "Lane A", 1), ("B", "Lane B", 4), ("C", "A tie", 1)]
    assert (result["step"], result["votes"], result["revealed"]) == (4, 6, None)
    assert all(b["right"] is False for b in result["bars"])


@pytest.mark.parametrize(("verdict", "right_key", "right", "percent"), [("a", "A", 1, 17), ("b", "B", 4, 67), ("tie", "C", 1, 17)])
def test_a_revealed_verdict_marks_the_right_bar_beside_the_split(verdict: str, right_key: str, right: int, percent: int) -> None:
    result = split({"revealed": verdict})
    assert result["revealed"] == verdict
    assert [b["key"] for b in result["bars"] if b["right"]] == [right_key]
    assert (result["right"], result["right_percent"]) == (right, percent)
    assert [b["count"] for b in result["bars"]] == [1, 4, 1]  # the split does not move with the verdict


def test_an_unknown_verdict_is_not_a_verdict() -> None:
    assert split({"revealed": "c"})["revealed"] is None


def test_the_report_says_the_split_and_whether_the_verdict_was_revealed() -> None:
    assert report_for("prediction", split())["summary"] == "Step 4: 6 votes · A 1 · B 4 · C 1 · verdict not revealed"
    shown = report_for("prediction", split({"revealed": "b"}))
    assert shown["summary"].endswith("verdict: lane B") and shown["tile"] == "B"


def test_the_sample_answers_make_a_preview() -> None:
    assert preview("prediction", {"step": 5})["votes"] == 10


def test_the_phone_gets_three_lettered_buttons_and_a_wrong_answer_is_refused() -> None:
    assert control_of(PREDICTION) == "choice"
    assert [c["key"] for c in fields(PREDICTION)["choices"]] == ["A", "B", "C"]
    assert clean_value(PREDICTION, "b") == "B"
    with pytest.raises(PollError):
        clean_value(PREDICTION, "D")


def test_lane_answers_are_read_from_a_line_one_answer_per_lane() -> None:
    mod = parser("lane_report")
    assert mod.parse_line("A yes B no") == {"a": "yes", "b": "no"}
    assert mod.parse_line("a: Sí, b: did not see") == {"a": "yes", "b": "unseen"}
    for line, code in (("", "nothing_picked"), ("A yes", "no_answer_b"), ("B no", "no_answer_a"), ("x" * 100, "too_much")):
        with pytest.raises(mod.LaneLineError) as refused:
            mod.parse_line(line)
        assert refused.value.code == code


def test_lane_answers_count_per_lane_and_say_they_are_self_reported() -> None:
    votes = [("A no B yes", "Ana"), ("A no B yes", "Ben"), ("A unseen B yes", "Cy"), ("A yes B no", "Di"), ("hello", "Ed"), ("A no B no", "Ana")]
    result = result_for("lane_report", {"step": 5}, [say(t, s) for t, s in votes])
    assert result["lanes"] == {"a": {"yes": 1, "no": 2, "unseen": 1}, "b": {"yes": 2, "no": 2, "unseen": 0}}  # Ana's later answer replaces her first
    assert (result["votes"], result["step"], result["self_reported"]) == (4, 5, True)
    assert "self-reported" in report_for("lane_report", result)["summary"]


def test_the_lane_control_sends_one_line_and_refuses_a_missing_lane() -> None:
    assert control_of(LANES) == "lanes"
    assert fields(LANES) == {"lanes": ["a", "b"], "answers": ["yes", "no", "unseen"]}
    assert clean_value(LANES, "A  yes\nB no") == "A yes B no"
    with pytest.raises(PollError) as refused:
        clean_value(LANES, "A yes")
    assert refused.value.detail == {"reason": "no_answer_b", "lane": "B"}


def test_nothing_in_either_type_names_a_control_step() -> None:
    """Which step is the control is revealed in the room: no option, label, sample or result key carries it."""
    for kind in ("prediction", "lane_report"):
        files = [p for root in (PARSERS_DIR, DATA_DIR, STAGE_DIR) for p in (root / kind).iterdir() if p.is_file()]
        text = "".join(p.read_text(encoding="utf-8") for p in files).lower()
        assert "control" not in text.replace("phone control", "").replace("src/room/controls.py", ""), kind
        assert {o["key"] for o in editors()[kind]["options"]} <= {"step", "choices"}
        assert "control" not in json.dumps(result_for(kind, {"step": 4}, []))


def test_the_phone_has_words_for_every_lane_reason_in_both_languages() -> None:
    code = (REPO_ROOT / "app" / "webapp" / "player" / "static" / "play" / "play-words.js").read_text(encoding="utf-8")
    mod = parser("lane_report")
    for key in mod.REASONS:
        assert code.count(f"      {key}: ") == 2, key
