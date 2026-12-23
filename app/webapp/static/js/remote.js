// /remote — the phone in the facilitator's hand: what is on stage,
// what comes next, the session and section clocks against the plan, the copilot's
// hints while it is on (a strip that folds away), and the same intents as
// the keyboard — next/previous, capture, timer, blackout — as big buttons, plus
// the music (play/pause, stop, volume) when the session has any, and on a quiz
// its phase, players, answers, time left and Lock (Next steps the quiz phases).
// Chat reads the live Zoom chat (tap a message to hide it); Groups shows the
// breakout rooms to read out. From another device it needs the pairing link
// made in Settings on the PC (app/webapp/auth.py).

import { icon } from '/static/_vendored/icons/icons.js';
import { initNavTabs } from '/static/_vendored/nav/nav-tabs.js';
import { emptyStateEl } from '/static/_vendored/empty-state/empty-state.js';
import { api, esc, oneLine, toast, currentTheme, toggleTheme, followAppearance, followFeatures, APP } from '/static/js/ui.js';
import { connectLive, neighbour, remaining, timerMode, hms, timing, driftText, liveHints, HINT_LABEL } from '/static/js/live.js';
import { createStage, applyTheme, clock } from '/static/js/stage-render.js';
import { sourceName } from '/static/js/chat-source.js';

const livePane = document.getElementById('paneLive');
const chatPane = document.getElementById('paneChat');
const groupsPane = document.getElementById('paneGroups');
const TICK_MS = 500; // the remote's clock readouts refresh twice a second between snapshots
let live = null;
let plan = null;
let preview = null;
let shellFor = null;
let chat = [];
let groupsRound = 'pairs';
const HINTS_KEY = APP + '.remote.hints'; // this phone's own fold of the hint strip
let hintsFolded = false;
try { hintsFolded = localStorage.getItem(HINTS_KEY) === 'folded'; } catch (e) { /* no storage: start open */ }
const READER_TEXT = {
  reading: 'reading', simulating: 'simulating', starting: 'starting', window_not_found: 'pop out the chat on the PC',
  stale: 'no answer from the reader', error: 'reader error', off: 'reader off',
};

// The pairing link carries a single-use ?pair= ticket: the server has spent it and set the
// cookie by now, so it leaves the address bar (and any screenshot or shared URL).
const openedWith = new URLSearchParams(location.search);
if (openedWith.has('pair') || openedWith.has('token')) history.replaceState(null, '', '/remote');

initNavTabs({ storageKey: APP + '.remote.tab', onChange: (tab) => { if (tab === 'groups') loadGroups(); } });

async function start() {
  try {
    await api('/api/live');
  } catch (e) {
    if (e.status === 401) { unpaired(e.code); return; }
  }
  live = connectLive('remote', {
    onPlan(p) {
      plan = p;
      applyTheme(p);
      shellFor = null;
      drawLive();
      loadChat();
      loadGroups();
    },
    onState(s) { followAppearance(s.appearance); followFeatures(s.features_off); drawLive(); drawChat(); },
    onMessage(msg) {
      if (msg.type === 'error') toast(msg.message, 'error');
      if (msg.type === 'chat') { chat = chat.concat(msg.messages); drawChat(); }
    },
    onConnection(online) {
      document.body.classList.toggle('offline', !online);
      if (online) loadChat();
    },
  });
  // request-budget-exempt: an on-screen clock; tick() redraws from the last snapshot and never calls the server.
  setInterval(tick, TICK_MS);
}

function unpaired(code) {
  document.querySelector('.tabs').hidden = true;
  livePane.innerHTML = headHtml();
  livePane.querySelector('[data-r-sub]').textContent = 'Not paired';
  livePane.querySelector('[data-theme-toggle]').remove();
  const card = document.createElement('div');
  card.className = 'card';
  card.appendChild(emptyStateEl('smartphone', code === 'remote_off'
    ? 'The phone remote is off. On the PC: Settings → Phone remote → Make the phone link, then open it on this phone.'
    : 'This phone is not paired yet. On the PC: Settings → Phone remote → Copy the link, then open it on this phone.'));
  livePane.appendChild(card);
}

