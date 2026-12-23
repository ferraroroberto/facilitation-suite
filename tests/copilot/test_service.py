"""The copilot end to end inside the live hub: two synthetic WAV channels → chunks → the (fake) hub →
transcript.jsonl with speaker labels → hints; stale hints dropped; failures told apart."""

from __future__ import annotations

import json
import threading
import time
from collections.abc import Callable, Iterator
from dataclasses import replace
from pathlib import Path

import pytest

from src.configuration.config import CopilotConfig, load_config
from src.copilot.audio import read_pcm, write_wav
from src.copilot.context import Run
from src.copilot.hints import Line
from src.copilot.service import CopilotError, CopilotService
from src.files.jsonl import read_jsonl
from src.live.actions import ACTIONS, Action, run_action
from src.live.hub import LiveHub, now_ms
from src.sessions.store import SessionStore
from tests.copilot.synth import speech
from tests.fixtures.demo import build_demo_session
from tests.fixtures.fake_hub import FakeHub

# Short chunks so a test runs in seconds: 1 s minimum, a 200 ms pause cuts.
FAST = {"min_chunk_s": 1, "max_chunk_s": 3, "silence_ms": 200, "hint_interval_s": 0}


def wait_for(cond: Callable[[], object], timeout: float = 10.0) -> None:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if cond():
            return
        time.sleep(0.05)
    raise AssertionError("timed out waiting")


@pytest.fixture
def hub_fake() -> Iterator[FakeHub]:
    fake = FakeHub()
    yield fake
    fake.close()


@pytest.fixture
def live(isolated_env: Path) -> LiveHub:
    sid, _ = build_demo_session(isolated_env / "sessions" / "demo" / "live", isolated_env / "sessions.local.yaml")
    hub = LiveHub(SessionStore(load_config()))
    hub.activate(sid)
    return hub


def make(live: LiveHub, consent: bool = True, **cfg: object) -> tuple[CopilotService, list[CopilotConfig]]:
    box = [replace(CopilotConfig(), **cfg)]
    service = CopilotService(live, lambda: box[0])
    if consent:
        service.confirm_consent()
    return service, box


def test_two_channels_become_a_labelled_transcript_and_hints(live: LiveHub, hub_fake: FakeHub, tmp_path: Path) -> None:
    write_wav(tmp_path / "me.wav", speech([("voice", 1.2), ("pause", 0.4)]))
    write_wav(tmp_path / "them.wav", speech([("pause", 0.2), ("voice", 1.2), ("pause", 0.4)]))
    hub_fake.transcripts += ["So which idea first?", "The cheapest one, I think."]
    copilot, _ = make(live, hub_url=hub_fake.url, capture="files", feed_dir=str(tmp_path), **FAST)
    copilot.start()
    folder = live.folder / "live" / "copilot"
    wait_for(lambda: len(read_jsonl(folder / "transcript.jsonl")) == 2)
    lines = read_jsonl(folder / "transcript.jsonl")
    assert sorted(line["speaker"] for line in lines) == ["me", "them"]
    assert all(line["t1"] > line["t0"] >= 0 and line["lag_ms"] >= 0 and line["text"] for line in lines)
    calls = hub_fake.calls_to("/v1/audio/transcriptions")
    assert len(calls) == 2 and {c["language"] for c in calls} == {"en"} and {c["model"] for c in calls} == {"whisper"}
    # the "them" line asked for hints with the plan's prefix and the line itself
    wait_for(lambda: copilot.snapshot()["hints"])
    snap = copilot.snapshot()
    assert snap["hints"][0]["type"] == "next_q" and snap["hints_model"] == "claude_haiku"
    prompt = hub_fake.calls_to("/v1/chat/completions")[0]["messages"][1]["content"]
    assert "On stage now:" in prompt and "them: " in prompt
    record = read_jsonl(folder / "hints.jsonl")[0]
    assert record["model"] == "claude_haiku" and record["lag_ms"] >= 0 and record["reason"] == "them"
    copilot.stop()
    assert not copilot.snapshot()["on"]
    # both channels were kept on disk as they arrived (the last part with the stop)
    wait_for(lambda: len(list(folder.glob("*.wav"))) == 2 and all(len(read_pcm(p)) > 40000 for p in folder.glob("*.wav")))


