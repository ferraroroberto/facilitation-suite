// Score board on the stage: for each step, the room's average share of tests
// passed, lane A beside lane B, so the gap between them is read across the
// session. Beside the chart: how many have sent the current step, and each
// lane's median lines and status spellings for it.

const WORDS = {
  en: { caption: 'Tests passed, room average', lane: 'Lane', step: 'Step', sent: 'sent', of: 'of', medians: 'Medians', loc: 'Lines', statuses: 'Status spellings', waiting: 'Waiting for the first score line' },
  es: { caption: 'Tests superados, media de la sala', lane: 'Carril', step: 'Paso', sent: 'enviados', of: 'de', medians: 'Medianas', loc: 'Líneas', statuses: 'Grafías de estado', waiting: 'Esperando la primera línea' },
};
const LANES = ['a', 'b'];

const percent = (share) => `${Math.round(share * 100)}%`;
const number = (x, lang, digits) => (x == null ? '–' : x.toLocaleString(lang, { maximumFractionDigits: digits }));
// Lines are whole things, so their median is shown whole; a count of spellings keeps its half.
const DIGITS = { loc: 0, statuses: 1 };

function build(body, steps, w) {
  const key = (lane) => `<span class="sb-key" data-lane="${lane}"></span>${w.lane} ${lane.toUpperCase()}`;
  body.innerHTML = '<div class="sb">' +
    `<div class="sb-chart"><div class="sb-legend"><span>${w.caption}</span>${LANES.map((l) => `<span class="sb-name">${key(l)}</span>`).join('')}</div>` +
    '<div class="sb-plot">' + steps.map((s) => `<div class="sb-step" data-step="${s.step}">` +
      '<div class="sb-bars">' + LANES.map((l) => `<span class="sb-col" data-lane="${l}"><span class="sb-value"></span><span class="sb-fill"></span></span>`).join('') + '</div>' +
      `<span class="sb-label">${w.step} ${s.step}</span></div>`).join('') + '</div></div>' +
    '<div class="sb-side"><p class="sb-now" data-now></p><p class="sb-count"><b data-submitted></b> <span data-joined></span></p>' +
    `<table class="sb-medians"><thead><tr><th>${w.medians}</th>${LANES.map((l) => `<th><span class="sb-key" data-lane="${l}"></span>${l.toUpperCase()}</th>`).join('')}</tr></thead>` +
    '<tbody>' + ['loc', 'statuses'].map((k) => `<tr data-median="${k}"><th>${w[k]}</th>${LANES.map((l) => `<td data-lane="${l}"></td>`).join('')}</tr>`).join('') +
    '</tbody></table></div></div>';
}

export function render(body, result, ctx) {
  const w = WORDS[ctx.lang] || WORDS.en;
  const steps = (result && result.steps) || [];
  if (!body.querySelector('.sb')) build(body, steps, w);
  const host = body.querySelector('.sb');
  if (!host) return;
  const current = (result && result.current) || null;
  steps.forEach((s) => {
    const step = host.querySelector(`.sb-step[data-step="${s.step}"]`);
    step.toggleAttribute('data-current', s.step === current);
    LANES.forEach((l) => {
      const col = step.querySelector(`.sb-col[data-lane="${l}"]`);
      col.toggleAttribute('data-empty', s[l] == null);
      col.style.setProperty('--share', String(s[l] || 0));
      col.querySelector('.sb-value').textContent = s[l] == null ? '' : percent(s[l]);
    });
  });
  const joined = ctx.join ? ctx.join.member_count : 0;
  const sent = (result && result.submitted) || 0;
  host.querySelector('[data-now]').textContent = current ? `${w.step} ${current}` : w.waiting;
  host.querySelector('[data-submitted]').textContent = current ? String(sent) : '';
  // "out of people joined" only while the room says who joined; a chat-only line never makes it 21 of 20.
  host.querySelector('[data-joined]').textContent = !current ? '' : joined >= sent && joined ? `${w.of} ${joined} ${w.sent}` : w.sent;
  ['loc', 'statuses'].forEach((k) => LANES.forEach((l) => {
    const value = current ? result.medians[l][k] : null;
    host.querySelector(`[data-median="${k}"] td[data-lane="${l}"]`).textContent = number(value, ctx.lang, DIGITS[k]);
  }));
}
