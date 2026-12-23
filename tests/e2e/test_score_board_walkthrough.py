"""The score board, end to end in a browser: the simulated-room script drives 20 phones over 7
steps against a disposable instance, the stage (``score_board.live``) shows the averages, counts
and medians those lines make, and a phone at 390 px is told what is wrong with a bad line before
it leaves the answer screen, then sends a good one.

Not part of the gate (``conftest.py``'s ``collect_ignore``; ``tests/room/test_score_board_room.py``
holds the numbers there). Run it on purpose after a change to the score board or the phone's box:

    .venv\\Scripts\\python.exe -m pytest tests/e2e/test_score_board_walkthrough.py

Screenshots land in ``data/proof/score-board/`` (``FS_PROOF_DIR`` moves them).
"""

from __future__ import annotations

import os
from decimal import ROUND_HALF_UP, Decimal
from pathlib import Path

from playwright.sync_api import Browser, Page, expect

from scripts.demos import score_board_demo as demo
from tests.fixtures import score_board_room as room

REPO = Path(__file__).resolve().parents[2]
PHONE = {"viewport": {"width": 390, "height": 844}, "has_touch": True, "is_mobile": True}


def _shown(value: float, digits: int) -> str:
    """A median as the stage writes it in English."""
    quantum = Decimal(1).scaleb(-digits)
    text = f"{Decimal(str(value)).quantize(quantum, ROUND_HALF_UP):,}"
    return text.removesuffix(".0")


def _check_stage(stage: Page, proof: Path) -> None:
    """Every step's two percentages, the current step's counter and each lane's medians."""
    for step in range(1, room.STEPS + 1):
        want = room.expected(step)
        values = stage.locator(f'.sb-step[data-step="{step}"] .sb-value')
        expect(values).to_have_text([f"{int(want[lane] * 100 + 0.5)}%" for lane in ("a", "b")])
    medians = room.expected(room.STEPS)["medians"]
    expect(stage.locator("[data-now]")).to_have_text(f"Step {room.STEPS}")
    expect(stage.locator(".sb-count")).to_have_text(f"{room.PHONES} of {room.PHONES} sent")
    for key in ("loc", "statuses"):
        cells = stage.locator(f'[data-median="{key}"] td')
        digits = 0 if key == "loc" else 1  # the stage shows lines whole (rounded half up, as the browser does)
        expect(cells).to_have_text([_shown(medians[lane][key], digits) for lane in ("a", "b")])
    stage.screenshot(path=str(proof / "stage.png"), animations="disabled", caret="hide")


def _check_phone(page: Page, base: str, player: str, phone: Page, proof: Path) -> None:
    """The refused line's reason stays on the answer screen; the corrected line is accepted."""
    assert page.request.post(f"{base}/api/actions/capture_toggle").ok  # reopen the board
    pin = page.request.get(f"{base}/api/live").json()["state"]["room"]["pin"]
    phone.goto(f"{player}/play?pin={pin}")
    phone.fill("#nickname", "Late")
    phone.click("#joinBtn")
    expect(phone.locator("[data-for=poll]")).to_be_visible()
    box = phone.locator("#pollLines")
    box.fill(room.BAD_LINE)
    phone.click("[data-poll-lines] button")
    expect(phone.locator("[data-poll-status]")).to_have_text("Not sent")
    expect(phone.locator("[data-poll-note]")).to_have_text("Lane B is missing: paste both lines.")
    expect(box).to_have_value(room.BAD_LINE)
    phone.screenshot(path=str(proof / "phone-refused.png"), animations="disabled", caret="hide")
    box.fill(room.score_line(0, room.STEPS))
    phone.click("[data-poll-lines] button")
    expect(phone.locator("[data-poll-note]")).to_contain_text(f"Step {room.STEPS} is on the board")
    expect(box).to_have_value("")
    phone.screenshot(path=str(proof / "phone-sent.png"), animations="disabled", caret="hide")
    assert phone.evaluate("document.documentElement.scrollWidth <= window.innerWidth")


def test_score_board_walkthrough(page: Page, browser: Browser, webapp) -> None:
    base, player = webapp.base_url, webapp.player_url
    proof = Path(os.environ.get("FS_PROOF_DIR") or REPO / "data" / "proof" / "score-board")
    proof.mkdir(parents=True, exist_ok=True)

    assert demo.run(base, player, room.PHONES, pause=0.2) == []
    stage = browser.new_context(viewport={"width": 1920, "height": 1080}).new_page()
    stage.goto(f"{base}/stage")
    _check_stage(stage, proof)
    phone_context = browser.new_context(**PHONE)
    _check_phone(page, base, player, phone_context.new_page(), proof)
    expect(stage.locator(".sb-count")).to_have_text(f"{room.PHONES + 1} of {room.PHONES + 1} sent")
    stage.screenshot(path=str(proof / "stage-after-late-phone.png"), animations="disabled", caret="hide")
    phone_context.close()
    stage.context.close()