// ---- Live ------------------------------------------------------------------------

const items = () => (plan && plan.run ? plan.run.items : []);

function headHtml() {
  return `<div class="card home-head remote-head"><span class="home-title">${icon('presentation')}` +
    '<span class="remote-titles"><span class="home-title-text">Live</span><span class="remote-sub" data-r-sub></span></span></span>' +
    // untracked-control-exempt: the phone remote never loads the usage log (docs/setup/privacy.md)
    `<button type="button" class="icon-button home-toggle" data-theme-toggle aria-label="Toggle theme" title="Toggle theme">${icon(currentTheme() === 'dark' ? 'sun' : 'moon')}</button></div>`;
}

function buildShell() {
  const key = plan && plan.active ? `${plan.session.id}:${plan.rev}` : 'idle';
  if (shellFor === key) return;
  shellFor = key;
  preview = null;
  livePane.innerHTML = headHtml();
  livePane.querySelector('[data-theme-toggle]').addEventListener('click', toggleTheme); // every screen, not just this phone
  if (!plan || !plan.active) {
    const card = document.createElement('div');
    card.className = 'card';
    card.appendChild(emptyStateEl('presentation', 'No session is live. Start it from the presenter on the PC.'));
    livePane.appendChild(card);
    return;
  }
  livePane.insertAdjacentHTML('beforeend',
    '<div class="card r-now"><div class="stage-host r-stage"></div>' +
      '<div class="r-caption"><b data-r-title></b><span class="r-count" data-r-count></span><span class="r-timer" data-r-timer></span></div></div>' +
    '<div class="card r-next"><div class="grow"><div class="r-label" data-r-nextlabel></div><div class="r-next-title" data-r-next></div></div>' +
      '<div class="r-clock"><b data-r-elapsed></b><span data-r-drift></span></div>' +
      '<div class="r-sec" data-r-sec hidden><span class="r-sec-name" data-r-secname></span><span class="r-sec-left" data-r-secleft></span></div></div>' +
    '<div class="card r-hints" data-r-hints hidden data-feature="copilot" data-surface="remote.copilot-hints">' +
      // untracked-control-exempt: the phone remote never loads the usage log (docs/setup/privacy.md)
      `<button type="button" class="r-hints-head" data-r-hints-fold aria-controls="rHintList">${icon('wand-sparkles')}` +
        `<b>Copilot</b><span class="r-hints-meta" data-r-hints-meta></span>${icon('chevron-down')}</button>` +
      '<ol class="r-hint-list" id="rHintList" data-r-hint-list></ol></div>' +
    // untracked-control-exempt: the phone remote never loads the usage log (docs/setup/privacy.md)
    `<button type="button" class="button-primary r-capture" data-r-capture hidden></button>` +
    '<div class="card r-quiz" data-r-quiz hidden data-surface="remote.quiz"><div class="r-quiz-top"><b data-r-qphase></b><span class="r-quiz-left" data-r-qleft></span></div>' +
      '<div class="small muted" data-r-qcounts></div>' +
      // untracked-control-exempt: the phone remote never loads the usage log (docs/setup/privacy.md)
      `<button type="button" class="button-primary r-capture" data-r-qlock>${icon('square')} Lock answers</button></div>` +
    '<div class="r-nav">' +
      // untracked-control-exempt: the phone remote never loads the usage log (docs/setup/privacy.md)
      `<button type="button" class="button-tint" data-r-prev>${icon('chevron-left')} Previous</button>` +
      // untracked-control-exempt: the phone remote never loads the usage log (docs/setup/privacy.md)
      `<button type="button" class="button-tint" data-r-nextbtn>Next ${icon('chevron-right')}</button></div>` +
    '<div class="r-more">' +
      // untracked-control-exempt: the phone remote never loads the usage log (docs/setup/privacy.md)
      `<button type="button" class="button-surface" data-r-ttoggle hidden></button>` +
      // untracked-control-exempt: the phone remote never loads the usage log (docs/setup/privacy.md)
      `<button type="button" class="button-surface" data-r-tplus hidden>${icon('plus')} 1 min</button>` +
      // untracked-control-exempt: the phone remote never loads the usage log (docs/setup/privacy.md)
      `<button type="button" class="button-surface" data-r-blackout>${icon('eye-off')} Blackout</button></div>` +
    '<div class="card r-music" data-r-music hidden data-feature="music" data-surface="remote.music">' +
      '<div class="r-music-now"><span data-r-mnow></span></div>' +
      '<div class="r-more">' +
        // untracked-control-exempt: the phone remote never loads the usage log (docs/setup/privacy.md)
        `<button type="button" class="button-surface" data-r-mtoggle></button>` +
        // untracked-control-exempt: the phone remote never loads the usage log (docs/setup/privacy.md)
        `<button type="button" class="icon-button" data-r-mprev aria-label="Previous track">${icon('skip-back')}</button>` +
        // untracked-control-exempt: the phone remote never loads the usage log (docs/setup/privacy.md)
        `<button type="button" class="icon-button" data-r-mnext aria-label="Next track">${icon('skip-forward')}</button>` +
        // untracked-control-exempt: the phone remote never loads the usage log (docs/setup/privacy.md)
        `<button type="button" class="button-surface" data-r-mstop>${icon('square')} Stop music</button></div>` +
      `<label class="r-music-vol">${icon('volume-2')}<input type="range" min="0" max="100" step="5" data-r-mvol aria-label="Music volume"></label></div>` +
    '<p class="small muted r-foot">The presenter on the PC does the same; this is for when you stand up or walk away from the keyboard.</p>');
  preview = createStage(livePane.querySelector('.r-stage'), { guides: false, blackout: true });
  const on = (sel, action) => livePane.querySelector(sel).addEventListener('click', () => live.send(action));
  on('[data-r-capture]', 'capture_toggle');
  on('[data-r-qlock]', 'quiz_lock');
  on('[data-r-prev]', 'prev');
  on('[data-r-nextbtn]', 'next');
  on('[data-r-ttoggle]', 'timer_toggle');
  on('[data-r-tplus]', 'timer_add_minute');
  on('[data-r-blackout]', 'blackout');
  on('[data-r-mtoggle]', 'music_toggle');
  on('[data-r-mprev]', 'music_prev');
  on('[data-r-mnext]', 'music_next');
  on('[data-r-mstop]', 'music_stop');
  const vol = livePane.querySelector('[data-r-mvol]');
  vol.addEventListener('change', () => live.send('music_volume', vol.value));
  livePane.querySelector('[data-r-hints-fold]').addEventListener('click', () => {
    hintsFolded = !hintsFolded;
    try { localStorage.setItem(HINTS_KEY, hintsFolded ? 'folded' : 'open'); } catch (e) { /* this visit only */ }
    tick();
  });
}

