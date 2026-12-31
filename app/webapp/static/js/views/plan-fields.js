// Plan tab: the item editor's fields — the generic rows and controls (field,
// segmentedChoice, input, selectField) and each item's font, other-text roles, timer,
// music and notes. plan.js keeps the list, selection, editor shell and preview,
// and binds the per-item fields to its state and redraws through planFields().

import { icon } from '/static/_vendored/shell/icons/icons.js';
import { api, esc, toast, switchRow } from '/static/js/ui.js';
import { fieldRow, rowGroup } from '/static/js/row-fields.js';
import { ROLES, TEXT_FONTS, sessionRole, fontName } from '/static/js/lettering.js';
import { STAGE_FONTS, BG_PRESETS, THEME_BG, normalizeFamily, resolveFont, fontValueText, sourceLabel, itemCanHold, followPresentation, holdGlobal, ownLettering } from '/static/js/font-source.js';

// An item's own title font; its first choice, 'theme', follows the presentation (fontField names it).
const FONTS = STAGE_FONTS.slice(1);
const TIMER_START = { manual: 'When I start it', on_enter: 'When the item opens', with_capture: 'With the capture' };
const TIMER_END = { keep: 'Keep showing 00:00', hide: 'Remove the timer', stop_capture: 'Stop the capture', advance: 'Go to the next item', chime: 'Play a chime' };
const MUSIC_START = { with_timer: 'With the timer', on_enter: 'When the item opens', manual: 'Only from the presenter' };
const SPOTIFY_LINK = /^(spotify:(playlist|album|artist|track|show|episode):[A-Za-z0-9]+|https?:\/\/open\.spotify\.com\/(intl-[A-Za-z-]+\/)?(playlist|album|artist|track|show|episode)\/[A-Za-z0-9]+)/;
const MUSIC_LEAVE = { fade_out: 'Fade out and stop', keep_playing: 'Keep playing' };
const MUSIC_TIMER_END = { fade_out: 'Fade out and stop', keep_playing: 'Keep playing until I stop it' };

/** A timer's length as the Plan tab shows and edits it: "m:ss" ("5:00"), read back by parseTimer. */
export function fmtTimer(sec) {
  const s = Math.max(0, Math.round(sec));
  return `${Math.floor(s / 60)}:${String(s % 60).padStart(2, '0')}`;
}

function parseTimer(text) {
  const t = String(text).trim();
  const m = t.match(/^(\d+)(?::(\d{1,2}))?$/);
  if (!m) return null;
  return m[2] === undefined ? parseInt(m[1], 10) * 60 : parseInt(m[1], 10) * 60 + parseInt(m[2], 10);
}

// Settings → defaults: the fades a newly switched-on music item starts with, and the global
// stage lettering each font row says it follows or differs from (null until loaded).
let musicDefaults = { fade_in_s: 2, fade_out_s: 2 };
let defaults = null;

/** Fetch the Settings defaults; the list and the editor redraw when the lettering changed. */
function loadDefaults({ st, renderList, renderEditor }) {
  api('/api/settings/defaults').then((d) => {
    musicDefaults = d.music;
    const changed = JSON.stringify(d.stage) !== JSON.stringify((defaults || {}).stage);
    defaults = d;
    if (changed && st.session) { renderList(); renderEditor(); }
  }).catch(() => { /* keep the last known */ });
}

// ---------------------------------------------------------------- rows and controls

export function field(label, control, extraClass = '') {
  // a single picker or one-line input is a row of its own, with room under it for the caller's hints
  if (control.matches('select, input')) {
    const wrap = document.createElement('div');
    wrap.className = `ed-row ed-field ${extraClass}`;
    wrap.append(rowGroup(fieldRow(label, control)), Object.assign(document.createElement('div'), { className: 'ed-control' }));
    return wrap;
  }
  const row = document.createElement('div');
  row.className = 'ed-row ' + extraClass;
  const l = document.createElement('div');
  l.className = 'ed-label';
  l.textContent = label;
  const c = document.createElement('div');
  c.className = 'ed-control';
  c.appendChild(control);
  row.append(l, c);
  return row;
}

