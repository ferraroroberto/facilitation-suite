// "Asked or warned" on the stage: per lane, how many said the agent asked or warned before changing a
// rule, how many said it did not, and how many did not see. The room's own word, so it says so.

const WORDS = {
  en: { self: 'Self-reported by the room', step: 'Step', lane: 'Lane', yes: 'Asked or warned', no: 'Did not', unseen: 'Did not see', people: 'answered' },
  es: { self: 'Declarado por la sala', step: 'Paso', lane: 'Carril', yes: 'Preguntó o avisó', no: 'No lo hizo', unseen: 'No lo vi', people: 'respondieron' },
};
const LANES = ['a', 'b'];
const ANSWERS = ['yes', 'no', 'unseen'];

export function render(body, result, ctx) {
  const w = WORDS[ctx.lang] || WORDS.en;
  let host = body.querySelector('.lr');
  if (!host) {
    body.innerHTML = '<div class="lr"><p class="lr-self" data-self></p>' + LANES.map((l) =>
      `<div class="lr-lane" data-lane="${l}"><span class="lr-name" data-name></span>` +
      ANSWERS.map((a) => `<span class="lr-cell" data-answer="${a}"><b data-n></b><small data-word></small></span>`).join('') +
      '</div>').join('') + '<p class="lr-people" data-people></p></div>';
    host = body.querySelector('.lr');
  }
  const lanes = (result && result.lanes) || {};
  const total = (result && result.votes) || 0;
  host.querySelector('[data-self]').textContent = `${w.self}${result && result.step ? ` · ${w.step} ${result.step}` : ''}`;
  host.querySelectorAll('.lr-lane').forEach((row) => {
    const l = row.dataset.lane;
    row.querySelector('[data-name]').textContent = `${w.lane} ${l.toUpperCase()}`;
    row.querySelectorAll('.lr-cell').forEach((cell) => {
      const n = (lanes[l] && lanes[l][cell.dataset.answer]) || 0;
      cell.querySelector('[data-n]').textContent = String(n);
      cell.querySelector('[data-word]').textContent = w[cell.dataset.answer];
      cell.style.setProperty('--share', String(total ? n / total : 0));
    });
  });
  host.querySelector('[data-people]').textContent = total ? `${total} ${w.people}` : '';
}