function drawLive() {
  buildShell();
  const s = live && live.state;
  const sub = livePane.querySelector('[data-r-sub]');
  if (!plan || !plan.active || !s || s.plan_rev !== plan.rev) {
    if (sub) sub.textContent = plan && plan.active ? 'Connecting…' : 'Not live';
    return;
  }
  const cur = items()[s.index] || null;
  const nxt = neighbour(items(), s.index, 1);
  const cap = s.capture && cur && s.capture.item_id === cur.id ? s.capture : null;
  preview.render(cur, { plan, state: s, now: live.now() });
  const where = cur ? `${cur.kind === 'slide' ? 'Slide' : 'Item'} ${s.index + 1} of ${s.count}` : '';
  sub.textContent = [where, cap && cap.live ? 'capturing' : '', s.blackout ? 'blackout' : ''].filter(Boolean).join(' · ');
  livePane.querySelector('[data-r-title]').textContent = cur ? oneLine(cur.title) : '';
  livePane.querySelector('[data-r-count]').textContent = cap ? `· ${cap.answers} answer${cap.answers === 1 ? '' : 's'}` : '';
  livePane.querySelector('[data-r-nextlabel]').textContent = nxt ? `Next · ${nxt.index + 1}` : 'Next';
  livePane.querySelector('[data-r-next]').textContent = nxt ? oneLine(nxt.title) : 'End of the session';

  const capBtn = livePane.querySelector('[data-r-capture]');
  capBtn.hidden = !(cur && cur.capture);
  if (cur && cur.capture) {
    const [glyph, label] = cap && cap.live ? ['square', 'Stop capture'] : cap && cap.stopped ? ['refresh-cw', 'Reopen capture'] : ['play', 'Start capture'];
    const html = `${icon(glyph)} ${label}`;
    if (capBtn.dataset.html !== html) { capBtn.dataset.html = html; capBtn.innerHTML = html; }
    capBtn.classList.toggle('live', !!(cap && cap.live));
  }
  livePane.querySelector('[data-r-prev]').disabled = !neighbour(items(), s.index, -1);
  livePane.querySelector('[data-r-nextbtn]').disabled = !nxt;
  const hasTimer = !!(cur && cur.timer);
  livePane.querySelector('[data-r-ttoggle]').hidden = !hasTimer;
  livePane.querySelector('[data-r-tplus]').hidden = !hasTimer;
  livePane.querySelector('[data-r-blackout]').classList.toggle('on', !!s.blackout);
  drawQuiz(cur, s.quiz);
  drawMusic(s.music);
  tick();
}

