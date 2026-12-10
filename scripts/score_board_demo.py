"""A simulated room for the score board: 20 phones send their score lines over 7 steps.

    python -m scripts.score_board_demo [--base http://127.0.0.1:8456] [--player http://127.0.0.1:8451] [--pause 3]

Open the stage (``<base>/stage``) first and watch it. The script writes its own
session through the app's API, **makes it the live session**, starts it over,
joins the phones through the player's public API and sends one step at a time.
It then stops the capture, exports the score CSV and compares every number the
app holds with the numbers the lines were written from. Everything is synthetic
(``tests/fixtures/score_board_room.py``).

Exit 0: the board and the CSV match. Exit 1: they do not, or the app refused a step.
"""

from __future__ import annotations

import argparse
import sys
import time
import uuid
from typing import Any, Optional

from scripts.room_polls_demo import _call
from tests.fixtures import score_board_room as room

FOLDER = "score-board-demo"


def _expect(status_body: tuple[int, Any], what: str, ok: int = 200) -> Any:
    status, body = status_body
    if status != ok:
        raise RuntimeError(f"{what} failed: HTTP {status} {body}")
    return body


def ensure_session(base: str) -> str:
    """The demo session with the score board as its one item: created, or found by its title and reset."""
    status, body = _call(base, "POST", "/api/sessions", {"title": room.TITLE, "workshop": "demo", "folder": FOLDER})
    if status == 201:
        sid = str(body["id"])
    elif status == 409:
        rows = _expect(_call(base, "GET", "/api/sessions"), "listing the sessions").get("sessions") or []
        sid = next((str(r["id"]) for r in rows if r.get("title") == room.TITLE), "")
        if not sid:
            raise RuntimeError("the demo folder exists but is not in the session list: add it from the Sessions tab")
    else:
        raise RuntimeError(f"creating the demo session failed: HTTP {status} {body}")
    current = _expect(_call(base, "GET", f"/api/sessions/{sid}"), "reading the demo session")["session"]
    _expect(_call(base, "PUT", f"/api/sessions/{sid}", {"session": {**current, **room.plan()}}), "saving the demo plan")
    return sid


def state(base: str) -> dict[str, Any]:
    return _expect(_call(base, "GET", "/api/live"), "reading the live state")["state"]


def open_board(base: str, sid: str) -> str:
    """Make the demo live from a clean start with its capture running; returns the room's PIN."""
    _expect(_call(base, "POST", "/api/live/activate", {"session": sid}), "going live")
    _expect(_call(base, "POST", "/api/actions/session_reset"), "starting the session over")
    _expect(_call(base, "POST", "/api/actions/capture_toggle"), "starting the capture")
    return str(state(base)["room"]["pin"])


def join(player: str, pin: str, n: int) -> dict[str, Any]:
    body = _expect(_call(player, "POST", "/play/api/join",
                         {"pin": pin, "nickname": f"Phone {n + 1:02d}", "key": uuid.uuid4().hex}), "joining")
    if body.get("state") != "joined":
        raise RuntimeError(f"phone {n + 1} could not join: {body.get('state')}")
    return body


def send(player: str, me: dict[str, Any], line: str) -> tuple[int, Any]:
    return _call(player, "POST", "/play/api/poll", {
        "player_id": me["player_id"], "secret": me["secret"], "item_id": room.ITEM_ID, "value": line,
        "key": uuid.uuid4().hex})


def mismatches(result: dict[str, Any], step: int, phones: int) -> list[str]:
    """What the app's live result says about ``step`` that the sent lines do not."""
    want = room.expected(step, phones)
    got = result["steps"][step - 1]
    out = [f"step {step} lane {lane}: {got[lane]} instead of {want[lane]}" for lane in ("a", "b") if got[lane] != want[lane]]
    if got["submissions"] != phones or result["submitted"] != phones or result["current"] != step:
        out.append(f"step {step}: {got['submissions']} lines, {result['submitted']} counted as sent")
    if result["medians"] != want["medians"]:
        out.append(f"step {step} medians: {result['medians']} instead of {want['medians']}")
    return out


def run(base: str, player: str, phones: int, pause: float) -> list[str]:
    sid = ensure_session(base)
    pin = open_board(base, sid)
    print(f"STAGE={base.rstrip('/')}/stage")
    print(f"PIN={pin}")
    people = [join(player, pin, n) for n in range(phones)]
    status, body = send(player, people[0], room.BAD_LINE)
    print(f"MALFORMED=HTTP {status} {(body.get('error') or {}).get('message')}")
    problems = [] if status == 422 else ["a malformed line was not refused"]
    for step in range(1, room.STEPS + 1):
        time.sleep(pause)
        for n, me in enumerate(people):
            ack = _expect(send(player, me, room.score_line(n, step)), f"step {step}, phone {n + 1}")
            if ack.get("state") != "accepted":
                raise RuntimeError(f"step {step}, phone {n + 1}: {ack.get('state')}")
        problems += mismatches(state(base)["capture"]["result"], step, phones)
        print(f"STEP={step} sent by {phones} phones")
    _expect(_call(base, "POST", "/api/actions/capture_toggle"), "stopping the capture")
    _expect(_call(base, "POST", f"/api/sessions/{sid}/exports/scores"), "exporting the score CSV")
    held = _expect(_call(base, "GET", f"/api/sessions/{sid}/results"), "reading the results")
    rows = sum(a["answers"] for a in held["activities"])
    print(f"CSV_ROWS={rows}")
    if rows != phones * room.STEPS:
        problems.append(f"{rows} rows instead of {phones * room.STEPS}")
    return problems


def main(argv: Optional[list[str]] = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--base", default="http://127.0.0.1:8456", help="the running app")
    ap.add_argument("--player", default="http://127.0.0.1:8451", help="its quiz player listener")
    ap.add_argument("--phones", type=int, default=room.PHONES)
    ap.add_argument("--pause", type=float, default=3.0, help="seconds between steps, to watch the board grow")
    args = ap.parse_args(argv)
    try:
        problems = run(args.base, args.player, args.phones, args.pause)
    except (OSError, RuntimeError, KeyError) as exc:
        print(f"FAILED: {exc}", file=sys.stderr)
        return 1
    for line in problems:
        print(f"MISMATCH: {line}", file=sys.stderr)
    print("BOARD=ok" if not problems else "BOARD=mismatch")
    return 0 if not problems else 1


if __name__ == "__main__":
    raise SystemExit(main())
