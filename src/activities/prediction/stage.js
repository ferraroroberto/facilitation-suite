// Prediction on the stage: one bar per answer (lane A, lane B, a tie) with its count and share.
// Once the facilitator reveals the judge's verdict, it shows beside the bars, the bar that was
// right is in full colour and the others step back, so the room's split and the result read together.

import { esc } from '/static/js/ui.js';

const WORDS = {
  en: { step: 'Step', verdict: { a: 'Lane A broke fewer old behaviours', b: 'Lane B broke fewer old behaviours', tie: 'A tie: neither lane broke fewer' }, right: (n, pct) => `${n} guessed it (${pct}%)`, none: 'Nobody guessed it' },
  es: { step: 'Paso', verdict: { a: 'El carril A rompió menos comportamientos antiguos', b: 'El carril B rompió menos comportamientos antiguos', tie: 'Empate: ningún carril rompió menos' }, right: (n, pct) => `${n} lo acertaron (${pct}%)`, none: 'Nadie lo acertó' },
};

const names = (n) => (n.length ? n.slice(0, 4).join(', ') + (n.length > 4 ? ` +${n.length - 4}` : '') : '');

export function render(body, result, ctx) {
  const w = WORDS[ctx.lang] || WORDS.en;
  const bars = (result && result.bars) || [];
  const sig = JSON.stringify(bars.map((b) => [b.key, b.label]));
  let host = body.querySelector('.pr');
  if (!host || host.dataset.sig !== sig) {
    body.innerHTML = '<div class="pr"><div class="pr-bars"></div><div class="pr-head"><span class="pr-step" data-step></span>' +
      '<p class="pr-verdict" data-verdict hidden></p><p class="pr-right" data-right hidden></p></div></div>';
    host = body.querySelector('.pr');
    host.dataset.sig = sig;
    host.querySelector('.pr-bars').innerHTML = bars.map((b) => '<div class="pr-row">' +
      `<span class="pr-key">${esc(b.key)}</span>` +
      `<span class="pr-main"><span class="pr-label">${esc(b.label)}</span>` +
      '<span class="pr-track"><span class="pr-fill"></span></span><small class="pr-names"></small></span>' +
      '<span class="pr-count"></span></div>').join('');
  }
  const verdict = result && result.revealed;
  host.toggleAttribute('data-revealed', Boolean(verdict));
  host.querySelector('[data-step]').textContent = result && result.step ? `${w.step} ${result.step}` : '';
  const line = host.querySelector('[data-verdict]');
  line.hidden = !verdict;
  line.textContent = verdict ? w.verdict[verdict] : '';
  const right = host.querySelector('[data-right]');
  right.hidden = !verdict || !result.votes;
  right.textContent = right.hidden ? '' : result.right ? w.right(result.right, result.right_percent) : w.none;
  const max = Math.max(1, ...bars.map((b) => b.count));
  host.querySelectorAll('.pr-row').forEach((row, i) => {
    const b = bars[i];
    row.classList.toggle('right', Boolean(b.right));
    row.querySelector('.pr-fill').style.width = `${(b.count / max) * 100}%`;
    row.querySelector('.pr-count').textContent = `${b.count} · ${b.percent}%`;
    row.querySelector('.pr-names').textContent = ctx.names ? names(b.names || []) : '';
  });
}