const QUIZ_TYPES = new Set(['quiz_lobby', 'quiz', 'quiz_podium']);
const QUIZ_PHASE = { lobby: 'Quiz lobby', question: 'Answers open', reveal: 'Answers locked', leaderboard: 'Leaderboard', podium: 'Podium' };

/** A quiz on stage: its phase, players and answers, the join PIN, time left and Lock (Next steps the phases). */
function drawQuiz(cur, q) {
  const box = livePane.querySelector('[data-r-quiz]');
  box.hidden = !(cur && cur.kind === 'activity' && QUIZ_TYPES.has(cur.type));
  if (box.hidden) return;
  const n = q && q.question_index != null ? ` · question ${q.question_index + 1} of ${q.question_count}` : '';
  livePane.querySelector('[data-r-qphase]').textContent = !q ? 'Not in a game' : q.error ? 'Cannot be played' : `${QUIZ_PHASE[q.phase] || 'Quiz'}${n}`;
  const pin = q && q.pin ? `PIN ${q.pin.slice(0, 3)} ${q.pin.slice(3)}` : 'Join · not configured';
  const answering = q && (q.phase === 'question' || q.phase === 'reveal');
  livePane.querySelector('[data-r-qcounts]').textContent = q && !q.error
    ? `${q.player_count} player${q.player_count === 1 ? '' : 's'}${answering ? ` · ${q.answered_count} answered` : ''} · ${pin}` : '';
  livePane.querySelector('[data-r-qlock]').disabled = !(q && q.phase === 'question');
}

/** Music: play/pause (the item's music when nothing plays), stop and the volume. */
function drawMusic(m) {
  const box = livePane.querySelector('[data-r-music]');
  box.hidden = !(m && (m.tracks.length || m.engaged));
  if (box.hidden) return;
  const { playing, paused } = m;
  livePane.querySelector('[data-r-mnow]').textContent = m.state === 'error' ? `Music error — ${m.detail}`
    : m.track ? `Music · ${m.track.label}${paused ? ' · paused' : ''}` : 'Music · nothing playing';
  const btn = livePane.querySelector('[data-r-mtoggle]');
  const html = playing ? `${icon('pause')} Pause music` : `${icon('play')} ${paused ? 'Resume' : 'Play'} music`;
  if (btn.dataset.html !== html) { btn.dataset.html = html; btn.innerHTML = html; }
  const skippable = playing && !!m.track && m.track.kind === 'spotify'; // a file is one track
  livePane.querySelector('[data-r-mprev]').disabled = !skippable;
  livePane.querySelector('[data-r-mnext]').disabled = !skippable;
  livePane.querySelector('[data-r-mstop]').disabled = !playing && !paused;
  const vol = livePane.querySelector('[data-r-mvol]');
  if (document.activeElement !== vol) vol.value = String(m.volume);
}