export function segmentedChoice(options, value, onPick, label, { track }) {
  const group = document.createElement('div');
  group.className = 'segmented ed-tabs';
  group.setAttribute('role', 'group');
  group.setAttribute('aria-label', label);
  options.forEach(([v, text, trailing]) => {
    const b = document.createElement('button');
    b.type = 'button';
    b.className = 'segmented-item';
    b.dataset.track = track;
    b.textContent = text;
    if (trailing) b.insertAdjacentHTML('beforeend', icon(trailing));
    b.setAttribute('aria-pressed', String(v === value));
    b.addEventListener('click', () => onPick(v));
    group.appendChild(b);
  });
  return group;
}

export function input(value, onChange, attrs = {}) {
  const el = document.createElement(attrs.textarea ? 'textarea' : 'input');
  el.className = 'input';
  // a number is text with a keypad: type="number" changes its value on a wheel scroll
  const number = attrs.type === 'number';
  if (!attrs.textarea) el.type = number ? 'text' : attrs.type || 'text';
  if (number) el.inputMode = attrs.step ? 'decimal' : 'numeric';
  el.value = value == null ? '' : value;
  Object.entries(attrs).forEach(([k, v]) => { if (!['textarea', 'type', 'min', 'max', 'step'].includes(k)) el.setAttribute(k, v); });
  el.addEventListener('input', () => {
    if (!number) { onChange(el.value, el); return; }
    const typed = el.value.trim().replace(',', '.');  // a phone keypad may offer a decimal comma
    const ok = typed === '' || Number.isFinite(Number(typed));
    el.setAttribute('aria-invalid', String(!ok));
    if (ok) onChange(typed, el);
  });
  return el;
}

/** A native <select>: `options` as `[value, label]` pairs (an array, or `Object.entries(map)`),
 *  the option matching `value` marked selected (compared as strings, so a numeric choice still
 *  matches); `onChange` gets the matching option's own `value` back, not the raw string, so a
 *  numeric choice keeps its type. */
export function selectField(label, options, value, onChange, { track }) {
  const sel = document.createElement('select');
  sel.className = 'select-native';
  sel.dataset.track = track;
  sel.setAttribute('aria-label', label);
  options.forEach(([v, l]) => {
    const o = document.createElement('option');
    o.value = v;
    o.textContent = l;
    o.selected = String(v) === String(value);
    sel.appendChild(o);
  });
  sel.addEventListener('change', () => {
    const picked = options.find(([v]) => String(v) === sel.value);
    onChange(picked ? picked[0] : sel.value);
  });
  return sel;
}

/** A new item font block. It seeds no size, so a title keeps following the session's until the item sets one. */
export const fontSeed = () => ({ family: 'theme' });

// ---------------------------------------------------------------- per-item fields
//
// Each takes `ctx`, the Plan tab's binding: `st` (the session being edited), `markDirty`
// (an edit happened), the redraws `updatePreview`, `renderList` and `renderEditor`, and
// `slideOf` (an item's imported slide).

function resetButton(text, onClick, { track }) {
  const b = document.createElement('button');
  b.type = 'button';
  b.className = 'button-ghost';
  b.dataset.track = track;
  b.innerHTML = `${icon('rotate-ccw')} ${esc(text)}`;
  b.addEventListener('click', onClick);
  return b;
}

/**
 * An item's own lettering — font, size (stage px on the 1920-wide canvas; for a
 * slide, its title text's size, empty = PowerPoint's sizes) and capitals. Each
 * follows the presentation (Sessions → Stage look) until the item sets its own;
 * each row says which layer is in effect (resolveFont) and offers the resets.
 */
