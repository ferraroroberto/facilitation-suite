"""Story 12: after the session — run the demo session live end to end (the
room's answers arrive as Zoom-chat messages), then open Results: every
activity in the order it happened with its frozen visual, the answers with
names, the check against Zoom's saved chat, the session PDF and the Excel
report."""

from __future__ import annotations

import time
import uuid
from pathlib import Path

import pytest
from openpyxl import load_workbook
from playwright.sync_api import Locator, Page, expect

from tests.e2e._surface import surface
from tests.e2e.conftest import shot
from tests.fixtures.conversation import write_demo_conversation
from tests.fixtures.demo import (
    LONG_TOP_ANSWER,
    RUN_ANSWERS,
    RUN_HIDDEN,
    build_demo_session,
    demo_person,
    zoom_saved_chat,
)


def _state(page: Page, base: str) -> dict:
    return page.request.get(f"{base}/api/live").json()["state"]


def _run_live(page: Page, base: str, sid: str) -> None:
    """Every item in order; each activity captures its answers, like the room typing in Zoom."""
    assert page.request.post(f"{base}/api/live/activate", data={"session": sid}).ok
    n = len(page.request.get(f"{base}/api/live").json()["plan"]["run"]["items"])
    person = 0
    for i in range(n):
        st = _state(page, base)
        item = st["item_id"]
        answers = RUN_ANSWERS.get(item)
        if answers:
            assert page.request.post(f"{base}/api/actions/capture_toggle").ok
            rows = []
            for text in answers:
                rows.append({"sender": demo_person(person % 14), "text": text, "time": time.strftime("%H:%M")})
                person += 1
            batch = {"batch": uuid.uuid4().hex, "source": "zoom", "messages": rows}
            assert page.request.post(f"{base}/api/chat/messages", data=batch).ok
            deadline = time.time() + 15
            while time.time() < deadline and (_state(page, base).get("capture") or {}).get("answers", 0) < len(answers):
                time.sleep(0.2)
            for msg in page.request.get(f"{base}/api/chat/messages").json()["messages"]:
                if (item, msg["text"]) in RUN_HIDDEN:
                    assert page.request.post(f"{base}/api/actions/hide_message/{msg['id']}").ok
            assert page.request.post(f"{base}/api/actions/capture_toggle").ok
        if i < n - 1:
            assert page.request.post(f"{base}/api/actions/next").ok


def _reconcile_with_zoom(page: Page, base: str, sid: str, folder, tmp_path) -> tuple[list, Path]:
    """Wait for the frozen captures, then check the app's record against Zoom's saved chat (synthetic); returns the chat and the saved file."""
    pngs = [folder / "live" / "captures" / f"{k}.png" for k in RUN_ANSWERS]
    deadline = time.time() + 90
    while not all(p.is_file() for p in pngs) and time.time() < deadline:
        time.sleep(0.5)
    assert all(p.is_file() for p in pngs), [p.name for p in pngs if not p.is_file()]

    # Zoom saved the whole chat at meeting end (synthetic): check the app's record against it
    chat = page.request.get(f"{base}/api/chat/messages").json()["messages"]
    saved = tmp_path / "meeting_saved_chat.txt"
    saved.write_text(zoom_saved_chat(chat), encoding="utf-8")
    rep = page.request.post(f"{base}/api/sessions/{sid}/reconcile", data={"path": str(saved)}).json()
    assert (rep["zoom_messages"], rep["matched"], rep["missing_count"]) == (40, 40, 0)
    assert page.request.post(f"{base}/api/live/deactivate").ok
    return chat, saved


