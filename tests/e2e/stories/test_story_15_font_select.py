"""Story 15: the session's stage font and line thickness (picked on the
Sessions tab, used by the stage previews), the word cloud's own capitals
(the session's, then one item's exception), then the plan list's multi-select —
Shift/Ctrl+click, the bulk panel, dragging the selection, deleting slides."""

from __future__ import annotations

import re
import shutil
import time
from pathlib import Path

import yaml
from playwright.sync_api import Locator, Page, expect

from tests.e2e._surface import surface
from tests.e2e.conftest import shot
from tests.e2e.timer_states import DEFAULT_STATES, TIMER_STATES, WHITE, assert_states
from tests.fixtures.demo import build_demo_session

# A font every Windows PC has, so the change is visible; else a renamed copy of the vendored one.
SYSTEM_FONT = Path("C:/Windows/Fonts/segoepr.ttf")
VENDORED = Path(__file__).resolve().parents[3] / "app" / "webapp" / "static" / "fonts" / "PatrickHand-Regular.ttf"


# A read can land while the server's own atomic replace of session.yaml (`src/sessions/store.py`'s
# `replace_held`) is briefly mid-flight — a Windows sharing violation, not a stuck save (#143). This
# story polls the file every 0.1 s while the app saves repeatedly, which is what makes the race
# likely enough to show up; a short retry here survives it instead of the whole poll loop aborting.
_READ_RETRY_WAITS = (0.02, 0.05, 0.1, 0.2, 0.3)


def _saved(folder: Path) -> dict:
    path = folder / "session.yaml"
    for wait in _READ_RETRY_WAITS:
        try:
            return yaml.safe_load(path.read_text(encoding="utf-8"))
        except PermissionError:
            time.sleep(wait)
    return yaml.safe_load(path.read_text(encoding="utf-8"))  # the last try raises what Windows says


# #281: once armed (`__armRead()`), the first read of the open session reaches the page only on `__releaseRead()`,
# though the server answered it at once (`__heldRead` says it did); `__readDone` says the page has taken the body,
# after which whatever it draws from it is already drawn (the rest of the redraw runs in the same microtask turn).
HOLD_NEXT_READ = """(path) => {
  const real = window.fetch.bind(window);
  let armed = false, release;
  window.__armRead = () => { armed = true; };
  window.__releaseRead = () => release();
  window.fetch = async (input, init) => {
    const res = await real(input, init);
    if (armed && input === path && init.method === 'GET') {
      armed = false;
      window.__heldRead = true;
      await new Promise((resolve) => { release = resolve; });
      const text = res.text.bind(res);
      res.text = async () => { const body = await text(); window.__readDone = true; return body; };
    }
    return res;
  };
}"""


def _until(check, timeout: float = 5.0) -> None:
    end = time.time() + timeout
    while not check():
        if time.time() > end:
            raise AssertionError("condition not met in time")
        time.sleep(0.1)


def _pick_stage_font(page: Page, webapp, sid: str, folder, font: Path) -> tuple[Locator, Locator]:
    """Sessions → Stage font: choose a font file, thicken its lines; returns the settings card and its sample question."""
    page.set_viewport_size({"width": 1440, "height": 900})
    page.add_init_script(f"localStorage.setItem('facilitation-suite.session', '{sid}')")
    # the native file dialog cannot open under test: answer the picker with the font
    page.route("**/api/pick", lambda route: route.fulfill(json={"path": str(font)}))
    page.goto(webapp.base_url + f"/#sessions/{sid}")  # the session open full screen (#150)

    # -- Sessions → Stage font: choose it, thicken its lines
    card = page.locator(".session-settings-card")
    expect(card.locator("[data-lettering]")).to_have_text("Patrick Hand (theme)")
    card.get_by_role("button", name="Font file…").click()
    expect(card.locator("[data-lettering]")).to_have_text(font.name)
    _until(lambda: (_saved(folder).get("font") or {}).get("file") == str(font))
    card.locator("input[type=range]").fill("2")
    expect(card.locator("output")).to_have_text("2 px")
    _until(lambda: _saved(folder)["font"]["stroke_px"] == 2)
    sample = card.locator(".st-question")
    expect(sample).to_have_css("-webkit-text-stroke-width", "2px")
    return card, sample


