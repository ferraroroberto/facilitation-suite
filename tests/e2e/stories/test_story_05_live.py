"""Story 5: go live — the stage and the presenter follow one state; keys, clicks, blackout, timer,
clocks, the copilot's hints, and starting the session over."""

from __future__ import annotations

import io
import re
from pathlib import Path

from PIL import Image
from playwright.sync_api import Browser, BrowserContext, Page, expect

from tests.e2e._geometry import effective_rect
from tests.e2e._page_errors import record_page_errors
from tests.e2e._surface import surface
from tests.e2e.conftest import set_stage_click, shot
from tests.e2e.timer_states import DEFAULT_STATES, TIMER_STATES, assert_states
from tests.fixtures.demo import build_demo_session

# The narrowest "On stage now" preview a facilitator can still read, in CSS px.
PREVIEW_MIN_WIDTH = 320

# #190: draw items with the stage's own renderer into a 1920×1080 host (scale 1, so every number is a
# canvas pixel), once per case, and report where the title text sits against the camera zone's middle.
CENTRE_ON_CAMERA = """async (cases) => {
  const { createStage } = await import('/static/js/stage-render.js');
  await document.fonts.ready;
  const out = [];
  for (const c of cases) {
    const host = document.createElement('div');
    host.style.cssText = 'position:fixed;left:0;top:0;width:1920px;height:1080px;z-index:99';
    document.body.appendChild(host);
    const stage = createStage(host);
    const ctx = { plan: { session: { id: 'x' }, run: { language: 'en' } }, state: {}, now: 0, result: null };
    stage.render(Object.assign({ id: c.name, profile: 'camera_pip', zone: c.zone, font: {} }, c.item), ctx);
    await new Promise((r) => requestAnimationFrame(() => requestAnimationFrame(r)));
    const top = host.getBoundingClientRect().top;
    const text = host.querySelector(c.kind === 'slide' ? '.st-tbox.title span' : '.st-question');
    const r = text.getBoundingClientRect();
    const zone = c.zone;
    out.push({ name: c.name, mid: (r.top + r.bottom) / 2 - top, zoneMid: zone ? ((zone[1] + zone[3]) / 2) * 1080 : null,
               lineHeight: parseFloat(getComputedStyle(text).lineHeight) / parseFloat(getComputedStyle(text).fontSize) });
    host.remove();
  }
  return out;
}"""
PIP = [0.738, 0.0, 1.0, 0.262]
# #190 reopened: where the camera really sits on the stage (canvas px at 1920x1080), read off the live
# stage: OBS's corner scene puts the 16:9 camera flush in the top-right corner, about 503 x 283. The
# centring is only as good as the profile's zone, so the shipped zone must be this box.
REAL_CAMERA = (1417, 0, 1920, 283)
CAMERA_CASES = [
    {"name": f"q{n}", "kind": "activity", "zone": PIP,
     "item": {"kind": "activity", "title": "\\n".join(["Where is the group strong?"] * n)}}
    for n in (1, 2, 3)
] + [
    {"name": "slide2", "kind": "slide", "zone": PIP,
     "item": {"kind": "slide", "slide_bg": "bg.png", "title": "Slide",
              "text_boxes": [{"x": 110, "y": 90, "w": 1100, "h": 230, "text": "One line\nTwo lines", "title": True,
                              "size": 72, "color": "#1f1f1f", "align": "left", "anchor": "top", "pad": [0, 0, 0, 0]}]}},
    # the other layouts keep the text where it was (top-aligned: well above the zone's middle)
    {"name": "screen_only", "kind": "activity", "zone": None, "item": {"kind": "activity", "title": "One line", "profile": "screen_only"}},
    {"name": "strip", "kind": "activity", "zone": [0.75, 0, 1, 1], "item": {"kind": "activity", "title": "One line", "profile": "camera_strip"}},
]


