"""Story 4: plan the session — edit an activity, give it its own timer, notes and a
title, break its question over two lines, keep its answers verbatim, duplicate it, reorder, skip, fold the
sections, add one with a breakout card in it, save. A preview drawn while its host has zero size (a
collapsed section, an inactive tab) is re-fit once it becomes visible (#103): a word cloud's words and a
quiz's answer tiles. Picking another OBS profile re-lays a quiz preview out around its camera box (#148)."""

from __future__ import annotations

import re
from pathlib import Path

import yaml
from playwright.sync_api import Page, expect

from tests.e2e._surface import surface
from tests.e2e.conftest import shot, small_targets
from tests.fixtures.demo import build_demo_session
from tests.fixtures.quiz_plan import LONG_ANSWERS, add_quiz_section

# On the stage (matches test_story_16_quiz_player.py's CLIPPED): a tile whose text overflows its box.
CLIPPED = """() => [...document.querySelectorAll('.qz-tile')].filter((t) => {
  const x = t.querySelector('.qz-text'), a = t.getBoundingClientRect(), b = x.getBoundingClientRect();
  return t.scrollHeight > t.clientHeight + 1 || b.top < a.top - 1 || b.bottom > a.bottom + 1;
}).map((t) => t.dataset.choice)"""
# In the Plan tab's preview: the quiz pieces (the question's own lines, the status row, the tiles)
# that reach into the dashed camera box of the item's profile (#148) — must be empty.
UNDER_GUIDE = """() => {
  const guide = document.querySelector('.preview-frame .st-guide');
  if (!guide) return [];
  const g = guide.getBoundingClientRect(), out = [];
  for (const e of document.querySelectorAll('.preview-frame :is(.st-question, .qz-status > :not([hidden]), .qz-tile)')) {
    let rects = [e.getBoundingClientRect()];
    if (e.matches('.st-question')) { const r = document.createRange(); r.selectNodeContents(e); rects = [...r.getClientRects()]; }
    if (rects.some((r) => r.width > 0 && r.left < g.right && r.right > g.left && r.top < g.bottom && r.bottom > g.top)) out.push(e.className);
  }
  return out;
}"""


def _hide_and_rebuild(page: Page, field) -> None:
    """Zero the stage preview's host — as a collapsed section's or an inactive tab's [hidden]
    pane leaves it — and rebuild it through the real edit -> markDirty -> updatePreview path
    while it stays hidden (a bump and, still hidden, its revert — so `field`'s saved value is
    unchanged), then reveal it again."""
    page.evaluate("""() => {
        const frame = document.querySelector('.preview-frame');
        frame.dataset.savedDisplay = frame.style.display;
        frame.style.display = 'none';
    }""")
    field.evaluate("""(el) => {
        const setter = Object.getOwnPropertyDescriptor(window.HTMLInputElement.prototype, 'value').set;
        const was = el.value;
        setter.call(el, `${was} `);
        el.dispatchEvent(new Event('input', { bubbles: true }));
        setter.call(el, was);
        el.dispatchEvent(new Event('input', { bubbles: true }));
    }""")
    page.evaluate("""() => {
        const frame = document.querySelector('.preview-frame');
        frame.style.display = frame.dataset.savedDisplay || '';
    }""")


def _fold_sections(page: Page) -> None:
    """Fold every section, open them again."""
    # fold every section, open them again
    page.locator("[data-fold=collapse]").click()
    expect(page.locator(".item-row")).to_have_count(0)
    page.locator("[data-fold=expand]").click()
    expect(page.locator(".item-row")).to_have_count(19)
    surface(page, "plan.outline")