def test_an_item_change_clears_hints_and_drops_an_answer_for_the_old_item(live: LiveHub, hub_fake: FakeHub) -> None:
    copilot, _ = make(live, hub_url=hub_fake.url, capture="off", **FAST)
    copilot.start()
    copilot.inject([("them", "We are running out of time")])
    wait_for(lambda: copilot.snapshot()["hints"])
    hub_fake.delay_s = 0.6
    copilot.inject([("them", "One more thing")])  # its answer comes back after the item changed
    live.next()
    assert copilot.snapshot()["hints"] == []  # cleared at once: they were for the item that left
    wait_for(lambda: len(read_jsonl(live.folder / "live" / "copilot" / "hints.jsonl")) >= 3)
    records = read_jsonl(live.folder / "live" / "copilot" / "hints.jsonl")
    assert any(r.get("dropped") == "stale" for r in records)
    assert {r["reason"] for r in records} >= {"inject", "item"}
    wait_for(lambda: copilot.snapshot()["hints_item_id"] == live.current()["id"])  # the new item's own hints


def test_local_only_asks_the_local_model_alone(live: LiveHub, hub_fake: FakeHub) -> None:
    copilot, _ = make(live, hub_url=hub_fake.url, capture="off", **FAST)
    copilot.set_local_only(True)
    assert live.store.load(live.session_id).copilot_local_only is True  # saved in session.yaml
    copilot.start()
    copilot.inject([("them", "This stays on this machine")])
    wait_for(lambda: copilot.snapshot()["hints"])
    assert [c["model"] for c in hub_fake.calls_to("/v1/chat/completions")] == ["agentic_light"]


def test_interview_mode_changes_the_prompt_and_the_speaker_label(live: LiveHub, hub_fake: FakeHub) -> None:
    copilot, _ = make(live, hub_url=hub_fake.url, capture="off", **FAST)
    copilot.set_mode("interview", "  Alex   Doe ")
    saved = live.store.load(live.session_id)
    assert (saved.copilot_mode, saved.copilot_interviewee) == ("interview", "Alex Doe")  # saved in session.yaml
    copilot.start()
    assert (copilot.snapshot()["mode"], copilot.snapshot()["interviewee"]) == ("interview", "Alex Doe")
    copilot.inject([("me", "What slowed the last release?"), ("them", "Late changes, mostly")])
    wait_for(lambda: copilot.snapshot()["hints"])
    system, user = (m["content"] for m in hub_fake.calls_to("/v1/chat/completions")[0]["messages"])
    assert "'Alex Doe' is the interviewee" in system
    assert "me: What slowed the last release?" in user and "Alex Doe: Late changes, mostly" in user
    lines = read_jsonl(live.folder / "live" / "copilot" / "transcript.jsonl")
    assert [line["speaker"] for line in lines] == ["me", "them"]  # the file keeps the channel names
    copilot.set_mode("workshop")  # switched while on: the next hint is asked at once, in the workshop shape
    wait_for(lambda: len(hub_fake.calls_to("/v1/chat/completions")) == 2)
    system, user = (m["content"] for m in hub_fake.calls_to("/v1/chat/completions")[1]["messages"])
    assert "'them' is everyone else on the call" in system and "them: Late changes, mostly" in user
    assert live.store.load(live.session_id).copilot_interviewee == "Alex Doe"  # the name is kept for later
    with pytest.raises(CopilotError) as err:
        copilot.set_mode("panel")
    assert err.value.status == 422 and live.store.load(live.session_id).copilot_mode == "workshop"
    copilot.stop()


def test_failures_are_kept_apart_and_clear(live: LiveHub, hub_fake: FakeHub) -> None:
    copilot, box = make(live, hub_url="http://127.0.0.1:9", capture="off", **FAST)
    copilot.start()
    copilot.inject([("them", "Hello")])
    wait_for(lambda: copilot.snapshot()["problems"])
    assert [p["code"] for p in copilot.snapshot()["problems"]] == ["hub_down"]
    box[0] = replace(box[0], hub_url=hub_fake.url, hint_timeout_s=1)
    hub_fake.delay_s = 1.5
    copilot.inject([("them", "Hello again")])
    wait_for(lambda: [p["code"] for p in copilot.snapshot()["problems"]] == ["hint_timeout"])
    hub_fake.delay_s = 0
    hub_fake.failing |= {"claude_haiku", "gemini_flash_lite", "agentic_light"}
    copilot.inject([("them", "And again")])
    wait_for(lambda: [p["code"] for p in copilot.snapshot()["problems"]] == ["hint_error"])
    hub_fake.failing.clear()
    copilot.inject([("them", "Fine now")])
    wait_for(lambda: copilot.snapshot()["problems"] == [] and copilot.snapshot()["hints"])