/** The parts that move every half second: item timer, session clock, drift. */
function tick() {
  const s = live && live.state;
  if (!preview || !s || !plan || !plan.active || s.plan_rev !== plan.rev) return;
  const cur = items()[s.index] || null;
  const now = live.now();
  const tEl = livePane.querySelector('[data-r-timer]');
  const ts = cur && cur.timer ? s.timers[cur.id] : null;
  if (cur && cur.timer) {
    const mode = timerMode(ts);
    tEl.textContent = clock(ts ? remaining(ts, now) : cur.timer.seconds);
    tEl.classList.toggle('running', mode === 'running');
    tEl.classList.toggle('done', mode === 'done');
    tEl.classList.toggle('paused', mode === 'paused');
    const btn = livePane.querySelector('[data-r-ttoggle]');
    const html = mode === 'running' ? `${icon('pause')} Pause` : `${icon('play')} ${mode === 'paused' ? 'Resume' : 'Timer'}`;
    if (btn.dataset.html !== html) { btn.dataset.html = html; btn.innerHTML = html; }
  } else {
    tEl.textContent = '';
  }
  const q = s.quiz;
  livePane.querySelector('[data-r-qleft]').textContent = q && q.phase === 'question' && q.deadline_ms
    ? clock(Math.max(0, (q.deadline_ms - now) / 1000)) : '';
  const t = timing(plan, s, cur, now);
  livePane.querySelector('[data-r-elapsed]').textContent = t ? hms(t.elapsed) : '--:--';
  const drift = livePane.querySelector('[data-r-drift]');
  drift.textContent = t ? driftText(t.drift) : 'clock not started';
  drift.className = t && t.drift >= 1 ? 'over' : '';
  drawSection(t);
  drawHints(s.copilot, cur, now);
}

/** The section on stage and its time left (or over), once the session clock runs. */
function drawSection(t) {
  const box = livePane.querySelector('[data-r-sec]');
  box.hidden = !(t && t.section);
  if (box.hidden) return;
  const left = t.section.minutes - t.inSection;
  livePane.querySelector('[data-r-secname]').textContent = t.section.name;
  const el = livePane.querySelector('[data-r-secleft]');
  el.textContent = left >= 0 ? `${clock(left * 60)} left of ${t.section.minutes} min` : `over by ${clock(-left * 60)}`;
  el.classList.toggle('over', left < 0);
}

/** While Copilot is on: its fresh hints for the item on stage, the same ones the presenter shows; folded,
 *  only how many there are. */
function drawHints(c, cur, now) {
  const box = livePane.querySelector('[data-r-hints]');
  box.hidden = !(c && c.on);
  if (box.hidden) return;
  const hints = liveHints(c, cur ? cur.id : null, now);
  livePane.querySelector('[data-r-hints-fold]').setAttribute('aria-expanded', String(!hintsFolded));
  box.classList.toggle('folded', hintsFolded);
  box.classList.toggle('has-hints', hints.length > 0);
  livePane.querySelector('[data-r-hints-meta]').textContent = hints.length
    ? `${hints.length} hint${hints.length === 1 ? '' : 's'}` : 'listening';
  const list = livePane.querySelector('[data-r-hint-list]');
  list.hidden = hintsFolded;
  const html = hints.map((h) => `<li class="r-hint"><span class="r-hint-type">${h.test ? 'Test · ' : ''}${esc(HINT_LABEL[h.type] || h.type)}</span>` +
    `<span class="r-hint-text">${esc(h.text)}</span></li>`).join('');
  if (list.dataset.html !== html) { list.dataset.html = html; list.innerHTML = html; }
}

