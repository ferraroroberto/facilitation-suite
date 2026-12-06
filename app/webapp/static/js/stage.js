// /stage — the window OBS captures. It only renders what the server says is on
// stage; keys (a presentation clicker sends PageDown/PageUp, Home/End jump to
// the first and last item) and — when Settings → Live tools allows it — a click (next)
// become intents. Double-click toggles full screen.
//
// /stage?freeze=<item> renders a stopped capture exactly once, from its frozen
// JSON, and marks <body data-ready="1"> — the headless browser that writes the
// session folder's live/captures/<item>.png waits for that (src/live/freeze.py);
// Results serves that picture from /api/sessions/<sid>/results/captures/<item>.png.

import { api } from '/static/js/ui.js';
import { connectLive, bindKeys, clickToAdvance } from '/static/js/live.js';
import { createStage, applyTheme } from '/static/js/stage-render.js';

const UPDATE_TICK_MS = 250; // clocks and timers on the stage tick locally between snapshots, a quarter second apart
const IDLE_CURSOR_MS = 2000; // the pointer hides after two quiet seconds so it never sits on the captured stage

// The letterbox around the scaled canvas is the background in effect on the canvas — the
// item's, the session's or the theme's — which only the canvas can read (the theme scopes
// its variables under .stage-canvas).
function syncLetterbox() {
  const canvas = host.querySelector('.stage-canvas');
  if (canvas) document.body.style.background = getComputedStyle(canvas).backgroundColor;
}

const host = document.getElementById('stage');
const params = new URLSearchParams(location.search);
const freezeId = params.get('freeze');

if (freezeId) renderFrozen(freezeId);
else runLive();

async function renderFrozen(id) {
  document.body.classList.add('freeze');
  const stage = createStage(host);
  const [data, frozen] = await Promise.all([api('/api/live'), api(`/api/live/captures/${encodeURIComponent(id)}`)]);
  await applyTheme(data.plan); // the session font must be declared before the fonts are awaited
  syncLetterbox();
  const ctx = { plan: data.plan, state: { timers: {}, blackout: false }, now: Date.now(), result: frozen.result, names: !!frozen.names };
  stage.render(frozen.item, ctx);
  await stage.ready();
  void host.offsetHeight; // lay out first, so the fonts the item uses start loading
  await document.fonts.ready;
  const fonts = await sessionFontState();
  stage.update(ctx);
  await new Promise((r) => requestAnimationFrame(() => requestAnimationFrame(r)));
  document.body.dataset.fonts = fonts;
  document.body.dataset.ready = '1';
}

// The session's title font is the @font-face named "Session Font" (src/sessions/theme.py). A face
// loads only when text first uses it, which can come after fonts.ready, so it is loaded here by name:
// 'loaded' → the picture has the font, 'failed' → it would show the fallback (the freeze writes none),
// 'none' → the session declares no font file.
async function sessionFontState() {
  const faces = [...document.fonts].filter((f) => f.family.replace(/["']/g, '') === 'Session Font');
  if (!faces.length) return 'none';
  await Promise.all(faces.map((f) => f.load().catch(() => null)));
  // state-literal-exempt: FontFace.status is the browser's own vocabulary; nothing here can declare it
  return faces.every((f) => f.status === 'loaded') ? 'loaded' : 'failed';
}

function runLive() {
  const stage = createStage(host);
  let plan = null;
  const preloaded = new Set();

  const live = connectLive('stage', {
    onPlan(p) {
      plan = p;
      applyTheme(p).then(syncLetterbox);
      draw();
    },
    onState() { draw(); },
  });

  function current() {
    if (!plan || !plan.active || !live.state) return null;
    return plan.run.items[live.state.index] || null;
  }

  function preload() {
    // The next two slides are fetched ahead so a click never shows a blank frame.
    const i = live.state ? live.state.index : 0;
    plan.run.items.slice(i + 1).filter((it) => !it.hidden).slice(0, 2).forEach((it) => {
      const file = it.slide_bg || it.slide_file; // the picture the stage will draw
      if (!file || preloaded.has(file)) return;
      preloaded.add(file);
      new Image().src = `/api/sessions/${encodeURIComponent(plan.session.id)}/slides/${file}`;
    });
  }

  function draw() {
    if (!plan || !live.state || live.state.plan_rev !== plan.rev) return;
    const ctx = { plan, state: live.state, now: live.now() };
    stage.render(current(), ctx);
    syncLetterbox(); // an item can set its own background, so the bars around the canvas follow each one
    if (plan.active) preload();
    document.title = plan.active ? `Stage · ${plan.session.title}` : 'facilitation-suite · stage';
  }

  setInterval(() => {
    if (plan && live.state && live.state.plan_rev === plan.rev) stage.update({ plan, state: live.state, now: live.now() });
  }, UPDATE_TICK_MS);

  function sayHello() { live.hello(window.innerWidth, window.innerHeight); }
  window.addEventListener('resize', sayHello);
  sayHello();

  bindKeys(live);
  // What a click does is Settings → Live tools: the next item (off by default), else — with
  // "restore camera on click" on, the default — the item's OBS profile again (the facilitator
  // switched OBS by hand and wants the slide's layout back; nothing without a profile or OBS).
  // A double-click is full screen, not two steps.
  const clicks = () => (live.state && live.state.stage_click) || {};
  clickToAdvance(document, live, {
    wait: 280,
    cancelOn: 'dblclick',
    enabled: () => !!(clicks().advance || clicks().restore_camera),
    action() {
      if (clicks().advance) { live.send('next'); return; }
      const it = current();
      const obs = live.state && live.state.obs;
      if (it && it.profile && obs && obs.connected) live.send('obs_profile', it.profile);
    },
  });

  document.addEventListener('dblclick', () => {
    if (document.fullscreenElement) document.exitFullscreen();
    else document.documentElement.requestFullscreen().catch(() => {});
  });

  let idle = null;
  document.addEventListener('mousemove', () => {
    document.body.classList.remove('idle');
    clearTimeout(idle);
    idle = setTimeout(() => document.body.classList.add('idle'), IDLE_CURSOR_MS);
  });
}