def test_a_channel_that_cannot_open_is_shown_and_the_rest_carries_on(live: LiveHub, hub_fake: FakeHub, tmp_path: Path) -> None:
    write_wav(tmp_path / "them.wav", speech([("voice", 1.2), ("pause", 0.4)]))  # no me.wav
    copilot, _ = make(live, hub_url=hub_fake.url, capture="files", feed_dir=str(tmp_path), **FAST)
    copilot.start()
    wait_for(lambda: {c["speaker"]: c["state"] for c in copilot.snapshot()["channels"]} == {"me": "error", "them": "recording"})
    assert "not available" in copilot.snapshot()["channels"][0]["detail"]
    flags = {c["speaker"]: (c["starting"], c["recording"], c["failed"]) for c in copilot.snapshot()["channels"]}
    assert flags == {"me": (False, False, True), "them": (False, True, False)}  # what the presenter card reads
    wait_for(lambda: copilot.snapshot()["stats"]["lines"] == 1)
    copilot.stop()


def test_toggle_is_a_live_action_and_closing_the_session_stops_it(live: LiveHub, monkeypatch: pytest.MonkeyPatch) -> None:
    copilot, _ = make(live, capture="off", hub_url="")
    monkeypatch.setitem(ACTIONS, "copilot_toggle", Action("copilot_toggle", "Copilot on/off", lambda hub, arg: copilot.toggle()))
    run_action(live, "copilot_toggle")
    assert copilot.on and copilot.snapshot()["problems"][0]["code"] == "no_hub"
    with pytest.raises(CopilotError):
        CopilotService(LiveHub(live.store), lambda: CopilotConfig(capture="off", hub_url="")).start()  # nothing live
    folder = live.folder
    live.deactivate()
    assert not copilot.on
    assert {"copilot_on", "copilot_off"} <= {e["event"] for e in read_jsonl(folder / "live" / "events.jsonl")}


def test_a_plan_saved_from_an_older_copy_keeps_the_presenters_local_only_and_mode(live: LiveHub) -> None:
    copilot, _ = make(live, capture="off", hub_url="")
    older = live.store.load(live.session_id)  # the Plan tab loaded it before the switch was flipped
    copilot.set_local_only(True)
    copilot.set_mode("interview", "Alex Doe")
    live.store.save_plan(live.session_id, older)
    kept = live.store.load(live.session_id)
    assert kept.copilot_local_only is True
    assert (kept.copilot_mode, kept.copilot_interviewee) == ("interview", "Alex Doe")


def test_the_rolling_summary_waits_its_interval_then_rides_in_the_hint_prompt(live: LiveHub, hub_fake: FakeHub) -> None:
    copilot, _ = make(live, hub_url=hub_fake.url, capture="off", summary_interval_s=300, **FAST)
    copilot.start()
    copilot.inject([("them", "Releases slip because changes come late")])
    wait_for(lambda: hub_fake.hint_calls())
    assert hub_fake.summary_calls() == []  # less than five minutes of transcript: nothing to fold yet
    copilot.summariser.due -= 300  # five minutes later
    copilot.inject([("them", "So a change freeze one week before")])
    wait_for(lambda: (live.folder / "live" / "copilot" / "summary.json").is_file())
    folded = hub_fake.summary_calls()[0]["messages"][1]["content"]
    assert "changes come late" in folded and "change freeze one week" in folded  # every line since the start
    saved = json.loads((live.folder / "live" / "copilot" / "summary.json").read_text(encoding="utf-8"))
    assert saved["text"] == hub_fake.summary and saved["model"] == "claude_haiku"
    calls = len(hub_fake.hint_calls())
    copilot.inject([("them", "Who tells product?")])
    wait_for(lambda: len(hub_fake.hint_calls()) > calls)
    assert f"summarised: {hub_fake.summary}" in hub_fake.hint_calls()[-1]["messages"][1]["content"]
    assert copilot.snapshot()["stats"]["summaries"] == 1
    copilot.stop()
    copilot.start()  # switched off and on: the summary is still there for the next prompt
    assert copilot.summariser.text == hub_fake.summary


