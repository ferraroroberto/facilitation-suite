// The stage lettering editor — the title font (an installed font or a font
// file, weight, line thickness), the text font (every other text; by default
// the chat hint's plain sans) and, for each kind of text, which of the two it
// uses and whether it is in capitals. One editor for a session's own
// lettering (Sessions tab) and for the default every new session starts from
// (Settings → Stage defaults); the caller says how a change is saved.

import { icon } from '/static/_vendored/shell/icons/icons.js';
import { esc, toast } from '/static/js/ui.js';
import { ROLES, TEXT_FONTS, sessionRole } from '/static/js/lettering.js';
import { STAGE_FONTS, BG_PRESETS, THEME_BG, letteringLabel, resolveFont, fontValueText, globalPatch, toneOf } from '/static/js/font-source.js';

export { letteringLabel };

export const FONT_DEFAULTS = {
  file: '', family: '', weight: 400, stroke_px: 0, caps: true, title_color: '', title_size: 0, slide_size: 0, bg: '',
  timer_idle: '', timer_running: '', timer_paused: '', timer_done: '', text_family: '', text_weight: 400, roles: {},
};

/** The stage timer's four states: the key in the block, its words, and the theme's colour (assets/themes/default.css). */
export const TIMER_STATES = [
  ['idle', 'Not started', '#1f1f1f'],
  ['running', 'Running', '#00a44e'],
  ['paused', 'Paused', '#f2b705'],
  ['done', 'Ended', '#c40c0c'],
];

/** A lettering block that says nothing the theme doesn't: saved as no block at all. */
export function isThemeLettering(f) {
  return !f.file && !f.family && f.weight === 400 && !f.stroke_px && f.caps !== false && !f.title_color && !f.title_size && !f.slide_size && !f.bg &&
    !TIMER_STATES.some(([key]) => f[`timer_${key}`]) &&
    !f.text_family && f.text_weight === 400 && !Object.keys(f.roles || {}).length;
}

/** The pill's text on a fill: white while it holds 3:1 (large text), else the dark ink — src/sessions/theme.py `timer_ink`. */
const timerInk = (fill) => (contrastRatio(fill, 'rgb(255, 255, 255)') >= 3 ? '#ffffff' : '#1f1f1f'); // js-color-literal-exempt: the stage theme's two inks, compared as numbers

