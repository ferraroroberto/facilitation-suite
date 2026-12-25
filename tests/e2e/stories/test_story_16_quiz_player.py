"""Story 16: two phones play the quiz (#52) — they join with the PIN and a nickname,
answer on the big tiles, see "Locked in" only once the server acked, survive a reload,
and see their result. One phone is 320 px wide on the WebSocket, the other polls.
The stage (#53) follows along: names pop into the lobby, the question shows no correct
answer and counts down from the server's deadline, the reveal marks it, the leaderboard ranks.
The first question has four 75-character answers under a corner camera (#84): the reveal shows
every line of every tile. The reveal, the leaderboard (that corner camera) and the podium (a camera
strip) keep their content out of the camera's box (#88); switching the live reveal to a camera
strip re-lays it out within a second, the long question and tiles fitting beside it (#148). The phones show that 120-character
question and the four answers' texts in their tiles (#90), every word of them at 320 and 390 px,
light and dark, and after the reveal the right answer's text. The podium reveals one place per
Next (#89): 3rd, 2nd, 1st, and the fourth Next moves on; a phone shows its own place only once it is
revealed (#147). The last question's reveal goes straight to that podium, never through a
leaderboard that would give it away, and Prev from its step 0 comes back to the reveal; the
presenter's Next says so (#158). Switched to Spanish on the leaderboard,
the stage and a reloaded phone say it in Spanish (#91). A stage reloaded on a lobby that already has
players shows every name (#111). The presenter's Sounds chip (#102) shows on the lobby, naming a
cue-file/device state — never blank."""

from __future__ import annotations

import copy
import json
import re

from playwright.sync_api import Browser, Page, expect
from playwright.sync_api import TimeoutError as PlaywrightTimeout

from tests.e2e._flaky import fail_first
from tests.e2e._page_errors import record_page_errors
from tests.e2e._surface import surface
from tests.fixtures.demo import build_demo_session
from tests.fixtures.quiz_plan import LONG_ANSWERS, LONG_QUESTION, PLAYER_QUIZ, add_quiz_section

SMALL = {"viewport": {"width": 320, "height": 568}, "has_touch": True, "is_mobile": True}
PHONE = {"viewport": {"width": 390, "height": 844}, "has_touch": True, "is_mobile": True}

# On the stage, in canvas px (1920×1080): the answer tiles whose text does not fit their box, and the
# pieces of content (tiles, bars, leaderboard rows, podium steps) that reach into the camera zone
# [x0, y0, x1, y1] (fractions) — both must be empty.
CLIPPED = """() => [...document.querySelectorAll('.qz-tile')].filter((t) => {
  const x = t.querySelector('.qz-text'), a = t.getBoundingClientRect(), b = x.getBoundingClientRect();
  return t.scrollHeight > t.clientHeight + 1 || b.top < a.top - 1 || b.bottom > a.bottom + 1;
}).map((t) => t.dataset.choice)"""
IN_CAMERA = """(z) => {
  const c = document.querySelector('.stage-canvas').getBoundingClientRect(), s = c.width / 1920;
  const cam = { l: z[0] * 1920, t: z[1] * 1080, r: z[2] * 1920, b: z[3] * 1080 };
  return [...document.querySelectorAll(
    '.qz-tile, .qz-bar, .qz-board-title, .qz-row, .qz-top, .qz-block')].filter((e) => {
    const r = e.getBoundingClientRect(), l = (r.left - c.left) / s, t = (r.top - c.top) / s;
    return l < cam.r && l + r.width / s > cam.l && t < cam.b && t + r.height / s > cam.t;
  }).map((e) => e.className);
}"""
# On the stage: the quiz content — the question's own lines included (they flow around a corner
# camera, #148) — that reaches past the 1920×1080 canvas or into the camera zone; both must be empty.
OFF_ZONE = """(z) => {
  const c = document.querySelector('.stage-canvas').getBoundingClientRect(), s = c.width / 1920;
  const cam = z && { l: z[0] * 1920, t: z[1] * 1080, r: z[2] * 1920, b: z[3] * 1080 };
  const boxes = [];
  for (const e of document.querySelectorAll('.st-question, .qz-status > :not([hidden]), .qz-tile, .qz-bar')) {
    let rects = [e.getBoundingClientRect()];
    if (e.matches('.st-question')) { const g = document.createRange(); g.selectNodeContents(e); rects = [...g.getClientRects()]; }
    for (const r of rects) {
      if (r.width < 1) continue;
      boxes.push([e.className, (r.left - c.left) / s, (r.top - c.top) / s, (r.right - c.left) / s, (r.bottom - c.top) / s]);
    }
  }
  return boxes.filter(([, l, t, r, b]) => l < -1 || t < -1 || r > 1921 || b > 1081 ||
    (cam && l < cam.r && r > cam.l && t < cam.b && b > cam.t)).map(([n]) => n);
}"""
# On a phone: how wide the page is, and which tiles (or the question) cut their text (#90).
PHONE_FIT = """() => ({ width: document.documentElement.scrollWidth,
  clipped: [...document.querySelectorAll('.tile, [data-qtext]')].filter((e) =>
    e.scrollHeight > e.clientHeight + 1 || e.scrollWidth > e.clientWidth + 1).map((e) => e.dataset.choice || 'question') })"""