def _open_results(page: Page, base: str, sid: str, shots) -> Locator:
    """Open Results: every activity in order, the answers with names, the frozen visual; returns the pane."""
    page.set_viewport_size({"width": 1440, "height": 900})
    page.add_init_script(f"localStorage.setItem('facilitation-suite.session', '{sid}')")
    page.goto(base + "/")
    page.click("#tabResults")
    pane = page.locator("#paneResults")
    expect(pane.locator(".check-banner")).to_contain_text("40 of 40 messages matched")
    expect(pane.locator(".result-row")).to_have_count(6)
    expect(pane.locator(".result-row").first).to_contain_text("Where are you joining from?")
    expect(pane.locator(".result-row").first).to_contain_text("1 unplaced")

    pane.locator(".result-row", has_text="kryptonite").click()
    expect(pane.locator(".result-detail h1")).to_contain_text("kryptonite")
    # #189: at 1440px the list and the detail sit side by side, the pane spanning the window
    assert pane.bounding_box()["width"] > 1000
    list_box = pane.locator(".split-list").bounding_box()
    detail_box = pane.locator(".split-detail").bounding_box()
    assert detail_box["x"] >= list_box["x"] + list_box["width"] - 1
    assert abs(detail_box["y"] - list_box["y"]) < 4
    expect(pane.locator(".result-detail .muted").first).to_contain_text("8 answers from")
    expect(pane.locator(".result-detail .muted").first).to_contain_text("1 hidden")
    # #99: a 60-char verbatim answer is the top result — full text in the detail's
    # top row (readable without hovering), and still whole in the PDF strip's tile
    # (CSS clamps it to 2 lines with an ellipsis; the DOM text is never truncated)
    expect(pane.locator(".top-row").first).to_contain_text(LONG_TOP_ANSWER)
    expect(pane.locator(".hidden-answer")).to_contain_text("hello")
    img = pane.locator(".result-visual img")
    expect(img).to_be_visible()
    page.wait_for_function("img => img.complete && img.naturalWidth === 1920", arg=img.element_handle())
    expect(pane.locator(".pdf-tile.live")).to_have_count(6)
    kryptonite_tile = pane.locator('.pdf-tile.live[data-item="act-kryptonite"] .pdf-tile-text')
    expect(kryptonite_tile).to_contain_text(LONG_TOP_ANSWER)
    expect(pane.locator(".pdf-head")).to_contain_text("10 slides + 6 live results")
    shot(page, shots / "story-12-results-1-desktop.png")
    surface(page, "results.detail")
    return pane


def _check_exports(page: Page, pane: Locator, folder) -> None:
    """A live tile selects its activity; the PDF and the Excel report land in exports/ with no browser download."""
    # a click on a live tile in the PDF strip selects that activity
    pane.locator(".pdf-tile.live", has_text="Live scale").click()
    expect(pane.locator(".result-row.is-selected")).to_contain_text("inner weather")
    expect(pane.locator(".top-row").first).to_contain_text("sun")

    downloads: list = []
    page.on("download", lambda d: downloads.append(d))
    expect(pane.locator(".export-open")).to_have_count(0)  # nothing exported yet: nothing to open
    pane.locator("[data-pdf]").click()
    expect(page.locator("#toast")).to_contain_text("and share PDF", timeout=120000)
    expect(page.locator("#toast")).to_contain_text("and participants' PDF")
    expect(page.locator("#toast")).to_contain_text("saved in exports/")
    for name in ("session-full.pdf", "session-share.pdf", "session-activities.pdf"):
        assert (folder / "exports" / name).read_bytes()[:5] == b"%PDF-"
    expect(pane.locator(".pdf-head")).to_contain_text("pages")

    pane.locator("[data-xlsx]").click()
    expect(page.locator("#toast")).to_contain_text("Excel report saved in exports/")
    assert len(load_workbook(folder / "exports" / "report.xlsx").sheetnames) == 8

    # another device opens the file inline from the link; this PC saves no copy
    links = pane.locator(".export-open a")
    expect(links).to_have_count(4)
    for link, kind in ((links.nth(0), "application/pdf"), (links.nth(1), "application/pdf"), (links.nth(2), "application/pdf"),
                       (links.nth(3), "spreadsheetml")):
        assert link.get_attribute("target") == "_blank" and link.get_attribute("download") is None
        res = page.request.get(link.evaluate("a => a.href"))
        assert res.ok and kind in res.headers["content-type"]
        assert res.headers["content-disposition"].startswith("inline")
    page.wait_for_timeout(500)
    assert downloads == []


def _check_analyze_command(page: Page, pane: Locator, folder: Path) -> None:
    """Analyze session copies the skill's command for this folder (a browser that refuses leaves it selected), and
    runs the analysis through the hub into report/."""
    page.context.grant_permissions(["clipboard-read", "clipboard-write"])
    card = pane.locator(".analyze-card")
    expect(card).to_have_attribute("data-state", "ready")
    expect(card.locator(".chip")).to_have_count(3)
    expect(card).to_contain_text("No playbook.md")
    expect(card).to_contain_text("report/ is empty")
    expected = f'/analyze-session "{folder}"'
    expect(card.locator(".analyze-command")).to_have_value(expected)
    card.locator("[data-copy]").click()
    expect(page.locator("#toast")).to_contain_text("Command copied")
    assert page.evaluate("navigator.clipboard.readText()") == expected

    # a statement, not an expression: Playwright calls a function an expression evaluates to
    page.evaluate("() => { navigator.clipboard.writeText = () => Promise.reject(new Error('blocked')); }")
    card.locator("[data-copy]").click()
    expect(card.locator(".analyze-note")).to_contain_text("blocked copying")
    assert page.evaluate("getSelection().toString() || document.activeElement.value.substring(document.activeElement.selectionStart, document.activeElement.selectionEnd)") == expected

    # Run analysis: the (fake) hub's answer lands in report/ and shows as a draft to review.
    card.locator("[data-run]").click()
    expect(card.locator(".analyze-run-note")).to_contain_text("Draft saved as report/analysis-")
    expect(card.locator(".analyze-draft")).to_be_visible()
    expect(card).to_contain_text("report/ holds 1 file")
    assert [p.name for p in (folder / "report").iterdir()] == [card.locator(".analyze-draft-head").inner_text().split("· ")[1]]


