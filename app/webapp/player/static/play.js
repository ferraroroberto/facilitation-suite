// The quiz player page. The server owns the game; this page renders the phone's own
// view (QuizService.player_view) and sends taps. Reliability rules:
// - identity (player_id + secret) lives in localStorage: a reload, a locked phone or a
//   network switch resumes the same player;
// - an answer is retried with backoff until the server acks it, and "Locked in" shows only
//   on that ack ("accepted" / "duplicate"); "too_late" says so;
// - live updates come over a WebSocket; while it is down, or after it dropped twice within
//   30 s, the page polls every second (and keeps trying the socket). `?transport=poll`
//   forces polling (a dev toggle).

import { ConnState, connState } from '/play/static/conn-state.js';
import { headingKind } from '/play/static/heading.js';
import { startPoll, singleFlight } from '/play/static/fleet/poll.js';
import { esc, sleep } from '/play/static/shared.js';

const STORE = 'facilitation-suite.play';
const THEME = 'facilitation-suite.play.theme';
const POLL_MS = 1000;
const FLAKY_WINDOW_MS = 30000;
// Retry schedules: each waits min(MAX, BASE * 2^attempt) ms. None of these was measured; they are
// stated guesses, kept short because a phone on a flaky mobile link is waiting on them.
const JOIN_BASE_MS = 500; // a first retry soon enough to ride out a dropped packet
const JOIN_MAX_MS = 4000; // the join button is spinning: cap the wait (the five waits sum to 11.5 s)
const JOIN_MAX_RETRIES = 5; // then say "unreachable" instead of spinning forever on a dead link
const RESUME_BASE_MS = 500; // as JOIN_BASE_MS
const RESUME_MAX_MS = 5000; // never gives up (the identity is kept), so it backs off a little more than join
const ANSWER_BASE_MS = 300; // a tap should land fast: the question is on a clock
const ANSWER_MAX_MS = 3000; // short, so a retry after a long outage can still land inside the answer window
const WS_RETRY_BASE_MS = 1000; // polling covers the gap, so the socket need not hurry
const WS_RETRY_MAX_MS = 15000; // many phones reconnect after a server restart: spread them out
const WS_OPEN_TIMEOUT_MS = 5000; // a socket not open by now is stuck behind a proxy or a dead link
// Every word the phone says, in the game's language: the view's `lang` once joined, the
// live session's (/play/api/ping) before. play.html's own words carry data-t="<key>" (and
// data-t-placeholder / data-t-label). tests/quiz/test_quiz_language.py checks both languages have
// every key used here and there. The texts the facilitator wrote (questions, answers) are as typed.
const TEXT = {
  en: {
    head_quiz: 'Quiz',
    head_poll: 'Poll',
    head_form: 'Feedback',
    head_room: 'Room',
    head_idle: 'Join',
    loading: 'Loading…',
    theme: 'Switch light or dark',
    conn_offline: 'Offline',
    conn_reconnecting: 'Reconnecting…',
    conn_connected: 'Connected',
    conn_live: 'Live',
    conn_online: 'Online',
    conn_checking: 'Connecting…',
    pin_label: 'Game PIN',
    nickname_label: 'Nickname',
    nickname_placeholder: 'Your name',
    join: 'Join',
    joining: 'Joining…',
    pin_digits: 'The game PIN has 6 digits.',
    pick_nickname: 'Pick a nickname.',
    wrong_pin: 'No game has that PIN — check the number on the screen.',
    no_game: "That game isn't open right now — wait for the host.",
    closed: 'That game has ended.',
    unreachable: "Can't reach the quiz — check your connection and try again.",
    too_many: 'Too many tries — wait a moment and try again.',
    failed: 'That did not work — try again.',
    no_quiz: 'No quiz is running right now — keep this page open.',
    gone: 'You are no longer in this game — join again.',
    in_lobby: "You're in! Watch the screen — the quiz starts soon.",
    watch: 'Watch the screen.',
    question: (i, n) => `Question ${i} of ${n}`,
    question_plain: 'Question',
    shape: { 1: 'triangle', 2: 'diamond', 3: 'circle', 4: 'square' },
    tile: (n, shapeName, text) => `Answer ${n} (${shapeName})${text ? `: ${text}` : ''}`,
    seconds: (s) => `${s} s`,
    times_up: "Time's up",
    locked: 'Locked in',
    watch_answer: 'Watch the screen for the answer.',
    too_late: 'Too late',
    too_late_detail: 'Time was up before your answer arrived.',
    not_sent: 'Not sent',
    refused: 'That answer was refused.',
    sending: 'Sending…',
    retrying: 'Sending… (retrying)',
    keep_open: 'Keep this page open.',
    correct: 'Correct',
    not_this_time: 'Not this time',
    no_answer: 'No answer',
    right_one: 'The answer',
    right_many: 'The answers',
    gained: (n) => `+${n} points`,
    points: (n) => `${n} points`,
    streak: (n) => `streak ${n}`,
    score: 'Score',
    final_score: 'Final score',
    leaderboard: 'Leaderboard',
    game_over: 'Game over',
    wait_podium: 'Wait for the podium…',
    removed: 'Removed',
    removed_detail: 'The host removed you from this game.',
    name_optional: 'Your name (optional)',
    room_wait: "You're in! Watch the screen.",
    form_ready: 'A feedback form is open. Your answers go only to the host.',
    open_form: 'Open the form',
    your_answer: 'Your answer',
    send: 'Send',
    sent: 'Sent',
    answer_is: (a) => `Your answer: ${a}`,
    can_change: 'You can change it until the poll closes.',
    poll_closed: 'The poll is closed.',
    poll_not_open: 'This poll is not open — watch the screen.',
    your_number: 'Your number',
    stars: (n) => `${n} star${n === 1 ? '' : 's'}`,
    score_label: 'Your score line',
    score_sent: (step) => `Step ${step} is on the board. Send that step again to correct it.`,
    score_error: (reason, lane) => ({
      empty: 'Paste your score line.',
      too_long: 'That is more than the score line: paste only the two lines that start with STEP.',
      no_step: 'The line must start with STEP and its number, as the judge prints it.',
      bad_step: 'The step must be a number from 1 to 7.',
      no_lane_a: 'Lane A is missing after the step.',
      no_lane_b: 'Lane B is missing: paste both lines.',
      bad_tests: `Lane ${lane}: the tests must read passed/total, like 9/22.`,
      passed_over_total: `Lane ${lane}: more tests passed than there are.`,
      bad_page: `Lane ${lane}: the page part must read page ✓, page 3✗ or page unknown.`,
      bad_loc: `Lane ${lane}: the lines part must read like 540 loc.`,
      bad_statuses: `Lane ${lane}: the statuses part must read like 1 status or 6 statuses.`,
      missing_part: `Lane ${lane}: a part is missing (tests · page · loc · statuses).`,
      extra_text: `Lane ${lane}: there is text after the statuses: paste only the score line.`,
    })[reason],
  },
  es: {
    head_quiz: 'Quiz',
    head_poll: 'Encuesta',
    head_form: 'Opinión',
    head_room: 'Sala',
    head_idle: 'Entrar',
    loading: 'Cargando…',
    theme: 'Cambiar a modo claro u oscuro',
    conn_offline: 'Sin conexión',
    conn_reconnecting: 'Reconectando…',
    conn_connected: 'Conectado',
    conn_live: 'En directo',
    conn_online: 'En línea',
    conn_checking: 'Conectando…',
    pin_label: 'PIN del juego',
    nickname_label: 'Apodo',
    nickname_placeholder: 'Tu nombre',
    join: 'Entrar',
    joining: 'Entrando…',
    pin_digits: 'El PIN del juego tiene 6 cifras.',
    pick_nickname: 'Elige un apodo.',
    wrong_pin: 'Ningún juego tiene ese PIN: revisa el número de la pantalla.',
    no_game: 'Ese juego aún no está abierto: espera a que empiece.',
    closed: 'Ese juego ya ha terminado.',
    unreachable: 'No hay conexión con el quiz: revisa tu conexión y vuelve a intentarlo.',
    too_many: 'Demasiados intentos: espera un momento y vuelve a intentarlo.',
    failed: 'No ha funcionado: vuelve a intentarlo.',
    no_quiz: 'Ahora mismo no hay ningún quiz en marcha: deja esta página abierta.',
    gone: 'Ya no estás en este juego: vuelve a entrar.',
    in_lobby: '¡Ya estás dentro! Mira la pantalla: el quiz empieza enseguida.',
    watch: 'Mira la pantalla.',
    question: (i, n) => `Pregunta ${i} de ${n}`,
    question_plain: 'Pregunta',
    shape: { 1: 'triángulo', 2: 'rombo', 3: 'círculo', 4: 'cuadrado' },
    tile: (n, shapeName, text) => `Respuesta ${n} (${shapeName})${text ? `: ${text}` : ''}`,
    seconds: (s) => `${s} s`,
    times_up: '¡Se acabó el tiempo!',
    locked: '¡Respuesta registrada!',
    watch_answer: 'Mira la pantalla para ver la respuesta.',
    too_late: 'Demasiado tarde',
    too_late_detail: 'Se acabó el tiempo antes de que llegara tu respuesta.',
    not_sent: 'No enviada',
    refused: 'No se ha aceptado esa respuesta.',
    sending: 'Enviando…',
    retrying: 'Enviando… (reintentando)',
    keep_open: 'Deja esta página abierta.',
    correct: '¡Correcto!',
    not_this_time: 'Esta vez no',
    no_answer: 'Sin respuesta',
    right_one: 'La respuesta correcta',
    right_many: 'Las respuestas correctas',
    gained: (n) => `+${n} puntos`,
    points: (n) => `${n} puntos`,
    streak: (n) => `racha de ${n}`,
    score: 'Puntuación',
    final_score: 'Puntuación final',
    leaderboard: 'Clasificación',
    game_over: 'Fin del juego',
    wait_podium: 'Espera al podio…',
    removed: 'Fuera del juego',
    removed_detail: 'Te han sacado de este juego.',
    name_optional: 'Tu nombre (opcional)',
    room_wait: '¡Ya estás dentro! Mira la pantalla.',
    form_ready: 'Hay un formulario de opinión abierto. Tus respuestas solo las ve quien presenta.',
    open_form: 'Abrir el formulario',
    your_answer: 'Tu respuesta',
    send: 'Enviar',
    sent: 'Enviada',
    answer_is: (a) => `Tu respuesta: ${a}`,
    can_change: 'Puedes cambiarla hasta que se cierre la votación.',
    poll_closed: 'La votación está cerrada.',
    poll_not_open: 'Esta votación no está abierta: mira la pantalla.',
    your_number: 'Tu número',
    stars: (n) => `${n} estrella${n === 1 ? '' : 's'}`,
    score_label: 'Tu línea de resultados',
    score_sent: (step) => `El paso ${step} ya está en el marcador. Vuelve a enviarlo para corregirlo.`,
    score_error: (reason, lane) => ({
      empty: 'Pega tu línea de resultados.',
      too_long: 'Eso es más que la línea de resultados: pega solo las dos líneas que empiezan por STEP.',
      no_step: 'La línea debe empezar por STEP y su número, tal como la imprime el juez.',
      bad_step: 'El paso tiene que ser un número del 1 al 7.',
      no_lane_a: 'Falta el carril A después del paso.',
      no_lane_b: 'Falta el carril B: pega las dos líneas.',
      bad_tests: `Carril ${lane}: los tests deben ir como superados/total, por ejemplo 9/22.`,
      passed_over_total: `Carril ${lane}: hay más tests superados que tests.`,
      bad_page: `Carril ${lane}: la parte de la página debe ser page ✓, page 3✗ o page unknown.`,
      bad_loc: `Carril ${lane}: la parte de las líneas debe ir como 540 loc.`,
      bad_statuses: `Carril ${lane}: la parte de los estados debe ir como 1 status o 6 statuses.`,
      missing_part: `Carril ${lane}: falta una parte (tests · page · loc · statuses).`,
      extra_text: `Carril ${lane}: sobra texto después de los estados: pega solo la línea de resultados.`,
    })[reason],
  },
};
let lang = 'en';
let T = TEXT.en;
// Kahoot allows 120-character questions and 75-character answers: the longer the text, the
// smaller the step, so a 320 px phone shows every word (the tiles grow; nothing is clipped).
const answerSize = (answers) => { const n = Math.max(0, ...answers.map((a) => a.length)); return n > 45 ? 's' : n > 20 ? 'm' : 'l'; };
const questionSize = (q) => (q.length > 80 ? 's' : q.length > 40 ? 'm' : 'l');

