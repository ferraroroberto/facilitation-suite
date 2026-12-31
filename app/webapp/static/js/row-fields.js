// The app's fields as rows of the vendored row-control component: label on the left, the value
// as muted text on the right, the whole row the target. These builders only write the component's
// markup around a field the caller already made; nothing here restyles it.

import { icon } from '/static/_vendored/shell/icons/icons.js';

const PICKED = ['datetime-local', 'date', 'time'];

const span = (className, text) => Object.assign(document.createElement('span'), { className, textContent: text });
const glyph = (name) => {
  const t = document.createElement('template');
  t.innerHTML = icon(name, 'settings-row-chevron');
  return t.content.firstElementChild;
};

/** A click on the row or the field opens the native picker; the keyboard still types into it. */
export function opensPicker(row, input) {
  row.addEventListener('click', (e) => {
    if (e.target.closest('button')) return;
    try { input.showPicker(); } catch (_) { input.focus(); }  // an engine without showPicker
  });
}

/**
 * One field as a row. A `<select>` becomes the picker row; a text, password or date input the
 * text row. `unit` draws it as a number with its unit after it. `className` adds the app's own
 * hooks.
 */
export function fieldRow(label, control, { unit = null, className = '' } = {}) {
  const row = document.createElement('label');
  row.className = `settings-row row-control ${className}`.trim();
  row.appendChild(span('settings-row-label', label));
  control.classList.remove('input', 'input-native', 'select-native');
  if (!control.getAttribute('aria-label')) control.setAttribute('aria-label', label);
  if (control.tagName === 'SELECT') {
    control.classList.add('settings-row-select');
    row.append(control, glyph('chevron-down'));
  } else if (unit !== null) {
    control.classList.add('settings-row-input');
    const number = span('settings-row-number', '');
    number.append(control, span('settings-row-unit', unit));
    row.appendChild(number);
  } else {
    control.classList.add('row-control-input');
    row.appendChild(control);
    if (PICKED.includes(control.type)) {
      row.appendChild(glyph('calendar-days'));
      opensPicker(row, control);
    }
  }
  return row;
}

/** A run of rows in the component's hairline box; `edit` is the surface where nearly every row is a field. */
export function rowGroup(...rows) {
  const group = document.createElement('div');
  group.className = 'row-control-group';
  group.dataset.rowSurface = 'edit';
  group.append(...rows);
  return group;
}
