"""Story 2: create a session folder from the app, see it in the ledger with its readiness list; it
starts from Settings → Stage defaults, can override them and reset to them (#110). An opened
session takes the whole pane; X, Esc and Back return to the list, /#sessions/<id> reopens it (#150).
Its details edit inline in its Session settings card and survive a reload (#151). Its Playbook card creates
playbook.md from a template, renders the file safely and reloads it after an edit (#338)."""

from __future__ import annotations

import re
import sys
from pathlib import Path

import yaml
from playwright.sync_api import Page, expect

from tests.e2e._geometry import assert_min_target
from tests.e2e._surface import surface
from tests.e2e.conftest import shot

UNPAINTED = "el => { const s = getComputedStyle(el); return [s.backgroundColor, s.borderTopWidth]; }"


def _set_timer_default(page: Page, webapp, defaults: str) -> None:
    """Settings → Stage defaults: the timer colour is a global default, saved on its own."""
    assert page.request.put(defaults, data={"stage": {"font": {"family": "Georgia", "weight": 700}}}).ok
    # #211: the timer colours are a global default too — set here in Settings, then copied into a new session
    page.goto(webapp.base_url + "/#settings/stage")
    page.locator('[data-track="settings.lettering-open"]').click()  # the lettering editor is in a sheet
    default_card = page.locator(".defaults-font-card")
    expect(default_card.locator("[data-timer-color]")).to_have_count(4)
    expect(default_card.locator("[data-timer-color=running]")).to_have_value("#00a44e")
    expect(default_card.locator("[data-timer-reset]")).to_be_disabled()
    default_card.locator("[data-timer-color=running]").fill("#1565c0")
    expect(default_card.locator("[data-timer-reset]")).to_be_enabled()
    expect(default_card.locator(".st-pill.running")).to_have_css("background-color", "rgb(21, 101, 192)")
    for _ in range(50):  # the change saves on its own
        saved_font = page.request.get(defaults).json()["stage"]["font"] or {}
        if saved_font.get("timer_running") == "#1565c0":
            break
        page.wait_for_timeout(100)
    assert saved_font.get("timer_running") == "#1565c0" and saved_font["family"] == "Georgia"
    surface(page, "settings.stage-defaults")


def _check_recording_retention(page: Page, webapp) -> None:
    """Settings → Live tools → Copilot recordings: the default keeps everything; a number of days is saved."""
    settings = webapp.base_url + "/api/copilot/settings"
    page.goto(webapp.base_url + "/#settings/live")
    days = page.locator("[data-rec-days]")
    expect(days).to_have_value("0")
    expect(days.locator("option:checked")).to_have_text("Keep recordings")
    days.select_option("30")
    for _ in range(50):
        if page.request.get(settings).json()["recording_retention_days"] == 30:
            break
        page.wait_for_timeout(100)
    assert page.request.get(settings).json()["recording_retention_days"] == 30
    expect(days.locator("option:checked")).to_have_text("Remove after 30 days")
    surface(page, "settings.recording-retention")
    assert page.request.put(settings, data={"recording_retention_days": 0}).ok  # the instance is shared


def _create_session(page: Page, webapp, shots) -> tuple[str, Path]:
    """The New session dialog creates the folder; the session opens full screen with its readiness list."""
    page.set_viewport_size({"width": 1440, "height": 900})
    page.goto(webapp.base_url + "/")
    page.click("[data-new]")
    dlg = page.locator("dialog[open]")
    # the dialog close is an .icon-button (project-scaffolding#339): unpainted at rest, a 44px target
    close = dlg.locator(".detail-close")
    assert close.evaluate(UNPAINTED) == ["rgba(0, 0, 0, 0)", "0px"]
    assert_min_target(close)
    expect(dlg).to_be_visible()
    surface(page, "sessions.new-session")
    dlg.locator("[name=title]").fill("Workshop · cohort A")
    dlg.locator("[name=workshop]").fill("demo-workshop")
    dlg.locator("[name=folder]").fill("cohort-a")
    dlg.locator("[name=date]").fill("2026-10-27T18:00")
    dlg.locator(".detail-save-btn").click()

    # the new session opens full screen: the list is gone, the nav stays, the URL deep-links it
    expect(page.locator(".detail-title h1")).to_have_text("Workshop · cohort A")
    expect(page.locator(".sessions-list")).to_be_hidden()
    expect(page.locator("#tabSessions")).to_be_visible()
    expect(page).to_have_url(re.compile(r"/#sessions/[0-9a-f]+$"))
    deep_link = page.url
    expect(page.locator(".ready-row")).to_have_count(8)  # OBS is off in the test config: no OBS check
    # #249: each row's status tick lines up on the left with the heading's tick, at the same rendered size
    ticks = page.evaluate("""() => {
        const box = (e) => { const r = e.getBoundingClientRect(); return [r.left, r.width, r.height]; };
        return { head: box(document.querySelector('.ready-card .card-title .icon')),
                 rows: [...document.querySelectorAll('.ready-row .ready-icon .icon')].map(box) };
    }""")
    assert len(ticks["rows"]) == 8
    for left, width, height in ticks["rows"]:
        assert abs(left - ticks["head"][0]) <= 1 and abs(width - ticks["head"][1]) <= 0.5 and abs(height - ticks["head"][2]) <= 0.5, ticks
    # the offline line reads Windows file attributes; anywhere else the app says it cannot tell
    if sys.platform == "win32":
        expect(page.locator(".status-line.ok")).to_contain_text("files on this PC")
    else:
        expect(page.locator(".status-line.unknown")).to_contain_text("Offline status unknown")
    session_yaml = webapp.root / "sessions" / "demo-workshop" / "cohort-a" / "session.yaml"
    assert session_yaml.is_file()
    shot(page, shots / "story-02-sessions-1-desktop.png")
    surface(page, "sessions.detail")
    return deep_link, session_yaml