def _check_conversation(page: Page, pane: Locator, folder: Path) -> None:
    """No card without the copilot; with its logs (synthetic), the transcript and the hints under their item."""
    card = pane.locator(".conversation-card")
    expect(card).to_have_attribute("data-state", "empty")
    expect(card).to_be_hidden()
    write_demo_conversation(folder)
    page.reload()
    expect(card).to_have_attribute("data-state", "ready")
    expect(card.locator(".collapse-count")).to_have_text("5 lines · 2 hints · 1 stale · 1 failed")
    card.locator("summary").click()
    weather = card.locator('.convo-item[data-item="act-weather"]')
    expect(weather.locator(".convo-item-title")).to_contain_text("inner weather")
    expect(weather.locator(".convo-speaker")).to_have_count(5)
    expect(weather.locator(".convo-line").first).to_contain_text("Me")
    expect(weather.locator(".convo-line").nth(1)).to_contain_text("Them")
    expect(weather.locator(".convo-hint--shown")).to_contain_text("Ask who picked rain and why")
    expect(weather.locator(".convo-hint--stale .chip.warn")).to_have_text("Dropped · stale")
    kryptonite = card.locator('.convo-item[data-item="act-kryptonite"]')
    expect(kryptonite.locator(".convo-hint--failed .chip.bad")).to_have_text("No hint · timed out")
    expect(kryptonite.locator(".convo-hint--shown")).to_contain_text("Personal readme runs 5 min late")
    card.scroll_into_view_if_needed()
    surface(page, "results.conversation")


def _check_reconcile_warning(page: Page, base: str, sid: str, pane: Locator, saved: Path, chat: list) -> None:
    """A saved chat with a message from before the reader started turns the banner amber and lists it."""
    # a file with a message from before the reader started: the banner turns amber and lists it
    saved.write_text("17:58:01 From Early Bird to Everyone:\n\tHello from the lobby!\n" + zoom_saved_chat(chat), encoding="utf-8")
    assert page.request.post(f"{base}/api/sessions/{sid}/reconcile", data={"path": str(saved)}).ok
    page.reload()
    expect(pane.locator(".check-banner.warn")).to_contain_text("40 of 41 messages matched · 1 missing")
    pane.locator("details.card--collapsible", has_text="Messages that differ").locator("summary").click()
    expect(pane.locator(".diff-row")).to_contain_text("Hello from the lobby!")
    surface(page, "results.reconcile-warning")


# Resolves with the card's open state two frames on: its toggle event and any re-render of the view have run by then.
_OPEN_AFTER_FRAMES = "el => new Promise((done) => requestAnimationFrame(() => requestAnimationFrame(() => done(el.open))))"


def _open_card(card: Locator, inside: str) -> None:
    """Open a collapsible card and wait until it stays open; a card a re-render closed again is clicked once more."""
    for _ in range(4):
        if not card.evaluate("el => el.open"):
            card.locator("summary").click()
        if card.evaluate(_OPEN_AFTER_FRAMES):
            break
    expect(card.locator(inside)).to_be_visible()


def _check_merge_names(page: Page, pane: Locator, folder: Path) -> None:
    """Two names are merged by hand, saved next to the plan, and undone; nothing merges without the click."""
    card = pane.locator("details.card--collapsible", has_text="People under several names")
    _open_card(card, "[data-from]")
    expect(card.locator(".diff-row")).to_have_count(0)
    assert not (folder / "aliases.yaml").exists()
    card.locator("[data-from]").select_option(index=0)
    card.locator("[data-into]").select_option(index=1)
    card.locator("[data-manual]").click()
    expect(card.locator(".chip.ok")).to_have_text("Merged")
    assert (folder / "aliases.yaml").is_file()
    _open_card(card, "[data-unmerge]")
    card.locator("[data-unmerge]").click()
    expect(card.locator(".diff-row")).to_have_count(0)
    assert not (folder / "aliases.yaml").exists()