def test_a_section_running_late_gets_one_computed_drift_hint_and_no_model_call(live: LiveHub, hub_fake: FakeHub) -> None:
    copilot, _ = make(live, hub_url=hub_fake.url, capture="off", drift_hint_minutes=5, **FAST)
    copilot.start()
    section = live.current()["section_id"]
    live.clock_started_at = now_ms() - 40 * 60_000  # 40 min into a 20-minute first section: 20 behind
    live.section_entered = {section: live.clock_started_at}
    copilot.hinting.check_drift()
    copilot.hinting.check_drift()  # once per section
    snap = copilot.snapshot()
    assert snap["hints"] == [{"type": "drift", "text": "20 min behind the plan in Welcome"}] and snap["hints_model"] == "clock"
    assert hub_fake.calls_to("/v1/chat/completions") == []
    records = [r for r in read_jsonl(live.folder / "live" / "copilot" / "hints.jsonl") if r["reason"] == "drift"]
    assert len(records) == 1 and records[0]["model"] == "clock" and records[0]["drift_min"] == 20


def test_past_the_hourly_cap_no_hint_is_asked_and_the_cap_is_its_own_line(live: LiveHub, hub_fake: FakeHub) -> None:
    copilot, _ = make(live, hub_url=hub_fake.url, capture="off", hint_calls_per_hour=2, **FAST)
    copilot.start()
    for n in (1, 2):
        copilot.inject([("them", f"Point number {n}")])
        wait_for(lambda n=n: len(read_jsonl(live.folder / "live" / "copilot" / "hints.jsonl")) == n)
    copilot.inject([("them", "A third point, past the cap")])
    time.sleep(0.3)
    assert len(hub_fake.hint_calls()) == 2
    problems = copilot.snapshot()["problems"]
    assert [(p["code"], p["level"]) for p in problems] == [("hint_capped", "warn")]
    assert problems[0]["message"].startswith("Hint cap reached — 2 hint calls in the last hour")
    assert copilot.snapshot()["stats"]["capped"] == 1


def test_switching_off_drops_the_waiting_hint_instead_of_waiting_for_the_call_in_flight(live: LiveHub, hub_fake: FakeHub) -> None:
    copilot, _ = make(live, hub_url=hub_fake.url, capture="off", **FAST)
    hub_fake.delay_s = 1.5  # a slow hub: the first call is still out when Copilot goes off
    before = set(threading.enumerate())
    copilot.start()
    run = copilot._run
    worker = next(t for t in set(threading.enumerate()) - before if t.name == "copilot-hints")
    copilot.inject([("them", "The first point")])
    wait_for(run.hints.empty)  # the worker has it: in flight
    copilot.inject([("them", "The second point")])  # waits behind it
    asked_at = time.monotonic()
    copilot.stop()
    assert time.monotonic() - asked_at < 0.5
    worker.join(10)
    assert not worker.is_alive()
    assert len(hub_fake.hint_calls()) == 1
    assert len(copilot.hinting.limit.calls) == 1  # the dropped request's place in the hourly cap came back


def test_a_hint_the_worker_picks_up_after_switching_off_is_never_asked(live: LiveHub, hub_fake: FakeHub) -> None:
    copilot, _ = make(live, hub_url=hub_fake.url, capture="off", **FAST)
    run = Run(live.session_id, "en", False)
    run.stopped.set()
    run.hints.put(object())  # taken just as Copilot went off, before the queue was emptied
    copilot.hinting.limit.take(0)
    copilot.hinting.worker(run)
    assert hub_fake.hint_calls() == [] and not copilot.hinting.limit.calls


def test_switching_off_during_a_failing_call_asks_no_further_model(live: LiveHub, hub_fake: FakeHub) -> None:
    copilot, _ = make(live, hub_url=hub_fake.url, capture="off", summary_interval_s=0, **FAST)
    hub_fake.delay_s = 0.5  # the first model is still thinking when Copilot goes off, then fails
    hub_fake.failing.add("claude_haiku")
    before = set(threading.enumerate())
    copilot.start()
    workers = [t for t in set(threading.enumerate()) - before if t.name in ("copilot-hints", "copilot-summary")]
    copilot.inject([("them", "The first point")])  # asks for a hint and for a summary
    wait_for(lambda: len(hub_fake.received) == 2)
    copilot.stop()
    for worker in workers:
        worker.join(10)
    assert len(workers) == 2 and not any(worker.is_alive() for worker in workers)
    assert [c["model"] for c in hub_fake.hint_calls()] == ["claude_haiku"]
    assert [c["model"] for c in hub_fake.summary_calls()] == ["claude_haiku"]


