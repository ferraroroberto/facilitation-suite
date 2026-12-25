"""Smoke: the app shell loads in both themes, the nav switches panes, Settings opens in its five
sections (its data structure viewer walked) and the presenter's music chip deep-links to Settings → Music (#110),
and on a phone the vendored nav owns `.app`'s padding (safe area on top, the
floating tab bar's reserve at the bottom) on both nav pages, where the rendered geometry also
holds: no sideways scroll, tabs that reach 44px and never overlap (#224). The quiz player
page answers beside it on its own port."""

from __future__ import annotations

import re

import yaml
from playwright.sync_api import Browser, Page, Route, expect

from tests.e2e._data_structure import seed_usage_log, walk_data_structure
from tests.e2e._geometry import (
    apply_matrix_leg,
    assert_min_target,
    assert_no_horizontal_overflow,
    assert_no_overlap,
)
from tests.e2e._page_errors import record_page_errors
from tests.e2e._surface import surface
from tests.fixtures.demo import build_demo_session

# A touch phone (coarse pointer, <=520px): the vendored nav-tabs.css phone rule applies.
PHONE = {"viewport": {"width": 390, "height": 844}, "has_touch": True, "is_mobile": True}
# top = safe area (0 in emulation) + 4px · sides = --gap · bottom = 21 + 61 + 21 + --gap
PHONE_PADDING = ["0px", "12px", "118px", "12px"]
WIDTHS = "els => els.map(e => [e.textContent, e.clientWidth, e.scrollWidth])"
# the longest reason src/configuration/features.py gives, with a path that has to wrap
LONG_REASON = "no webapp/cloudflared.yml (copy webapp/cloudflared.sample.yml)"
UNPAINTED = "el => { const s = getComputedStyle(el); return [s.backgroundColor, s.borderTopWidth]; }"
APP_PADDING = """() => {
  const s = getComputedStyle(document.querySelector('.app'));
  return [s.paddingTop, s.paddingRight, s.paddingBottom, s.paddingLeft];
}"""


def assert_settings_hints_fit(phone_page: Page, base_url: str) -> None:
    """A settings hint is one ellipsized line, so every one has to fit it on a phone, with each feature
    block shown both ways: what it covers, and that it cannot run here (the reason wraps under the group)."""
    state = {"available": True, "reads": 0}

    def features_as(route: Route) -> None:
        state["reads"] += 1
        response = route.fetch()
        body = response.json()
        for block in body["features"]:
            block.update(available=state["available"], reason=None if state["available"] else LONG_REASON)
        route.fulfill(response=response, json=body)

    phone_page.route(base_url + "/api/settings", features_as)
    for available in (True, False):
        state.update(available=available, reads=0)
        phone_page.goto("about:blank")  # the app drops the hash once Settings is open, so each pass loads anew
        phone_page.goto(base_url + "/#settings/features")
        expect(phone_page.locator("#autoUpdateRow [data-auto-update-hint]")).to_be_visible()
        assert state["reads"] == 1  # a second load redraws the pane and hides the auto-update row again
        hints = phone_page.locator("#paneSettings .settings-row-hint:visible")
        footnotes = phone_page.locator("#paneSettings .settings-footnote:visible")
        expect(footnotes.filter(has_text=LONG_REASON)).to_have_count(0 if available else 6)
        for theme in ("light", "dark"):
            apply_matrix_leg(phone_page, 390, theme)
            assert hints.count() >= 7  # six blocks and the auto-update row
            cut = [row for row in hints.evaluate_all(WIDTHS) if row[2] > row[1]]
            assert not cut, f"settings hints cut off at 390px, {theme}: {cut}"
            assert not [row for row in footnotes.evaluate_all(WIDTHS) if row[2] > row[1]], theme
    phone_page.unroute(base_url + "/api/settings")


def _check_music_chip_and_picker(page: Page, webapp, errors: list[str]) -> None:
    """The presenter's music chip opens Settings → Music; with nothing live the presenter offers the session picker."""
    # #110: the presenter's music chip opens Settings → Music in the app's window (no Spotify login here)
    folder = webapp.root / "sessions" / "demo" / "smoke-music"
    sid, _ = build_demo_session(folder, webapp.root / "sessions.local.yaml")
    raw = yaml.safe_load((folder / "session.yaml").read_text(encoding="utf-8"))
    raw["sections"][0]["items"][0]["music"] = {"source": "file", "path": "audio/synthetic.mp3", "start": "manual"}
    (folder / "session.yaml").write_text(yaml.safe_dump(raw, sort_keys=False), encoding="utf-8")
    assert page.request.post(webapp.base_url + "/api/live/activate", data={"session": sid}).ok
    page.goto(f"{webapp.base_url}/presenter?session={sid}")
    chip = page.locator('.p-chips a.chip[href="/#settings/music"]')
    expect(chip).to_contain_text("Music · idle")
    surface(page, "presenter.music")
    with page.context.expect_page() as opened:
        chip.click()
    app_tab = opened.value
    expect(app_tab.locator("[data-section=music]")).to_be_in_viewport()
    expect(app_tab.locator("[data-value=spotify]")).to_have_text("Not set up")
    app_tab.locator("[data-value=spotify]").click()  # the row opens its sheet
    expect(app_tab.locator("[data-connect]")).to_be_disabled()  # no client id in .env
    surface(app_tab, "settings.spotify")
    app_tab.close()
    assert page.request.post(webapp.base_url + "/api/live/deactivate").ok
    page.goto(f"{webapp.base_url}/presenter")  # nothing live, no session named: the picker
    expect(page.locator(".p-picker")).to_be_visible()
    expect(page.locator(".p-picker [data-track='live.go-live']").first).to_be_visible()  # the list, not "Loading…"
    surface(page, "presenter.picker")
    assert errors == []


