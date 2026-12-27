// Editor dialogs (vendored modal contract), a confirm dialog and the row menus.
// Never window.confirm/prompt: native browser dialogs block the page.

import { createRowMenu } from '/static/_vendored/controls/row-menu/row-menu.js';
import { icon } from '/static/_vendored/shell/icons/icons.js';
import { esc } from '/static/js/ui.js';

/**
 * An editor <dialog>: fields = [{name, label, type, value, placeholder, hint, options, step, min, max}].
 * Resolves with {name: value} on Save, or null when dismissed (Escape, ×, backdrop).
 */
export function formDialog({ title, fields, saveLabel = 'Save', wide = false }) {
  return new Promise((resolve) => {
    const dlg = document.createElement('dialog');
    dlg.className = 'detail-dialog' + (wide ? ' dialog-wide' : '');
    dlg.dataset.trackView = 'dialog.form';
    dlg.dataset.surface = 'dialog.form';
    const rows = fields.map((f) => {
      const id = 'f-' + f.name;
      let control;
      if (f.type === 'select') {
        control = `<select class="select-native" id="${id}" data-track="dialog.field-select" name="${f.name}">` +
          f.options.map((o) => `<option value="${esc(o.value)}"${String(o.value) === String(f.value) ? ' selected' : ''}>${esc(o.label)}</option>`).join('') +
          '</select>';
      } else if (f.type === 'textarea') {
        control = `<textarea class="input" id="${id}" name="${f.name}" rows="3" placeholder="${esc(f.placeholder || '')}">${esc(f.value || '')}</textarea>`;
      } else {
        control = `<input class="input-native" id="${id}" name="${f.name}" type="${f.type || 'text'}" value="${esc(f.value == null ? '' : f.value)}" placeholder="${esc(f.placeholder || '')}"${f.step ? ` step="${esc(f.step)}"` : ''}${f.min != null ? ` min="${esc(f.min)}"` : ''}${f.max != null ? ` max="${esc(f.max)}"` : ''}${f.required ? ' required' : ''}>`;
      }
      return `<label class="row"><span>${esc(f.label)}</span>${control}</label>` +
        (f.hint ? `<p class="dialog-hint">${esc(f.hint)}</p>` : '');
    }).join('');
    dlg.innerHTML =
      `<form class="detail-card" method="dialog">` +
      `<div class="detail-header"><h2>${esc(title)}</h2>` +
      `<button type="button" class="icon-button detail-close" aria-label="Close" data-close data-track="dialog.form-close">${icon('x')}</button></div>` +
      rows +
      `<div class="detail-actions"><button type="submit" class="button-primary detail-save-btn" data-track="dialog.form-save">${esc(saveLabel)}</button></div>` +
      `</form>`;
    document.body.appendChild(dlg);
    const form = dlg.querySelector('form');
    const save = dlg.querySelector('.detail-save-btn');
    const validate = () => { save.disabled = !form.checkValidity(); };
    form.addEventListener('input', validate);
    validate();
    let result = null;
    form.addEventListener('submit', (e) => {
      e.preventDefault();
      result = {};
      fields.forEach((f) => { result[f.name] = form.elements[f.name].value; });
      dlg.close();
    });
    dlg.querySelector('[data-close]').addEventListener('click', () => dlg.close());
    dlg.addEventListener('click', (e) => { if (e.target === dlg) dlg.close(); });
    dlg.addEventListener('close', () => { dlg.remove(); resolve(result); });
    dlg.showModal();
    const first = form.querySelector('input, select, textarea');
    if (first) first.focus();
  });
}

/**
 * A sheet: an empty <dialog> with a title and a close button, for the caller to fill and redraw
 * (`body`). `onClose` runs once it is dismissed (Escape, ×, backdrop). `track` is its usage view id.
 */
export function sheetDialog({ title, track, wide = false, onClose = null }) {
  // unmarked-surface-exempt: a sheet is a different surface per caller, so each caller stamps its own id on the returned dlg
  const dlg = document.createElement('dialog');
  // the vendored settings-group sheet: it fits the screen, only its body scrolls, Done stays pinned
  dlg.className = 'detail-dialog settings-sheet' + (wide ? ' dialog-wide' : '');
  dlg.dataset.trackView = track;
  dlg.innerHTML =
    `<div class="detail-card">` +
    `<div class="detail-header"><h2 tabindex="-1" autofocus>${esc(title)}</h2>` +
    `<button type="button" class="icon-button detail-close" aria-label="Close" data-close data-track="dialog.sheet-close">${icon('x')}</button></div>` +
    `<div class="sheet-body settings-sheet-body"></div>` +
    `<div class="detail-actions"><button type="button" class="button-primary detail-save-btn" data-close data-track="dialog.sheet-done">Done</button></div></div>`;
  document.body.appendChild(dlg);
  dlg.querySelectorAll('[data-close]').forEach((b) => b.addEventListener('click', () => dlg.close()));
  dlg.addEventListener('click', (e) => { if (e.target === dlg) dlg.close(); });
  dlg.addEventListener('close', () => { dlg.remove(); if (onClose) onClose(); });
  dlg.showModal();
  return { dlg, body: dlg.querySelector('.sheet-body') };
}

/** Confirm dialog; resolves true/false. `danger` styles the action destructive. */
export function confirmDialog({ title, message, actionLabel = 'Confirm', danger = false }) {
  return new Promise((resolve) => {
    const dlg = document.createElement('dialog');
    dlg.className = 'detail-dialog';
    dlg.dataset.trackView = 'dialog.confirm';
    dlg.dataset.surface = 'dialog.confirm';
    dlg.innerHTML =
      `<div class="detail-card">` +
      `<div class="detail-header"><h2>${esc(title)}</h2>` +
      `<button type="button" class="icon-button detail-close" aria-label="Close" data-close data-track="dialog.confirm-close">${icon('x')}</button></div>` +
      `<p class="dialog-message">${esc(message)}</p>` +
      `<div class="detail-actions"><button type="button" class="${danger ? 'button-tint danger' : 'button-primary detail-save-btn'} dialog-confirm" data-ok data-track="dialog.confirm-ok">${esc(actionLabel)}</button></div>` +
      `</div>`;
    document.body.appendChild(dlg);
    let ok = false;
    dlg.querySelector('[data-ok]').addEventListener('click', () => { ok = true; dlg.close(); });
    dlg.querySelector('[data-close]').addEventListener('click', () => dlg.close());
    dlg.addEventListener('click', (e) => { if (e.target === dlg) dlg.close(); });
    dlg.addEventListener('close', () => { dlg.remove(); resolve(ok); });
    dlg.showModal();
  });
}

/**
 * The row menus of one list, on the vendored row-menu component. Call attach()
 * for each menu button as the list is built, then endRender() once, so a menu
 * that was open stays open across a redraw. items = [{label, icon, onClick,
 * danger}]; `label` and `icon` may be functions, read each time the menu opens.
 */
export function rowMenus() {
  const menus = createRowMenu();
  return {
    attach(key, anchor, items) {
      const menu = menus.attach(key, anchor, items.map((it) => ({
        label: it.label, glyph: it.icon, danger: it.danger, onTap: it.onClick, dataset: { track: 'row-menu.item' },
      })));
      menu.dataset.surface = 'dialog.row-menu';
    },
    endRender: () => menus.endRender(),
  };
}