def _check_session_lettering(page: Page, session_yaml: Path, defaults: str) -> None:
    """The new session starts from the default lettering; a change overrides it, Reset takes it back."""
    # Mark the Zoom auto-update check done: it persists into session.yaml.
    page.locator(".ready-row.state-warn [data-action=confirm_zoom_update]").click()
    expect(page.locator(".ready-row.state-ok", has_text="Zoom auto-update")).to_have_count(1)
    assert "zoom_autoupdate_off: true" in session_yaml.read_text(encoding="utf-8")

    # #110: the new session starts from the default lettering; a change overrides it, Reset takes it back
    card = page.locator(".session-settings-card")
    state = card.locator("[data-look-state]")
    expect(state).to_have_text("Using the default")
    expect(card.locator("[data-lettering]")).to_have_text("Georgia (serif)")
    assert yaml.safe_load(session_yaml.read_text(encoding="utf-8"))["font"]["family"] == "Georgia"
    assert yaml.safe_load(session_yaml.read_text(encoding="utf-8"))["font"]["timer_running"] == "#1565c0"  # #211
    card.locator("select[aria-label='Title font']").select_option("system-ui")
    expect(state).to_have_text("Overridden")
    expect(card.locator("[data-global-diff]")).to_contain_text("Differs from global (Georgia (serif))")
    card.locator("[data-look-reset]").click()
    page.locator(".dialog-confirm").click()  # every item following the presentation changes: it asks first
    expect(state).to_have_text("Using the default")
    expect(card.locator("[data-look-reset]")).to_have_count(0)
    saved = yaml.safe_load(session_yaml.read_text(encoding="utf-8"))["font"]
    assert saved["family"] == "Georgia" and saved["weight"] == 700 and saved["timer_running"] == "#1565c0"
    assert page.request.put(defaults, data={"stage": {"font": None}}).ok  # the theme's lettering for the stories after this


def _check_open_and_close(page: Page, webapp, deep_link: str) -> None:
    """X, Esc and Back return to the list; the deep link reopens the session."""
    # #150: X closes to the list (the session stays selected), Esc and Back do too, a deep link reopens it
    page.locator("[data-close-session]").click()
    expect(page.locator(".sessions-detail")).to_be_hidden()
    expect(page.locator(".session-row.is-selected .action-row-title")).to_have_text("Workshop · cohort A")
    expect(page).to_have_url(webapp.base_url + "/")
    page.locator(".session-row.is-selected").click()
    expect(page.locator(".ready-row")).to_have_count(8)  # OBS is off in the test config: no OBS check
    page.keyboard.press("Escape")
    expect(page.locator(".sessions-list")).to_be_visible()
    page.locator(".session-row.is-selected").click()
    expect(page.locator(".sessions-detail")).to_be_visible()
    page.go_back()
    expect(page.locator(".sessions-list")).to_be_visible()
    expect(page.locator(".sessions-detail")).to_be_hidden()
    page.click("#tabPlan")
    expect(page.locator("#panePlan .home-head .status")).to_have_text("0 sections · 0:00")  # the selected session
    page.goto(deep_link)
    page.reload()
    expect(page.locator(".detail-title h1")).to_have_text("Workshop · cohort A")
    expect(page.locator(".sessions-list")).to_be_hidden()