# The reveal's bars: which shape icons spill outside their bar, even at 0 votes (a bar at its
# floor height, #93) — must be empty. getBoundingClientRect, not scrollHeight: overflow:hidden on
# the bar does not grow its scrollHeight for a flex child that overflows it.
BAR_ICON_CLIPPED = """() => [...document.querySelectorAll('.qz-bar')].filter((b) => {
  const fill = b.querySelector('.qz-bar-fill'), shape = b.querySelector('.qz-shape');
  const f = fill.getBoundingClientRect(), s = shape.getBoundingClientRect();
  return s.top < f.top - 1 || s.bottom > f.bottom + 1 || s.left < f.left - 1 || s.right > f.right + 1;
}).map((b) => b.dataset.bar)"""
# The countdown ring's digits (a Range around the text, not the centring box, which always fills
# the ring) stay clear of the ring's own stroke even at 3 digits (a 120/240 s limit, #93): every
# corner of the text is within the circle's radius, minus half the stroke's width.
COUNTDOWN_FITS = """() => {
  const clock = document.querySelector('.qz-clock');
  const svg = clock.querySelector('svg'), track = clock.querySelector('.qz-track');
  const secs = clock.querySelector('[data-qz-secs]');
  const sr = svg.getBoundingClientRect(), scale = sr.width / 120; // the viewBox is 0 0 120 120
  const cx = sr.left + 60 * scale, cy = sr.top + 60 * scale;
  const strokeW = parseFloat(getComputedStyle(track).strokeWidth) * scale;
  const inradius = 54 * scale - strokeW / 2;
  const range = document.createRange();
  range.selectNodeContents(secs);
  const t = range.getBoundingClientRect();
  const corners = [[t.left, t.top], [t.right, t.top], [t.left, t.bottom], [t.right, t.bottom]];
  return corners.every(([x, y]) => Math.hypot(x - cx, y - cy) <= inradius);
}"""


def _phone(browser: Browser, spec: dict, errors: list[str]) -> Page:
    page = browser.new_context(**spec).new_page()
    record_page_errors(page, errors)
    return page


def _join(page: Page, url: str, nickname: str) -> None:
    page.goto(url)
    page.fill("#nickname", nickname)
    page.click("#joinBtn")
    expect(page.locator("[data-for=wait]")).to_contain_text("You're in")


