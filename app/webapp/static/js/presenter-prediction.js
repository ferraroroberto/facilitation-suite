// /presenter — a prediction's reveal on its capture card: once the capture is stopped (the question
// is closed), the facilitator picks what the judge's summary says, and the stage shows the room's split
// beside it. Taking it off again is one click; nothing here opens or closes the question (Space does).

export const isPrediction = (it) => !!(it && it.kind === 'activity' && it.type === 'prediction');

const VERDICTS = [
  ['a', 'Lane A broke fewer', 'live.prediction-reveal-a'],
  ['b', 'Lane B broke fewer', 'live.prediction-reveal-b'],
  ['tie', 'A tie', 'live.prediction-reveal-tie'],
];
const NOTE = {
  open: 'Stop the capture to close the question, then reveal what the judge said.',
  ready: "Pick what the judge's summary says: which lane broke fewer old behaviours.",
  shown: 'On the stage now. Pick another to correct it, or hide it.',
};

/** Build the reveal row under the capture button when `cur` is a prediction item. */
export function buildPrediction(body, cur, live) {
  if (!isPrediction(cur)) return;
  body.insertAdjacentHTML('beforeend',
    '<div class="p-reveal" data-surface="presenter.prediction"><p class="small muted p-cap-counts" data-revealnote></p>' +
    '<div class="p-timer-actions">' +
    VERDICTS.map(([v, label, track]) => `<button type="button" class="button-surface" data-verdict="${v}" data-track="${track}">${label}</button>`).join('') +
    '<button type="button" class="button-surface" data-verdict="clear" data-track="live.prediction-hide">Hide verdict</button></div></div>');
  body.querySelectorAll('[data-verdict]').forEach((b) => b.addEventListener('click', () => live.send('prediction_reveal', b.dataset.verdict)));
}

/** Enable the buttons only while the question is closed, and mark the verdict on the stage (nothing on other items). */
export function drawPrediction(body, c) {
  if (!body.querySelector('.p-reveal')) return;
  const stopped = !!(c && c.stopped);
  const shown = c ? c.reveal : null;
  body.querySelector('[data-revealnote]').textContent = !stopped ? NOTE.open : shown ? NOTE.shown : NOTE.ready;
  body.querySelectorAll('[data-verdict]').forEach((b) => {
    b.disabled = !stopped || (b.dataset.verdict === 'clear' && !shown);
    if (b.dataset.verdict !== 'clear') b.setAttribute('aria-pressed', String(b.dataset.verdict === shown));
  });
}
