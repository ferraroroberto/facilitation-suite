// The phone's control for the "asked or warned" question: one row per lane, a button per answer
// (yes, no, did not see), and a Send that waits until both lanes have one. It sends the line the
// type's parser reads (src/activities/lane_report/parse.py): "A yes B no".

import { esc } from '/play/static/shared.js';

const LANES = ['a', 'b'];
const ANSWERS = ['yes', 'no', 'unseen'];
const SENT = /\bA\s+(yes|no|unseen)\s+B\s+(yes|no|unseen)\b/i;

let picks = { item_id: null, a: null, b: null }; // this phone's pick per lane, not sent yet

/** The phone's counted answer as people read it: "Lane A: Asked or warned · Lane B: Did not". */
export function lanesShown(answer, T) {
  const m = SENT.exec(String(answer || ''));
  return m ? LANES.map((l, i) => `${T.lane_name(l.toUpperCase())}: ${T[`lane_${m[i + 1].toLowerCase()}`]}`).join(' · ') : String(answer || '');
}

export function drawLanes(box, v, chosen, busy, T, send) {
  const sig = JSON.stringify([v.item_id, v.lanes, v.answers, T.lane_yes]);
  if (box.dataset.sig !== sig) {
    box.dataset.sig = sig;
    const sent = SENT.exec(String(chosen || ''));
    picks = { item_id: v.item_id, a: sent ? sent[1].toLowerCase() : null, b: sent ? sent[2].toLowerCase() : null };
    box.innerHTML = (v.lanes || LANES).map((l) => `<fieldset class="play-lane"><legend>${esc(T.lane_name(l.toUpperCase()))}</legend>`
      + `<div class="play-lane-row">${(v.answers || ANSWERS).map((a) => `<button type="button" class="play-lane-btn" data-lane="${l}" data-answer="${a}" aria-pressed="false">${esc(T[`lane_${a}`])}</button>`).join('')}</div></fieldset>`).join('')
      + `<button type="button" class="button-primary play-wide" data-lanes-send>${esc(T.send)}</button>`;
    box.querySelectorAll('.play-lane-btn').forEach((b) => b.addEventListener('click', () => {
      picks[b.dataset.lane] = b.dataset.answer;
      paint(box, false);
    }));
    box.querySelector('[data-lanes-send]').addEventListener('click', () => {
      if (picks.a && picks.b) send(`A ${picks.a} B ${picks.b}`);
    });
  }
  paint(box, busy);
}

function paint(box, busy) {
  box.querySelectorAll('.play-lane-btn').forEach((b) => {
    b.setAttribute('aria-pressed', String(picks[b.dataset.lane] === b.dataset.answer));
    b.disabled = busy;
  });
  box.querySelector('[data-lanes-send]').disabled = busy || !(picks.a && picks.b);
}