function fontField({ st, markDirty, updatePreview, renderList, renderEditor }, it, label, sized) {
  const font = it.font || fontSeed();
  const box = document.createElement('div');
  box.className = 'font-props';
  const paints = [];
  const set = (change) => {
    it.font = Object.assign(fontSeed(), it.font, change);
    markDirty();
    updatePreview(it);
    paints.forEach((paint) => paint());
    renderList();
  };
  const reset = (change) => { change(); markDirty(); renderList(); renderEditor(); };
  const prop = (key, name, control, { unit = null, after = [] } = {}) => {
    const row = document.createElement('div');
    row.className = 'font-prop';
    row.dataset.prop = key;
    const chip = document.createElement('span');
    const actions = document.createElement('span');
    actions.className = 'font-prop-actions';
    const source = document.createElement('div');  // under the row, which the picker covers
    source.className = 'font-prop-source';
    source.append(chip, actions);
    source.append(...after);  // a second control (the colour swatch) cannot share a row its picker covers
    row.append(fieldRow(name, control, { unit }), source);
    const paint = () => {
      const r = resolveFont(st.session, defaults, it, key);
      const own = r.source === 'item';
      control.classList.toggle('src-own', own);
      control.classList.toggle('src-inherited', !own);
      chip.className = `chip src-chip${own ? ' accent' : ''}`;
      chip.textContent = sourceLabel(key, r);
      actions.replaceChildren();
      if (own) actions.appendChild(resetButton('Reset to presentation', () => reset(() => followPresentation(it, key)), { track: 'plan.font-reset-presentation' }));
      if (r.value !== r.global && itemCanHold(key, r.global)) actions.appendChild(resetButton('Reset to global', () => reset(() => holdGlobal(it, key, r)), { track: 'plan.font-reset-global' }));
    };
    paints.push(paint);
    box.appendChild(row);
  };
  const presentation = (key) => fontValueText(key, resolveFont(st.session, defaults, null, key).value);
  const famValue = normalizeFamily(font.family);
  const families = [['theme', `As the presentation (${presentation('family')})`], ...FONTS];
  if (!families.some(([v]) => v === famValue)) families.push([famValue, famValue]);
  prop('family', 'Font', selectField(label, families, famValue, (v) => set({ family: v }), { track: 'plan.font-family' }));
  if (sized) {
    const r = resolveFont(st.session, defaults, it, 'size');
    const size = input(r.value, (v) => { const n = parseInt(v, 10); if (n >= 12 && n <= 240) set({ size_px: n }); }, { type: 'number', min: '12', max: '240', 'aria-label': 'Font size in stage px (1920 wide)' });
    size.classList.add('size-input');
    prop('size', 'Size', size, { unit: 'px' });
  } else {
    // a slide's title size: empty while it follows sizes from PowerPoint; its other text scales with it
    const size = input(resolveFont(st.session, defaults, it, 'slide_size').value || '', (v) => { const n = parseInt(v, 10); if (n >= 12 && n <= 240) set({ size_px: n }); },
      { type: 'number', min: '12', max: '240', placeholder: 'PowerPoint', 'aria-label': 'Slide title size in stage px (1920 wide)' });
    size.classList.add('size-input', 'slide-size-input');
    prop('slide_size', 'Size', size, { unit: 'px' });
  }
  const capsValue = font.caps === true ? 'caps' : font.caps === false ? 'typed' : '';
  prop('caps', 'Capitals', selectField('Capitals',
    [['', `As the presentation (${presentation('caps')})`], ['caps', 'ALL CAPS'], ['typed', 'As typed']],
    capsValue,
    (v) => set({ caps: v === 'caps' ? true : v === 'typed' ? false : null }), { track: 'plan.font-caps' }));
  // the background behind this item — a slide's too, where it fills the bars around the picture: a preset or a colour
  const ownBg = String(font.bg || '').toLowerCase();
  const bgOptions = [['', `As the presentation (${presentation('bg')})`], ...BG_PRESETS.filter(([v]) => v)];
  if (ownBg && !bgOptions.some(([v]) => v === ownBg)) bgOptions.push([ownBg, ownBg]);
  const picker = Object.assign(document.createElement('input'), { type: 'color', className: 'font-color', value: ownBg || resolveFont(st.session, defaults, null, 'bg').value || THEME_BG });
  picker.setAttribute('aria-label', 'Background colour');
  picker.dataset.track = 'plan.font-bg-color';
  picker.addEventListener('change', () => reset(() => { it.font = Object.assign(fontSeed(), it.font, { bg: picker.value }); }));
  prop('bg', 'Background', selectField('Background', bgOptions, ownBg,
    (v) => (v ? set({ bg: v }) : reset(() => followPresentation(it, 'bg'))), { track: 'plan.font-bg' }), { after: [picker] });
  paints.push(() => { picker.value = resolveFont(st.session, defaults, it, 'bg').value || THEME_BG; });
  paints.forEach((paint) => paint());
  box.dataset.rowSurface = 'edit';
  return field(label, box);
}