def _check_stale_read_ignored(page: Page, webapp, sid: str, card: Locator) -> None:
    """An older read of the session that lands last must not draw over the newer card."""
    # #281: two reads of the session can be in flight (a save redraws the card, and so does the list's refresh),
    # and on a loaded CI runner the older one landed last and drew a stale card. Hold the next read, rename the
    # session behind it, draw the card again, then let the older read in: it must not draw over the newer card.
    page.evaluate(HOLD_NEXT_READ, f"/api/sessions/{sid}")
    page.click("#tabPlan")
    expect(page.locator('[data-item="act-map"]')).to_be_visible()  # the Plan tab has read the session too
    page.evaluate("() => window.__armRead()")
    page.click("#tabSessions")  # opening a tab draws the open session again
    page.wait_for_function("() => window.__heldRead === true")
    current = page.request.get(f"{webapp.base_url}/api/sessions/{sid}").json()["session"]
    current["title"] = "Renamed behind the held read"
    assert page.request.put(f"{webapp.base_url}/api/sessions/{sid}", data={"session": current}).ok
    page.click("#tabPlan")
    page.click("#tabSessions")
    title = card.locator("[data-meta=title]")
    expect(title).to_have_value("Renamed behind the held read")
    page.evaluate("() => window.__releaseRead()")
    page.wait_for_function("() => window.__readDone === true")
    expect(title).to_have_value("Renamed behind the held read")


def _check_look_settings(page: Page, folder, card: Locator, sample: Locator, shots) -> None:
    """The title's colour and size, the session's own timer colours, and the word cloud's capitals."""
    # #191: the title's colour and size; a pale colour is flagged against the grey stage,
    # and the warning stays once the save redraws the card.
    card.locator("[data-title-color]").fill("#fafafa")
    expect(card.locator("[data-title-color-reset]")).to_be_enabled()
    expect(card.locator("[data-contrast]")).to_contain_text("hard to read")
    card.locator("[data-title-color]").fill("#c62828")
    _until(lambda: (_saved(folder).get("font") or {}).get("title_color") == "#c62828")
    expect(card.locator("[data-title-color]")).to_have_value("#c62828")
    expect(card.locator("[data-title-color]")).not_to_have_attribute("data-dirty", "1")
    expect(card.locator("[data-contrast]")).not_to_contain_text("hard to read")
    expect(card.locator("[data-contrast]")).to_contain_text(":1 on the stage background")
    expect(sample).to_have_css("color", "rgb(198, 40, 40)")
    card.locator("[data-title-size]").fill("96")
    card.locator("[data-title-size]").press("Tab")
    _until(lambda: (_saved(folder).get("font") or {}).get("title_size") == 96)
    expect(card.locator('[data-global-diff="size"]')).to_be_visible()
    # #211: this session's own timer colours (idle and running here); the sample pills follow at once
    card.locator("[data-timer-color=idle]").fill("#6a1b9a")
    card.locator("[data-timer-color=running]").fill("#1565c0")
    _until(lambda: (_saved(folder).get("font") or {}).get("timer_running") == "#1565c0")
    assert _saved(folder)["font"]["timer_idle"] == "#6a1b9a"
    expect(card.locator(".st-pill.idle")).to_have_css("background-color", "rgb(106, 27, 154)")
    expect(card.locator(".st-pill.running")).to_have_css("background-color", "rgb(21, 101, 192)")
    # the stage background: a preset saves it and the sample turns dark with light ink; Theme puts it back
    card.get_by_role("button", name="Black", exact=True).click()
    _until(lambda: _saved(folder)["font"].get("bg") == "#000000")
    expect(card.get_by_role("button", name="Black", exact=True)).to_have_attribute("aria-pressed", "true")
    expect(card.locator(".font-sample")).to_have_attribute("data-tone", "dark")
    expect(card.locator(".font-sample")).to_have_css("background-color", "rgb(0, 0, 0)")
    card.get_by_role("button", name="Theme", exact=True).click()
    _until(lambda: not _saved(folder)["font"].get("bg"))
    expect(card.get_by_role("button", name="Theme", exact=True)).to_have_attribute("aria-pressed", "true")
    expect(card.locator(".font-sample")).not_to_have_attribute("data-tone", re.compile("."))
    page.wait_for_function("() => document.fonts.check('64px \"Session Font\"')")
    card.scroll_into_view_if_needed()
    shot(page, shots / "story-15-font-1-sessions.png")
    surface(page, "sessions.stage-font")
    ready = page.locator(".ready-row", has_text="Stage font")
    expect(ready).to_have_class("list-row ready-row state-ok")
    # the title font letters titles only; the word cloud goes to capitals on its own
    expect(card.locator(".st-hint")).not_to_have_css("font-family", "\"Session Font\", \"Patrick Hand\", system-ui, sans-serif")
    card.locator(".role-row[data-role=answers] [data-role-caps=true]").click()
    _until(lambda: _saved(folder)["font"].get("roles") == {"answers": {"caps": True}})
    expect(page.locator(".session-settings-card .font-sample-words")).to_have_css("text-transform", "uppercase")


