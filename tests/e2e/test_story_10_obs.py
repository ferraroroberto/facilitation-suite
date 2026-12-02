"""Story 10: OBS profiles — OBS follows each item's profile; a profile's scene is
changed in Settings. Runs its own instance wired to a stand-in OBS."""

from __future__ import annotations

import tempfile
from pathlib import Path

from playwright.sync_api import Page, expect

from tests.e2e._surface import surface
from tests.e2e.conftest import boot_instance, shot, stop_instance
from tests.fixtures.demo import build_demo_session
from tests.fixtures.fake_obs import FakeObs


def _until(page: Page, cond, timeout_ms: int = 5000) -> None:
    """Poll ``cond`` (the stand-in OBS is another thread) until it holds or ``timeout_ms`` passes."""
    for _ in range(timeout_ms // 100):
        try:
            if cond():
                return
        except IndexError:
            pass
        page.wait_for_timeout(100)
    assert cond()


def test_obs_follows_the_profile(page: Page, shots) -> None:
    fake = FakeObs(["Slides + camera", "Camera PiP", "Screen only", "Camera big"])
    with tempfile.TemporaryDirectory(prefix="fs-e2e-obs-", ignore_cleanup_errors=True) as tmp:
        proc, inst = boot_instance(
            Path(tmp),
            obs={"host": "127.0.0.1", "port": fake.port, "password": ""}, features={"obs": True},
            profiles={"camera_strip": {"scene": "Slides + camera"}, "camera_pip": {"scene": "Camera PiP"}},
        )
        try:
            sid, _ = build_demo_session(inst.root / "sessions" / "demo" / "obs-story", inst.root / "sessions.local.yaml")
            page.set_viewport_size({"width": 1440, "height": 900})
            page.goto(f"{inst.base_url}/presenter?session={sid}")
            expect(page.locator(".p-chips")).to_contain_text("OBS · profile Camera strip", timeout=15000)
            page.keyboard.press("ArrowRight")  # the map: camera PiP
            expect(page.locator(".p-chips")).to_contain_text("OBS · profile Camera PiP")
            assert fake.switched[-1] == "Camera PiP"

            # #191: the facilitator switches OBS by hand; a click on the stage (it does not advance by
            # default) puts the item's own camera layout back
            stage = page.context.new_page()
            stage.goto(f"{inst.base_url}/stage")
            expect(stage.locator(".st-item")).to_be_visible()
            assert page.request.post(f"{inst.base_url}/api/actions/obs_profile/camera_strip").ok
            _until(page, lambda: fake.switched[-1] == "Slides + camera")
            stage.mouse.click(300, 300)
            _until(page, lambda: fake.switched[-1] == "Camera PiP")
            expect(page.locator(".p-sub")).to_contain_text("2 of 18")  # the click did not go on
            stage.close()

            # Settings: give Camera PiP another scene
            page.goto(f"{inst.base_url}/")
            page.locator("[data-open-settings]").first.click()
            expect(page.locator("[data-value=obs-state]")).to_have_text("OBS connected")
            page.locator("[data-profile=camera_pip]").click()
            page.locator("dialog select[name=scene]").select_option("Camera big")
            surface(page, "settings.obs-profile")
            page.locator('dialog:not([data-surface="app.restart-sheet"]) .detail-save-btn').click()
            expect(page.locator("[data-profile=camera_pip]")).to_contain_text("Camera big")
            shot(page, shots / "story-10-obs-1-settings.png")
            # the save reconnects OBS, so the row can read Connecting… first: capture it settled
            expect(page.locator("[data-value=obs-state]")).to_have_text("OBS connected")
            surface(page, "settings.obs")

            # #191: a click on the stage goes on only when this switch is on (off by default)
            card = page.locator("[data-group=stage-click]")
            expect(card.locator("[role=switch]")).to_have_count(2)  # next item (off), restore camera layout (on)
            expect(card.locator("[role=switch]").nth(0)).to_have_attribute("aria-checked", "false")
            expect(card.locator("[role=switch]").nth(1)).to_have_attribute("aria-checked", "true")
            card.locator("[role=switch]").nth(0).click()
            expect(page.locator("[data-group=stage-click]").locator("[role=switch]").nth(0)).to_have_attribute("aria-checked", "true")
            # the switch moves at once and the save follows: wait for the server to have it
            page.wait_for_function("() => fetch('/api/settings').then((r) => r.json()).then((j) => j.stage_click.advance === true)")
        finally:
            stop_instance(proc)
            fake.close()