def _prepare_quiz_game(page: Page, base: str, sid: str, folder) -> tuple[list, int, str]:
    """Add the player quiz to the session, go live on its lobby; returns the run items, the podium's 1-based position and the join PIN."""
    section = copy.deepcopy(PLAYER_QUIZ)
    first = section["items"][1]
    first["options"].update(LONG_ANSWERS)
    first["options"]["time_limit"] = 240  # a 3-digit countdown (Kahoot allows up to 240s, #93)
    first["question"] = LONG_QUESTION
    first["profile"] = "camera_pip"  # a camera box in the top-right corner, as in a real session
    section["items"][-1]["profile"] = "camera_strip"  # the podium beside a camera strip
    add_quiz_section(folder, section)
    assert page.request.post(f"{base}/api/live/activate", data={"session": sid}).ok
    items = page.request.get(f"{base}/api/live").json()["plan"]["run"]["items"]
    lobby = next(n for n, it in enumerate(items) if it["id"] == "pq-lobby") + 1
    podium = next(n for n, it in enumerate(items) if it["id"] == "pq-podium") + 1
    assert page.request.post(f"{base}/api/actions/goto/{lobby}").ok
    pin = page.request.get(f"{base}/api/live").json()["state"]["quiz"]["pin"]
    return items, podium, pin


def _check_sounds_chip(page: Page, base: str, sid: str) -> None:
    """The Sounds chip names a real state (never blank) whatever this machine's audio setup is."""
    # #102: the Sounds chip names a real state (never blank) whatever this machine's audio setup is
    page.goto(f"{base}/presenter?session={sid}")
    expect(page.locator("[data-qsound] .chip")).to_have_text(re.compile(r"Sounds ·|No audio output device"))


def _open_phones(browser: Browser) -> tuple[list[str], Page, Page, Page]:
    """Two phones (320 px on the WebSocket, 390 px polling) and the stage window; returns the page-error list and the three pages."""
    errors: list[str] = []
    ana, bo = _phone(browser, SMALL, errors), _phone(browser, PHONE, errors)
    stage = _phone(browser, {"viewport": {"width": 1280, "height": 720}}, errors)  # what Zoom sees (#53)
    return errors, ana, bo, stage


def _join_players(page: Page, base: str, webapp, pin: str, ana: Page, bo: Page, stage: Page) -> None:
    """Two phones and a third player join the lobby; the stage shows every name, also after a reload."""
    stage.goto(f"{base}/stage")
    # no public URL in this instance: the lobby says phones cannot join yet, instead of a dead QR
    expect(stage.locator("[data-qz-note]")).to_contain_text("not set up")
    _join(ana, f"{webapp.player_url}/play?pin={pin}", "Ana")
    _join(bo, f"{webapp.player_url}/play?pin={pin}&transport=poll", "Bo")
    expect(ana.locator("body")).to_have_attribute("data-transport", "ws")
    expect(bo.locator("body")).to_have_attribute("data-transport", "poll")
    quiz = page.request.get(f"{base}/api/live").json()["state"]["quiz"]
    assert [p["name"] for p in quiz["players"]] == ["Ana", "Bo"]
    expect(stage.locator(".qz-player")).to_have_text(["Ana", "Bo"])  # the names popped in
    # a third player, straight through the player API, who never answers: the podium's 3rd (#89)
    cy = page.request.post(f"{webapp.player_url}/play/api/join", data={"pin": pin, "nickname": "Cy"})
    assert cy.ok and cy.json()["state"] == "joined"
    # a stage (re)opened on a lobby that already has players shows every name, not "+3 more" (#111)
    stage.reload()
    expect(stage.locator(".qz-player:visible")).to_have_text(["Ana", "Bo", "Cy"])
    expect(ana.locator('[data-for="wait"]')).to_be_visible()
    surface(ana, "player.wait")