/** The plan list's mark on an item with its own lettering: its size (or "Own font"), the tooltip naming what it overrides. */
function letteringChip({ st }, it) {
  const own = ownLettering(st.session, defaults, it);
  if (!own.length) return '';
  const size = resolveFont(st.session, defaults, it, it.kind === 'slide' ? 'slide_size' : 'size');
  return `<span class="chip lettering-chip" title="${esc(`Overrides: ${own.join(', ')}`)}">${icon('type')}${size.source === 'item' ? `${size.value} px` : own.every((o) => o.startsWith('background')) ? 'Own colour' : 'Own font'}</span>`;
}

/**
 * An item's other text — the chat hint, the answers, a subtitle, a slide's
 * text — in the session's lettering, or its own font and capitals (it.font.roles).
 */
function rolesField({ st, markDirty, updatePreview, renderList }, it, keys) {
  const wrap = document.createElement('div');
  wrap.className = 'row-control-group';
  wrap.dataset.rowSurface = 'edit';
  const own = (it.font || {}).roles || {};
  const setRole = (key, change) => {
    const f = Object.assign(fontSeed(), it.font);
    const roles = Object.assign({}, f.roles);
    const mine = Object.assign({}, roles[key], change);
    if (!mine.font) delete mine.font;
    if (mine.caps !== true && mine.caps !== false) delete mine.caps;
    if (Object.keys(mine).length) roles[key] = mine; else delete roles[key];
    if (Object.keys(roles).length) f.roles = roles; else delete f.roles;
    it.font = f;
    markDirty();
    updatePreview(it);
    renderList();  // its own-lettering mark
  };
  keys.forEach((key) => {
    const role = ROLES.find((r) => r.key === key);
    const session = sessionRole(st.session.font, key);
    const mine = own[key] || {};
    const fonts = [['', `As the session (${fontName(session.font)})`], ['title', 'Title font'], ['text', 'Text font'],
      ...TEXT_FONTS.filter(([v]) => v)];
    if (mine.font && !fonts.some(([v]) => v === mine.font)) fonts.push([mine.font, mine.font]);
    const font = selectField(`${role.label}: font`, fonts, mine.font || '', (v) => setRole(key, { font: v }), { track: 'plan.role-font' });
    const caps = selectField(`${role.label}: capitals`,
      [['', `As the session (${session.caps ? 'ALL CAPS' : 'as typed'})`], ['caps', 'ALL CAPS'], ['typed', 'As typed']],
      mine.caps === true ? 'caps' : mine.caps === false ? 'typed' : '',
      (v) => setRole(key, { caps: v === 'caps' ? true : v === 'typed' ? false : null }), { track: 'plan.role-caps' });
    const name = Object.assign(document.createElement('p'), { className: 'small muted role-name', textContent: role.label });
    wrap.append(name, fieldRow('Font', font), fieldRow('Capitals', caps));
  });
  return field('Other text', wrap);
}