# Draw an n-line question beside the corner camera and leave it on the page (the host is removed by the
# caller), so a screenshot can be measured for its ink rather than its DOM box.
DRAW_QUESTION = """async ([zone, lines]) => {
  const { createStage } = await import('/static/js/stage-render.js');
  await document.fonts.ready;
  const host = document.createElement('div');
  host.id = 'ink-host';
  host.style.cssText = 'position:fixed;left:0;top:0;width:1920px;height:1080px;z-index:99;background:#f2f2f2';
  document.body.appendChild(host);
  const ctx = { plan: { session: { id: 'x' }, run: { language: 'en' } }, state: {}, now: 0, result: null };
  createStage(host).render({ id: 'ink', profile: 'camera_pip', zone, font: {}, kind: 'activity',
                             title: Array(lines).fill('¿Qué has aprendido sobre la kriptonita?').join('\\n') }, ctx);
  await new Promise((r) => requestAnimationFrame(() => requestAnimationFrame(r)));
}"""


def _ink_rows(png: bytes, x_end: int) -> tuple[int, int]:
    """First and last pixel row, left of ``x_end``, that differ from the slide's #F2F2F2 background."""
    left = Image.open(io.BytesIO(png)).convert("L").crop((0, 0, x_end, 1080))
    box = left.point(lambda v: 255 if abs(v - 242) > 24 else 0).getbbox()
    assert box, "no ink on the stage"
    return box[1], box[3] - 1


def _reflowed(page: Page) -> None:
    """A viewport resize has been laid out and its resize handlers have run (two frames)."""
    page.evaluate("() => new Promise((r) => requestAnimationFrame(() => requestAnimationFrame(() => r())))")


def _open_presenter(page: Page, webapp, sid: str) -> None:
    """The presenter opens on the first item, with no Music card for a session without music."""
    page.set_viewport_size({"width": 1440, "height": 900})
    page.goto(f"{webapp.base_url}/presenter?session={sid}")
    expect(page.locator(".p-sub")).to_contain_text("1 of 18")
    expect(page.locator(".p-music")).to_be_hidden()  # a session without music: no Music card, no chip
    if page.request.get(f"{webapp.base_url}/api/live").json()["state"]["reader"]["last_read_ms"]:
        expect(page.locator(".p-chat [data-age]")).to_contain_text("updated")  # written by a one-second tick
    surface(page, "presenter.opening")


def _check_header_wraps(page: Page) -> None:
    """The header wraps at phone width, and keeps a readable title at tablet widths."""
    # #98: the header wraps at phone width instead of pushing the page sideways
    page.set_viewport_size({"width": 390, "height": 844})
    _reflowed(page)
    scroll_width = page.evaluate("document.documentElement.scrollWidth")
    client_width = page.evaluate("document.documentElement.clientWidth")
    assert scroll_width <= client_width, f"presenter scrolls sideways at 390px ({scroll_width} > {client_width})"

    # #126: at tablet widths the title keeps a readable share of the row instead of
    # being squeezed to nothing by the chips and icon buttons
    for width in (600, 768, 1024):
        page.set_viewport_size({"width": width, "height": 900})
        _reflowed(page)
        title_width = page.locator(".p-title").bounding_box()["width"]
        assert title_width > 120, f"presenter title squeezed to {title_width}px at {width}px wide"
        scroll_width = page.evaluate("document.documentElement.scrollWidth")
        client_width = page.evaluate("document.documentElement.clientWidth")
        assert scroll_width <= client_width, f"presenter scrolls sideways at {width}px ({scroll_width} > {client_width})"
    page.set_viewport_size({"width": 1440, "height": 900})


def _check_preview_keeps_size(page: Page) -> None:
    """The "On stage now" preview is the facilitator's check of what Zoom sees: a short window
    (a laptop as the second screen) shrinks the cards around it, never the preview."""
    preview = page.locator(".p-now .p-stage")
    for width, height in ((1920, 1080), (1440, 900), (1366, 768), (1280, 720)):
        page.set_viewport_size({"width": width, "height": height})
        _reflowed(page)
        box = effective_rect(preview).visual
        assert box.width >= PREVIEW_MIN_WIDTH, f"the On stage now preview is {box.width:g}x{box.height:g}px at {width}x{height}"
        assert abs(box.width / box.height - 16 / 9) < 0.02, f"the preview is not 16:9 at {width}x{height}: {box.width:g}x{box.height:g}"
        assert page.evaluate("() => document.documentElement.scrollHeight <= innerHeight"), f"the page scrolls at {width}x{height}"
    page.set_viewport_size({"width": 1440, "height": 900})
    _reflowed(page)