def _edit_closing_activity(page: Page) -> str:
    """The closing word cloud: a title, a two-line question, font size, its own 90 s timer, notes. Returns the theme the page started in."""
    # the closing word cloud: a title, a question on two lines, font size, its own 90 s timer, notes
    page.locator(".item-row", has_text="What do you take away today?").click()
    page.locator(".ed-row", has_text="Title").locator("input").fill("Take-home word")
    page.get_by_placeholder("What did you learn about this group?").fill(r"One word\nyou take home")
    page.locator(".ed-row", has_text="Question font").locator(".font-prop[data-prop=size] input").fill("88")
    # the size row says where its value comes from: the item's own, back to the presentation's, then its own again
    size = page.locator(".ed-row", has_text="Question font").locator(".font-prop[data-prop=size]")
    expect(size.locator(".src-chip")).to_have_text(re.compile(r"^This item · presentation is \d+$"))
    expect(page.locator(".item-row.selected .lettering-chip")).to_have_text("88 px")
    size.get_by_role("button", name="Reset to presentation").click()
    expect(size.locator(".src-chip")).to_have_text(re.compile(r"^(Global|Presentation · global is \d+)$"))
    expect(size.locator("input")).to_have_class(re.compile("src-inherited"))
    expect(page.locator(".item-row.selected .lettering-chip")).to_have_count(0)
    size.locator("input").fill("88")
    page.locator(".timer-box .toggle").click()
    page.locator(".dur-input").fill("1:30")
    page.get_by_label("Notes").fill("Read the top three aloud.")
    expect(page.locator(".dirty-bar")).to_be_visible()
    assert small_targets(page) == []  # #167: the plan and its editor, every control reaches 44px
    # #167: the 44px fields keep a drawn boundary: a real 1px border, or the vendored select's control-border ring
    # inside its transparent band (COLOR-03)
    drawn = page.eval_on_selector_all(
        ".sec-min input, .input:not(textarea), .select-native",
        "els => els.map(e => { const s = getComputedStyle(e); return s.borderTopWidth === '1px' || (s.borderTopColor === 'rgba(0, 0, 0, 0)' && /inset/.test(s.boxShadow)); })",
    )
    assert drawn and all(drawn)
    # #167: a glyph in a button label is on the icons.size inline step (16px), not the label's 1em
    assert set(page.eval_on_selector_all(".button-surface .icon, .button-ghost .icon, .button-tint .icon", "els => els.map(e => e.getBoundingClientRect().width).filter(w => w > 0)")) == {16}
    expect(page.locator(".preview-frame .wc-text", has_text="everything")).to_be_visible()  # the preview's words
    surface(page, "plan.editor")
    # #167: --muted is under 4.5:1 on a selected (accent-soft) row in both themes and on the dark section band,
    # so the secondary text there is the primary ink -- the same colour as the name beside it
    theme = page.evaluate("document.documentElement.dataset.theme")
    color = lambda sel: page.locator(sel).first.evaluate("e => getComputedStyle(e).color")  # noqa: E731
    for mode in ("light", "dark"):
        page.evaluate("t => { document.documentElement.dataset.theme = t; }", mode)
        assert color(".item-row.selected .num") == color(".item-row.selected .item-title")
    assert color(".sec-row .sec-meta") == color(".sec-row .sec-name")  # the dark band, the theme left on
    page.evaluate("t => { document.documentElement.dataset.theme = t; }", theme)
    expect(page.locator(".preview-frame .st-question")).to_have_js_property("innerHTML", "One word<br>you take home")
    expect(page.locator(".item-row.selected .item-title")).to_have_text("Take-home word")
    return theme


def _edit_music_and_answers(page: Page, theme: str) -> None:
    """Music on the item, its 44px controls, and the answers shown verbatim."""
    # #205: music on the item — "When the timer ends" shows only with a timer
    page.locator(".music-box .toggle").click()
    # #207: the music editor's controls, the volume slider included, reach 44px; dragging and arrows still work
    for width, mode in ((1440, theme), (390, "dark"), (390, "light")):  # desktop, then the phone in both themes
        page.set_viewport_size({"width": width, "height": 900})
        page.evaluate("t => { document.documentElement.dataset.theme = t; }", mode)
        assert page.get_by_label("Music volume").bounding_box()["height"] >= 44
    page.set_viewport_size({"width": 1440, "height": 900})
    page.evaluate("t => { document.documentElement.dataset.theme = t; }", theme)
    assert small_targets(page) == []
    surface(page, "plan.music-editor")
    volume = page.get_by_label("Music volume")
    assert page.locator(".music-volume output").evaluate("e => e.textContent") == "80%"  # the default
    volume.focus()
    page.keyboard.press("ArrowLeft")
    expect(page.locator(".music-volume output")).to_have_text("75%")
    box = volume.bounding_box()
    page.mouse.click(box["x"] + box["width"] * 0.25, box["y"] + box["height"] / 2)
    assert 15 <= int(page.locator(".music-volume output").evaluate("e => parseInt(e.textContent)")) <= 35
    ends = page.get_by_label("When the timer ends")
    expect(ends).to_have_value("fade_out")
    expect(page.locator(".music-box .ed-hint").last).to_contain_text("At 00:00 it fades out and stops.")
    ends.select_option("keep_playing")
    expect(page.locator(".music-box .ed-hint").last).to_contain_text("At 00:00 the music keeps playing until you stop it")
    page.locator(".timer-box .toggle").click()  # no timer: the choice goes away (the timer's own settings stay)
    expect(page.get_by_label("When the timer ends")).to_have_count(0)
    expect(page.get_by_label("When leaving the item")).to_be_visible()
    page.locator(".timer-box .toggle").click()
    expect(page.get_by_label("When the timer ends")).to_have_value("keep_playing")
    # answers verbatim: the preview's sample "saying yes to everything" stops being split into words
    whole = page.locator(".preview-frame .wc-text", has_text="saying yes to everything")
    expect(page.locator(".preview-frame .wc-text", has_text="everything")).to_have_text("everything")
    page.get_by_label("How answers become words").select_option("verbatim")
    expect(whole).to_be_visible()