/** The presenter's notes. A slide starts from its PowerPoint notes; editing them keeps the deck as it is. */
function notesField({ markDirty, slideOf }, it) {
  const deck = it.kind === 'slide' ? ((slideOf(it) || {}).notes || '') : '';
  const box = input(it.notes || deck, (v) => { it.notes = v === deck ? '' : v; markDirty(); }, { textarea: true, rows: '4', 'aria-label': 'Notes',
    placeholder: it.kind === 'slide' ? 'No speaker notes in the deck — write yours here' : 'What to say or do on this item' });
  box.classList.add('notes-input');
  const row = field('Notes', box, 'with-hint');
  row.querySelector('.ed-control').insertAdjacentHTML('beforeend', `<p class="ed-hint">${it.kind === 'slide'
    ? (it.notes ? 'Edited here — the PowerPoint notes stay in the deck. Clear the box to get them back.' : 'From your PowerPoint. Editing them here leaves the deck as it is.')
    : 'Shown on the presenter while this item is on stage.'}</p>`);
  return row;
}

function timerField({ markDirty, renderList, renderEditor }, it) {
  const wrap = document.createElement('div');
  wrap.className = 'timer-box';
  const on = !!(it.timer && it.timer.enabled);
  const isAct = it.kind === 'activity';
  wrap.appendChild(switchRow(on, on ? '' : 'No timer on this item', (next) => {
    if (next) {
      const long = it.kind === 'break' || it.kind === 'breakout';
      it.timer = Object.assign({ seconds: isAct ? 180 : long ? 600 : 120, start: isAct ? 'with_capture' : 'manual', show_on: isAct || long ? 'stage' : 'presenter', end: isAct ? 'stop_capture' : 'keep' }, it.timer || {}, { enabled: true });
    } else if (it.timer) {
      it.timer.enabled = false;
    }
    markDirty();
    renderList();
    renderEditor();
  }, 'Timer on this item'));
  if (on) {
    const t = it.timer;
    const dur = input(fmtTimer(t.seconds), (v, el) => {
      const s = parseTimer(v);
      el.classList.toggle('invalid', s == null || s < 5);
      if (s != null && s >= 5) { t.seconds = s; markDirty(); }
    }, { 'aria-label': 'Timer duration (m:ss)', placeholder: '3:00' });
    dur.classList.add('dur-input');
    const grid = rowGroup(fieldRow('Duration (m:ss)', dur));
    grid.classList.add('timer-grid');
    const sel = (label, map, value, onPick, skip = []) => {
      const options = Object.entries(map).filter(([k]) => !skip.includes(k));
      const s = selectField(label, options, value, (v) => { onPick(v); markDirty(); }, { track: 'plan.timer-select' });
      return optLine(label, s);
    };
    grid.appendChild(sel('Starts', TIMER_START, t.start, (v) => { t.start = v; }, isAct ? [] : ['with_capture']));
    grid.appendChild(sel('Shows on', { stage: 'Stage', presenter: 'Presenter only', both: 'Stage and presenter' }, t.show_on, (v) => { t.show_on = v; }));
    grid.appendChild(sel('At the end', TIMER_END, t.end, (v) => { t.end = v; }, isAct ? [] : ['stop_capture']));
    wrap.appendChild(grid);
  }
  return field('Timer', wrap);
}

/** The Spotify link box and its one-line help. */
function spotifyLink(m, markDirty) {
  const wrap = document.createDocumentFragment();
  const link = input(m.uri, (v, el) => {
    const ok = SPOTIFY_LINK.test(v.trim());
    el.classList.toggle('invalid', v.trim() !== '' && !ok);
    m.uri = v.trim();
    markDirty();
  }, { placeholder: 'https://open.spotify.com/playlist/…', 'aria-label': 'Spotify link' });
  wrap.appendChild(rowGroup(fieldRow('Link', link)));
  const help = document.createElement('p');
  help.className = 'ed-hint';
  help.textContent = 'A playlist, album, artist or track link (Share → Copy link) — it plays on the Spotify desktop app of this PC (Premium; docs/music.md → Spotify setup).';
  wrap.appendChild(help);
  return wrap;
}