def _open_stage(page: Page, browser: Browser, webapp, sid: str, errors: list[str]) -> tuple[BrowserContext, Page]:
    """The stage window opens on the opening divider, in the stage font; returns its context and page."""
    stage_ctx = browser.new_context(viewport={"width": 1280, "height": 720})
    stage = stage_ctx.new_page()
    record_page_errors(stage, errors)
    stage.goto(f"{webapp.base_url}/stage")
    # the opening divider: its text-free picture, and its title drawn in the stage font
    expect(stage.locator(".st-slide")).to_have_attribute("src", f"/api/sessions/{sid}/slides/slide-101-bg.png")
    expect(stage.locator(".st-tbox.title")).to_have_text("Welcome to the workshop")
    assert "Patrick Hand" in stage.locator(".st-tbox.title").evaluate("e => getComputedStyle(e).fontFamily")
    # the slide's other text is in the text font (the chat hint's plain sans), as typed
    tagline = stage.locator(".st-tbox:not(.title)")
    expect(tagline).to_have_text("Two hours, one team")
    assert "Patrick Hand" not in tagline.evaluate("e => getComputedStyle(e).fontFamily")
    expect(tagline).to_have_css("text-transform", "none")
    expect(page.locator(".p-chips")).to_contain_text("Stage · 1280×720")
    # #211: the presenter's header has no app icon, so the title starts at the header's left edge
    expect(page.locator(".p-top img")).to_have_count(0)
    left = page.evaluate("() => [document.querySelector('.p-top'), document.querySelector('.p-title')]"
                         ".map((e) => e.getBoundingClientRect().left)")
    assert abs(left[1] - left[0]) <= 1, left
    return stage_ctx, stage


def _check_camera_centring(page: Page, browser: Browser, webapp, stage: Page) -> None:
    """Under a corner camera the title text is centred on the camera's middle, judged by the rendered ink."""
    # → on the presenter moves the stage to the map activity (camera PiP, question on stage)
    page.keyboard.press("ArrowRight")
    expect(stage.locator(".st-question")).to_have_text("Where are you joining from?")
    expect(page.locator(".p-next .p-meta")).to_contain_text("Today's menu")
    expect(page.locator(".p-notes")).to_contain_text("Your city and country")

    # #190: under a corner camera the title text is centred on the camera's middle (1, 2 and 3 lines,
    # an imported slide's title box too) with tight line spacing; the other layouts do not move it
    got = {c["name"]: c for c in stage.evaluate(CENTRE_ON_CAMERA, CAMERA_CASES)}
    for name in ("q1", "q2", "q3", "slide2"):
        assert abs(got[name]["mid"] - got[name]["zoneMid"]) <= 4, got[name]
        assert got[name]["lineHeight"] <= 1.05, got[name]
    assert got["screen_only"]["mid"] < 140 and got["strip"]["mid"] < 140, got

    # #190 reopened: judge the rendered INK, not the DOM box. The shipped Camera PiP zone is what the
    # centring follows, so 1, 2 and 3 lines drawn beside it must sit with their ink midline on the real
    # camera's midline (the first fix centred the box on a zone that sat 40 px below the camera)
    zone = page.request.get(f"{webapp.base_url}/api/settings").json()["profiles"]["camera_pip"]["zone"]
    camera_mid = (REAL_CAMERA[1] + REAL_CAMERA[3]) / 2
    ink_ctx = browser.new_context(viewport={"width": 1920, "height": 1080})
    ink = ink_ctx.new_page()
    ink.goto(f"{webapp.base_url}/stage")
    off = {}
    for lines in (1, 2, 3):
        ink.evaluate(DRAW_QUESTION, [zone, lines])
        top, bottom = _ink_rows(ink.screenshot(), REAL_CAMERA[0] - 20)
        off[lines] = (top + bottom) / 2 - camera_mid
        ink.evaluate("document.getElementById('ink-host').remove()")
    ink_ctx.close()
    assert all(abs(v) <= 3 for v in off.values()), f"ink midline minus camera midline (px at 1920x1080), by line count: {off}"


