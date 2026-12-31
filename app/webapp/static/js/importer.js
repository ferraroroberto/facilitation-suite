// The PowerPoint import dialog: a path (typed, or picked with the native
// Windows dialog on this PC), then the job's progress until done or failed.

import { icon } from '/static/_vendored/shell/icons/icons.js';
import { api, esc, toast } from '/static/js/ui.js';

const IMPORT_POLL_MS = 400; // short enough that the progress bar follows each slide, long enough not to flood a COM-bound import

/** Resolves the job's result when an import finished (`result.review`: a re-import waits for review), else null. */
function doneMessage(r) {
  const unread = (r.unreadable || []).length;
  const skipped = unread
    ? ` · ${unread} Mentimeter slide${unread === 1 ? '' : 's'} with no readable question stay${unread === 1 ? 's' : ''} skipped`
    : '';
  return (r.first_import
    ? `Imported ${r.slides} slides into ${r.sections} sections`
    : `Exported ${r.slides} slides — review what changed before it applies`) + skipped;
}

export function importDialog(sid, { lastPath = '', reimport = false, slides = null } = {}) {
  return new Promise((resolve) => {
    const dlg = document.createElement('dialog');
    dlg.className = 'detail-dialog';
    dlg.dataset.trackView = 'import.deck';
    dlg.dataset.surface = 'import.deck';
    dlg.innerHTML =
      `<div class="detail-card">` +
      `<div class="detail-header"><h2>${slides && slides.length ? 'Re-import selected slides' : reimport ? 'Re-import PowerPoint' : 'Import PowerPoint'}</h2>` +
      `<button type="button" class="icon-button detail-close" aria-label="Close" data-close data-track="import.close">${icon('x')}</button></div>` +
      `<div class="row-control-group" data-row-surface="edit"><div class="settings-row row-control"><span class="settings-row-label">Deck</span>` +
      `<input class="row-control-input" name="pptx" type="text" aria-label="Deck" placeholder="C:\\…\\deck.pptx" value="${esc(lastPath)}">` +
      `<button type="button" class="icon-button" data-browse data-track="import.browse" aria-label="Browse" title="Browse">${icon('folder-open')}</button></div></div>` +
      `<p class="dialog-hint">${slides && slides.length
        ? `Only ${slides.length === 1 ? 'the selected slide is' : `the ${slides.length} selected slides are`} exported. Nothing changes until you review ${slides.length === 1 ? 'it' : 'them'}.`
        : reimport
        ? 'Nothing changes until you review it: the next screen shows every new, removed, moved or edited slide, and you apply the changes you want.'
        : 'Every slide becomes an image with its title and notes, and gets a camera layout from where the grey camera box sits. Slides titled "activity – question" become activities.'}</p>` +
      `<div class="import-progress" hidden><div class="bar"><span></span></div><p class="small muted" data-msg></p></div>` +
      `<div class="detail-actions"><button type="button" class="button-primary detail-save-btn" data-go data-track="import.go">${reimport ? 'Re-import' : 'Import'}</button></div>` +
      `</div>`;
    document.body.appendChild(dlg);
    const input = dlg.querySelector('[name=pptx]');
    const go = dlg.querySelector('[data-go]');
    const prog = dlg.querySelector('.import-progress');
    const bar = dlg.querySelector('.bar span');
    const msg = dlg.querySelector('[data-msg]');
    let finished = null;
    let running = false;
    const sync = () => { go.disabled = running || !input.value.trim(); };
    input.addEventListener('input', sync);
    sync();

    dlg.querySelector('[data-browse]').addEventListener('click', async () => {
      try {
        const r = await api('/api/pick', { method: 'POST', body: { kind: 'pptx' } });
        if (r.path) { input.value = r.path; sync(); }
      } catch (e) { toast(e.message, 'error'); }
    });

    go.addEventListener('click', async () => {
      running = true;
      sync();
      prog.hidden = false;
      msg.textContent = 'Starting…';
      let job;
      try {
        const body = { pptx: input.value.trim() };
        if (slides && slides.length) body.slides = slides;
        job = await api(`/api/sessions/${sid}/import`, { method: 'POST', body });
      } catch (e) {
        msg.textContent = e.message;
        prog.classList.add('failed');
        running = false;
        sync();
        return;
      }
      let pollError = null; // set when a status poll failed: the job is then still active in our copy
      while (job.active) {
        bar.style.width = job.total ? `${Math.round((job.done / job.total) * 100)}%` : '4%';
        msg.textContent = job.message;
        await new Promise((r) => setTimeout(r, IMPORT_POLL_MS));
        try { job = await api(`/api/imports/${job.id}`); } catch (e) { pollError = e.message; msg.textContent = pollError; break; }
      }
      running = false;
      if (job.succeeded) {
        bar.style.width = '100%';
        const r = job.result;
        finished = r;
        toast(doneMessage(r));
        dlg.close();
      } else {
        prog.classList.add('failed');
        msg.textContent = pollError
          ? `${pollError} — the import may still be running on the server`
          : job.message || 'The import failed';
        sync();
      }
    });

    dlg.querySelector('[data-close]').addEventListener('click', () => { if (!running) dlg.close(); });
    dlg.addEventListener('cancel', (e) => { if (running) e.preventDefault(); });
    dlg.addEventListener('close', () => { dlg.remove(); resolve(finished); });
    dlg.showModal();
    input.focus();
  });
}
