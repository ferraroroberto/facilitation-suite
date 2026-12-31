// Editor dialogs (vendored modal contract), a confirm dialog and the row menus.
// Never window.confirm/prompt: native browser dialogs block the page.

import { createRowMenu } from '/static/_vendored/controls/row-menu/row-menu.js';
import { icon } from '/static/_vendored/shell/icons/icons.js';
import { esc } from '/static/js/ui.js';
import { fieldRow, rowGroup } from '/static/js/row-fields.js';

/** One dialog field's control: a picker, a multi-line box, or a one-line input. */
function control(f) {
  const el = document.createElement(f.type === 'select' ? 'select' : f.type === 'textarea' ? 'textarea' : 'input');
  el.id = 'f-' + f.name;
  el.name = f.name;
  if (f.type === 'select') {
    el.dataset.track = 'dialog.field-select';
    f.options.forEach((o) => el.add(new Option(o.label, o.value, false, String(o.value) === String(f.value))));
    return el;
  }
  if (f.placeholder) el.placeholder = f.placeholder;
  if (f.required) el.required = true;
  if (f.type === 'textarea') { el.className = 'input'; el.rows = 3; el.value = f.value || ''; return el; }
  // a number is text with a keypad: type="number" changes its value on a wheel scroll
  el.type = f.type === 'number' ? 'text' : f.type || 'text';
  if (f.type === 'number') el.inputMode = f.decimal ? 'decimal' : 'numeric';
  el.value = f.value == null ? '' : f.value;
  return el;
}

/** Why a number field is refused, or '' when it is empty or in range. */
function numberError(f, text) {
  const typed = text.trim().replace(',', '.');
  if (typed === '') return '';
  const n = Number(typed);
  const min = f.min == null ? -Infinity : f.min;
  const max = f.max == null ? Infinity : f.max;
  if (!Number.isFinite(n) || (!f.decimal && !Number.isInteger(n))) return f.decimal ? 'Enter a number' : 'Enter a whole number';
  if (n < min || n > max) return f.max == null ? `Enter ${min} or more` : `Enter a number from ${min} to ${max}`;
  return '';
}

/** The fields as borderless rows in one group, each hint under it; a multi-line box keeps its label above. */
function drawFields(host, fields) {
  const rows = [];
  const flush = () => { if (rows.length) host.appendChild(rowGroup(...rows.splice(0))); };
  const after = (className, text) => host.appendChild(Object.assign(document.createElement('p'), { className, textContent: text }));
  fields.forEach((f) => {
    const el = control(f);
    if (f.type === 'textarea') {
      flush();
      const label = document.createElement('label');
      label.className = 'field';
      label.append(Object.assign(document.createElement('span'), { textContent: f.label }), el);
      host.appendChild(label);
    } else {
      const row = fieldRow(f.label, el);
      rows.push(row);
      if (f.type === 'number') {
        const error = Object.assign(document.createElement('span'), { className: 'row-control-error', hidden: true });
        error.setAttribute('role', 'alert');
        row.appendChild(error);
        el.addEventListener('input', () => {
          const why = numberError(f, el.value);
          el.setCustomValidity(why);
          el.setAttribute('aria-invalid', String(!!why));
          error.textContent = why;
          error.hidden = !why;
        });
      }
    }
    if (f.hint) { flush(); after('dialog-hint', f.hint); }
  });
  flush();
}

/**
 * An editor <dialog>: fields = [{name, label, type, value, placeholder, hint, options, decimal, min, max}].
 * Resolves with {name: value} on Save, or null when dismissed (Escape, ×, backdrop).
 */
export function formDialog({ title, fields, saveLabel = 'Save', wide = false }) {
  return new Promise((resolve) => {
    const dlg = document.createElement('dialog');
    dlg.className = 'detail-dialog' + (wide ? ' dialog-wide' : '');
    dlg.dataset.trackView = 'dialog.form';
    dlg.dataset.surface = 'dialog.form';
    dlg.innerHTML =
      `<form class="detail-card" method="dialog">` +
      `<div class="detail-header"><h2>${esc(title)}</h2>` +
      `<button type="button" class="icon-button detail-close" aria-label="Close" data-close data-track="dialog.form-close">${icon('x')}</button></div>` +
      `<div class="dialog-fields"></div>` +
      `<div class="detail-actions"><button type="submit" class="button-primary detail-save-btn" data-track="dialog.form-save">${esc(saveLabel)}</button></div>` +
      `</form>`;
    document.body.appendChild(dlg);
    drawFields(dlg.querySelector('.dialog-fields'), fields);
    const form = dlg.querySelector('form');
    const save = dlg.querySelector('.detail-save-btn');
    const validate = () => { save.disabled = !form.checkValidity(); };
    form.addEventListener('input', validate);
    validate();
    let result = null;
    form.addEventListener('submit', (e) => {
      e.preventDefault();
      result = {};
      fields.forEach((f) => {
        const { value } = form.elements[f.name];
        result[f.name] = f.type === 'number' ? value.trim().replace(',', '.') : value;
      });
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
