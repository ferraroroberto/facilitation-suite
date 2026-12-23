"""Where a stage font value comes from (``static/js/font-source.js``): the global default,
the presentation, or the item — the one resolver the Plan editor, the plan list and
Stage look read. The module has no imports, so Node runs it as it is."""

from __future__ import annotations

import json
import shutil
import subprocess

import pytest

from src.configuration.config import PROJECT_ROOT
from src.no_window import NO_WINDOW

MODULE = PROJECT_ROOT / "app" / "webapp" / "static" / "js" / "font-source.js"

# Each case: [session.font, defaults.stage.font, item (or null), prop].
CASES = {
    "global": [{"title_size": 72}, None, {"kind": "activity", "font": {"family": "theme"}}, "size"],
    "presentation": [{"title_size": 90}, None, {"kind": "activity"}, "size"],
    "item": [{"title_size": 90}, {"title_size": 72}, {"kind": "activity", "font": {"size_px": 120}}, "size"],
    "item_matches_global": [{"title_size": 90}, None, {"kind": "activity", "font": {"size_px": 72}}, "size"],
    "slide_has_no_size": [None, None, {"kind": "slide", "font": {"size_px": 120}}, "size"],
    "slide_size_powerpoint": [None, None, {"kind": "slide", "font": {"family": "theme"}}, "slide_size"],
    "slide_size_presentation": [{"slide_size": 88}, None, {"kind": "slide"}, "slide_size"],
    "slide_size_item": [{"slide_size": 88}, {"slide_size": 72}, {"kind": "slide", "font": {"size_px": 100}}, "slide_size"],
    "slide_size_not_an_activity": [{"slide_size": 88}, None, {"kind": "activity", "font": {"size_px": 100}}, "slide_size"],
    "caps_presentation": [{"caps": False}, None, None, "caps"],
    "caps_item": [None, None, {"kind": "break", "font": {"caps": False}}, "caps"],
    "caps_null_follows": [None, None, {"kind": "break", "font": {"caps": None}}, "caps"],
    "family_global_file": [{"file": "C:/f/Hand.ttf"}, {"file": "C:/f/Hand.ttf"}, {"kind": "activity", "font": {"family": "Patrick Hand"}}, "family"],
    "family_item": [{"family": "Georgia"}, None, {"kind": "activity", "font": {"family": "system-ui"}}, "family"],
    "bg_global": [{"bg": "#000000"}, {"bg": "#000000"}, {"kind": "slide"}, "bg"],
    "bg_presentation": [{"bg": "#000000"}, None, {"kind": "activity"}, "bg"],
    "bg_item_on_a_slide": [{"bg": "#ffffff"}, {"bg": "#000000"}, {"kind": "slide", "font": {"bg": "#000000"}}, "bg"],
    "bg_item_matches_global": [{"bg": "#ffffff"}, {"bg": "#000000"}, {"kind": "break", "font": {"bg": "#000000"}}, "bg"],
    "bg_null_follows": [None, None, {"kind": "break", "font": {"bg": None}}, "bg"],
}

SCRIPT = """
const m = await import(process.argv[1]);
const cases = JSON.parse(process.argv[2]);
const out = {};
for (const [name, [font, globalFont, item, prop]] of Object.entries(cases)) {
  const r = m.resolveFont({ font }, { stage: { font: globalFont } }, item, prop);
  out[name] = { ...r, label: m.sourceLabel(prop, r) };
}
const it = { kind: 'activity', font: { family: 'theme', size_px: 120 } };
out.own = m.ownLettering({ font: { title_size: 90 } }, null, it);
m.followPresentation(it, 'size');
out.followed = JSON.parse(JSON.stringify(it));
const r = m.resolveFont({ font: { caps: false } }, null, it, 'caps');
m.holdGlobal(it, 'caps', r);
out.held = it;
out.patch = m.globalPatch('family', { stage: { font: { family: 'Georgia' } } });
const slide = { kind: 'slide', font: { family: 'theme', bg: '#000000' } };
out.bgOwn = m.ownLettering({ font: {} }, null, slide);
out.bgHold = [m.itemCanHold('bg', ''), m.itemCanHold('bg', '#000000')];
m.followPresentation(slide, 'bg');
out.bgFollowed = slide;
out.bgPatch = m.globalPatch('bg', { stage: { font: { bg: '#000000' } } });
const deck = { kind: 'slide', font: { family: 'theme', size_px: 100 } };
out.slideOwn = m.ownLettering({ font: {} }, null, deck);
out.slideOwnOver = m.ownLettering({ font: { slide_size: 88 } }, null, deck);
out.slideHold = [m.itemCanHold('slide_size', 0), m.itemCanHold('slide_size', 88)];
m.followPresentation(deck, 'slide_size');
out.slideFollowed = deck;
out.slidePatch = m.globalPatch('slide_size', { stage: { font: { slide_size: 72 } } });
out.tone = ['#000000', '#1f1f1f', '#333333', '#f2f2f2', '#ffffff', '#c62828', '#1565c0', '', null, 'black'].map((c) => m.toneOf(c));
out.family = [undefined, "", "theme", "Patrick Hand", "Georgia"].map((f) => [m.normalizeFamily(f), m.ownFamily(f)]);
console.log(JSON.stringify(out));
"""