def _check_inline_details(page: Page, session_yaml: Path) -> None:
    """The details edit inline in Session settings, each saved to session.yaml on its own."""
    # #151: the details edit inline in Session settings, each saved to session.yaml on its own
    settings = page.locator(".session-settings-card")
    title = settings.locator("[data-meta=title]")
    title.fill("Workshop · cohort A (rehearsal)")
    title.press("Enter")
    expect(page.locator(".detail-title h1")).to_have_text("Workshop · cohort A (rehearsal)")
    settings.locator("[data-meta=date]").fill("2026-11-03T09:30")
    settings.locator("[data-meta=date]").press("Enter")
    settings.locator("[data-meta=duration_minutes]").fill("90")
    settings.locator("[data-meta=duration_minutes]").press("Tab")
    summary = page.locator(".detail-title p")
    expect(summary).to_contain_text("Tue 3 Nov · 09:30–11:00 · 1:30 planned")
    hint = settings.locator(".font-sample .st-hint")  # the stage preview says the new words at once
    settings.locator("[data-meta=language]").select_option("es")
    expect(hint).to_have_text("Escribe tu respuesta en el chat")
    expect(summary).to_contain_text("Español on stage")
    settings.locator("[data-meta=chat_hint]").fill("Contesta en el chat")
    settings.locator("[data-meta=chat_hint]").press("Enter")
    expect(hint).to_have_text("Contesta en el chat")
    settings.locator("[data-meta=answer_via]").select_option("chat")
    for _ in range(50):  # the select saves on its own; read the file once it holds the choice
        if yaml.safe_load(session_yaml.read_text(encoding="utf-8")).get("answer_via") == "chat":
            break
        page.wait_for_timeout(100)
    saved =yaml.safe_load(session_yaml.read_text(encoding="utf-8"))
    assert saved["title"] == "Workshop · cohort A (rehearsal)" and saved["duration_minutes"] == 90
    assert saved["language"] == "es" and saved["chat_hint"] == "Contesta en el chat"
    assert str(saved["date"]).startswith("2026-11-03") and saved["answer_via"] == "chat"
    page.reload()
    expect(title).to_have_value("Workshop · cohort A (rehearsal)")
    expect(settings.locator("[data-meta=date]")).to_have_value("2026-11-03T09:30")
    expect(settings.locator("[data-meta=duration_minutes]")).to_have_value("90")
    expect(settings.locator("[data-meta=language]")).to_have_value("es")
    expect(settings.locator("[data-meta=answer_via]")).to_have_value("chat")
    expect(hint).to_have_text("Contesta en el chat")


def _check_playbook(page: Page, session_yaml: Path) -> None:
    """The Playbook card: Create writes the template, a hand-edited file shows on Reload, raw HTML stays text."""
    card = page.locator(".playbook-card")
    expect(card.locator(".empty-state-message")).to_have_text("No playbook for this session yet")
    expect(page.locator(".file-box")).not_to_contain_text("playbook.md")
    card.get_by_role("button", name="Create playbook").click()
    expect(card.locator(".prose h5").first).to_have_text("Purpose")
    playbook = session_yaml.parent / "playbook.md"
    assert playbook.is_file() and playbook.read_text(encoding="utf-8").startswith("# Playbook")
    expect(page.locator(".file-box")).to_contain_text("playbook.md")  # the folder card lists it after the redraw
    surface(page, "sessions.playbook")

    table = "| a | b |\n|---|---|\n| 1 | 2 |"
    lines = "\n".join(f"- line {n}" for n in range(40))
    long_text = f"# Edited\n\n<script>window.__pwned = 1</script> **bold**\n\n{table}\n\n{lines}\n"
    playbook.write_text(long_text, encoding="utf-8")
    card.get_by_role("button", name="Reload").click()
    body = card.locator(".playbook-body")
    expect(body.locator("h4")).to_have_text("Edited")
    expect(body.locator("strong")).to_have_text("bold")
    expect(body.locator("td")).to_have_text(["1", "2"])
    expect(body).to_contain_text("<script>window.__pwned = 1</script>")  # shown as text, never run
    assert page.evaluate("() => window.__pwned") is None and body.locator("script").count() == 0
    toggle = card.locator("[data-toggle]")
    expect(toggle).to_be_visible()  # forty lines are longer than the collapsed box
    assert_min_target(toggle)
    expect(body).to_have_attribute("data-collapsed", "")
    collapsed_height = body.bounding_box()["height"]
    toggle.click()
    expect(body).not_to_have_attribute("data-collapsed", "")
    expect(toggle).to_have_attribute("aria-expanded", "true")
    assert body.bounding_box()["height"] > collapsed_height * 2  # the whole list, not the first lines
    toggle.click()
    expect(body).to_have_attribute("data-collapsed", "")
    expect(toggle).to_have_text("Show all")


def test_create_a_session_and_see_it_ready_list(page: Page, webapp, shots) -> None:
    defaults = webapp.base_url + "/api/settings/defaults"
    _set_timer_default(page, webapp, defaults)
    _check_recording_retention(page, webapp)
    deep_link, session_yaml = _create_session(page, webapp, shots)
    _check_playbook(page, session_yaml)
    _check_session_lettering(page, session_yaml, defaults)
    _check_open_and_close(page, webapp, deep_link)
    _check_inline_details(page, session_yaml)