const $ = (sel) => document.querySelector(sel);
const main = $('.play');
const params = new URLSearchParams(location.search);
const urlPin = (params.get('pin') || '').replace(/\D/g, '');
const forcePoll = params.get('transport') === 'poll';

let me = load(); // {player_id, secret, pin, name, game_id, key}
let msg = null; // the last view message
let offset = 0; // server clock − Date.now()
let pending = null; // {item_id, choice, state: 'sending' | ack state, message?}
let pollPending = null; // a poll answer on its way: {item_id, value, state: 'sending' | 'error', retrying?}
let picks = { item_id: null, keys: [] }; // a multiple-choice poll's choices picked but not sent yet
let heading = 'idle'; // which activity the header names: quiz | poll | form | room | idle (nothing to answer yet)
let nameRequired = true; // a quiz is on stage (/play/api/ping): its players need a nickname
const newKey = () => (crypto.randomUUID ? crypto.randomUUID() : String(Math.random()).slice(2));
const shownAt = {}; // item_id → performance.now() when its tiles appeared on this phone
let tick = null;

// ------------------------------------------------------------------ storage

function load() {
  try { return JSON.parse(localStorage.getItem(STORE) || 'null'); } catch { return null; }
}
function save(v) {
  me = v;
  try { v ? localStorage.setItem(STORE, JSON.stringify(v)) : localStorage.removeItem(STORE); } catch { /* private mode: this tab only */ }
}