/** The music file line: the current file and the picker that copies a new one into the session's audio/. */
function musicFileRow({ st, markDirty, renderList, renderEditor }, m) {
  const src = document.createElement('div');
  src.className = 'music-src';
  src.hidden = m.source === 'spotify';
  src.innerHTML = `<span class="music-file${m.path ? '' : ' muted'}">${icon('music')}<span>${esc(m.path || 'No file yet')}</span></span>` +
    `<button type="button" class="button-surface" data-pick data-track="plan.music-pick-file">${icon('folder-open')} Choose file…</button>`;
  src.querySelector('[data-pick]').addEventListener('click', async () => {
    try {
      const picked = await api('/api/pick', { method: 'POST', body: { kind: 'audio' } });
      if (!picked.path) return;
      const res = await api(`/api/sessions/${st.sid}/audio`, { method: 'POST', body: { path: picked.path } });
      Object.assign(m, { source: 'file', path: res.path });
      markDirty();
      renderList();
      renderEditor();
      toast(`${res.name} is in the session's audio folder`);
    } catch (e) {
      toast(e.message, 'error');
    }
  });
  return src;
}

/** One option of the timer, music or answer lists: a field as a row, anything else after its label. */
function optLine(label, control) {
  if (control.matches('select, input')) return fieldRow(label, control, { className: 'opt-line' });
  const l = document.createElement('label');
  l.className = 'opt-line';
  l.append(Object.assign(document.createElement('span'), { className: 'small', textContent: label }), control);
  return l;
}

/** The music option grid: volume, fades, when it starts and what happens when the timer ends or the item is left. */
function musicOptions({ markDirty, renderEditor }, it, m, timed) {
  const grid = rowGroup();
  grid.classList.add('timer-grid');
  const vol = document.createElement('span');
  vol.className = 'music-volume';
  vol.innerHTML = `<input type="range" min="0" max="100" step="5" aria-label="Music volume"><output class="small"></output>`;
  const range = vol.querySelector('input');
  range.value = String(m.volume);
  vol.querySelector('output').textContent = `${m.volume}%`;
  range.addEventListener('input', () => { m.volume = Number(range.value); vol.querySelector('output').textContent = `${m.volume}%`; markDirty(); });
  grid.appendChild(optLine('Volume', vol));
  const secs = (key, label) => {
    const el = input(m[key], (v, e) => {
      const n = Number(v);
      const ok = v !== '' && Number.isFinite(n) && n >= 0 && n <= 60;
      e.classList.toggle('invalid', !ok);
      if (ok) { m[key] = n; markDirty(); }
    }, { type: 'number', min: '0', max: '60', step: '0.5', 'aria-label': label });
    return optLine(label, el);
  };
  grid.appendChild(secs('fade_in_s', 'Fade in (s)'));
  grid.appendChild(secs('fade_out_s', 'Fade out (s)'));
  const sel = (label, map, key, rerender) => {
    const s = selectField(label, Object.entries(map), m[key], (v) => { m[key] = v; markDirty(); if (rerender) renderEditor(); }, { track: 'plan.music-select' });
    return optLine(label, s);
  };
  grid.appendChild(sel('Starts', MUSIC_START, 'start', true));
  if (timed) grid.appendChild(sel('When the timer ends', MUSIC_TIMER_END, 'on_timer_end', true));
  grid.appendChild(sel('When leaving the item', MUSIC_LEAVE, 'on_leave', false));
  return grid;
}