def _check_timer_and_reload(page: Page, stage: Page, stage_ctx: BrowserContext, webapp) -> None:
    """The item's timer runs on both screens; a reloaded or reopened stage comes back on the same item."""
    # the item's own timer: T starts it on both screens
    page.keyboard.press("t")
    expect(stage.locator("[data-pill]")).to_be_visible()
    expect(page.locator("[data-tstate]")).to_have_text("running")
    # #211: a running timer is green on the stage (white on it), not the not-started black
    expect(stage.locator("[data-pill]")).to_have_css("background-color", "rgb(0, 164, 78)")
    expect(stage.locator("[data-pill]")).to_have_css("color", "rgb(255, 255, 255)")
    page.locator("[data-tadd]").click()
    expect(page.locator("[data-tclock]")).to_have_text(re.compile(r"^(02:5\d|03:00)$"))  # 2 min + 1 min
    page.keyboard.press("t")
    expect(page.locator("[data-tstate]")).to_have_text("paused")
    expect(stage.locator("[data-pill]")).to_have_css("background-color", "rgb(242, 183, 5)")
    # #211: all four states, pill and big clock, as colours (the stage-render code the stage runs)
    assert_states(stage.evaluate(TIMER_STATES), DEFAULT_STATES)

    # #191: the server holds the position, so a reloaded stage, and one opened again, come back on
    # the same item with its (paused) timer rather than on a start or blank state
    stage.reload()
    expect(stage.locator(".st-question")).to_have_text("Where are you joining from?")
    expect(stage.locator("[data-pill].paused")).to_be_visible()
    reopened = stage_ctx.new_page()
    reopened.goto(f"{webapp.base_url}/stage")
    expect(reopened.locator(".st-question")).to_have_text("Where are you joining from?")
    expect(reopened.locator("[data-pill].paused")).to_be_visible()
    reopened.close()


def _check_clocks_and_navigation(page: Page, stage: Page, webapp, shots) -> None:
    """The stage clicker, the presenter-only clocks, blackout, the break timer, and click / End / Home navigation."""
    # the clicker on the stage window drives the presenter too (PageDown = next)
    stage.keyboard.press("PageDown")
    expect(page.locator(".p-sub")).to_contain_text("3 of 18")

    # presenter-only clocks
    page.locator("[data-cstart]").click()
    expect(page.locator("[data-secname]")).to_have_text("Welcome")
    expect(page.locator("[data-drift]")).to_have_text("on time")
    expect(stage.locator("[data-secname]")).to_have_count(0)

    # blackout
    page.keyboard.press("b")
    expect(stage.locator("[data-blackout]")).to_be_visible()
    expect(page.locator("[data-flag]")).to_be_visible()
    page.keyboard.press("b")
    expect(stage.locator("[data-blackout]")).to_be_hidden()

    # the break opens with its on-enter timer running on the stage
    page.locator(".p-thumb", has_text="Coffee break").click()
    expect(stage.locator(".st-break-title")).to_have_text("Coffee break")
    expect(stage.locator("[data-clock]")).to_contain_text("09:")
    shot(page, shots / "story-05-live-1-presenter.png")
    shot(stage, shots / "story-05-live-2-stage.png")
    surface(page, "presenter.break-timer")

    # a click on "on stage now" goes on; End and Home jump to the ends
    page.locator(".p-now .p-stage").click()
    expect(page.locator(".p-sub")).to_contain_text("12 of 18")
    # #191: a click on the stage window does not go on by default (a stray click must not move the
    # presentation); Settings → Live tools → "A click on the stage goes to the next item" turns it on
    stage.mouse.click(640, 360)
    stage.wait_for_timeout(600)  # past the click's 280 ms wait
    expect(page.locator(".p-sub")).to_contain_text("12 of 18")
    set_stage_click(page, webapp, True)
    stage.mouse.click(640, 360)
    expect(page.locator(".p-sub")).to_contain_text("13 of 18")
    set_stage_click(page, webapp, False)
    page.keyboard.press("End")
    expect(page.locator(".p-sub")).to_contain_text("18 of 18")
    stage.keyboard.press("Home")
    expect(page.locator(".p-sub")).to_contain_text("1 of 18")