// -------------------------------------------------------------------- http

async function post(path, body) {
  const r = await fetch(path, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body), cache: 'no-store' });
  let data = null;
  try { data = await r.json(); } catch { /* an empty or HTML body: a proxy error */ }
  return { status: r.status, ok: r.ok, data };
}

function clock(data) {
  if (data && typeof data.now_ms === 'number') offset = data.now_ms - Date.now();
}

// -------------------------------------------------------------- connection

let ws = null;
let wsOpen = false;
let wsRetry = 0;
let wsTimer = null;
let drops = [];
let polling = false; // the websocket is down or flaky, so the state is read over HTTP
let pollHandle = null;
const poll = singleFlight(readState); // the poll and the unlocked-phone catch-up share one read
let online = null;

function setConn() {
  const el = $('#conn');
  const conn = connState({ online, polling, wsOpen, joined: Boolean(me) });
  el.dataset.conn = conn;
  el.textContent = {
    [ConnState.OFFLINE]: me ? T.conn_reconnecting : T.conn_offline, [ConnState.POLLING]: T.conn_connected,
    [ConnState.ONLINE]: me ? T.conn_live : T.conn_online, [ConnState.CHECKING]: T.conn_checking,
  }[conn];
  document.body.dataset.transport = wsOpen && !polling ? 'ws' : polling ? 'poll' : 'none';
}

function flaky() {
  const now = Date.now();
  drops = drops.filter((t) => now - t < FLAKY_WINDOW_MS);
  return drops.length >= 2;
}

function updatePolling() {
  const need = me && (forcePoll || !wsOpen || flaky());
  if (need && !polling) {
    polling = true;
    if (!pollHandle) pollHandle = startPoll(poll, POLL_MS, { activeWhile: () => polling });
    pollHandle.kick();
  } else if (!need && polling) {
    polling = false;
  }
  setConn();
}