def _check_first_question(page: Page, base: str, ana: Page, bo: Page, stage: Page) -> None:
    """The first question: four tiles on every screen, no correct answer on the stage, the server's countdown, the long texts whole."""
    assert page.request.post(f"{base}/api/actions/next").ok  # the first question
    for phone in (ana, bo):
        expect(phone.locator(".tile")).to_have_count(4)
        expect(phone.locator("[data-qindex]")).to_have_text("Question 1 of 2")
        expect(phone.locator("[data-heading]")).to_have_text("Quiz")
    # the stage: four tiles, nothing marks the correct answer before the reveal (the plan it gets holds it)
    expect(stage.locator(".qz-tile")).to_have_count(4)
    expect(stage.locator("[data-qz-index]")).to_have_text("Question 1 of 2")
    assert stage.locator("[data-correct], .qz-tile.correct, .qz-tile.wrong, .qz-bar").count() == 0
    # its countdown is the server's deadline, on the server's clock, within half a second
    live = page.request.get(f"{base}/api/live").json()
    shown = int(stage.get_attribute("[data-qz-clock]", "data-left-ms"))
    assert abs(shown - (live["state"]["quiz"]["deadline_ms"] - live["server_now"])) < 500
    # the 240 s limit's 3-digit countdown fits inside the ring, not spilling past its edge (#93)
    expect(stage.locator("[data-qz-secs]")).to_have_text(re.compile(r"^\d{3}$"))  # three digits, not "240": it ticks on within a second (#278)
    assert stage.evaluate(COUNTDOWN_FITS)
    # 320 px: the four tiles fit, nothing scrolls sideways
    assert ana.evaluate("document.documentElement.scrollWidth") <= 320
    assert ana.locator(".tile").first.bounding_box()["width"] >= 120
    # the question and every answer's text, whole, on both phones, in light and in dark (#90)
    for phone, width in ((ana, 320), (bo, 390)):
        expect(phone.locator("[data-qtext]")).to_have_text(LONG_QUESTION)
        expect(phone.locator(".tile .tile-text")).to_have_text(list(LONG_ANSWERS.values()))
        for theme in ("light", "dark"):
            phone.evaluate("(t) => { document.documentElement.dataset.theme = t; }", theme)
            assert phone.evaluate(PHONE_FIT) == {"width": width, "clipped": []}, (width, theme)


def _answer_and_reveal(page: Page, base: str, ana: Page, bo: Page) -> None:
    """Both phones lock an answer in (one survives a reload); the reveal tells each its result."""
    surface(ana, "player.question")
    # each first send fails (a dropped link, a 429): the phone sends the same answer again until acked
    dropped = fail_first(ana, "/play/api/answer")
    slowed = fail_first(bo, "/play/api/answer", 429)
    ana.locator('.tile[data-choice="2"]').click()  # right
    bo.locator('.tile[data-choice="1"]').click()  # wrong
    for phone in (ana, bo):
        expect(phone.locator("[data-answer-status]")).to_contain_text("Locked in")
    surface(ana, "player.locked")
    for sent in (dropped, slowed):
        assert len(sent) == 2 and sent[0] == sent[1], sent
    ana.reload()  # the same player, still locked in
    expect(ana.locator("[data-answer-status]")).to_contain_text("Locked in")
    expect(ana.locator("[data-locked-shape]")).to_have_attribute("data-choice", "2")

    assert page.request.post(f"{base}/api/actions/next").ok  # reveal
    expect(page.locator("[data-qnext]")).to_contain_text("Show the leaderboard")  # not the last question
    expect(ana.locator("[data-result]")).to_contain_text("Correct")
    expect(ana.locator("[data-result-detail]")).to_contain_text("points · #1")
    expect(bo.locator("[data-result]")).to_contain_text("Not this time")
    surface(ana, "player.result")
    for phone in (ana, bo):  # the right answer's text, next to the result
        expect(phone.locator("[data-right] .play-right-text")).to_have_text([LONG_ANSWERS["answer_2"]])
    quiz = page.request.get(f"{base}/api/live").json()["state"]["quiz"]
    assert quiz["distribution"] == [1, 1, 0, 0] and quiz["answered_count"] == 2