def _duplicate_and_skip(page: Page) -> None:
    """Duplicate the activity (the copy follows it and is selected), then skip the slide after it."""
    # duplicate it: the copy follows it and is selected
    page.locator(".ed-tools [data-dup]").click()
    expect(page.locator(".sec-row", has_text="Closing")).to_contain_text("3 items")

    # skip the slide after it, and move the closing section's slide to the top
    page.locator(".item-row", has_text="Thank you!").click()
    page.locator(".ed-row", has_text="In this session").locator(".toggle").click()


def _hide_slides_and_reorder(page: Page, theme: str) -> None:
    """Hide a slide like PowerPoint (switch, kebab, H key), then move the closing section's slide to the top."""
    # #249: hide a slide like PowerPoint -- the row's kebab and the H key drive the same flag as the switch
    thanks = page.locator(".item-row", has_text="Thank you!")
    take_home = page.locator(".item-row", has_text="Take-home word").first
    switch = page.locator(".ed-row", has_text="In this session").locator(".toggle")
    hidden = re.compile("hidden-item")
    expect(thanks).to_have_class(hidden)
    for mode in ("light", "dark"):  # a dimmed thumbnail with an eye-off mark, not a strikethrough, in both themes
        page.evaluate("t => { document.documentElement.dataset.theme = t; }", mode)
        expect(thanks.locator(".thumb-hidden")).to_be_visible()
        expect(thanks.locator(".thumb")).to_have_css("opacity", "0.4")
        expect(thanks.locator(".item-title")).to_have_css("text-decoration-line", "none")
    page.evaluate("t => { document.documentElement.dataset.theme = t; }", theme)
    thanks.locator(".kebab").click()
    expect(page.locator(".row-menu-item")).to_have_text("Show slide")  # in step with the switch
    surface(page, "plan.item-menu")
    page.locator(".row-menu-item").click()
    expect(thanks).not_to_have_class(hidden)
    expect(switch).to_have_attribute("aria-checked", "true")
    thanks.locator(".kebab").click()
    expect(page.locator(".row-menu-item")).to_have_text("Hide slide")
    page.locator(".row-menu-item").click()
    expect(thanks).to_have_class(hidden)
    expect(switch).to_have_attribute("aria-checked", "false")
    # the kebab acts on the whole selection when its row is part of one
    take_home.click(modifiers=["Control"])
    take_home.locator(".kebab").click()
    expect(page.locator(".row-menu-item")).to_have_text("Hide 2 items")
    page.locator(".row-menu-item").click()
    expect(take_home).to_have_class(hidden)
    expect(thanks).to_have_class(hidden)
    take_home.locator(".kebab").click()
    expect(page.locator(".row-menu-item")).to_have_text("Show 2 items")
    page.locator(".row-menu-item").click()
    expect(take_home).not_to_have_class(hidden)
    expect(thanks).not_to_have_class(hidden)
    # H on a focused row toggles it, and the switch follows
    thanks.click()
    page.keyboard.press("h")
    expect(thanks).to_have_class(hidden)
    expect(switch).to_have_attribute("aria-checked", "false")
    page.keyboard.press("h")
    expect(thanks).not_to_have_class(hidden)
    expect(switch).to_have_attribute("aria-checked", "true")
    page.keyboard.press("h")  # hidden again for the save below
    expect(thanks).to_have_class(hidden)
    assert small_targets(page) == []  # the kebab reaches 44px

    page.locator("[data-up]").click()
    page.locator("[data-up]").click()