async function readState() {
  if (!me) return updatePolling();
  try {
    const r = await fetch(`/play/api/state?player_id=${encodeURIComponent(me.player_id)}&secret=${encodeURIComponent(me.secret)}`, { cache: 'no-store' });
    if (!r.ok) throw new Error(`HTTP ${r.status}`);
    online = true;
    onView(await r.json());
  } catch {
    online = false;
  }
  updatePolling();
}

function hello() {
  if (ws && wsOpen && me) ws.send(JSON.stringify({ op: 'hello', player_id: me.player_id, secret: me.secret }));
}

function connectWs() {
  clearTimeout(wsTimer);
  if (forcePoll || !me || ws) return;
  const sock = new WebSocket(`${location.protocol === 'https:' ? 'wss:' : 'ws:'}//${location.host}/play/ws`);
  ws = sock;
  let opened = false;
  const giveUp = setTimeout(() => { if (!opened) sock.close(); }, WS_OPEN_TIMEOUT_MS);
  sock.onopen = () => {
    opened = true;
    clearTimeout(giveUp);
    wsOpen = true;
    online = true;
    wsRetry = 0;
    hello();
    updatePolling();
  };
  sock.onmessage = (ev) => {
    let m = null;
    try { m = JSON.parse(ev.data); } catch { return; }
    if (m.type === 'view') onView(m);
  };
  sock.onclose = () => {
    clearTimeout(giveUp);
    if (ws !== sock) return;
    ws = null;
    wsOpen = false;
    drops.push(Date.now());
    updatePolling();
    wsTimer = setTimeout(connectWs, Math.min(WS_RETRY_MAX_MS, WS_RETRY_BASE_MS * 2 ** wsRetry++));
  };
}

function startTransport() {
  updatePolling();
  if (ws && wsOpen) hello();
  else connectWs();
}

document.addEventListener('visibilitychange', () => {
  if (document.visibilityState !== 'visible' || !me) return;
  poll(); // an unlocked phone catches up at once
  if (!ws) connectWs();
});

// ------------------------------------------------------------------ join

// The join form. A room member asked into a quiz on stage (`forQuiz`) sees it again with the
// nickname now required; a phone on the form already (a poll tick) keeps its focus and typing.
function showJoin(error, forQuiz = false) {
  setHeading(forQuiz ? 'quiz' : 'idle');
  if (forQuiz) nameRequired = true;
  $('#nickname').placeholder = nameRequired ? T.nickname_placeholder : T.name_optional;
  const box = $('#joinError');
  box.hidden = !error;
  box.textContent = error || '';
  if (main.dataset.screen === 'join' && !error) return;
  main.dataset.screen = 'join';
  const pin = $('#pin');
  if (!pin.value && (urlPin || (me && me.pin))) pin.value = urlPin || me.pin;
  (pin.value ? $('#nickname') : pin).focus({ preventScroll: true });
}

async function join(ev) {
  ev.preventDefault();
  const pin = $('#pin').value.replace(/\D/g, '');
  const nickname = $('#nickname').value.trim();
  if (pin.length !== 6) return showJoin(T.pin_digits);
  if (!nickname && nameRequired) return showJoin(T.pick_nickname);
  const btn = $('#joinBtn');
  btn.disabled = true;
  btn.textContent = T.joining;
  // The same key on every retry; a room member keeps its own, so joining a quiz later stays the same phone.
  const key = (me && me.key) || newKey();
  try {
    for (let attempt = 0; ; attempt++) {
      let r = null;
      try { r = await post('/play/api/join', { pin, nickname, key }); } catch { r = null; }
      if (r === null || r.status >= 500) {
        if (attempt >= JOIN_MAX_RETRIES) return showJoin(T.unreachable);
        await sleep(Math.min(JOIN_MAX_MS, JOIN_BASE_MS * 2 ** attempt));
        continue;
      }
      clock(r.data);
      if (r.status === 429) return showJoin(T.too_many);
      if (!r.ok) {
        if (r.data?.error?.code === 'bad_nickname') { nameRequired = true; return showJoin(T.pick_nickname); }
        return showJoin(T.failed);
      }
      const d = r.data;
      if (d.state !== 'joined') return showJoin({ wrong_pin: T.wrong_pin, no_game: T.no_game, closed: T.closed }[d.state] || T.failed);
      save({ player_id: d.player_id, secret: d.secret, pin, name: d.name, game_id: d.game_id, key });
      main.dataset.screen = 'wait'; // off the form, so a later quiz invitation shows it fresh
      if (d.view) onView(d.view);
      startTransport();
      return;
    }
  } finally {
    btn.disabled = false;
    btn.textContent = T.join;
  }
}

async function resume() {
  for (let attempt = 0; ; attempt++) {
    let r = null;
    try { r = await post('/play/api/resume', { player_id: me.player_id, secret: me.secret }); } catch { r = null; }
    if (r && r.ok) {
      clock(r.data);
      const d = r.data;
      if (d.state === 'resumed') {
        if (d.view) onView(d.view);
        return startTransport();
      }
      if (d.state === 'kicked') return render('kicked');
      if (d.state === 'no_game') { showWait(T.no_quiz); return startTransport(); }
      save(null); // unknown: this game is gone (or it was another game) — join again
      return showJoin();
    }
    online = false;
    setConn();
    await sleep(Math.min(RESUME_MAX_MS, RESUME_BASE_MS * 2 ** attempt)); // offline or the server is restarting: keep the identity, retry
  }
}