def _check_hidden_item(page: Page) -> None:
    """A hidden item is dimmed in the filmstrip; Next and Previous step over it, a click opens it."""
    # #249: a hidden item (the demo's "Who are you with?", 8) is dimmed and marked in the filmstrip; Next and
    # Previous step over it, and a click on it still opens it
    page.locator('.p-thumb[data-goto="7"]').click()
    expect(page.locator(".p-sub")).to_contain_text("7 of 18")
    hidden = page.locator(".p-thumb.hidden-item")
    expect(hidden).to_have_count(1)
    expect(hidden).to_have_attribute("data-goto", "8")
    expect(hidden.locator(".p-thumb-hidden")).to_be_visible()
    expect(hidden.locator(".p-thumb-text")).to_have_css("opacity", "0.4")
    page.keyboard.press("ArrowRight")
    expect(page.locator(".p-sub")).to_contain_text("9 of 18")
    page.keyboard.press("ArrowLeft")
    expect(page.locator(".p-sub")).to_contain_text("7 of 18")
    hidden.click()
    expect(page.locator(".p-sub")).to_contain_text("8 of 18 (hidden)")
    page.keyboard.press("ArrowRight")  # from a hidden item Next goes on to the next shown one
    expect(page.locator(".p-sub")).to_contain_text("9 of 18")


def _check_copilot(page: Page, webapp, session_yaml: Path) -> None:
    """Copilot on: an injected transcript turns into hints on the presenter's card and its chip; off again
    (the instance is shared), the hints go with it."""
    card = page.locator(".p-copilot")
    expect(card.locator(".p-meta")).to_have_text("off")
    _assert_fits_full_hd(page, "Copilot off")
    # No consent is recorded for this session yet: switching on asks first, and "no" records nothing.
    card.locator("[data-cop-on]").click()
    expect(page.locator(".dialog-confirm")).to_be_visible()
    surface(page, "presenter.confirm-copilot-consent")
    page.locator("dialog[open] [data-close]").click()
    expect(card.locator("[data-cop-on]")).to_have_attribute("aria-checked", "false")
    assert "copilot_consent" not in session_yaml.read_text(encoding="utf-8")
    card.locator("[data-cop-on]").click()
    page.locator(".dialog-confirm").click()
    expect(page.locator("[data-chips]")).to_contain_text("Copilot · on")  # the toggle follows the saved confirmation
    assert "copilot_consent: true" in session_yaml.read_text(encoding="utf-8")
    assert '"event": "copilot_consent"' in (session_yaml.parent / "live" / "events.jsonl").read_text(encoding="utf-8")
    r = page.request.post(f"{webapp.base_url}/api/copilot/transcript",
                          data={"lines": [{"speaker": "them", "text": "We could test the cheapest idea first"}]})
    assert r.ok, r.text()
    expect(card.locator(".p-hint").first).to_contain_text("Ask which idea they would test first")
    expect(card.locator(".p-hint")).to_have_count(2)
    expect(page.locator("[data-chips]")).to_contain_text("Copilot · on")
    surface(page, "presenter.copilot-hints")
    _check_copilot_panel(page, webapp, card)
    card.locator("[data-cop-on]").click()  # off, then on again: the question is asked once per session
    expect(card.locator(".p-hint")).to_have_count(0)
    expect(card.locator(".p-meta")).to_have_text("off")
    card.locator("[data-cop-on]").click()
    expect(card.locator("[data-cop-on]")).to_have_attribute("aria-checked", "true")
    expect(page.locator("dialog[open]")).to_have_count(0)
    card.locator("[data-cop-on]").click()
    expect(card.locator(".p-meta")).to_have_text("off")
    _check_interview(card, session_yaml)


def _assert_fits_full_hd(page: Page, what: str) -> None:
    """At 1920x1080 the whole cockpit is in view: the document scrolls neither sideways nor down."""
    page.set_viewport_size({"width": 1920, "height": 1080})
    _reflowed(page)
    scroll_w, scroll_h, view_w, view_h = page.evaluate(
        "() => { const e = document.documentElement; return [e.scrollWidth, e.scrollHeight, innerWidth, innerHeight]; }")
    assert (view_w, view_h) == (1920, 1080)
    assert scroll_w <= view_w and scroll_h <= view_h, f"{what}: the presenter scrolls at 1920x1080 ({scroll_w}x{scroll_h} in {view_w}x{view_h})"
    page.set_viewport_size({"width": 1440, "height": 900})
    _reflowed(page)