def _check_rebuild(page: Page, base: str, sid: str, pane: Locator, folder: Path) -> None:
    """Rebuild results: the preview names what moves and writes nothing, confirming backs up and rebuilds, Undo restores."""
    card = pane.locator(".rebuild-card")
    expect(card).to_have_attribute("data-step", "idle")
    session = page.request.get(f"{base}/api/sessions/{sid}").json()["session"]
    cloud = next(it for sec in session["sections"] for it in sec["items"] if it["id"] == "act-kryptonite")
    cloud["options"] = {**(cloud.get("options") or {}), "terms": "words"}  # the Plan changes an option after the session ran
    assert page.request.put(f"{base}/api/sessions/{sid}", data={"session": session}).ok
    card.locator("[data-preview]").click()
    expect(card).to_have_attribute("data-step", "preview")
    expect(card.locator(".rebuild-row")).to_have_count(6)
    expect(card.locator(".rebuild-row", has_text="kryptonite")).to_contain_text("removed")
    expect(card.locator("[data-confirm]")).to_have_text("Rebuild 1 activity")
    assert not list((folder / "live").glob("rebuild-backup-*"))  # a preview writes nothing
    surface(page, "results.rebuild-preview")

    card.locator("[data-confirm]").click()
    expect(page.locator("#toast")).to_contain_text("Results rebuilt", timeout=120000)
    assert len(list((folder / "live").glob("rebuild-backup-*"))) == 1
    expect(card).to_have_attribute("data-step", "idle")
    card.locator("[data-undo]").click()
    expect(page.locator("#toast")).to_contain_text("Previous results restored")
    assert not list((folder / "live").glob("rebuild-backup-*"))


def _check_finish_session(page: Page, pane: Locator, folder: Path) -> None:
    """Finish session runs the wrap-up in one tap: the Plan change above rebuilds, the exports and the analysis follow."""
    card = pane.locator(".wrapup-card")
    card.locator("[data-wrapup]").click()
    toast = page.locator("#toast")
    expect(toast).to_contain_text("Rebuild: 1 rebuilt", timeout=180000)
    expect(toast).to_contain_text("Excel: Saved")
    expect(toast).to_contain_text("Analysis: Running through the hub")
    expect(pane.locator(".wrapup-card [data-wrapup-note]")).to_contain_text("PDF: ")
    assert len(list((folder / "live").glob("rebuild-backup-*"))) == 1


def _check_phone_layout(page: Page, pane: Locator, shots) -> None:
    """At phone width a long verbatim answer wraps inside its row instead of painting over the next one."""
    page.set_viewport_size({"width": 390, "height": 844})
    page.reload()
    expect(pane.locator(".result-row")).to_have_count(6)

    # #121: a long verbatim answer wraps to several lines in "Answers, with
    # names" at phone width — each row must grow to fit it, not overlap the
    # row after it (LONG_TOP_ANSWER appears 3 times among act-kryptonite's
    # answers, so this also covers two long rows back to back).
    pane.locator(".result-row", has_text="kryptonite").click()
    answer_rows = pane.locator(".answers-card .list .answer-row")
    expect(answer_rows).to_have_count(9)
    # Measure every row + its text span in one atomic JS call — reading each
    # box over a separate round trip is racy against the browser's own layout
    # and paint timing.
    measurements = pane.locator(".answers-card .list").evaluate(
        "list => Array.from(list.querySelectorAll('.answer-row')).map(row => ({"
        "  rowHeight: row.getBoundingClientRect().height,"
        "  textHeight: row.querySelector('.grow').getBoundingClientRect().height,"
        "}))"
    )
    assert len(measurements) == 9
    for i, m in enumerate(measurements):
        assert m["textHeight"] <= m["rowHeight"] + 1, (
            f"answer row {i}'s wrapped text (height={m['textHeight']}) "
            f"overflows its row box (height={m['rowHeight']}) — it will paint over the next row"
        )
    shot(page, shots / "story-12-results-2-phone.png")
    expect(pane.locator("[data-run]")).to_contain_text("Run again", timeout=30000)  # the wrap-up's analysis has finished
    surface(page, "results.phone")


@pytest.mark.needs_chromium
def test_results_after_the_session(page: Page, webapp, shots, tmp_path) -> None:
    base = webapp.base_url
    folder = webapp.root / "sessions" / "demo" / "results-story"
    sid, _ = build_demo_session(folder, webapp.root / "sessions.local.yaml")
    _run_live(page, base, sid)
    chat, saved = _reconcile_with_zoom(page, base, sid, folder, tmp_path)
    pane = _open_results(page, base, sid, shots)
    _check_exports(page, pane, folder)
    _check_analyze_command(page, pane, folder)
    _check_conversation(page, pane, folder)
    _check_reconcile_warning(page, base, sid, pane, saved, chat)
    _check_merge_names(page, pane, folder)
    _check_rebuild(page, base, sid, pane, folder)
    _check_finish_session(page, pane, folder)
    _check_phone_layout(page, pane, shots)