// ------------------------------------------------------------------ views

// The header and the tab title name the activity on stage, in the phone's language.
function setHeading(kind) {
  heading = kind;
  const text = T[`head_${kind}`];
  $('[data-heading]').textContent = text;
  document.title = text;
}

function showWait(text) {
  $('[data-name]').textContent = me ? me.name : '';
  $('[data-wait-text]').textContent = text;
  main.dataset.screen = 'wait';
}

function render(screen) {
  main.dataset.screen = screen;
}

function onView(m) {
  clock(m);
  if (m.state === 'unknown_player') {
    save(null);
    stopTick();
    return showJoin(T.gone);
  }
  if (m.state === 'no_game') { setHeading('idle'); return showWait(T.no_quiz); }
  if (m.view && m.view.lang) setLang(m.view.lang);
  msg = m;
  draw();
}

function shape(n) {
  return `<svg aria-hidden="true"><use href="#s-${n}"/></svg>`;
}

// The answer text of tile n ('' when the server sent none).
function answerText(v, n) {
  const i = Array.isArray(v.answers) ? v.tiles.indexOf(n) : -1;
  return i >= 0 ? v.answers[i] || '' : '';
}

function draw() {
  const v = msg && msg.view;
  if (!v) return;
  setHeading(headingKind(v));
  if (v.kind === 'poll') { stopTick(); return drawPoll(v); }
  if (v.kind === 'room') { stopTick(); return v.quiz_join ? showJoin('', true) : showWait(T.room_wait); }
  if (v.kind === 'form') { stopTick(); return drawFormLink(v); }
  if (v.kicked) { stopTick(); return render('kicked'); }
  const question = v.item_id && Array.isArray(v.tiles);
  if (pending && pending.item_id !== v.item_id && pending.state !== 'sending') pending = null;

  if (v.phase === 'question' && question && v.open) {
    const mine = v.answer || (pending && pending.item_id === v.item_id && pending.state !== 'not_open' ? pending : null);
    if (mine) return drawLocked(v, mine);
    return drawTiles(v);
  }
  stopTick();
  if ((v.phase === 'question' || v.phase === 'reveal') && question) return drawResult(v);
  if (v.phase === 'leaderboard' || v.phase === 'podium') return drawStanding(v);
  showWait(v.phase === 'lobby' ? T.in_lobby : T.watch);
}

function drawTiles(v) {
  const box = $('[data-tiles]');
  const texts = v.tiles.map((n) => answerText(v, n));
  const sig = JSON.stringify([v.item_id, v.tiles, texts, lang]);
  if (box.dataset.sig !== sig) {
    box.dataset.sig = sig;
    box.dataset.size = answerSize(texts);
    box.innerHTML = v.tiles.map((n, i) =>
      `<button type="button" class="tile" data-choice="${n}" aria-label="${esc(T.tile(n, T.shape[n], texts[i]))}">${shape(n)}`
      + `${texts[i] ? `<span class="tile-text">${esc(texts[i])}</span>` : ''}</button>`).join('');
    box.querySelectorAll('.tile').forEach((b) => b.addEventListener('click', () => answer(v.item_id, Number(b.dataset.choice))));
  }
  const qtext = $('[data-qtext]');
  qtext.textContent = v.question || '';
  qtext.dataset.size = questionSize(qtext.textContent);
  qtext.hidden = !v.question;
  box.querySelectorAll('.tile').forEach((b) => { b.disabled = false; });
  $('[data-qindex]').textContent = v.question_index != null ? T.question(v.question_index + 1, v.question_count) : T.question_plain;
  render('question');
  if (!(v.item_id in shownAt)) shownAt[v.item_id] = performance.now();
  startTick(v);
}

function drawLocked(v, mine) {
  const choice = mine.choice;
  const badge = $('[data-locked-shape]');
  badge.dataset.choice = choice;
  badge.innerHTML = shape(choice);
  const st = $('[data-answer-status]');
  const acked = v.answer || mine.state === 'accepted' || mine.state === 'duplicate';
  if (acked) {
    st.dataset.kind = 'ok';
    st.innerHTML = `<svg class="icon" aria-hidden="true"><use href="#i-check"/></svg> ${esc(T.locked)}`;
    $('[data-locked-text]').textContent = T.watch_answer;
  } else if (mine.state === 'too_late') {
    st.dataset.kind = 'bad';
    st.textContent = T.too_late;
    $('[data-locked-text]').textContent = T.too_late_detail;
  } else if (mine.state === 'error') {
    st.dataset.kind = 'bad';
    st.textContent = T.not_sent;
    $('[data-locked-text]').textContent = T.refused; // the server's reason is in English: the phone says its own
  } else {
    st.dataset.kind = 'wait';
    st.textContent = mine.retrying ? T.retrying : T.sending;
    $('[data-locked-text]').textContent = T.keep_open;
  }
  render('locked');
  startTick(v);
}