def test_a_summary_the_worker_picks_up_after_switching_off_is_never_asked(live: LiveHub, hub_fake: FakeHub) -> None:
    copilot, _ = make(live, hub_url=hub_fake.url, capture="off", summary_interval_s=0, **FAST)
    run = Run(live.session_id, "en", False)
    copilot._run = run  # no worker serves it: the request waits until the call below
    copilot.summariser.add(Line("them", "Releases slip because changes come late", time.time()))
    copilot.summariser.maybe_refresh()
    run.stopped.set()
    run.summaries.put(None)
    copilot.summariser.worker(run)
    assert hub_fake.received == [] and not copilot.summariser.limit.calls
    assert copilot.snapshot()["problems"] == []
    assert not (live.folder / "live" / "copilot" / "hints.jsonl").exists()


def test_the_playbook_feeds_the_hint_prompt_and_a_changed_file_is_read_again(live: LiveHub, hub_fake: FakeHub) -> None:
    copilot, _ = make(live, hub_url=hub_fake.url, capture="off", **FAST)
    assert copilot.snapshot()["playbook"] == {"exists": False, "chars": 0, "used_chars": 0}
    (live.folder / "playbook.md").write_text("# Playbook\n\nAlways ask for a concrete example.\n", encoding="utf-8")
    copilot.start()
    copilot.inject([("them", "We could test the cheapest idea first")])
    wait_for(lambda: hub_fake.calls_to("/v1/chat/completions"))
    prompt = hub_fake.calls_to("/v1/chat/completions")[0]["messages"][1]["content"]
    assert "Always ask for a concrete example." in prompt and prompt.index("Playbook") < prompt.index("On stage now:")
    assert copilot.snapshot()["playbook"]["exists"] is True
    (live.folder / "playbook.md").write_text("# Playbook\n\nKeep every question short and open.\n", encoding="utf-8")
    copilot.inject([("them", "And then?")])
    wait_for(lambda: len(hub_fake.calls_to("/v1/chat/completions")) >= 2)
    assert "Keep every question short and open." in hub_fake.calls_to("/v1/chat/completions")[-1]["messages"][1]["content"]


def test_a_solo_test_checks_the_facilitators_own_channel_and_labels_the_hint(live: LiveHub, hub_fake: FakeHub) -> None:
    copilot, _ = make(live, hub_url=hub_fake.url, capture="off", **FAST)
    with pytest.raises(CopilotError) as off:
        copilot.test_hint()
    assert off.value.code == "copilot_off"
    copilot.start()
    with pytest.raises(CopilotError) as quiet:
        copilot.test_hint()
    assert quiet.value.code == "nothing_heard"  # an empty transcript is not worth a model call
    assert copilot.snapshot()["last_check"] is None
    copilot._add_line("me", "I would start with the cheapest prototype", time.time(), {"injected": True})  # a solo dry run: only me
    copilot.test_hint()
    wait_for(lambda: copilot.snapshot()["hints"])
    snap = copilot.snapshot()
    assert snap["hints"] and all(h["test"] is True for h in snap["hints"])
    assert snap["last_check"]["outcome"] == "shown" and snap["last_check"]["test"] is True and snap["last_check"]["reason"] == "test"
    assert "me: I would start with the cheapest prototype" in hub_fake.calls_to("/v1/chat/completions")[0]["messages"][1]["content"]
    assert read_jsonl(live.folder / "live" / "copilot" / "hints.jsonl")[0]["reason"] == "test"
    copilot.inject([("them", "A real question from the call")])  # a real hint is never labelled
    wait_for(lambda: copilot.snapshot()["last_check"]["reason"] == "inject")
    assert not any(h.get("test") for h in copilot.snapshot()["hints"])


def test_status_says_when_each_channel_was_last_transcribed_and_its_level(live: LiveHub, hub_fake: FakeHub, tmp_path: Path) -> None:
    write_wav(tmp_path / "me.wav", speech([("voice", 1.2), ("pause", 0.4)]))
    write_wav(tmp_path / "them.wav", speech([("pause", 0.2), ("voice", 1.2), ("pause", 0.4)]))
    hub_fake.transcripts += ["So which idea first?", "The cheapest one, I think."]
    copilot, _ = make(live, hub_url=hub_fake.url, capture="files", feed_dir=str(tmp_path), **FAST)
    assert copilot.snapshot()["last_chunk_at"] == {}
    copilot.start()
    wait_for(lambda: set(copilot.snapshot()["last_chunk_at"]) == {"me", "them"})
    channels = {c["speaker"]: c for c in copilot.snapshot()["channels"]}
    assert all(c["level"] is not None and c["level"]["db"] < 0 for c in channels.values())
    copilot.stop()
    assert copilot.snapshot()["channels"] == []
