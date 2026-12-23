"""The live hub: run order, movement, timers, clocks, durability and /ws sync."""

from __future__ import annotations

import json
import sys
import threading
from pathlib import Path

import pytest

from src.configuration.config import load_config
from src.files.jsonl import read_jsonl
from src.live.actions import run_action
from src.live.hub import LiveError, LiveHub, now_ms
from src.live.plan import DEFAULT_TITLES, build_run, one_line
from src.sessions.model import parse_session
from src.sessions.store import SessionStore
from tests.fixtures.demo import PLAN, build_demo_session


@pytest.fixture
def demo(isolated_env: Path) -> tuple[str, Path]:
    return build_demo_session(isolated_env / "sessions" / "demo" / "live", isolated_env / "sessions.local.yaml")


@pytest.fixture
def hub(demo: tuple[str, Path]) -> LiveHub:
    h = LiveHub(SessionStore(load_config()))
    h.activate(demo[0])
    return h


def test_run_keeps_hidden_items_marked_and_plans_section_starts() -> None:
    run = build_run(parse_session(PLAN), None)
    ids = [it["id"] for it in run["items"]]
    assert len(ids) == 18 and [it["id"] for it in run["items"] if it["hidden"]] == ["act-pairs"]  # "In this session" off
    assert [it["index"] for it in run["items"]] == list(range(18))
    starts = [s["planned_start"] for s in run["sections"]]
    assert starts == [0, 20, 60, 70, 110]  # a hidden item adds and removes no planned time
    assert run["sections"][2]["has_break"] is True
    brk = next(it for it in run["items"] if it["kind"] == "break")
    assert brk["title"] == "Coffee break" and brk["timer"]["start"] == "on_enter"
    # an untitled slide without slides.json falls back to "Slide <id>"
    assert run["items"][0]["title"] == "Slide 101" and run["items"][0]["slide_missing"] is True


def test_a_section_opens_on_its_first_shown_item() -> None:
    session = parse_session(PLAN)
    session.sections[1].items[0].include = False  # the readme section's first slide
    run = build_run(session, None)
    assert run["sections"][1]["first_index"] == 6  # slide 105, not the hidden slide 104 at 5
    for it in session.sections[1].items:
        it.include = False
    assert build_run(session, None)["sections"][1]["first_index"] is None


def test_next_and_prev_step_over_hidden_items_but_goto_opens_one(hub: LiveHub) -> None:
    hidden = next(it for it in hub.items if it["hidden"])
    before, after = hub.items[hidden["index"] - 1], hub.items[hidden["index"] + 1]
    hub.goto(before["index"])
    run_action(hub, "next")
    assert hub.current()["id"] == after["id"]  # Next skips the hidden item
    run_action(hub, "prev")
    assert hub.current()["id"] == before["id"]  # and so does Previous
    run_action(hub, "goto", str(hidden["index"] + 1))
    assert hub.current()["id"] == hidden["id"]  # the presenter can still open it on purpose
    run_action(hub, "next")
    assert hub.current()["id"] == after["id"]  # Next from a hidden item goes on to the next shown one
    hub.goto(hidden["index"])
    run_action(hub, "prev")
    assert hub.current()["id"] == before["id"]


def test_next_and_prev_stop_at_the_ends_when_the_edge_items_are_hidden(hub: LiveHub) -> None:
    last, first = len(hub.items) - 1, 0
    hub.items[last]["hidden"] = hub.items[first]["hidden"] = True
    hub.goto(last - 1)
    hub.next()  # nothing shown after: stay
    assert hub.index == last - 1
    hub.goto(first + 1)
    hub.prev()
    assert hub.index == first + 1


def test_a_timer_that_advances_skips_a_hidden_item(hub: LiveHub) -> None:
    item = hub.items[3]
    hub.items[4]["hidden"] = True
    item["timer"] = {"enabled": True, "seconds": 5, "start": "manual", "show_on": "stage", "end": "advance"}
    hub.goto(3)
    hub.timer_toggle()
    hub.timers[item["id"]].running_since = now_ms() - 6_000
    hub._timer_end(item["id"])
    assert hub.index == 5