def _add_section_and_breakout(page: Page) -> None:
    """A new section from the add menu, with a breakout card in it."""
    # a new section right after "Working agreement", from its add menu
    page.locator(".add-slot .button-tint").nth(3).click()
    page.locator(".row-menu-item", has_text="Section after this one").click()
    page.fill("#f-name", "Energiser")
    surface(page, "plan.new-section")
    page.locator('dialog:not([data-surface="app.restart-sheet"]) .detail-save-btn').click()
    expect(page.locator(".sec-row").nth(4)).to_contain_text("Energiser")
    # a breakout card in it: the round under its title, a ten-minute clock
    page.locator(".add-slot .button-tint").nth(4).click()
    page.locator(".row-menu-item", has_text="Breakout").click()
    page.locator("#panePlan .ed-row", has_text="Rooms").locator(".segmented-item", has_text="Groups of 4 · A").click()
    expect(page.locator(".item-row.selected")).to_contain_text("Groups of 4 · A")
    expect(page.locator(".preview-frame .st-break-title")).to_have_text("Breakout rooms")
    expect(page.locator(".preview-frame .st-sub")).to_have_text("Groups of 4 · A")  # no shuffle yet: no room count
    expect(page.locator(".preview-frame [data-clock]")).to_have_text("10:00")
    expect(page.locator("#toast")).to_be_hidden()  # an earlier save's toast would be captured with it
    surface(page, "plan.breakout")
    page.locator(".item-row", has_text="Take-home word").first.click()
    expect(page.locator(".preview-frame .wc-word").first).to_be_visible()  # sample answers drawn


def _check_previews_refit(page: Page) -> None:
    """A preview drawn while its host has zero size is laid out once it is shown again; a quiz's tiles follow the camera box."""
    # #103: a preview drawn while its host has zero size never lays out — until it is opened
    # again. Rebuild the word cloud (and, for a quiz, its answer tiles) while its host is hidden:
    # once revealed, every word — and every tile's text — must already be there and fit, with no
    # further action.
    word_count = page.locator(".preview-frame .wc-word").count()
    assert word_count > 0
    _hide_and_rebuild(page, page.locator(".ed-row", has_text="Title").locator("input").first)
    expect(page.locator(".preview-frame .wc-word")).to_have_count(word_count)

    page.locator(".item-row", has_text="Refit?").first.click()
    expect(page.locator(".preview-frame .qz-tile")).to_have_count(4)
    assert page.evaluate(CLIPPED) == []
    _hide_and_rebuild(page, page.locator(".ed-row", has_text="Title").locator("input").first)
    expect(page.locator(".preview-frame .qz-tile")).to_have_count(4)
    assert page.evaluate(CLIPPED) == []
    expect(page.locator("#toast")).to_be_hidden()  # an earlier save's toast would be captured with it
    surface(page, "plan.quiz-editor")
    # #148: picking another OBS profile re-lays the quiz preview out around that profile's camera box
    for label, profile in (("Camera strip", "camera_strip"), ("Camera PiP", "camera_pip"), ("Screen only", "screen_only")):
        page.locator("#panePlan .ed-row", has_text="Camera layout").locator(".segmented-item", has_text=label).click()
        expect(page.locator(".preview-frame .st-item")).to_have_attribute("data-profile", profile)
        page.wait_for_function(f"() => ({UNDER_GUIDE})().length === 0 && ({CLIPPED})().length === 0")

    page.locator(".item-row", has_text="Take-home word").first.click()
    expect(page.locator(".preview-frame .wc-word").first).to_be_visible()