/** WCAG contrast ratio of a #rrggbb text colour on a CSS `rgb(r, g, b)` background, or null if unreadable. */
export function contrastRatio(hex, bg) {
  const bgParts = String(bg || '').match(/\d+(\.\d+)?/g);
  if (!/^#[0-9a-f]{6}$/i.test(hex || '') || !bgParts || bgParts.length < 3) return null;
  const lum = (rgb) => {
    const [r, g, b] = rgb.map((c) => { const s = c / 255; return s <= 0.03928 ? s / 12.92 : ((s + 0.055) / 1.055) ** 2.4; });
    return 0.2126 * r + 0.7152 * g + 0.0722 * b;
  };
  const a = lum([1, 3, 5].map((i) => parseInt(hex.slice(i, i + 2), 16)));
  const b = lum(bgParts.slice(0, 3).map(Number));
  return (Math.max(a, b) + 0.05) / (Math.min(a, b) + 0.05);
}

const fileName = (path) => String(path || '').split(/[\\/]/).pop();

/** The sample canvas shows a background as the stage does: the colour, and the light ink a dark one asks for. */
function paintSampleBg(sample, bg) {
  if (bg) sample.style.setProperty('--st-bg', bg); else sample.style.removeProperty('--st-bg');
  if (toneOf(bg)) sample.dataset.tone = toneOf(bg); else delete sample.dataset.tone;
}

/** The timer's four colours: the sample pills follow as you pick, a change saves; the theme's own colour saves as none. */
function wireTimerColours(card, sample, save) {
  TIMER_STATES.forEach(([key, , theme]) => {
    const el = card.querySelector(`[data-timer-color=${key}]`);
    el.addEventListener('input', () => {
      sample.style.setProperty(`--st-timer-${key}`, el.value);
      sample.style.setProperty(`--st-timer-${key}-ink`, timerInk(el.value));
      card.querySelector('[data-timer-reset]').disabled = false;
    });
    el.addEventListener('change', () => save({ [`timer_${key}`]: el.value === theme ? '' : el.value }));
  });
  card.querySelector('[data-timer-reset]').addEventListener('click',
    () => save(Object.fromEntries(TIMER_STATES.map(([key]) => [`timer_${key}`, '']))));
}

/** The background rows: a preset saves at once; the picker's sample follows as you pick, a change saves. */
function wireBackground(card, sample, save, onPaint) {
  const bgEl = card.querySelector('[data-bg-color]');
  bgEl.addEventListener('input', () => { paintSampleBg(sample, bgEl.value); onPaint(); });
  bgEl.addEventListener('change', () => save(bgEl.value));
  card.querySelectorAll('[data-bg-preset]').forEach((b) => b.addEventListener('click', () => save(b.dataset.bgPreset)));
}

/** The title's colour and contrast readout: the sample follows as you pick, a change saves. */
function wireTitleColour(card, sample, save, themeReady) {
  const colorEl = card.querySelector('[data-title-color]');
  const contrastEl = card.querySelector('[data-contrast]');
  const paintContrast = () => {
    const set = !card.querySelector('[data-title-color-reset]').disabled || colorEl.dataset.dirty === '1';
    const ratio = set ? contrastRatio(colorEl.value, getComputedStyle(sample).backgroundColor) : null;
    contrastEl.textContent = ratio ? `${ratio.toFixed(1)}:1 on the stage background${ratio < 3 ? ' — hard to read' : ''}` : '';
    contrastEl.className = `small ${ratio && ratio < 3 ? 'chip warn' : 'muted'}`;
  };
  paintContrast();
  // A caller that attaches `card` right after wiring, or loads a theme stylesheet asynchronously,
  // needs a second pass once computed styles reflect the live stage background.
  if (!sample.isConnected) queueMicrotask(() => { if (sample.isConnected) paintContrast(); });
  if (themeReady) themeReady.then(() => { if (sample.isConnected) paintContrast(); });
  colorEl.addEventListener('input', () => {
    colorEl.dataset.dirty = '1';
    sample.style.setProperty('--st-title-color', colorEl.value);
    paintContrast();
  });
  colorEl.addEventListener('change', () => save(colorEl.value));
  card.querySelector('[data-title-color-reset]').addEventListener('click', () => save(''));
  return paintContrast;
}

/**
 * A session's title size, capitals or font against the global default (Settings → Stage
 * defaults): a chip and a reset when they differ, nothing when they match or when the
 * editor is the global default itself (no `defaults`).
 */
function globalDiff(font, defaults, prop) {
  if (!defaults) return '';
  const r = resolveFont({ font }, defaults, null, prop);
  if (r.source !== 'presentation') return '';
  return `<div class="global-diff" data-global-diff="${prop}">` +
    `<span class="chip">Differs from global (${esc(fontValueText(prop, r.global))})</span>` +
    `<button type="button" class="button-ghost" data-reset-global="${prop}" data-track="font.reset-global">${icon('rotate-ccw')} Reset to global</button></div>`;
}

/** The stage themes as <option>s (a theme no longer on this PC stays, marked). */
export function themeOptions(themes, now) {
  const all = themes.some((t) => t.value === now) ? themes : [...themes, { value: now, label: `${now} (not on this PC)` }];
  return all.map((t) => `<option value="${esc(t.value)}"${t.value === now ? ' selected' : ''}>${esc(t.source === 'library' ? 'Library · ' + t.label : t.label)}</option>`).join('');
}

/** Two buttons (or more) as a vendored segmented control; `value` is the pressed one, `track` the usage id. */
function tabs({ track, label, attr, options, value }) {
  // dynamic-id-exempt: `track` is the constant id every caller of this declared builder passes
  const item = ([v, l]) => `<button type="button" class="segmented-item" aria-pressed="${v === value}" data-track="${track}" ${attr}="${esc(String(v))}">${esc(l)}</button>`;
  return `<div class="segmented ed-tabs" role="group" aria-label="${esc(label)}">${options.map(item).join('')}</div>`;
}

/** A row of the editor: the label, then what it holds. */
const row = (label, body, className = '') => `<div class="settings-row ${className}"><span class="settings-row-label">${label}</span>${body}</div>`;

/** A picker row: the native select covers the row, its value muted beside the chevron. */
const pickerRow = (label, attrs, options) => `<label class="settings-row row-control"><span class="settings-row-label">${label}</span>` +
  // untracked-control-exempt: every caller of this builder passes its constant data-track in `attrs`
  `<select class="settings-row-select" ${attrs}>${options}</select>${icon('chevron-down', 'settings-row-chevron')}</label>`;

/** A size in stage px: text with a keypad, empty for the default. */
const sizeRow = (label, attrs, value, className = '') => `<label class="settings-row row-control ${className}"><span class="settings-row-label">${label}</span>` +
  `<span class="settings-row-number"><input class="settings-row-input" type="text" inputmode="numeric" ${attrs} value="${value || ''}">` +
  `<span class="settings-row-unit">px</span></span></label>`;

const GROUP = '<div class="row-control-group" data-row-surface="edit">';

/**
 * The editor's markup: the sample (a small stage canvas) and the rows.
 * opts: hint (the chat hint's words), sampleClass (extra class on the sample
 * canvas), library ([{name, path}] font files to offer as title fonts), defaults
 * (the Settings defaults payload, for a session's editor: its differences from them).
 */
export function fontEditorHtml(font, { hint, sampleClass = '', library = [], defaults = null }) {
  const f = Object.assign({}, FONT_DEFAULTS, font || {});
  const file = (f.file || '').trim();
  const stroke = Number(f.stroke_px) || 0;
  const color = f.title_color || '';
  const size = Number(f.title_size) || 0;
  const slideSize = Number(f.slide_size) || 0;
  const inLibrary = library.some((l) => l.path === file);
  const timerVars = TIMER_STATES.filter(([key]) => f[`timer_${key}`])
    .map(([key]) => `;--st-timer-${key}:${esc(f[`timer_${key}`])};--st-timer-${key}-ink:${timerInk(f[`timer_${key}`])}`).join('');
  const bg = f.bg || '';
  return `<div class="font-sample-host"><div class="stage-canvas font-sample ${esc(sampleClass)}"${toneOf(bg) ? ` data-tone="${toneOf(bg)}"` : ''} style="--st-font-stroke:${stroke}px` +
    `${bg ? `;--st-bg:${esc(bg)}` : ''}${color ? `;--st-title-color:${esc(color)}` : ''}${size ? `;--st-title-size:${size}px` : ''}${timerVars}">` +
    `<h1 class="st-question">Hello, group!</h1>` +
    `<div class="font-sample-row"><span class="st-hint">${icon('message-square')}${esc(hint)}</span>` +
    `<div class="st-body"><span class="font-sample-words">meetings · focus</span></div></div>` +
    `<div class="font-sample-row font-sample-timers">${TIMER_STATES.map(([key, label]) =>
      `<span class="st-pill ${key}">${icon('timer')}${esc(label)}</span>`).join('')}</div></div></div>` +
    `<h4 class="font-group">Title font</h4>${GROUP}` +
    pickerRow('Font', 'aria-label="Title font" data-title-family data-track="font.title-family"',
      STAGE_FONTS.map(([v, l]) => `<option value="${esc(v)}"${!file && v === f.family ? ' selected' : ''}>${esc(l)}</option>`).join('') +
      library.map((l) => `<option value="${esc('file:' + l.path)}"${l.path === file ? ' selected' : ''}>Library · ${esc(l.name)}</option>`).join('') +
      (file && !inLibrary ? `<option value="__file" selected>File · ${esc(fileName(file))}</option>` : '')) +
    `<button type="button" class="settings-row row-control row-control-add" data-font-pick data-track="font.pick-file">${icon('folder-open', 'settings-row-icon')}` +
    `<span class="settings-row-label">${file ? 'Change file…' : 'Font file…'}</span></button>` +
    globalDiff(font, defaults, 'family') +
    row('Weight', tabs({ track: 'font.title-weight', label: 'Title weight', attr: 'data-weight', options: [[400, 'Regular'], [700, 'Bold']], value: f.weight })) +
    `<label class="settings-row font-stroke"><span class="settings-row-label">Line thickness</span>` +
    `<input type="range" min="0" max="6" step="0.25" value="${stroke}" aria-label="Line thickness in stage px">` +
    `<output class="mono small">${stroke} px</output></label>` +
    row('Colour', `<span class="inline-controls"><input type="color" class="font-color" aria-label="Title colour" data-title-color value="${esc(color || '#1f1f1f')}">` +
      `<button type="button" class="button-tint danger" data-title-color-reset data-track="font.color-reset"${color ? '' : ' disabled'}>Reset colour</button>` +
      `<span class="small muted" data-contrast></span></span>`) +
    sizeRow('Size', 'placeholder="72" aria-label="Title size in stage px" data-title-size', size) + globalDiff(font, defaults, 'size') +
    sizeRow('Slide size', 'placeholder="PowerPoint" aria-label="Slide title size in stage px" data-slide-size', slideSize, 'font-slide-size') +
    globalDiff(font, defaults, 'slide_size') + `</div>` +
    `<p class="small muted font-note">Colour and size letter activity titles and questions; an empty size is 72. Imported slides keep their PowerPoint colour; a slide size draws each slide's title at that size exactly and scales its other text with it, empty keeps the PowerPoint sizes.</p>` +
    (file ? `<p class="mono small muted font-path" title="${esc(file)}">${esc(file)}</p>` : '') +
    `<h4 class="font-group">Text font</h4>${GROUP}` +
    pickerRow('Font', 'aria-label="Text font" data-text-family data-track="font.text-family"',
      TEXT_FONTS.map(([v, l]) => `<option value="${esc(v)}"${v === f.text_family ? ' selected' : ''}>${esc(l)}</option>`).join('') +
      (f.text_family && !TEXT_FONTS.some(([v]) => v === f.text_family) ? `<option value="${esc(f.text_family)}" selected>${esc(f.text_family)}</option>` : '')) +
    row('Weight', tabs({ track: 'font.text-weight', label: 'Text weight', attr: 'data-text-weight', options: [[400, 'Regular'], [700, 'Bold']], value: f.text_weight })) + `</div>` +
    `<h4 class="font-group">Each kind of text</h4><div class="font-rows role-rows">` +
    ROLES.map((r) => {
      const now = sessionRole(f, r.key);
      return `<div class="role-row" data-role="${r.key}"><span class="small">${esc(r.label)}</span>` +
        tabs({ track: 'font.role-font', label: `${r.label}: font`, attr: 'data-role-font', options: [['title', 'Title font'], ['text', 'Text font']], value: now.font === 'title' ? 'title' : 'text' }) +
        tabs({ track: 'font.role-caps', label: `${r.label}: capitals`, attr: 'data-role-caps', options: [['true', 'ALL CAPS'], ['false', 'As typed']], value: String(now.caps) }) + '</div>' +
        (r.key === 'title' ? globalDiff(font, defaults, 'caps') : '');  // a title's capitals are font.caps
    }).join('') + `</div>` +
    `<h4 class="font-group">Background</h4>${GROUP}` +
    row('Colour', `<span class="inline-controls">` +
      tabs({ track: 'font.bg-preset', label: 'Background preset', attr: 'data-bg-preset', options: BG_PRESETS, value: bg }) +
      `<input type="color" class="font-color" aria-label="Background colour" data-bg-color data-track="font.bg-color" value="${esc(bg || THEME_BG)}"></span>`) +
    globalDiff(font, defaults, 'bg') + `</div>` +
    `<p class="small muted font-note">The stage background behind every item that does not set its own: the canvas, the bars around it in the /stage window and the area around the camera. A dark colour turns the text light. An item can set its own in the Plan tab.</p>` +
    `<h4 class="font-group">Timer colours</h4>${GROUP}` +
    TIMER_STATES.map(([key, label, theme]) => row(esc(label),
      `<input type="color" class="font-color" aria-label="Timer colour: ${esc(label.toLowerCase())}" data-timer-color="${key}" value="${esc(f[`timer_${key}`] || theme)}">`)).join('') +
    row('', `<span class="inline-controls"><button type="button" class="button-tint danger" data-timer-reset` +
      `${TIMER_STATES.some(([key]) => f[`timer_${key}`]) ? '' : ' disabled'}>Reset colours</button></span>`) + `</div>` +
    `<p class="small muted font-note">The stage timer — the pill on an activity or slide, the big clock on a break or breakout — takes the colour of its state: the pill as its fill, the clock as its text.</p>`;
}

/**
 * Wire the editor inside `card`.
 * opts: current() → the saved block (or null); save(next|null) → Promise<bool>
 * (null = the theme's lettering); redraw() after a saved change; pickFile() →
 * Promise<path|''> for "Font file…"; defaults, as given to fontEditorHtml, for
 * each "Reset to global"; themeReady, an optional Promise that resolves once
 * an async theme stylesheet has loaded so contrast re-measures against it.
 */
export function wireFontEditor(card, { current, save, redraw, pickFile, defaults = null, themeReady = null }) {
  const sample = card.querySelector('.font-sample');
  const range = card.querySelector('input[type=range]');
  const out = card.querySelector('output');
  // from what is saved now: the thickness slider saves without drawing the card again
  const saveFont = (change) => {
    const next = Object.assign({}, FONT_DEFAULTS, current() || {}, change);
    return save(isThemeLettering(next) ? null : next);
  };
  // one kind of text: back to its default = no entry for it
  const setRole = (key, change) => {
    const role = ROLES.find((r) => r.key === key);
    const roles = Object.assign({}, (current() || {}).roles);
    const mine = Object.assign({}, roles[key], change);
    if (!mine.font || mine.font === role.font) delete mine.font;
    if (mine.caps !== true) delete mine.caps;
    if (Object.keys(mine).length) roles[key] = mine; else delete roles[key];
    return saveFont({ roles });
  };
  const again = async (p) => { if (await p) redraw(); };
  card.querySelector('[data-title-family]').addEventListener('change', (e) => {
    const v = e.target.value;
    if (v.startsWith('file:')) again(saveFont({ file: v.slice(5) }));
    else if (v !== '__file') again(saveFont({ file: '', family: v }));
  });
  card.querySelector('[data-text-family]').addEventListener('change', (e) => again(saveFont({ text_family: e.target.value })));
  card.querySelectorAll('[data-reset-global]').forEach((b) => b.addEventListener('click', () => again(saveFont(globalPatch(b.dataset.resetGlobal, defaults)))));
  card.querySelectorAll('[data-weight]').forEach((b) => b.addEventListener('click', () => again(saveFont({ weight: Number(b.dataset.weight) }))));
  card.querySelectorAll('[data-text-weight]').forEach((b) => b.addEventListener('click', () => again(saveFont({ text_weight: Number(b.dataset.textWeight) }))));
  card.querySelectorAll('.role-row').forEach((row) => {
    const key = row.dataset.role;
    row.querySelectorAll('[data-role-font]').forEach((b) => b.addEventListener('click', () => again(setRole(key, { font: b.dataset.roleFont }))));
    row.querySelectorAll('[data-role-caps]').forEach((b) => b.addEventListener('click', () => {
      const caps = b.dataset.roleCaps === 'true';
      again(key === 'title' ? saveFont({ caps }) : setRole(key, { caps }));  // a title's capitals are font.caps
    }));
  });
  // the title's colour and size: the sample follows as you pick, a change saves
  const paintContrast = wireTitleColour(card, sample, (title_color) => again(saveFont({ title_color })), themeReady);
  wireBackground(card, sample, (bg) => again(saveFont({ bg })), paintContrast);
  wireTimerColours(card, sample, (change) => again(saveFont(change)));
  const sizeEl = card.querySelector('[data-title-size]');
  sizeEl.addEventListener('input', () => sample.style.setProperty('--st-title-size', `${Number(sizeEl.value) || 72}px`));
  sizeEl.addEventListener('change', async () => {
    const n = Math.round(Number(sizeEl.value)) || 0;
    const size = n ? Math.min(240, Math.max(24, n)) : 0;
    sizeEl.value = size || '';
    if (!(await saveFont({ title_size: size }))) return;
    toast(size ? `Title size ${size} px saved` : 'Title size back to the theme’s');
    if (defaults) redraw();  // its difference from the global default
  });
  const slideSizeEl = card.querySelector('[data-slide-size]');
  slideSizeEl.addEventListener('change', async () => {
    const n = Math.round(Number(slideSizeEl.value)) || 0;
    const size = n ? Math.min(240, Math.max(12, n)) : 0;
    slideSizeEl.value = size || '';
    if (!(await saveFont({ slide_size: size }))) return;
    toast(size ? `Slide size ${size} px saved` : 'Slide sizes back to PowerPoint’s');
    if (defaults) redraw();  // its difference from the global default
  });
  range.addEventListener('input', () => {
    out.textContent = `${range.value} px`;
    sample.style.setProperty('--st-font-stroke', `${range.value}px`);
  });
  range.addEventListener('change', async () => {
    if (await saveFont({ stroke_px: Number(range.value) })) toast(`Line thickness ${range.value} px saved`);
  });
  card.querySelector('[data-font-pick]').addEventListener('click', async () => {
    const path = await pickFile();
    if (!path) return;
    if (await saveFont({ file: path })) { toast('Stage font saved'); redraw(); }
  });
}