def test_movement_and_bounds(hub: LiveHub) -> None:
    assert hub.index == 0 and hub.current()["title"] == "Welcome to the workshop"
    run_action(hub, "next")
    assert hub.current()["id"] == "act-map"
    run_action(hub, "prev")
    run_action(hub, "prev")  # clamps at the first item
    assert hub.index == 0
    run_action(hub, "goto_section", "4")
    assert hub.current()["section_id"] == "sec-agreement"
    run_action(hub, "goto", "999")
    assert hub.index == len(hub.items) - 1
    with pytest.raises(LiveError) as err:
        run_action(hub, "goto_section", "9")
    assert err.value.code == "no_section"
    with pytest.raises(LiveError) as err:
        run_action(hub, "nope")
    assert err.value.code == "unknown_action"


def test_blackout_and_names_toggle(hub: LiveHub) -> None:
    run_action(hub, "blackout")
    run_action(hub, "names_toggle")
    snap = hub.snapshot()["state"]
    assert snap["blackout"] is True and snap["names"] is True
    run_action(hub, "blackout")
    assert hub.snapshot()["state"]["blackout"] is False


def test_on_enter_timer_starts_when_the_break_opens(hub: LiveHub) -> None:
    brk = next(it for it in hub.items if it["kind"] == "break")
    hub.goto(brk["index"])
    t = hub.timers[brk["id"]]
    assert t.running_since is not None and t.total == 600


def test_timer_toggle_add_minute_reset(hub: LiveHub) -> None:
    with pytest.raises(LiveError) as err:
        run_action(hub, "timer_toggle")  # the first slide has no timer
    assert err.value.code == "no_timer"
    hub.goto(1)  # act-map: 120 s, starts with the capture
    run_action(hub, "timer_toggle")
    t = hub.timers["act-map"]
    assert t.running_since is not None
    run_action(hub, "timer_toggle")
    assert t.running_since is None and 119 <= t.remaining(now_ms()) <= 120
    run_action(hub, "timer_add_minute")
    assert t.total == 180
    run_action(hub, "timer_reset")
    assert "act-map" not in hub.timers


def test_timer_end_behaviours(hub: LiveHub) -> None:
    sent: list[dict] = []
    client = hub.connect("presenter")
    client.push = sent.append  # type: ignore[method-assign]
    # chime: the break's timer
    brk = next(it for it in hub.items if it["kind"] == "break")
    hub.goto(brk["index"])
    hub.timers[brk["id"]].running_since = now_ms() - 601_000
    hub._timer_end(brk["id"])
    assert hub.timers[brk["id"]].done is True
    assert any(m.get("type") == "chime" for m in sent)
    # advance: only while the item is on stage
    item = hub.items[3]
    item["timer"] = {"enabled": True, "seconds": 5, "start": "manual", "show_on": "stage", "end": "advance"}
    hub.goto(3)
    hub.timer_toggle()
    hub.timers[item["id"]].running_since = now_ms() - 6_000
    hub._timer_end(item["id"])
    assert hub.index == 4
    # a minute added after the end restarts a fresh running minute
    hub.goto(3)
    hub.timer_add_minute()
    t = hub.timers[item["id"]]
    assert t.done is False and t.running_since is not None and t.total == 60


def test_clock_start_records_section_entries(hub: LiveHub) -> None:
    hub.next()
    assert hub.section_entered == {}  # the clock is not running yet
    hub.clock_start()
    assert list(hub.section_entered) == ["sec-welcome"]
    run_action(hub, "goto_section", "2")
    assert "sec-readme" in hub.section_entered
    hub.clock_reset()
    assert hub.clock_started_at is None and hub.section_entered == {}


def test_state_and_events_survive_a_restart(hub: LiveHub, demo: tuple[str, Path]) -> None:
    sid, folder = demo
    hub.clock_start()
    hub.goto(5)
    hub.toggle_blackout()
    events = [json.loads(line) for line in (folder / "live" / "events.jsonl").read_text(encoding="utf-8").splitlines()]
    assert [e["event"] for e in events][:3] == ["session_live", "clock_start", "item"]
    fresh = LiveHub(SessionStore(load_config()))
    fresh.activate(sid)
    assert fresh.index == 5 and fresh.blackout is True and fresh.clock_started_at == hub.clock_started_at