def _check_plan_preview(page: Page) -> None:
    """Plan: the stage preview draws the question in the session font with its lines thickened, and the timer colours."""
    # -- Plan: the stage preview draws the question in the session font, lines thickened
    page.click("#tabPlan")
    page.locator('[data-item="act-kryptonite"]').click()  # saved as "Patrick Hand" = the theme font
    q = page.locator(".preview-frame .st-question")
    expect(q).to_contain_text("kryptonite")
    expect(q).to_have_css("font-family", re.compile("Session Font"))
    expect(q).to_have_css("-webkit-text-stroke-width", "2px")
    expect(q).to_have_css("color", "rgb(198, 40, 40)")  # #191: the session's title colour on the preview
    expect(q).to_have_css("font-size", "72px")  # this item set its own size (the demo's): it wins
    page.locator('[data-item="act-map"]').click()  # an item with no size of its own follows the session's
    expect(page.locator(".preview-frame .st-question")).to_have_css("font-size", "96px")
    expect(page.locator(".preview-frame .st-question")).to_have_css("color", "rgb(198, 40, 40)")
    # an item's own background: black on its preview with light ink; Reset to presentation follows the session's again
    canvas = page.locator(".preview-frame .stage-canvas")
    row = page.locator('#panePlan .font-prop[data-prop="bg"]')
    row.locator("select").select_option("#000000")
    expect(canvas).to_have_css("background-color", "rgb(0, 0, 0)")
    expect(canvas).to_have_attribute("data-tone", "dark")
    expect(row.locator(".src-chip")).to_have_text("This item · presentation is theme")
    row.get_by_role("button", name="Reset to presentation").click()
    expect(canvas).to_have_css("background-color", "rgb(242, 242, 242)")
    page.locator('[data-item="act-kryptonite"]').click()
    expect(page.locator("#panePlan select[aria-label=\"Question font\"]")).to_have_value("theme")
    # this item's word cloud as typed after all: its own exception, on its preview only
    body = page.locator(".preview-frame .st-body")
    expect(body).to_have_css("text-transform", "uppercase")
    page.locator("#panePlan select[aria-label=\"Answers (word cloud, cards, feed…): capitals\"]").select_option("typed")
    expect(body).to_have_css("text-transform", "none")

    # #211: the session's timer colours on a preview — the break's clock, not started, is the idle override —
    # and a stage drawn with each timer state wears the override for idle and running, the default for the rest.
    # Opened before the multi-select on purpose: it leaves the page scrolled down, which the drag below must survive (#213).
    page.locator('[data-item="brk-coffee"]').click()
    expect(page.locator(".preview-frame [data-clock]")).to_have_css("color", "rgb(106, 27, 154)")
    want = {name: dict(colours) for name, colours in DEFAULT_STATES.items()}
    want["idle"] = {"pill": (106, 27, 154), "ink": WHITE, "clock": (106, 27, 154)}
    want["running"] = {"pill": (21, 101, 192), "ink": WHITE, "clock": (21, 101, 192)}
    assert_states(page.evaluate(TIMER_STATES), want)