// ---- Chat ------------------------------------------------------------------------

async function loadChat() {
  try {
    const r = await api('/api/chat/messages');
    chat = r.messages;
  } catch (e) { chat = []; }
  drawChat();
}

function drawChat() {
  const hidden = new Set((live && live.state && live.state.hidden) || []);
  const reader = live && live.state && live.state.reader;
  const name = sourceName(reader);
  const status = reader ? (name !== 'Zoom' &&reader.state === 'window_not_found' ? 'open the chat on the PC' : READER_TEXT[reader.state] || reader.state) : '';
  chatPane.innerHTML = `<div class="card home-head"><span class="home-title">${icon('message-square')}<span class="home-title-text">${name} chat</span></span>` +
    `<span class="status">${esc(status)}</span></div>`;
  const shown = chat.filter((m) => !m.own).slice(-80).reverse();
  const card = document.createElement('div');
  card.className = 'card list-card';
  if (!shown.length) {
    card.appendChild(emptyStateEl('message-square', 'No messages yet.'));
  } else {
    card.innerHTML = '<p class="small muted r-chat-hint">Tap a message to hide it from the activity; tap again to count it back.</p>' +
      // untracked-control-exempt: the phone remote never loads the usage log (docs/setup/privacy.md)
      shown.map((m) => `<button type="button" class="r-msg${hidden.has(m.id) ? ' hidden-msg' : ''}" data-id="${m.id}">` +
        `<span class="r-msg-head"><b>${esc(m.sender)}</b><span class="muted small">${esc(m.time)}</span></span>` +
        `<span class="r-msg-text">${esc(m.text)}</span></button>`).join('');
    card.addEventListener('click', (e) => {
      const b = e.target.closest('[data-id]');
      if (!b || !live) return;
      live.send(b.classList.contains('hidden-msg') ? 'unhide_message' : 'hide_message', b.dataset.id);
    });
  }
  chatPane.appendChild(card);
}

// ---- Groups ----------------------------------------------------------------------

async function loadGroups() {
  groupsPane.innerHTML = `<div class="card home-head"><span class="home-title">${icon('shuffle')}<span class="home-title-text">Breakout rooms</span></span></div>`;
  const card = document.createElement('div');
  card.className = 'card';
  groupsPane.appendChild(card);
  if (!plan || !plan.active) { card.appendChild(emptyStateEl('shuffle', 'Rooms show here while a session is live.')); return; }
  let data;
  try {
    data = await api(`/api/sessions/${plan.session.id}/groups`);
  } catch (e) { card.appendChild(emptyStateEl('triangle-alert', e.message)); return; }
  if (!data.rounds) { card.appendChild(emptyStateEl('shuffle', 'Not shuffled yet — shuffle in the Groups tab on the PC.')); return; }
  const tabs = document.createElement('div');
  tabs.className = 'segmented';
  tabs.setAttribute('role', 'group');
  tabs.setAttribute('aria-label', 'Round');
  tabs.innerHTML = ['pairs', 'g4a', 'g4b'].map((k) =>
    // untracked-control-exempt: the phone remote never loads the usage log (docs/setup/privacy.md)
    `<button type="button" class="segmented-item" aria-pressed="${k === groupsRound}" data-round="${k}">${esc(data.labels[k])}</button>`).join('');
  tabs.addEventListener('click', (e) => {
    const b = e.target.closest('[data-round]');
    if (b) { groupsRound = b.dataset.round; loadGroups(); }
  });
  card.appendChild(tabs);
  card.insertAdjacentHTML('beforeend', `<ol class="r-rooms">${data.rounds[groupsRound].map((g, i) =>
    `<li><b>Room ${i + 1}</b><span>${g.map(esc).join(', ')}</span></li>`).join('')}</ol>`);
}

start();