def test_the_live_session_is_resumed_at_startup(demo: tuple[str, Path], isolated_env: Path) -> None:
    sid, folder = demo
    pointer = isolated_env / "data" / "live.json"
    hub = LiveHub(SessionStore(load_config()), last_live=pointer)
    assert hub.resume_last() is None and hub.session_id is None  # nothing was live
    hub.activate(sid)
    hub.clock_start()
    at = hub.item_by_id("slide-105")["index"]  # a slide with a manual timer
    hub.goto(at)
    hub.timer_toggle()
    assert json.loads(pointer.read_text(encoding="utf-8"))["session_id"] == sid
    assert json.loads((folder / "live" / "state.json").read_text(encoding="utf-8"))["live"] is True
    fresh = LiveHub(SessionStore(load_config()), last_live=pointer)  # a crash, then a fresh server
    assert fresh.resume_last() == sid
    assert fresh.session_id == sid and fresh.index == at and fresh.clock_started_at == hub.clock_started_at
    assert fresh.timers["slide-105"].running_since is not None
    assert fresh.snapshot()["state"]["timers"] == hub.snapshot()["state"]["timers"]
    events = [json.loads(line) for line in (folder / "live" / "events.jsonl").read_text(encoding="utf-8").splitlines()]
    assert events[-1]["event"] == "session_live" and events[-1]["resumed"] is True and events[-1]["index"] == at
    assert fresh.resume_last() is None  # already live: nothing to do


def test_a_closed_session_is_never_resumed(demo: tuple[str, Path], isolated_env: Path) -> None:
    sid, folder = demo
    pointer = isolated_env / "data" / "live.json"
    state = folder / "live" / "state.json"
    hub = LiveHub(SessionStore(load_config()), last_live=pointer)
    hub.activate(sid)
    hub.goto(3)
    hub.deactivate()  # the presenter's Close
    assert not pointer.exists() and json.loads(state.read_text(encoding="utf-8"))["live"] is False
    stale = json.dumps({"session_id": sid})
    pointer.write_text(stale, encoding="utf-8")  # a pointer whose removal failed: state.json still says closed
    fresh = LiveHub(SessionStore(load_config()), last_live=pointer)
    assert fresh.resume_last() is None and fresh.session_id is None and not pointer.exists()
    # A state.json from before the resume (no "live" key) is no proof it was live either.
    data = json.loads(state.read_text(encoding="utf-8"))
    del data["live"]
    state.write_text(json.dumps(data), encoding="utf-8")
    pointer.write_text(stale, encoding="utf-8")
    assert fresh.resume_last() is None and fresh.session_id is None
    # Nor is a session the ledger no longer lists; going live by hand still restores the position.
    pointer.write_text(json.dumps({"session_id": "0123456789"}), encoding="utf-8")
    assert fresh.resume_last() is None
    fresh.activate(sid)
    assert fresh.index == 3


def test_the_server_resumes_at_startup_unless_switched_off(demo: tuple[str, Path], isolated_env: Path) -> None:
    from fastapi.testclient import TestClient

    from app.webapp.server import create_app
    from tests.conftest import write_test_config

    sid, _ = demo
    with TestClient(create_app(), client=("127.0.0.1", 50000)) as c:
        c.post("/api/live/activate", json={"session": sid}).raise_for_status()
        c.post("/api/actions/goto/3").raise_for_status()
    with TestClient(create_app(), client=("127.0.0.1", 50000)) as c:  # a restart: live again, no "Go live"
        state = c.get("/api/live").json()["state"]
        assert state["session_id"] == sid and state["index"] == 2
    write_test_config(isolated_env / "config.json", session_root=str(isolated_env / "sessions"),
                      live={"resume_on_start": False})
    with TestClient(create_app(), client=("127.0.0.1", 50000)) as c:
        assert c.get("/api/live").json()["state"]["active"] is False


@pytest.mark.skipif(sys.platform != "win32", reason="Windows refuses to replace a file another program holds open")
def test_state_written_while_onedrive_holds_it_open(hub: LiveHub, demo: tuple[str, Path]) -> None:
    state = demo[1] / "live" / "state.json"
    # held for a moment (OneDrive uploading it): the write waits and goes through
    held = open(state, encoding="utf-8")
    threading.Timer(0.1, held.close).start()
    hub.goto(3)
    assert hub.write_error is None and json.loads(state.read_text(encoding="utf-8"))["item_id"] == hub.current()["id"]
    # held for longer: kept in memory with a warning, which goes with the next good write
    with open(state, encoding="utf-8"):
        hub.goto(4)
        assert hub.write_error == "Could not write state.json in the session folder — kept in memory"
    hub.goto(5)
    assert hub.write_error is None and json.loads(state.read_text(encoding="utf-8"))["item_id"] == hub.current()["id"]