def _check_multi_select(page: Page, shots) -> None:
    """Multi-select: click, Shift+click a range, Ctrl+click one out, the bulk panel, dragging the selection."""
    # -- multi-select: click, Shift+click a range, Ctrl+click one out
    rows = page.locator(".item-row")
    page.locator('[data-item="slide-104"]').click()
    page.locator('[data-item="act-kryptonite"]').click(modifiers=["Shift"])
    expect(page.locator(".item-row.is-selected")).to_have_count(4)
    expect(page.locator(".plan-split .detail-title h1")).to_have_text("4 items selected")
    page.locator('[data-item="act-pairs"]').click(modifiers=["Control"])
    expect(page.locator(".item-row.is-selected")).to_have_count(3)
    expect(page.locator(".plan-split .detail-title p")).to_contain_text("2 slides · 1 activity")
    page.locator(".bulk-card .segmented-item", has_text="Screen only").click()
    expect(page.locator('.bulk-card .segmented-item[aria-pressed="true"]')).to_contain_text("Screen only")
    shot(page, shots / "story-15-font-2-multiselect.png")
    expect(page.locator("#toast")).to_be_hidden()  # an earlier save's toast would be captured with it
    surface(page, "plan.multiselect")

    # drag the three onto the top half of an earlier slide: they land before it, in order
    # Both rows are scrolled into view first (#213): Playwright's `drag_to` scrolls only the source, so with
    # the page left scrolled down (the break above was opened) the target sat off-screen and the drag never began.
    source, target = page.locator('[data-item="slide-105"]'), page.locator('[data-item="slide-102"]')
    source.scroll_into_view_if_needed()
    target.scroll_into_view_if_needed()
    source.drag_to(target, target_position={"x": 40, "y": 4})
    order = rows.evaluate_all("rs => rs.map(r => r.dataset.item)")
    assert order[:6] == ["slide-101", "act-map", "slide-104", "slide-105", "act-kryptonite", "slide-102"], order
    expect(page.locator(".item-row.is-selected")).to_have_count(3)


def _check_delete_slides(page: Page) -> None:
    """Esc keeps one; a single imported slide and a keyboard-extended pair can be deleted."""
    # Esc keeps one; a single imported slide can now be deleted from its editor
    page.locator('[data-item="slide-105"]').press("Escape")
    expect(page.locator(".item-row.is-selected")).to_have_count(1)
    page.locator('[data-item="slide-101"]').click()
    page.locator(".ed-tools [data-delete]").click()
    expect(page.locator(".dialog-message")).to_contain_text("stays in the deck")
    surface(page, "plan.confirm-delete")
    page.locator(".dialog-confirm").click()
    expect(page.locator('[data-item="slide-101"]')).to_have_count(0)

    # Shift+Down extends from the keyboard, Delete deletes both
    page.locator('[data-item="slide-107"]').click()
    page.locator('[data-item="slide-107"]').press("Shift+ArrowDown")
    expect(page.locator(".item-row.is-selected")).to_have_count(2)
    page.keyboard.press("Delete")
    expect(page.locator('.detail-dialog:not([data-surface="app.restart-sheet"]) h2')).to_have_text("Delete 2 items?")
    page.locator(".dialog-confirm").click()
    expect(page.locator('[data-item="slide-107"], [data-item="slide-108"]')).to_have_count(0)


def _save_and_check_yaml(page: Page, webapp, sid: str, folder) -> None:
    """Save, and read the plan back from session.yaml; the deleted slides stay in the deck."""
    page.locator(".dirty-bar [data-save]").click()
    expect(page.locator(".dirty-bar")).to_have_count(0)
    saved = _saved(folder)
    ids = [i.get("id") for s in saved["sections"] for i in s["items"]]
    assert "slide-101" not in ids and "slide-107" not in ids and "slide-108" not in ids
    welcome = saved["sections"][0]["items"]
    assert [i["id"] for i in welcome] == ["act-map", "slide-104", "slide-105", "act-kryptonite", "slide-102", "act-weather", "slide-103"]
    assert {i["profile"] for i in welcome[1:4]} == {"screen_only"}
    # the deleted slides are still in the deck, to add back
    deck = page.request.get(f"{webapp.base_url}/api/sessions/{sid}/slides").json()
    assert {101, 107, 108} <= {s["slide_id"] for s in deck["slides"]}


def test_stage_font_and_multi_select(page: Page, webapp, shots) -> None:
    folder = webapp.root / "sessions" / "demo" / "font-story"
    sid, _ = build_demo_session(folder, webapp.root / "sessions.local.yaml")
    font = SYSTEM_FONT if SYSTEM_FONT.is_file() else Path(shutil.copy(VENDORED, webapp.root / "Synthetic-Regular.ttf"))
    card, sample = _pick_stage_font(page, webapp, sid, folder, font)
    _check_stale_read_ignored(page, webapp, sid, card)
    _check_look_settings(page, folder, card, sample, shots)
    _check_plan_preview(page)
    _check_multi_select(page, shots)
    _check_delete_slides(page)
    _save_and_check_yaml(page, webapp, sid, folder)
