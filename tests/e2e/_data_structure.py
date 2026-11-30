"""Settings → Data structure, walked inside the smoke story while Settings is open: the row for the
usage log (read for real, from the instance's own file), the vendored sheet with its list and diagram,
and Copy Mermaid on a page with no clipboard API. The viewer's behaviour is proven in
project-scaffolding; this proves the app's wiring leaves it whole."""

from __future__ import annotations

from pathlib import Path

from playwright.sync_api import Page, expect

from src.usage_log import UsageLog
from tests.e2e._surface import surface

# A row whose value must never reach the page: the viewer shows structure only.
ROW_VALUE = "e2e-row-value-never-shown"

# Over plain HTTP the browser has no clipboard API, so the copy goes through a selected textarea.
# The copy event says what was really taken: a textarea outside the modal sheet cannot take it.
_NO_CLIPBOARD_API = """() => {
  Object.defineProperty(navigator, 'clipboard', { value: undefined, configurable: true });
  document.addEventListener('copy', () => { window.__copied = document.activeElement.value || ''; });
}"""


def seed_usage_log(instance_root: Path) -> None:
    """One row in the instance's usage log (its ``FS_USAGE_DB``), so the file is there to be read."""
    UsageLog(instance_root / "data" / "usage.sqlite3").insert_rows(
        [("2026-01-01T00:00:00Z", ROW_VALUE, "session_start", None, None, "desktop", "windows")])


def walk_data_structure(page: Page) -> None:
    rows = page.locator("#dataStructure .data-structure-row")
    expect(rows).to_have_count(1)
    expect(rows).to_contain_text("Usage log")
    expect(rows).to_contain_text("1 table")

    rows.click()
    sheet = page.locator(".data-structure-sheet")
    expect(sheet.locator('.schema-row[data-table="events"]')).to_be_visible()
    page.evaluate(_NO_CLIPBOARD_API)
    sheet.locator(".schema-copy").click()
    expect(sheet.locator(".schema-status")).to_have_text("Mermaid copied")
    assert page.evaluate("window.__copied").startswith("erDiagram")

    sheet.locator('[data-view="diagram"]').click()
    expect(sheet.locator(".schema-box")).to_have_count(1)
    sheet.locator('.schema-box[data-table="events"]').click()
    expect(sheet.locator(".schema-title")).to_have_text("events")
    expect(sheet).to_contain_text("session_id")  # a column's name
    expect(sheet).not_to_contain_text(ROW_VALUE)  # never what a row holds
    surface(page, "settings.data-structure-sheet")
    sheet.locator(".schema-done").click()
    expect(sheet).to_be_hidden()