def test_a_failed_event_is_kept_and_written_with_the_next_one(hub: LiveHub, demo: tuple[str, Path],
                                                              fail_append_once) -> None:
    fail_append_once("events.jsonl")
    hub.goto(3)
    assert hub.write_error == "Could not write events.jsonl in the session folder — kept in memory"
    hub.goto(4)
    assert hub.write_error is None
    moves = [r["index"] for r in read_jsonl(demo[1] / "live" / "events.jsonl") if r["event"] == "item"]
    assert moves == [3, 4]  # the kept one first, each once


def test_plan_save_reloads_and_keeps_the_current_item(hub: LiveHub, demo: tuple[str, Path]) -> None:
    sid, _ = demo
    hub.goto(4)
    current = hub.current()["id"]
    session = hub.store.load(sid)
    session.sections[0].items[0].include = False  # hide an item before the current one
    hub.store.save(sid, session)
    hub._reload(sid)
    assert hub.current()["id"] == current and hub.index == 4  # a hidden item stays in the run, so nothing shifts


def test_ws_keeps_stage_and_presenter_in_sync(client, demo: tuple[str, Path]) -> None:
    sid, _ = demo
    assert client.post("/api/live/activate", json={"session": sid}).status_code == 200
    with client.websocket_connect("/ws?role=stage") as stage, client.websocket_connect("/ws?role=presenter") as presenter:
        for ws in (stage, presenter):
            assert ws.receive_json()["type"] == "plan"
            assert ws.receive_json()["type"] == "state"
        stage.send_json({"type": "hello", "w": 1920, "h": 1080})
        presenter.send_json({"type": "action", "action": "next"})

        def until(ws, pred):
            for _ in range(20):
                m = ws.receive_json()
                if m["type"] == "state" and pred(m["state"]):
                    return m["state"]
            raise AssertionError("state never arrived")

        s = until(stage, lambda st: st["index"] == 1)
        assert s["item_id"] == "act-map"
        p = until(presenter, lambda st: st["index"] == 1 and st["stages"] == [{"w": 1920, "h": 1080}])
        assert p["item_id"] == "act-map"
        presenter.send_json({"type": "action", "action": "timer_toggle"})
        assert until(stage, lambda st: "act-map" in st["timers"])["timers"]["act-map"]["running_since"]
        stage.send_json({"type": "action", "action": "bogus"})
        for _ in range(10):
            m = stage.receive_json()
            if m["type"] == "error":
                assert m["code"] == "unknown_action"
                break
        else:
            raise AssertionError("no error message")


def test_rest_actions_and_errors(client, demo: tuple[str, Path]) -> None:
    r = client.post("/api/actions/next")
    assert r.status_code == 409 and r.json()["error"]["code"] == "not_live"
    assert client.post("/api/live/activate", json={"session": "nope"}).status_code == 404
    client.post("/api/live/activate", json={"session": demo[0]})
    assert client.post("/api/actions/next").json() == {"action_id": "next", "ok": True}
    assert client.get("/api/live").json()["state"]["index"] == 1
    ids = {a["id"] for a in client.get("/api/actions").json()["actions"]}
    assert {"next", "prev", "blackout", "timer_toggle", "goto_section"} <= ids
    assert client.post("/api/live/deactivate").json() == {"active": False}
    assert client.get("/api/live").json()["plan"]["active"] is False


def test_one_line_joins_the_stage_line_breaks() -> None:
    # A title typed with "\n" breaks on the stage; lists and the results show it on one line.
    assert one_line("What switches\nthis group off?") == "What switches this group off?"
    assert one_line("Two\nlines ") == "Two lines"
    assert one_line("") == ""


def test_notes_from_the_plan_replace_the_slide_notes() -> None:
    meta = {"slides": [{"slide_id": 7, "title": "Hello", "notes": "From the deck", "file": "slide-7.png"}]}
    s = parse_session({"title": "x", "sections": [{"name": "S", "items": [
        {"kind": "slide", "slide_id": 7}, {"kind": "slide", "slide_id": 7, "notes": "Mine"},
        {"kind": "break", "notes": "Stretch"}, {"kind": "activity", "type": "feed", "title": "Ideas"}]}]})
    notes = [(it["notes"], it["notes_own"]) for it in build_run(s, meta)["items"]]
    assert notes == [("From the deck", False), ("Mine", True), ("Stretch", True), ("", False)]
    from src.sessions.model import dump_session
    dumped = [i for sec in dump_session(s)["sections"] for i in sec["items"]]
    assert "notes" not in dumped[0] and dumped[1]["notes"] == "Mine"


