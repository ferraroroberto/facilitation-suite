"""Predictions in the room: phones answer while the question is open, the facilitator closes it and
reveals the judge's verdict beside the split, and a late answer is never counted; then each phone says,
per lane, whether the agent asked or warned, self-reported."""

from __future__ import annotations

import json
from collections.abc import Iterator

import pytest
from fastapi.testclient import TestClient

from app.webapp.player.server import create_player_app
from tests.fixtures.demo import build_demo_session
from tests.fixtures.quiz_plan import add_quiz_section
from tests.room.test_room_polls import capture, goto, join, send, view

SECTION = {"id": "sec-day180", "name": "Day 180", "minutes": 20, "items": [
    {"kind": "activity", "id": "act-predict-4", "type": "prediction", "question": "Which lane will break fewer old behaviours?",
     "options": {"step": 4}},
    {"kind": "activity", "id": "act-asked-4", "type": "lane_report", "question": "Did the agent ask or warn before changing a rule?",
     "options": {"step": 4}},
]}


@pytest.fixture
def rig(client: TestClient, isolated_env) -> Iterator[tuple[TestClient, TestClient, str, str]]:
    sid, folder = build_demo_session(isolated_env / "sessions" / "demo" / "predict", isolated_env / "sessions.local.yaml")
    add_quiz_section(folder, SECTION, at=99)
    assert client.post("/api/live/activate", json={"session": sid}).status_code == 200
    app = create_player_app(client.app.state.quiz, client.app.state.polls)
    with TestClient(app, client=("127.0.0.1", 50001)) as phone:
        yield client, phone, client.get("/api/live").json()["state"]["room"]["pin"], sid
    app.state.detach()


def toggle(client: TestClient) -> None:
    assert client.post("/api/actions/capture_toggle").status_code == 200


def reveal(client: TestClient, verdict: str) -> int:
    return client.post(f"/api/actions/prediction_reveal/{verdict}").status_code


def test_open_answer_close_reveal_and_a_late_answer_is_not_counted(rig) -> None:
    client, phone, pin, sid = rig
    goto(client, "act-predict-4")
    people = [join(phone, pin, name) for name in ("Ana", "Ben", "Cy", "Di")]
    assert view(phone, people[0])["open"] is False
    assert send(phone, people[0], "act-predict-4", "B")["state"] == "not_open"  # before the question opens

    toggle(client)  # the facilitator opens the question before the step
    shown = view(phone, people[0])
    assert (shown["control"], shown["open"], [c["label"] for c in shown["choices"]]) == ("choice", True, ["Lane A", "Lane B", "A tie"])
    for me, pick in zip(people, ("B", "B", "A", "B"), strict=True):
        assert send(phone, me, "act-predict-4", pick)["state"] == "accepted"
    assert send(phone, people[3], "act-predict-4", "C")["answer"] == "C"  # a change while it is open replaces the earlier answer
    assert reveal(client, "b") == 409  # the verdict cannot show while the question is open

    toggle(client)  # closed when the agents start
    assert send(phone, people[0], "act-predict-4", "A")["state"] == "not_open"
    cap = capture(client)
    assert [b["count"] for b in cap["result"]["bars"]] == [1, 2, 1] and cap["result"]["revealed"] is None

    assert reveal(client, "b") == 200  # after the judge runs
    cap = capture(client)
    result = cap["result"]
    assert (cap["reveal"], result["revealed"], result["right"], result["right_percent"]) == ("b", "b", 2, 50)
    assert [b["count"] for b in result["bars"]] == [1, 2, 1]  # the split is the one that closed

    frozen = json.loads((client.app.state.live.folder / "live" / "captures" / "act-predict-4.json").read_text(encoding="utf-8"))
    assert frozen["result"]["revealed"] == "b" and frozen["item"]["options"]["revealed"] == "b"  # kept for the debrief
    assert reveal(client, "clear") == 200 and capture(client)["result"]["revealed"] is None
    assert reveal(client, "maybe") == 422


def test_a_verdict_survives_a_restart_of_the_capture_state(rig) -> None:
    client, phone, pin, sid = rig
    goto(client, "act-predict-4")
    toggle(client)
    me = join(phone, pin, "Ana")
    assert send(phone, me, "act-predict-4", "A")["state"] == "accepted"
    toggle(client)
    assert reveal(client, "tie") == 200
    capture_service = client.app.state.capture
    capture_service.reveals.clear()
    capture_service._session = None  # what a restarted server does: read captures.json again
    capture_service._load()
    assert capture_service.reveals == {"act-predict-4": "tie"}


def test_a_verdict_is_only_for_a_prediction(rig) -> None:
    client, _, _, _ = rig
    goto(client, "act-asked-4")
    toggle(client)
    toggle(client)
    assert reveal(client, "a") == 409


def test_asked_or_warned_is_one_tap_per_lane_and_self_reported(rig) -> None:
    client, phone, pin, sid = rig
    goto(client, "act-asked-4")
    toggle(client)
    ana, ben = join(phone, pin, "Ana"), join(phone, pin, "Ben")
    shown = view(phone, ana)
    assert (shown["control"], shown["lanes"], shown["answers"]) == ("lanes", ["a", "b"], ["yes", "no", "unseen"])
    refused = send(phone, ana, "act-asked-4", "A yes")
    assert refused["status"] == 422 and refused["error"]["detail"] == {"reason": "no_answer_b", "lane": "B"}
    assert send(phone, ana, "act-asked-4", "A no B yes")["answer"] == "A no B yes"
    assert send(phone, ben, "act-asked-4", "A unseen B yes")["state"] == "accepted"
    result = capture(client)["result"]
    assert result["lanes"] == {"a": {"yes": 0, "no": 1, "unseen": 1}, "b": {"yes": 2, "no": 0, "unseen": 0}}
    assert result["self_reported"] is True
    toggle(client)
    assert send(phone, ana, "act-asked-4", "A yes B yes")["state"] == "not_open"
