"""Story 14: the phone remote — what is on stage, what is next, the session
and section clocks; the copilot's hints, folded or open; Next, Start capture (the timer starts with it), answers counting up,
blackout; the chat to hide a message from; the breakout rooms to read out;
one light/dark for the presenter, the phone and the app (#92); and what an
unpaired phone sees."""

from __future__ import annotations

import time
import uuid

from playwright.sync_api import Browser, Locator, Page, expect

from tests.e2e._surface import surface
from tests.e2e.conftest import shot
from tests.fixtures.demo import build_demo_session, demo_person

PHONE = {"width": 390, "height": 844}


def _state(page: Page, base: str) -> dict:
    return page.request.get(f"{base}/api/live").json()["state"]


def _follow_and_capture(page: Page, base: str, shots) -> Locator:
    """The remote follows the stage item by item; Start capture starts the timer and the answers count up. Returns the status line."""
    page.set_viewport_size(PHONE)
    page.goto(f"{base}/remote")
    sub = page.locator("[data-r-sub]")
    expect(sub).to_contain_text("Slide 1 of")
    expect(page.locator("[data-r-next]")).to_have_text("Where are you joining from?")
    expect(page.locator("[data-r-capture]")).to_be_hidden()  # a slide has nothing to capture
    expect(page.locator("[data-r-prev]")).to_be_disabled()

    page.locator("[data-r-nextbtn]").click()  # to the map activity
    expect(sub).to_contain_text("Item 2 of")
    expect(page.locator("[data-r-capture]")).to_contain_text("Start capture")
    for _ in range(5):  # on to the kryptonite word cloud (item 8)
        before = sub.inner_text()
        page.locator("[data-r-nextbtn]").click()
        expect(sub).not_to_have_text(before)  # the remote followed before the next tap
    page.locator("[data-r-nextbtn]").click()
    expect(page.locator("[data-r-title]")).to_contain_text("kryptonite")
    page.locator("[data-r-capture]").click()
    expect(page.locator("[data-r-capture]")).to_contain_text("Stop capture")
    expect(sub).to_contain_text("capturing")
    expect(page.locator("[data-r-timer]")).to_have_class("r-timer running")  # starts with the capture

    rows = [{"sender": demo_person(i), "text": t, "time": time.strftime("%H:%M")}
            for i, t in enumerate(["meetings", "perfectionism", "meetings", "notifications", "can you hear me?", "tiredness"])]
    assert page.request.post(f"{base}/api/chat/messages", data={"batch": uuid.uuid4().hex, "source": "zoom", "messages": rows}).ok
    expect(page.locator("[data-r-count]")).to_contain_text("6 answers", timeout=10000)
    expect(page.locator("[data-r-elapsed]")).not_to_have_text("--:--")
    page.wait_for_function("() => document.fonts.ready.then(() => true)")
    shot(page, shots / "story-14-remote-1-live.png", settle=0.6)  # let the cloud settle
    surface(page, "remote.live")
    return sub


def _check_section_and_hints(page: Page, base: str) -> None:
    """The section clock under Next; with Copilot on, its hints in a strip that folds away and stays folded
    on this phone across a reload; off again (the instance is shared), the strip goes."""
    expect(page.locator("[data-r-secleft]")).to_contain_text("left of")
    hints = page.locator("[data-r-hints]")
    expect(hints).to_be_hidden()  # Copilot off
    assert page.request.post(f"{base}/api/copilot/consent").ok
    assert page.request.post(f"{base}/api/actions/copilot_toggle").ok
    expect(page.locator("[data-r-hints-meta]")).to_have_text("listening")
    r = page.request.post(f"{base}/api/copilot/transcript",
                          data={"lines": [{"speaker": "them", "text": "We could test the cheapest idea first"}]})
    assert r.ok, r.text()
    expect(hints.locator(".r-hint").first).to_contain_text("Ask which idea they would test first")
    expect(page.locator("[data-r-hints-meta]")).to_have_text("2 hints")
    surface(page, "remote.copilot-hints")
    page.locator("[data-r-hints-fold]").click()
    expect(page.locator("[data-r-hint-list]")).to_be_hidden()
    expect(page.locator("[data-r-hints-fold]")).to_have_attribute("aria-expanded", "false")
    page.reload()
    expect(page.locator("[data-r-hints-meta]")).to_have_text("2 hints")
    expect(page.locator("[data-r-hint-list]")).to_be_hidden()
    page.locator("[data-r-hints-fold]").click()
    expect(hints.locator(".r-hint")).to_have_count(2)
    assert page.request.post(f"{base}/api/actions/copilot_toggle").ok
    expect(hints).to_be_hidden()


def _check_chat_and_groups(page: Page, shots) -> None:
    """Hide a chat message by tapping it; the breakout rooms to read out."""
    # the chat: "can you hear me?" is not an answer — tap it to hide it
    page.click("#tabChat")
    msg = page.locator(".r-msg", has_text="can you hear me?")
    msg.click()
    expect(msg).to_have_class("r-msg hidden-msg")
    page.click("#tabLive")
    expect(page.locator("[data-r-count]")).to_contain_text("5 answers")
    page.click("#tabChat")
    expect(msg).to_be_visible()
    shot(page, shots / "story-14-remote-2-chat.png")
    surface(page, "remote.chat")

    page.click("#tabGroups")
    expect(page.locator(".r-rooms li").first).to_contain_text("Room 1")
    page.locator(".segmented-item", has_text="Groups of 4 · A").click()
    expect(page.locator('.segmented-item[aria-pressed="true"]')).to_contain_text("Groups of 4 · A")
    shot(page, shots / "story-14-remote-3-groups.png")
    surface(page, "remote.groups")