def _open_settings_sheets(page: Page) -> None:
    """Each Settings row that opens a sheet shows it, and Close puts the pane back."""
    for name in ("remote", "deck", "lettering", "library", "credits"):
        page.locator(f'#paneSettings [data-track="settings.{name}-open"]').click()
        sheet = page.locator(f'dialog[data-surface="settings.{name}"]')
        expect(sheet).to_be_visible()
        surface(page, f"settings.{name}")
        sheet.locator("[data-close]").first.click()
        expect(sheet).to_be_hidden()


def test_shell_loads_and_navigates(page: Page, browser: Browser, webapp) -> None:
    errors: list[str] = []
    record_page_errors(page, errors)
    page.set_viewport_size({"width": 1440, "height": 900})
    page.goto(webapp.base_url + "/")
    expect(page.locator("#paneSessions .home-head")).to_have_count(1)
    # the head toggles are .icon-button's (project-scaffolding#339): unpainted at rest, a 44px target
    toggle = page.locator("#paneSessions .home-head .home-toggle").first
    assert toggle.evaluate(UNPAINTED) == ["rgba(0, 0, 0, 0)", "0px"]
    assert_min_target(toggle)
    # sha plus the built_at timestamp: a missing field would drop the "· <ts>" half
    expect(page.locator("#buildReadout")).to_have_text(re.compile(r"^Build: \S+ · \d{4}-\d{2}-\d{2} \d{2}:\d{2}$"))
    # desktop keeps the app's own --gap padding on the sides and bottom
    assert page.evaluate(APP_PADDING)[1:] == ["12px", "12px", "12px"]
    expect(page.locator("#paneSessions .session-row, #paneSessions .empty-state").first).to_be_visible()  # the list was read
    surface(page, "sessions.empty")

    page.click("#tabPlan")
    expect(page.locator("#panePlan")).to_be_visible()
    expect(page.locator("#paneSessions")).to_be_hidden()
    expect(page.locator("#panePlan .item-row, #panePlan .empty-state").first).to_be_visible()
    expect(page.locator("#panePlan", has_text="Reading the plan…")).to_have_count(0)
    surface(page, "plan.empty")

    seed_usage_log(webapp.root)
    page.locator("#panePlan [data-open-settings]").click()
    expect(page.locator("#paneSettings")).to_be_visible()
    expect(page.locator("#paneSettings .settings-group-label")).to_have_text(
        ["Appearance", "Available features", "Stage defaults", "Music", "Chat reader", "Clicking the stage", "Copilot overlay",
         "Copilot recordings", "Remote control", "Data structure", "About"])
    expect(page.locator('#paneSettings select[aria-label="Overlay screen"]')).to_be_visible()  # a card drawn after its own request
    surface(page, "settings.pane")
    _open_settings_sheets(page)
    walk_data_structure(page)
    # Available features: switching Music off takes its section away at once; on again brings it back
    music = page.locator('#paneSettings [data-feature-key="music"] [role="switch"]')
    music.click()
    expect(page.locator("#paneSettings .settings-group-label", has_text="Music")).to_have_count(0)
    # a tap on the row's caption (not the switch) toggles it too: one click, one save
    page.locator('#paneSettings [data-feature-key="music"] .settings-row-label').click()
    expect(page.locator("#paneSettings .settings-group-label", has_text="Music")).to_have_count(1)

    before = page.evaluate("document.documentElement.dataset.theme")
    other = "light" if before == "dark" else "dark"
    with page.expect_response("**/api/settings/appearance"):  # #92: it sets the global appearance
        page.locator(f'#paneSettings [data-appearance="{other}"]').click()
    after = page.evaluate("document.documentElement.dataset.theme")
    assert before != after
    # the full page closes back onto the tab it was opened from
    page.locator("#paneSettings [data-close-settings]").click()
    expect(page.locator("#paneSettings")).to_be_hidden()
    expect(page.locator("#panePlan")).to_be_visible()
    # put it back for the stories after this one
    assert page.request.put(webapp.base_url + "/api/settings/appearance", data={"appearance": "system"}).ok
    assert errors == []

    _check_music_chip_and_picker(page, webapp, errors)

    # #49/#52: the quiz player page answers beside the app on its own (free) port.
    page.goto(webapp.player_url + "/play?pin=123456")
    expect(page.locator("#joinForm")).to_be_visible()
    expect(page.locator("#pin")).to_have_value("123456")
    expect(page.locator("#conn")).to_have_attribute("data-conn", "online")  # the ping answered
    surface(page, "player.join")
    assert errors == []

    # #46: app.css loads after nav-tabs.css, so an unscoped `.app { padding }`
    # there silently clobbers the nav's phone padding.
    phone = browser.new_context(**PHONE)
    try:
        p = phone.new_page()
        for path in ("/", "/remote"):
            p.goto(webapp.base_url + path)
            expect(p.locator(".app")).to_have_count(1)
            assert p.evaluate(APP_PADDING) == PHONE_PADDING, path
            # #224: the rendered leg -- effective hit rectangles and overflow, which no static scan proves
            tabs = p.locator(".tabs .tab")
            assert_no_horizontal_overflow(p)
            assert_min_target(tabs)
            assert_no_overlap(tabs)
            if path == "/":  # the list is read after the shell is up
                expect(p.locator("#paneSessions .session-row").first).to_be_visible()
                surface(p, "sessions.phone-empty")
            else:
                expect(p.locator(".empty-state", has_text="No session is live.")).to_be_visible()
                surface(p, "remote.idle")
        assert_settings_hints_fit(p, webapp.base_url)
    finally:
        phone.close()
