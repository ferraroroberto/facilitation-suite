"""Every overflow-menu trigger (the ⋮) is the vendored ``icon-button``.

A trigger is recognised by its glyph, not by its accessible name: a name can hold
the word "menu" without opening one, as a slide thumbnail's title does.
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[3]
STATIC = ROOT / "app" / "webapp" / "static"

# The Lucide ellipsis glyphs (through ``icon()`` or the sprite) and the ⋮ ⋯ characters or entities.
GLYPH = re.compile(
    r"""icon\(\s*['"](?:ellipsis(?:-vertical)?|more-(?:vertical|horizontal))['"]"""
    r"""|#i-(?:ellipsis|more-)|[⋮⋯]|&vellip;|&#8942;|&#x22ee;|\\u22e[ef]""",
    re.IGNORECASE,
)
OPENING_TAG = re.compile(r"<([a-z][\w-]*)\b([^<>]*)>")


def sources() -> list[Path]:
    """The app's own pages and scripts: vendored components and the sprite are not triggers."""
    found = [p for base in (STATIC, ROOT / "src") for pattern in ("*.js", "*.html") for p in base.rglob(pattern)]
    return sorted(p for p in found if "_vendored" not in p.parts and p != STATIC / "sprite.html")


def triggers(text: str) -> list[tuple[int, bool]]:
    """``(line number, is the vendored icon-button)`` for each overflow glyph outside a comment."""
    found = []
    for number, line in enumerate(text.splitlines(), 1):
        if line.lstrip().startswith(("//", "*", "/*", "<!--")):
            continue
        for glyph in GLYPH.finditer(line):
            buttons = [tag for tag in OPENING_TAG.finditer(line, 0, glyph.start()) if tag[1] == "button"]
            classes = re.search(r'\bclass="([^"]*)"', buttons[-1][2]) if buttons else None
            found.append((number, classes is not None and "icon-button" in classes[1].split()))
    return found


def test_overflow_triggers_are_the_vendored_icon_button() -> None:
    found = [(path, line, ok) for path in sources() for line, ok in triggers(path.read_text(encoding="utf-8"))]
    assert found, "no overflow trigger found at all: the glyph pattern no longer matches the app"
    bespoke = [f"{path.relative_to(ROOT).as_posix()}:{line}" for path, line, ok in found if not ok]
    assert not bespoke, 'overflow trigger that is not <button class="icon-button">: ' + ", ".join(bespoke)


@pytest.mark.parametrize("markup", [
    """`<button type="button" class="button-surface" aria-label="More">${icon('ellipsis-vertical')}</button>`""",
    """'<button type="button" class="more-btn">⋮</button>'""",
    """`<span class="icon-button">${icon('ellipsis')}</span>`""",
    """trigger.innerHTML = icon('ellipsis-vertical');""",
])
def test_a_bespoke_overflow_trigger_is_caught(markup: str) -> None:
    assert triggers(markup) == [(1, False)]