def _check_capture_and_blackout(page: Page, base: str, sub: Locator) -> None:
    """Reopen the capture and toggle the blackout from the phone."""
    page.click("#tabLive")
    page.locator("[data-r-capture]").click()
    expect(page.locator("[data-r-capture]")).to_contain_text("Reopen capture")
    page.locator("[data-r-blackout]").click()
    expect(sub).to_contain_text("blackout")
    assert _state(page, base)["blackout"] is True
    page.locator("[data-r-blackout]").click()
    expect(sub).not_to_contain_text("blackout")


def _check_appearance_everywhere(page: Page, browser: Browser, base: str, webapp) -> None:
    """One light/dark for every facilitator screen, whatever the browser or device."""
    # #92: one light/dark for every facilitator screen, whatever the browser or device
    appearance = f"{base}/api/settings/appearance"
    assert page.request.put(appearance, data={"appearance": "dark"}).ok
    desk = browser.new_context(viewport={"width": 1440, "height": 900}, color_scheme="light")
    try:
        presenter, app_tab, stage, play = (desk.new_page() for _ in range(4))
        presenter.goto(f"{base}/presenter")
        app_tab.goto(f"{base}/")
        stage.goto(f"{base}/stage")
        play.goto(f"{webapp.player_url}/play")
        screens = (presenter, app_tab, page)
        for p in screens:  # the OS says light; the server's dark wins over the pre-paint guess
            expect(p.locator("html")).to_have_attribute("data-theme", "dark")
        # the presenter's sun/moon switches the phone and an app tab in another browser, no reload
        presenter.locator(".p-top [data-theme-toggle]").click()
        for p in screens:
            expect(p.locator("html")).to_have_attribute("data-theme", "light", timeout=1500)
        presenter.locator(".p-top [data-theme-toggle]").click()
        expect(app_tab.locator("html")).to_have_attribute("data-theme", "dark", timeout=1500)
        # a reload paints the chosen theme first: no flash of the OS's light
        app_tab.add_init_script("""
          window.__stateFrames = 0;  // live snapshots received: the page follows the server's theme on each
          const Socket = window.WebSocket;
          window.WebSocket = class extends Socket {
            constructor(...args) {
              super(...args);
              this.addEventListener('message', (ev) => { if (/"type":\\s*"state"/.test(String(ev.data))) window.__stateFrames++; });
            }
          };
          window.__themes = [];
          new MutationObserver(() => window.__themes.push(document.documentElement.dataset.theme))
            .observe(document, { attributes: true, attributeFilter: ['data-theme'], subtree: true });""")
        app_tab.reload()
        expect(app_tab.locator("#paneSessions .home-head")).to_have_count(1)
        app_tab.wait_for_function("window.__stateFrames > 0")  # the live snapshot has arrived
        assert set(app_tab.evaluate("window.__themes")) == {"dark"}
        # `system` follows each device's own OS setting, live
        assert page.request.put(appearance, data={"appearance": "system"}).ok
        expect(app_tab.locator("html")).to_have_attribute("data-theme", "light", timeout=1500)
        app_tab.emulate_media(color_scheme="dark")
        expect(app_tab.locator("html")).to_have_attribute("data-theme", "dark")
        expect(presenter.locator("html")).to_have_attribute("data-theme", "light")
        # the stage keeps the session's look and /play the player's own choice
        assert stage.evaluate("document.documentElement.dataset.theme") is None
        expect(play.locator("html")).to_have_attribute("data-theme", "light")
    finally:
        desk.close()


def _check_unpaired_phone(browser: Browser, base: str, shots) -> None:
    """A phone that has not opened the pairing link is told how to pair."""
    # a phone that has not opened the pairing link is told how to pair
    stranger = browser.new_context(viewport=PHONE)
    other = stranger.new_page()
    other.route("**/api/live", lambda route: route.fulfill(
        status=401, content_type="application/json",
        body='{"error": {"code": "remote_token_required", "message": "This device is not paired — open the phone link from Settings on the PC"}}'))
    other.goto(f"{base}/remote")
    expect(other.locator(".empty-state")).to_contain_text("Settings → Phone remote")
    expect(other.locator(".tabs")).to_be_hidden()
    shot(other, shots / "story-14-remote-4-unpaired.png")
    surface(other, "remote.unpaired")
    stranger.close()


def test_phone_remote(page: Page, browser: Browser, webapp, shots) -> None:
    base = webapp.base_url
    folder = webapp.root / "sessions" / "demo" / "remote-story"
    sid, _ = build_demo_session(folder, webapp.root / "sessions.local.yaml")
    assert page.request.post(f"{base}/api/sessions/{sid}/groups/shuffle", data={"seed": 7}).ok
    assert page.request.post(f"{base}/api/live/activate", data={"session": sid}).ok
    assert page.request.post(f"{base}/api/actions/clock_start").ok
    sub = _follow_and_capture(page, base, shots)
    _check_section_and_hints(page, base)
    _check_chat_and_groups(page, shots)
    _check_capture_and_blackout(page, base, sub)
    _check_appearance_everywhere(page, browser, base, webapp)
    _check_unpaired_phone(browser, base, shots)