function drawResult(v) {
  const title = $('[data-result]');
  const detail = $('[data-result-detail]');
  const a = v.answer;
  if (a && a.correct === true) {
    title.dataset.kind = 'ok';
    title.innerHTML = `<svg class="icon" aria-hidden="true"><use href="#i-check"/></svg> ${esc(T.correct)}`;
    detail.textContent = [v.last_points != null ? T.gained(v.last_points) : '', standing(v)].filter(Boolean).join(' · ');
  } else if (a && a.correct === false) {
    title.dataset.kind = 'bad';
    title.textContent = T.not_this_time;
    detail.textContent = standing(v);
  } else if (a) {
    title.dataset.kind = '';
    title.textContent = T.times_up;
    detail.textContent = T.watch_answer;
  } else {
    const late = pending && pending.item_id === v.item_id && pending.state === 'too_late';
    title.dataset.kind = 'bad';
    title.textContent = late ? T.too_late : T.no_answer;
    detail.textContent = standing(v);
  }
  drawRight(v);
  render('result');
}

// The right answer(s) under the result — shape and text, so a phone alone tells the whole story.
function drawRight(v) {
  const box = $('[data-right]');
  const nums = Array.isArray(v.correct) && Array.isArray(v.tiles) ? v.correct.filter((n) => v.tiles.includes(n)) : [];
  box.hidden = nums.length === 0;
  box.innerHTML = nums.length === 0 ? '' : `<p class="play-right-label">${esc(nums.length > 1 ? T.right_many : T.right_one)}</p>`
    + nums.map((n) => `<p class="play-right-item" data-choice="${n}"><span class="play-badge play-badge-sm" data-choice="${n}">${shape(n)}</span>`
      + `<span class="play-right-text">${esc(answerText(v, n) || T.tile(n, T.shape[n], ''))}</span></p>`).join('');
}

function drawStanding(v) {
  const title = $('[data-result]');
  title.dataset.kind = '';
  const final = v.phase === 'podium';
  // A place the stage has not revealed yet never reaches the phone: it waits for the podium.
  title.innerHTML = v.rank ? `${v.rank === 1 ? '<svg class="icon" aria-hidden="true"><use href="#i-crown"/></svg> ' : ''}#${v.rank}`
    : esc(v.rank_pending ? T.wait_podium : final ? T.game_over : T.leaderboard);
  $('[data-result-detail]').textContent = `${final ? T.final_score : T.score}: ${T.points(fmt(v.score || 0))}${v.streak > 1 ? ` · ${T.streak(v.streak)}` : ''}`;
  drawRight({});
  render('result');
}

function standing(v) {
  return v.rank ? `#${v.rank} · ${T.points(fmt(v.score || 0))}` : '';
}

const fmt = (n) => Number(n).toLocaleString(lang);

// ------------------------------------------------------------------ timer

function startTick(v) {
  const left = () => Math.max(0, Math.ceil((v.deadline_ms - (Date.now() + offset)) / 1000));
  const draw1 = () => {
    const s = left();
    $('[data-left]').textContent = s > 0 ? T.seconds(s) : T.times_up;
    $('[data-timer]').toggleAttribute('data-low', s <= 5);
  };
  stopTick();
  if (!v.deadline_ms) return;
  draw1();
  tick = setInterval(draw1, 250);
}

function stopTick() {
  if (tick !== null) clearInterval(tick);
  tick = null;
}

// ------------------------------------------------------------------ answer

// Send an answer until the server settles it: the ack, or a 422 refusal, is what comes back. Offline,
// a proxy error, 429 or a restart (no_game until it is live again) call `onRetry` and send the same
// body again, after the backoff or the server's retry_after_s, whichever is longer.
async function postUntilAcked(path, body, onRetry) {
  for (let attempt = 0; ; attempt++) {
    let r = null;
    try { r = await post(path, body); } catch { r = null; }
    if (r && r.ok && r.data.state !== 'no_game') {
      clock(r.data);
      online = true;
      return r;
    }
    if (r && r.status === 422) return r;
    onRetry();
    const wait = r && r.status === 429 ? (r.data?.error?.detail?.retry_after_s || 1) * 1000 : 0;
    await sleep(Math.max(wait, Math.min(ANSWER_MAX_MS, ANSWER_BASE_MS * 2 ** attempt)));
  }
}

async function answer(itemId, choice) {
  if (!me || (pending && pending.item_id === itemId)) return; // one answer per question
  document.querySelectorAll('.tile').forEach((b) => { b.disabled = true; });
  const elapsed = Math.max(0, Math.round(performance.now() - (shownAt[itemId] ?? performance.now())));
  const mine = { item_id: itemId, choice, state: 'sending' };
  pending = mine;
  draw();
  const body = { player_id: me.player_id, secret: me.secret, item_id: itemId, choice, elapsed_ms: elapsed };
  const redraw = () => { if (pending === mine) draw(); }; // a later question may have taken over
  const r = await postUntilAcked('/play/api/answer', body, () => { mine.retrying = true; redraw(); });
  if (r.status === 422) {
    mine.state = 'error';
    return redraw();
  }
  Object.assign(mine, { choice: r.data.choice || choice, state: r.data.state, retrying: false });
  if (r.data.state === 'kicked') return render('kicked');
  if (r.data.state === 'unknown_player') { save(null); return showJoin(T.gone); }
  if (r.data.state === 'not_open' && pending === mine) { pending = null; return draw(); } // not asked yet: wait
  return redraw();
}

// ------------------------------------------------------------------ polls

// A room poll on stage: its question and one control (a text answer, a button per scale number or
// star, a lettered button per choice, or a number box). The phone's counted answer comes from the
// server; it can be changed until the poll closes.
// An open feedback form on stage: its title and a link to the form page (form.html), the same page its QR opens.
function drawFormLink(v) {
  $('[data-form-title]').textContent = v.title || '';
  $('[data-form-link]').href = v.link || '#';
  render('formlink');
}