def _check_reveal_on_stage(stage: Page, items: list) -> list:
    """The reveal marks the correct answer, every bar icon and tile line shows whole, nothing sits under the camera; returns the camera zone."""
    # the reveal: bars per answer, the correct one marked by a check and a label, not by colour alone
    expect(stage.locator(".qz-tile.correct")).to_have_attribute("data-choice", "2")
    expect(stage.locator(".qz-tile.correct [data-correct]")).to_have_text("Correct")
    expect(stage.locator(".qz-bar-count")).to_have_text(["1", "1", "0", "0"])
    # every bar's shape icon shows whole, even at 0 votes (a bar at its floor height, #93)
    assert stage.evaluate(BAR_ICON_CLIPPED) == []
    # every line of every 75-character answer shows, none under the camera (#84)
    stage.evaluate("document.fonts.ready")
    try:
        stage.wait_for_function(f"() => ({CLIPPED})().length === 0", timeout=3000)
    except PlaywrightTimeout:
        pass
    assert stage.evaluate(CLIPPED) == []
    zone = next(it for it in items if it["id"] == "pq-1")["zone"]
    assert zone and stage.evaluate(IN_CAMERA, zone) == []
    assert stage.evaluate(OFF_ZONE, zone) == []
    return zone


def _check_camera_strip_relayout(page: Page, base: str, sid: str, stage: Page) -> None:
    """The live item switched to a camera strip re-lays the reveal out within a second, with no reload."""
    # #148: the live item switched to a camera strip re-lays the reveal out within a second, with no
    # reload — the long question and its tiles fit beside the strip, none past the stage's edge
    stage.evaluate("window.__sameStage = true")
    session = page.request.get(f"{base}/api/sessions/{sid}").json()["session"]
    for profile in ("camera_strip", "camera_pip"):  # and back, for the steps below
        for sec in session["sections"]:
            for it in sec["items"]:
                if it.get("id") == "pq-1":
                    it["profile"] = profile
        assert page.request.put(f"{base}/api/sessions/{sid}", data={"session": session}).ok
        expect(stage.locator(".st-item")).to_have_attribute("data-profile", profile, timeout=1000)
        live = page.request.get(f"{base}/api/live").json()["plan"]["run"]["items"]
        now_zone = next(it for it in live if it["id"] == "pq-1")["zone"]
        try:
            stage.wait_for_function(f"(z) => ({OFF_ZONE})(z).length === 0 && ({CLIPPED})().length === 0",
                                    arg=now_zone, timeout=3000)
        except PlaywrightTimeout:
            pass
        assert stage.evaluate(OFF_ZONE, now_zone) == [], profile
        assert stage.evaluate(CLIPPED) == [], profile
    assert stage.evaluate("window.__sameStage") is True


def _check_leaderboard(page: Page, base: str, ana: Page, bo: Page, stage: Page, zone: list) -> None:
    """The leaderboard ranks the players on every screen, clear of the camera."""
    assert page.request.post(f"{base}/api/actions/next").ok  # leaderboard
    expect(ana.locator("[data-result]")).to_contain_text("#1")
    expect(bo.locator("[data-result]")).to_contain_text("#2")
    expect(stage.locator(".qz-row .qz-who")).to_have_text(["Ana", "Bo", "Cy"])
    assert stage.evaluate(IN_CAMERA, zone) == []  # rank 1's score beside the camera, not under it (#88)


def _check_spanish(page: Page, base: str, sid: str, ana: Page, stage: Page) -> None:
    """The session switched to Spanish: after a reload the stage and the phone both speak it."""
    # the session switched to Spanish (#91): after a reload the stage and the phone both speak it
    session = page.request.get(f"{base}/api/sessions/{sid}").json()["session"]
    assert page.request.put(f"{base}/api/sessions/{sid}", data={"session": {**session, "language": "es"}}).ok
    for _ in range(50):
        if page.request.get(f"{base}/api/live").json()["plan"]["run"].get("language") == "es":
            break
        page.wait_for_timeout(100)
    stage.reload()
    ana.reload()
    expect(stage.locator(".qz-board-title")).to_have_text("Clasificación")
    expect(ana.locator("[data-result-detail]")).to_contain_text("Puntuación")
    assert ana.evaluate("document.documentElement.lang") == "es"