def test_the_session_language_names_default_titles_and_the_hint() -> None:
    raw = {"title": "x", "language": "es", "chat_hint": "Write your answer in the Zoom chat", "sections": [{"name": "S", "items": [
        {"kind": "break"}, {"kind": "activity", "type": "groups_reveal"}, {"kind": "break", "title": "Café"},
        {"kind": "activity", "type": "quiz_lobby"}, {"kind": "activity", "type": "quiz_podium"}]}]}
    s = parse_session(raw)
    assert s.chat_hint == ""  # the old stored English default now follows the language
    run = build_run(s, None)
    assert run["language"] == "es" and run["chat_hint"] == ""
    assert [it["title"] for it in run["items"]] == ["Descanso", "¿Con quién estás?", "Café", "Quiz", "Podio"]
    raw["language"] = "en"  # English keeps the quiz types' own labels (#91)
    assert [it["title"] for it in build_run(parse_session(raw), None)["items"]][3:] == ["Quiz lobby", "Quiz podium"]
    assert parse_session({"title": "x", "chat_hint": "Escribe en el chat"}).chat_hint == "Escribe en el chat"
    with pytest.raises(ValueError):
        parse_session({"title": "x", "language": "fr"})


def test_the_session_says_how_people_answer() -> None:
    s = parse_session({"title": "x", "sections": []})
    assert s.answer_via == "both"  # a plan that never set it advertises both routes
    assert build_run(s, None)["answer_via"] == "both"
    for via in ("room", "chat"):
        assert build_run(parse_session({"title": "x", "answer_via": via}), None)["answer_via"] == via
    with pytest.raises(ValueError):
        parse_session({"title": "x", "answer_via": "phone"})


def test_default_titles_match_the_stage_words() -> None:
    # src/live/plan.py and stage-words.js say the same default titles in each language.
    js = (Path(__file__).resolve().parents[3] / "app" / "webapp" / "static" / "js" / "stage-words.js").read_text(encoding="utf-8")
    for lang, titles in DEFAULT_TITLES.items():
        block = js.split(f"  {lang}: {{", 1)[1].split("\n  },", 1)[0]
        for key, js_key in (("break", "break"), ("breakout", "breakout"), ("groups_reveal", "reveal"), ("room_join", "join"),
                             ("form", "feedback")):
            assert f"{js_key}: '{titles[key]}'" in block, (lang, key)


def test_a_slide_with_text_boxes_is_drawn_by_the_stage_unless_kept_as_a_picture() -> None:
    box = {"x": 96, "y": 54, "w": 960, "h": 108, "text": "Hello", "size": 80, "color": "#1f1f1f", "align": "left", "anchor": "top", "pad": [0, 0, 0, 0]}
    meta = {"slides": [{"slide_id": 7, "title": "Hello", "file": "slide-7.png", "bg_file": "slide-7-bg.png", "boxes": [box]},
                       {"slide_id": 8, "title": "Picture", "file": "slide-8.png"}]}
    s = parse_session({"title": "x", "sections": [{"name": "S", "items": [
        {"kind": "slide", "slide_id": 7}, {"kind": "slide", "slide_id": 7, "live_text": False}, {"kind": "slide", "slide_id": 8}]}]})
    run = build_run(s, meta)["items"]
    assert run[0]["slide_bg"] == "slide-7-bg.png" and run[0]["text_boxes"] == [box] and run[0]["slide_file"] == "slide-7.png"
    assert "text_boxes" not in run[1] and "text_boxes" not in run[2]


def test_a_breakout_says_its_round_and_carries_the_rooms() -> None:
    rounds = {"pairs": [["A", "B"], ["C", "D"]], "g4a": [["A", "B", "C", "D"]]}
    s = parse_session({"title": "x", "sections": [{"name": "S", "items": [
        {"kind": "breakout", "options": {"round": "pairs"}, "timer": {"seconds": 600}},
        {"kind": "breakout", "title": "Share in fours", "options": {"round": "g4a"}}, {"kind": "breakout"}]}]})
    assert [it.id[:4] for it in s.all_items()] == ["bko-"] * 3
    run = build_run(s, None, rounds)["items"]
    assert [(it["title"], it["rooms"]) for it in run] == [
        ("Breakout rooms", rounds["pairs"]), ("Share in fours", rounds["g4a"]), ("Breakout rooms", [])]
    assert run[0]["timer"]["seconds"] == 600
    assert build_run(parse_session({"title": "x", "language": "es", "sections": [{"name": "S", "items": [{"kind": "breakout"}]}]}),
                     None)["items"][0]["title"] == "Salas de grupos"