@pytest.fixture(scope="module")
def resolved() -> dict:
    node = shutil.which("node")
    if node is None:
        pytest.skip("Node is not installed (the gate's static ratchet needs it too)")
    run = subprocess.run([node, "--input-type=module", "-e", SCRIPT, MODULE.as_uri(), json.dumps(CASES)],
                         capture_output=True, text=True, encoding="utf-8", timeout=30, check=False,
                         creationflags=NO_WINDOW)
    assert run.returncode == 0, run.stderr
    return json.loads(run.stdout)


def test_the_three_sources(resolved: dict) -> None:
    assert resolved["global"] == {"value": 72, "source": "global", "presentation": 72, "global": 72, "label": "Global"}
    assert resolved["presentation"]["source"] == "presentation"
    assert resolved["presentation"]["label"] == "Presentation · global is 72"
    assert resolved["item"] == {"value": 120, "source": "item", "presentation": 90, "global": 72,
                                "label": "This item · presentation is 90"}
    assert resolved["item_matches_global"]["label"] == "This item · matches global"


def test_each_property(resolved: dict) -> None:
    assert resolved["slide_has_no_size"]["source"] == "global"  # a slide keeps its PowerPoint sizes
    assert resolved["caps_presentation"]["label"] == "Presentation · global is ALL CAPS"
    assert resolved["caps_item"]["source"] == "item" and resolved["caps_item"]["value"] is False
    assert resolved["caps_null_follows"]["source"] == "global"
    # the same font file in both layers, and the item's legacy "Patrick Hand" = follow
    assert resolved["family_global_file"]["source"] == "global"
    assert resolved["family_item"]["label"] == "This item · presentation is Georgia (serif)"


def test_resets_and_overrides(resolved: dict) -> None:
    assert resolved["own"] == ["size 120 px (presentation: 90 px)"]
    assert resolved["followed"] == {"kind": "activity", "font": {"family": "theme"}}
    assert resolved["held"]["font"] == {"family": "theme", "caps": True}  # global's ALL CAPS, held by the item
    assert resolved["patch"] == {"file": "", "family": "Georgia"}


def test_the_theme_family_has_one_resolver(resolved: dict) -> None:
    # (normalized for the select, the family an item sets itself) per stored value
    assert resolved["family"] == [[None, ""], ["", ""], ["theme", ""], ["theme", ""], ["Georgia", "Georgia"]]


def test_the_background_has_the_same_three_layers(resolved: dict) -> None:
    assert resolved["bg_global"]["source"] == "global" and resolved["bg_global"]["value"] == "#000000"
    assert resolved["bg_presentation"]["label"] == "Presentation · global is theme"
    # a slide's own background counts: it fills the bars around the picture
    assert resolved["bg_item_on_a_slide"] == {"value": "#000000", "source": "item", "presentation": "#ffffff", "global": "#000000",
                                              "label": "This item · matches global"}
    assert resolved["bg_item_matches_global"]["label"] == "This item · matches global"
    assert resolved["bg_null_follows"]["source"] == "global"
    assert resolved["bgOwn"] == ["background black (presentation: theme)"]
    assert resolved["bgHold"] == [False, True]  # an item cannot hold "the theme's": it follows instead
    assert resolved["bgFollowed"] == {"kind": "slide", "font": {"family": "theme"}}
    assert resolved["bgPatch"] == {"bg": "#000000"}


def test_a_dark_background_asks_for_light_ink(resolved: dict) -> None:
    # black, near-black and dark red/blue are dark; the grey theme, white and mid-light colours are not; garbage is not
    assert resolved["tone"] == ["dark", "dark", "dark", "", "", "dark", "dark", "", "", ""]


def test_a_slide_size_has_the_same_three_layers(resolved: dict) -> None:
    assert resolved["slide_size_powerpoint"] == {"value": 0, "source": "global", "presentation": 0, "global": 0, "label": "Global"}
    assert resolved["slide_size_presentation"]["label"] == "Presentation · global is from PowerPoint"
    assert resolved["slide_size_item"] == {"value": 100, "source": "item", "presentation": 88, "global": 72,
                                           "label": "This item · presentation is 88"}
    assert resolved["slide_size_not_an_activity"]["source"] == "presentation"  # an activity's size_px is its title size
    assert resolved["slideOwn"] == ["size 100 px (presentation: from PowerPoint)"]
    assert resolved["slideOwnOver"] == ["size 100 px (presentation: 88 px)"]
    assert resolved["slideHold"] == [False, True]  # an item cannot hold PowerPoint's sizes: it follows instead
    assert resolved["slideFollowed"] == {"kind": "slide", "font": {"family": "theme"}}
    assert resolved["slidePatch"] == {"slide_size": 72}