def _check_copilot_panel(page: Page, webapp, card) -> None:
    """The panel is one strip until Details opens it; it says what is read and where hints show; a solo
    test (an injected line from the facilitator's own channel) gives a hint labelled Test."""
    panel = card.locator("[data-cop-panel]")
    detail = panel.locator("[data-cop-detail]")
    expect(detail).to_be_hidden()
    expect(panel.locator("[data-cop-check]")).to_contain_text("hint shown")
    _assert_fits_full_hd(page, "Copilot on, panel collapsed")
    panel.locator("[data-cop-more]").click()
    expect(detail).to_be_visible()
    next_col, pop = page.locator(".p-col-next").bounding_box(), detail.bounding_box()
    # laid exactly over the Next card and the music card under it: the column's four edges, no tolerance
    assert pop == next_col, (pop, next_col)
    _assert_fits_full_hd(page, "Copilot Details open")
    expect(panel.locator("[data-read-notes]")).to_contain_text("Notes")
    expect(panel.locator("[data-read-playbook]")).to_contain_text("none yet")
    expect(panel.locator("[data-cop-where]")).to_contain_text("overlay window is off")  # the e2e instance has no overlay
    expect(panel.locator("a[href='/#settings/live']")).to_be_visible()
    surface(page, "presenter.copilot-panel")
    r = page.request.post(f"{webapp.base_url}/api/copilot/transcript",
                          data={"lines": [{"speaker": "me", "text": "I would start with the cheapest prototype"}]})
    assert r.ok, r.text()
    panel.locator("[data-cop-test]").click()
    expect(card.locator(".p-hint-type").first).to_contain_text("Test ·")
    expect(panel.locator("[data-cop-check]")).to_contain_text("Test: hint shown")
    hints = page.request.get(f"{webapp.base_url}/api/copilot/state").json()["hints"]
    assert hints and all(h.get("test") for h in hints)  # the overlay reads the same block, so it draws the label too
    _assert_fits_full_hd(page, "Copilot on, panel open")
    panel.locator("[data-cop-more]").click()
    expect(detail).to_be_hidden()


def _check_interview(card, session_yaml: Path) -> None:
    """Interview on: the name field shows, a name saved with Enter lands in session.yaml; off again hides it."""
    name = card.locator("[data-cop-name]")
    expect(name).to_be_hidden()
    card.locator("[data-cop-interview]").click()
    expect(card.locator("[data-cop-interview]")).to_have_attribute("aria-checked", "true")
    expect(name).to_be_focused()  # a new interview starts with the name
    name.fill("Alex Doe")
    name.press("Enter")
    expect(name).not_to_be_focused()
    expect(name).to_have_attribute("data-saved", "Alex Doe")  # set from the snapshot: the server has it
    expect(name).to_have_value("Alex Doe")
    surface(card.page, "presenter.copilot-interview")
    text = session_yaml.read_text(encoding="utf-8")
    assert "copilot_mode: interview" in text and "copilot_interviewee: Alex Doe" in text
    card.locator("[data-cop-interview]").click()
    expect(name).to_be_hidden()
    expect(card.locator("[data-cop-interview]")).to_have_attribute("aria-checked", "false")


def _check_start_over(page: Page, folder) -> None:
    """Start over after the rehearsal: first item, no clock; the run so far is kept aside."""
    # start over after the rehearsal: first item, no clock; the run so far is kept aside
    page.keyboard.press("End")
    page.locator("[data-reset]").click()
    expect(page.locator(".dialog-confirm")).to_be_visible()
    surface(page, "presenter.confirm-reset")
    page.locator(".dialog-confirm").click()
    expect(page.locator(".p-sub")).to_contain_text("1 of 18")
    expect(page.locator("[data-cstart]")).to_be_visible()
    assert [d.name.startswith("live-") for d in folder.iterdir()].count(True) == 1


def test_stage_and_presenter_stay_in_sync(page: Page, browser: Browser, webapp, shots) -> None:
    folder = webapp.root / "sessions" / "demo" / "live-story"
    sid, _ = build_demo_session(folder, webapp.root / "sessions.local.yaml")
    errors: list[str] = []
    record_page_errors(page, errors)
    _open_presenter(page, webapp, sid)
    _check_header_wraps(page)
    _check_preview_keeps_size(page)
    stage_ctx, stage = _open_stage(page, browser, webapp, sid, errors)
    _check_camera_centring(page, browser, webapp, stage)
    _check_timer_and_reload(page, stage, stage_ctx, webapp)
    _check_clocks_and_navigation(page, stage, webapp, shots)
    _check_hidden_item(page)
    _check_copilot(page, webapp, folder / "session.yaml")
    _check_start_over(page, folder)
    stage_ctx.close()
    assert errors == []