function drawPoll(v) {
  if (pollPending && pollPending.item_id !== v.item_id) pollPending = null;
  const p = pollPending;
  const busy = Boolean(p && p.state === 'sending');
  const q = $('[data-poll-question]');
  q.textContent = v.question || '';
  q.hidden = !v.question;
  drawTyped($('[data-poll-text]'), $('#pollText'), v.control === 'text' && !v.multiline, v, busy);
  drawLines($('[data-poll-lines]'), $('#pollLines'), v, busy);
  $('#pollText').maxLength = v.max_length || 80;
  drawTyped($('[data-poll-number]'), $('#pollNumber'), v.control === 'number', v, busy);
  $('[data-poll-unit]').textContent = v.unit || '';
  const scale = $('[data-poll-scale]');
  scale.hidden = !['scale', 'stars'].includes(v.control) || !v.open;
  if (!scale.hidden) drawScale(scale, v, p ? p.value : v.answer, busy);
  const choices = $('[data-poll-choices]');
  choices.hidden = v.control !== 'choice' || !v.open;
  if (!choices.hidden) drawChoices(choices, v, p ? p.value : v.answer, busy);
  const send = $('[data-poll-choice-send]');
  send.hidden = choices.hidden || !v.multiple;
  send.disabled = busy || !(picks.item_id === v.item_id && picks.keys.length);
  const st = $('[data-poll-status]');
  const note = $('[data-poll-note]');
  if (busy) {
    st.dataset.kind = 'wait';
    st.textContent = p.retrying ? T.retrying : T.sending;
    note.textContent = T.keep_open;
  } else if (p && p.state === 'error') {
    st.dataset.kind = 'bad';
    st.textContent = T.not_sent;
    note.textContent = (p.reason && T.score_error(p.reason.reason, p.reason.lane)) || T.refused;
  } else if (v.answer) {
    st.dataset.kind = 'ok';
    st.innerHTML = `<svg class="icon" aria-hidden="true"><use href="#i-check"/></svg> ${esc(T.sent)}`;
    const step = v.multiline && /^STEP\s*(\d+)/i.exec(v.answer);
    note.textContent = step ? `${T.score_sent(step[1])}${v.open ? '' : ` ${T.poll_closed}`}`
      : `${T.answer_is(answerShown(v))} · ${v.open ? T.can_change : T.poll_closed}`;
  } else {
    st.dataset.kind = '';
    st.textContent = '';
    note.textContent = v.open ? '' : T.poll_not_open;
  }
  render('poll');
}

// A text or number box with its Send: shown while its poll is open, starting from what this phone sent.
function drawTyped(form, input, shown, v, busy) {
  form.hidden = !shown || !v.open;
  if (!shown) return;
  if (input.dataset.item !== v.item_id) { // a new poll: start from what this phone already sent
    input.dataset.item = v.item_id;
    input.value = v.answer || '';
  }
  input.disabled = busy;
  form.querySelector('button').disabled = busy;
}

// The multi-line box of a score line: it keeps what was typed (a refused line is fixed in place) and
// starts empty for the next one, so a later step is pasted over nothing.
function drawLines(form, input, v, busy) {
  form.hidden = !v.multiline || !v.open;
  if (!v.multiline) return;
  if (input.dataset.item !== v.item_id) {
    input.dataset.item = v.item_id;
    input.value = '';
  }
  input.maxLength = v.max_length;
  input.disabled = busy;
  form.querySelector('button').disabled = busy;
}

// The phone's answer as people read it: a choice's letters with their words, stars as a count.
function answerShown(v) {
  if (v.control === 'stars') return T.stars(Number(v.answer));
  if (v.control === 'number' && v.unit) return `${v.answer} ${v.unit}`;
  if (v.control !== 'choice') return v.answer;
  const label = Object.fromEntries((v.choices || []).map((c) => [c.key, c.label]));
  return String(v.answer).split(',').map((k) => (label[k] ? `${k} · ${label[k]}` : k)).join(', ');
}

function drawScale(box, v, chosen, busy) {
  const nums = [];
  for (let n = v.min; n <= v.max; n++) nums.push(n);
  const stars = v.control === 'stars';
  const sig = JSON.stringify([v.item_id, v.control, nums, v.labels]);
  if (box.dataset.sig !== sig) {
    box.dataset.sig = sig;
    box.toggleAttribute('data-stars', stars);
    box.innerHTML = nums.map((n, i) => `<button type="button" class="play-scale-btn" data-value="${n}" aria-pressed="false"`
      + `${stars ? ` aria-label="${esc(T.stars(n))}"><svg class="icon" aria-hidden="true"><use href="#i-star"/></svg>` : `>${n}`}`
      + `${v.labels && v.labels[i] ? `<small>${esc(v.labels[i])}</small>` : ''}</button>`).join('');
    box.querySelectorAll('.play-scale-btn').forEach((b) => b.addEventListener('click', () => sendPoll(v.item_id, b.dataset.value)));
  }
  box.querySelectorAll('.play-scale-btn').forEach((b) => {
    b.setAttribute('aria-pressed', String(b.dataset.value === String(chosen ?? '')));
    b.toggleAttribute('data-on', stars && chosen != null && Number(b.dataset.value) <= Number(chosen));
    b.disabled = busy;
  });
}