/** The item's music: a file copied into the session's audio/, synced to the item's timer. */
function musicField(ctx, it) {
  const { markDirty, renderList, renderEditor } = ctx;
  const wrap = document.createElement('div');
  wrap.className = 'music-box';
  const on = !!(it.music && it.music.enabled !== false);
  wrap.appendChild(switchRow(on, on ? '' : 'No music on this item', (next) => {
    if (next) {
      it.music = Object.assign({ source: 'file', path: '', volume: 80, fade_in_s: musicDefaults.fade_in_s, fade_out_s: musicDefaults.fade_out_s,
        loop: false, start: 'with_timer', on_leave: 'fade_out', on_timer_end: 'fade_out' },
        it.music || {}, { enabled: true });
    } else if (it.music) {
      it.music.enabled = false;
    }
    markDirty();
    renderList();
    renderEditor();
  }, 'Music on this item'));
  if (!on) return field('Music', wrap);
  const m = it.music;
  wrap.appendChild(segmentedChoice([['file', 'File'], ['spotify', 'Spotify']], m.source || 'file', (v) => {
    m.source = v;
    markDirty();
    renderList();
    renderEditor();
  }, 'Music source', { track: 'plan.music-source' }));
  if (m.source === 'spotify') wrap.appendChild(spotifyLink(m, markDirty));
  wrap.appendChild(musicFileRow(ctx, m));
  if (m.source !== 'spotify') {
    const hint = document.createElement('p');
    hint.className = 'ed-hint';
    hint.textContent = 'The file is copied into the session folder (audio/): mp3, wav, ogg or flac.';
    wrap.appendChild(hint);
  }
  if (m.start === 'with_timer' && !(it.timer && it.timer.enabled)) {
    wrap.insertAdjacentHTML('beforeend', '<p class="ed-hint warn">This item has no timer — the music starts with it. Add a timer, or start the music when the item opens.</p>');
  }
  const timed = !!(it.timer && it.timer.enabled);
  wrap.appendChild(musicOptions(ctx, it, m, timed));
  if (m.source !== 'spotify') wrap.appendChild(switchRow(!!m.loop, 'Start over at the end (loop)', (next) => { m.loop = next; markDirty(); }));
  const how = document.createElement('p');
  how.className = 'ed-hint';
  how.textContent = !timed ? 'With no timer, the music stops from the presenter, or when you leave the item (as set above).'
    : 'Pausing the timer fades the music out and pauses it; a reset fades it out and stops it. '
      + (m.on_timer_end === 'keep_playing' ? 'At 00:00 the music keeps playing until you stop it (Stop, in the presenter).' : 'At 00:00 it fades out and stops.');
  wrap.appendChild(how);
  return field('Music', wrap);
}

/** An activity's own options (from its type's spec) as switches, selects and inputs; null when it has none. */
function answersField({ markDirty, renderList }, it, spec) {
  const opts = spec.options || [];
  if (!opts.length) return null;
  const box = rowGroup();
  box.classList.add('opt-list');
  it.options = it.options || {};
  opts.forEach((o) => {
    const cur = it.options[o.key] !== undefined ? it.options[o.key] : o.default;
    const setOpt = (v) => { it.options[o.key] = v; markDirty(); };
    if (o.kind === 'switch') {
      box.appendChild(switchRow(!!cur, o.label, setOpt));
    } else if (o.kind === 'select') {
      // A choice keeps its type: a number stays a number in session.yaml (a quiz's time limit).
      box.appendChild(optLine(o.label, selectField(o.label, o.choices, cur, (v) => { setOpt(v); renderList(); }, { track: 'plan.activity-option' }))); // the round shows as a chip
    } else {
      const el = input(cur, (v) => setOpt(o.kind === 'number' ? (v === '' ? o.default : Number(v)) : v), { type: o.kind === 'number' ? 'number' : 'text', placeholder: o.placeholder || '', 'aria-label': o.label });
      box.appendChild(optLine(o.label, el));
    }
  });
  return field('Answers', box);
}

/** The per-item fields, each bound to the Plan tab through `ctx` (`{ st, markDirty, updatePreview, renderList, renderEditor, slideOf }`),
 *  the plan list's lettering mark, and the Settings defaults they read. */
export function planFields(ctx) {
  return {
    loadDefaults: () => loadDefaults(ctx),
    letteringChip: (it) => letteringChip(ctx, it),
    fontField: (it, label, sized) => fontField(ctx, it, label, sized),
    rolesField: (it, keys) => rolesField(ctx, it, keys),
    notesField: (it) => notesField(ctx, it),
    timerField: (it) => timerField(ctx, it),
    musicField: (it) => musicField(ctx, it),
    answersField: (it, spec) => answersField(ctx, it, spec),
  };
}