def _size_a_slide(page: Page) -> None:
    """The opening divider's title size: its own 96 px draws the title exactly and scales its tagline (22 of 48) with it;
    back to the presentation it follows PowerPoint's sizes again, then holds 96 for the save."""
    page.locator(".item-row", has_text="Welcome to the workshop").click()
    size = page.locator(".ed-row", has_text="Title font").locator(".font-prop[data-prop=slide_size]")
    expect(size.locator(".src-chip")).to_have_text("Global")
    expect(size.locator("input")).to_have_value("")
    size.locator("input").fill("96")
    expect(size.locator(".src-chip")).to_have_text("This item · presentation is from PowerPoint")
    expect(page.locator(".item-row.selected .lettering-chip")).to_have_text("96 px")
    boxes = page.locator(".preview-frame .st-tbox")
    expect(boxes.first).to_have_css("font-size", "96px")
    expect(boxes.nth(1)).to_have_css("font-size", "44px")
    size.get_by_role("button", name="Reset to presentation").click()
    expect(size.locator(".src-chip")).to_have_text("Global")
    expect(page.locator(".item-row.selected .lettering-chip")).to_have_count(0)
    expect(page.locator(".preview-frame .st-tbox.exact")).to_have_count(0)
    size.locator("input").fill("96")
    page.locator(".item-row", has_text="Take-home word").first.click()  # the story goes on with the closing activity


def _save_and_check_yaml(page: Page, shots, folder) -> None:
    """Save, and read the plan back from session.yaml."""
    shot(page, shots / "story-04-plan-1-desktop.png")
    page.locator(".ed-save").click()
    expect(page.locator(".dirty-bar")).to_have_count(0)

    saved = yaml.safe_load((Path(folder) / "session.yaml").read_text(encoding="utf-8"))
    assert [s["name"] for s in saved["sections"]] == [
        "Welcome", "Personal readme", "Break", "Working agreement", "Energiser", "Closing", "Refit check"]
    assert [(i["kind"], i["options"], i["timer"]["seconds"]) for i in saved["sections"][4]["items"]] == [("breakout", {"round": "g4a"}, 600)]
    closing = saved["sections"][-2]["items"]
    assert [i.get("slide_id") or i["id"] for i in closing][:2] == [110, "act-takeaway"]
    assert closing[0]["include"] is False
    act, copy = closing[1], closing[2]
    assert act["title"] == "Take-home word"
    assert act["question"] == r"One word\nyou take home"
    assert act["font"]["size_px"] == 88
    assert act["notes"] == "Read the top three aloud."
    assert act["options"] == {"terms": "verbatim"}
    assert act["music"]["on_timer_end"] == "keep_playing" and act["music"]["on_leave"] == "fade_out"
    assert act["timer"] == {"enabled": True, "seconds": 90, "start": "with_capture", "show_on": "stage", "end": "stop_capture"}
    assert copy["id"] != act["id"] and {k: v for k, v in copy.items() if k != "id"} == {k: v for k, v in act.items() if k != "id"}
    # untouched items keep no timer: timers are decided item by item
    assert "timer" not in saved["sections"][0]["items"][0]
    assert saved["sections"][0]["items"][0]["font"]["size_px"] == 96  # the opening divider's own title size


def test_edit_the_plan_and_save_it(page: Page, webapp, shots) -> None:
    folder = webapp.root / "sessions" / "demo" / "plan-story"
    sid, _ = build_demo_session(folder, webapp.root / "sessions.local.yaml")
    add_quiz_section(folder, {
        "id": "sec-refit", "name": "Refit check", "minutes": 5,
        "items": [{"kind": "activity", "id": "act-refit-quiz", "type": "quiz", "question": "Refit?",
                   "options": {**LONG_ANSWERS, "correct": "1", "time_limit": 20}}],
    }, at=5)  # appended after "Closing" — doesn't shift any of the other sections' positions
    page.set_viewport_size({"width": 1440, "height": 900})
    page.add_init_script(f"localStorage.setItem('facilitation-suite.session', '{sid}')")
    page.goto(webapp.base_url + "/")
    page.click("#tabPlan")
    expect(page.locator(".sec-row")).to_have_count(6)
    # #183: Plan spans the window at 1440px (only the Sessions list holds the 772px measure)
    assert page.locator("#panePlan").bounding_box()["width"] > 1000
    _fold_sections(page)
    theme = _edit_closing_activity(page)
    _size_a_slide(page)
    _edit_music_and_answers(page, theme)
    _duplicate_and_skip(page)
    _hide_slides_and_reorder(page, theme)
    _add_section_and_breakout(page)
    _check_previews_refit(page)
    _save_and_check_yaml(page, shots, folder)