// One lettered button per choice: a tap sends it, or with several allowed toggles it until Send.
function drawChoices(box, v, chosen, busy) {
  const sig = JSON.stringify([v.item_id, v.choices, v.multiple]);
  if (box.dataset.sig !== sig) {
    box.dataset.sig = sig;
    box.innerHTML = (v.choices || []).map((c) => `<button type="button" class="play-choice-btn" data-key="${esc(c.key)}" aria-pressed="false">`
      + `<b>${esc(c.key)}</b><span>${esc(c.label)}</span></button>`).join('');
    box.querySelectorAll('.play-choice-btn').forEach((b) => b.addEventListener('click', () => pickChoice(b.dataset.key)));
  }
  if (picks.item_id !== v.item_id) picks = { item_id: v.item_id, keys: chosen ? String(chosen).split(',') : [] };
  const on = v.multiple ? picks.keys : String(chosen ?? '').split(',');
  box.querySelectorAll('.play-choice-btn').forEach((b) => {
    b.setAttribute('aria-pressed', String(on.includes(b.dataset.key)));
    b.disabled = busy;
  });
}

function pickChoice(key) {
  const v = msg && msg.view;
  if (!v || v.kind !== 'poll' || v.control !== 'choice') return;
  if (!v.multiple) return sendPoll(v.item_id, key);
  picks.keys = picks.keys.includes(key) ? picks.keys.filter((k) => k !== key) : [...picks.keys, key].sort();
  draw();
}

// Send a poll answer until the server acks it: one key for every retry, so it is never counted twice.
async function sendPoll(itemId, value) {
  if (!me || (pollPending && pollPending.state === 'sending')) return;
  const mine = { item_id: itemId, value, state: 'sending' };
  pollPending = mine;
  draw();
  const body = { player_id: me.player_id, secret: me.secret, item_id: itemId, value, key: newKey() };
  const r = await postUntilAcked('/play/api/poll', body, () => { mine.retrying = true; draw(); });
  if (r.status === 422) {
    mine.state = 'error';
    mine.reason = r.data?.error?.detail; // a score line's reason: the phone says it in its own language
    return draw();
  }
  if (pollPending === mine) pollPending = null;
  if (r.data.state === 'accepted') $('#pollLines').value = '';
  const st = r.data.state;
  if (st === 'unknown_player' || st === 'closed') { save(null); return showJoin(T.gone); }
  const v = msg && msg.view;
  if (v && v.kind === 'poll' && v.item_id === itemId) {
    v.answer = r.data.answer ?? v.answer;
    if (st === 'not_open') v.open = false;
  }
  return draw();
}

['[data-poll-text]', '[data-poll-number]', '[data-poll-lines]'].forEach((sel) => $(sel).addEventListener('submit', (ev) => {
  ev.preventDefault();
  const v = msg && msg.view;
  const text = ev.target.querySelector('input, textarea').value.trim();
  if (v && v.kind === 'poll' && text) sendPoll(v.item_id, text);
}));
$('[data-poll-choice-send]').addEventListener('click', () => {
  const v = msg && msg.view;
  if (v && v.kind === 'poll' && picks.item_id === v.item_id && picks.keys.length) sendPoll(v.item_id, picks.keys.join(','));
});

// ------------------------------------------------------------------ theme

$('[data-theme-toggle]').addEventListener('click', () => {
  const next = document.documentElement.dataset.theme === 'dark' ? 'light' : 'dark';
  document.documentElement.dataset.theme = next;
  try { localStorage.setItem(THEME, next); } catch { /* this tab only */ }
});

// ------------------------------------------------------------------ language

// Say everything in `l` (en | es; English when unknown): the page's own words now, the drawn
// screens on their next draw (onView sets the language before it draws).
function setLang(l) {
  const next = TEXT[l] ? l : 'en';
  if (next === lang) return;
  lang = next;
  T = TEXT[lang];
  document.documentElement.lang = lang;
  setHeading(heading);
  document.querySelectorAll('[data-t]').forEach((el) => { el.textContent = T[el.dataset.t]; });
  document.querySelectorAll('[data-t-placeholder]').forEach((el) => { el.placeholder = T[el.dataset.tPlaceholder]; });
  document.querySelectorAll('[data-t-label]').forEach((el) => { el.setAttribute('aria-label', T[el.dataset.tLabel]); });
  setConn();
}

// ------------------------------------------------------------------ start

$('#joinForm').addEventListener('submit', join);
$('#pin').addEventListener('input', (e) => { e.target.value = e.target.value.replace(/[^\d ]/g, ''); });

const pinged = fetch('/play/api/ping', { cache: 'no-store' })
  .then(async (r) => {
    online = r.ok;
    const d = r.ok ? await r.json().catch(() => null) : null;
    if (d && d.lang) setLang(d.lang); // before joining: the language of the game on stage
    if (d && d.name_required === false) nameRequired = false; // no quiz on stage: joining the room needs no name
  })
  .catch(() => { online = false; })
  .finally(setConn);

// The first screen waits for the ping (a moment at most), so it opens in the game's language.
Promise.race([pinged, sleep(1500)]).then(() => {
  if (me && (!urlPin || urlPin === me.pin)) resume();
  else {
    if (me) save(null); // a new game's PIN: the old identity belongs to another game
    showJoin();
  }
});