def _check_podium(page: Page, base: str, folder, items: list, podium: int, ana: Page, bo: Page, stage: Page, errors: list[str]) -> None:
    """The last question's reveal goes straight to the podium, one place per Next; a phone learns its place once the stage shows it."""
    # #158: the last question's reveal goes straight to the podium — the stage never shows a
    # leaderboard (its top 5 would give the podium away) — and Prev from step 0 comes back to it
    assert page.request.post(f"{base}/api/actions/goto/{podium - 1}").ok  # the last question
    expect(stage.locator("[data-qz-index]")).to_have_text("Pregunta 2 de 2")
    stage.evaluate("""() => { window.__board = false; new MutationObserver(() => {
      if (document.querySelector('[data-qz-view="leaderboard"]')) window.__board = true;
    }).observe(document.body, { subtree: true, childList: true, attributes: true }); }""")
    assert page.request.post(f"{base}/api/actions/next").ok  # its reveal
    expect(stage.locator(".qz-tile.correct")).to_have_attribute("data-choice", "1")
    expect(page.locator("[data-qnext]")).to_contain_text("On to the podium")
    shown = stage.locator(".qz-step.shown .qz-pname")  # laid out 2nd, 1st, 3rd
    for move in ("next", "prev", "next"):  # the podium at step 0, back to the reveal, the podium again
        assert page.request.post(f"{base}/api/actions/{move}").ok
        if move == "prev":
            expect(stage.locator(".qz-tile.correct")).to_have_attribute("data-choice", "1")
            continue
        expect(stage.locator(".qz-step")).to_have_count(3)
        expect(shown).to_have_count(0)  # nothing yet: each Next reveals one place
    assert stage.evaluate("window.__board") is False
    records = [json.loads(line) for line in (folder / "live" / "quiz.jsonl").read_text(encoding="utf-8").splitlines()]
    assert [r["item_id"] for r in records if r.get("op") == "phase" and r["phase"] == "leaderboard"] == ["pq-1"]
    # a phone learns its place only once the stage reveals it (#147), in the session's language
    for phone in (ana, bo):
        expect(phone.locator("[data-result]")).to_have_text("Espera al podio…")
    for names, ana_says, bo_says in ((["Cy"], "Espera al podio…", "Espera al podio…"),
                                     (["Bo", "Cy"], "Espera al podio…", "#2"),
                                     (["Bo", "Ana", "Cy"], "#1", "#2")):  # 3rd, then 2nd, then 1st
        assert page.request.post(f"{base}/api/actions/next").ok
        expect(shown).to_have_text(names)
        expect(ana.locator("[data-result]")).to_have_text(ana_says)
        expect(bo.locator("[data-result]")).to_have_text(bo_says)
    strip = next(it for it in items if it["id"] == "pq-podium")["zone"]
    assert strip and stage.evaluate(IN_CAMERA, strip) == []
    assert page.request.post(f"{base}/api/actions/next").ok  # the fourth Next moves on
    assert page.request.get(f"{base}/api/live").json()["state"]["index"] == podium  # 0-based: the item after
    assert errors == []


def test_two_phones_play_a_question(page: Page, browser: Browser, webapp) -> None:
    base = webapp.base_url
    folder = webapp.root / "sessions" / "demo" / "quiz-story"
    sid, folder = build_demo_session(folder, webapp.root / "sessions.local.yaml")
    items, podium, pin = _prepare_quiz_game(page, base, sid, folder)
    _check_sounds_chip(page, base, sid)
    errors, ana, bo, stage = _open_phones(browser)
    try:
        _join_players(page, base, webapp, pin, ana, bo, stage)
        _check_first_question(page, base, ana, bo, stage)
        _answer_and_reveal(page, base, ana, bo)
        zone = _check_reveal_on_stage(stage, items)
        _check_camera_strip_relayout(page, base, sid, stage)
        _check_leaderboard(page, base, ana, bo, stage, zone)
        _check_spanish(page, base, sid, ana, stage)
        _check_podium(page, base, folder, items, podium, ana, bo, stage, errors)
    finally:
        ana.context.close()
        bo.context.close()
        stage.context.close()
        page.request.post(f"{base}/api/live/deactivate")
