"""The score board in the room: 20 phones send 7 steps through the player API into one capture;
the live result holds the right averages and medians, a bad line is refused with its reason, a
resent step replaces its line, and the score CSV has one row per participant per step."""

from __future__ import annotations

import csv
import io
from collections.abc import Iterator
from typing import Any

import pytest
from fastapi.testclient import TestClient

from app.webapp.player.server import create_player_app
from tests.fixtures import score_board_room as room
from tests.fixtures.demo import build_demo_session
from tests.fixtures.quiz_plan import add_quiz_section
from tests.room.test_room_polls import capture, goto, join, send, view


@pytest.fixture
def rig(client: TestClient, isolated_env) -> Iterator[tuple[TestClient, TestClient, str, str]]:
    sid, folder = build_demo_session(isolated_env / "sessions" / "demo" / "board", isolated_env / "sessions.local.yaml")
    add_quiz_section(folder, room.plan()["sections"][0], at=99)
    assert client.post("/api/live/activate", json={"session": sid}).status_code == 200
    app = create_player_app(client.app.state.quiz, client.app.state.polls)
    with TestClient(app, client=("127.0.0.1", 50001)) as phone:
        yield client, phone, client.get("/api/live").json()["state"]["room"]["pin"], sid
    app.state.detach()


def results_of(client: TestClient) -> dict[str, Any]:
    return capture(client)["result"]


def test_twenty_phones_over_seven_steps_make_the_board_and_the_csv(rig) -> None:
    client, phone, pin, sid = rig
    goto(client, room.ITEM_ID)
    assert client.post("/api/actions/capture_toggle").status_code == 200
    people = [join(phone, pin, f"Phone {n + 1:02d}", key=f"k{n}") for n in range(room.PHONES)]
    shown = view(phone, people[0])
    assert shown["control"] == "text" and shown["multiline"] is True

    bad = send(phone, people[0], room.ITEM_ID, room.BAD_LINE)
    assert bad["status"] == 422 and bad["error"]["detail"] == {"reason": "no_lane_b", "lane": ""}
    assert results_of(client)["answers"] == 0

    for step in range(1, room.STEPS + 1):
        for n, me in enumerate(people):
            assert send(phone, me, room.ITEM_ID, room.score_line(n, step))["state"] == "accepted"
        result, want = results_of(client), room.expected(step)
        assert (result["current"], result["submitted"]) == (step, room.PHONES)
        assert {k: result["steps"][step - 1][k] for k in ("a", "b")} == {k: want[k] for k in ("a", "b")}
        assert result["medians"] == want["medians"]
    assert [s["submissions"] for s in result["steps"]] == [room.PHONES] * room.STEPS

    # A correction of an earlier step replaces that line; every other step keeps its own.
    assert send(phone, people[0], room.ITEM_ID, room.score_line(1, 3))["state"] == "accepted"
    result = results_of(client)
    assert result["answers"] == room.PHONES * room.STEPS and result["steps"][2]["submissions"] == room.PHONES

    assert client.post(f"/api/sessions/{sid}/exports/scores").status_code == 409  # nothing frozen yet
    assert client.post("/api/actions/capture_toggle").status_code == 200
    assert client.post(f"/api/sessions/{sid}/exports/scores").status_code == 200
    text = client.get(f"/api/sessions/{sid}/exports/scores.csv").content.decode("utf-8-sig")
    rows = list(csv.DictReader(io.StringIO(text)))
    assert len(rows) == room.PHONES * room.STEPS
    last = next(r for r in rows if r["Nickname"] == "Phone 02" and r["Step"] == "7")
    want = room.figures(1, 7)
    assert [last[f"A {c}"] for c in ("tests passed", "tests total", "app started", "page errors", "lines",
                                     "status spellings")] == [
        str(want["a"]["passed"]), str(want["a"]["total"]), "yes", str(want["a"]["page"]), str(want["a"]["loc"]),
        str(want["a"]["statuses"])]
    assert last["B tests passed"] == str(want["b"]["passed"])
