// Settings → Data structure: how the app's own SQLite files are built. The rows and the sheet are
// the vendored data-structure's (GET /api/schema: structure only, never a row of data). The group is
// built once and re-appended on every redraw of the page, so its rows survive a Settings save; it is
// read when Settings opens, never polled.

import { initDataStructure } from '/static/_vendored/data/data-structure/data-structure.js';
import { settingsGroup } from '/static/js/views/settings-rows.js';

let nodes = null; // the group's label, card and footnote
let structure = null;

/**
 * Copy from inside the open sheet. Over plain HTTP the browser has no clipboard API, and the page
 * behind a modal is inert, so the selection fallback has to live in the dialog.
 */
async function copyText(text) {
  try {
    await navigator.clipboard.writeText(text);
    return;
  } catch (e) { /* no clipboard API here, or it refused: copy a selection instead */ }
  // untracked-control-exempt: a throwaway copy buffer, never seen or tapped
  const area = document.createElement('textarea');
  area.value = text;
  area.setAttribute('readonly', '');
  area.setAttribute('aria-hidden', 'true');
  area.style.cssText = 'position:fixed;top:0;left:0;width:1px;height:1px;opacity:0;';
  const previous = document.activeElement;
  (document.querySelector('.data-structure-sheet') || document.body).appendChild(area);
  try {
    area.focus();
    area.select();
    area.setSelectionRange(0, text.length);
    if (!document.execCommand('copy')) throw new Error('the browser blocked the clipboard');
  } finally {
    area.remove();
    if (previous) previous.focus();
  }
}

function build() {
  if (structure) return;
  const { frag, card } = settingsGroup('data-structure', 'Data structure');
  card.id = 'dataStructure';
  card.dataset.surface = 'settings.data-structure';
  nodes = [...frag.childNodes];
  structure = initDataStructure(card, { copyText });
}

/** The group, ready to append (again after each redraw). */
export function dataStructureGroup() {
  build();
  const frag = document.createDocumentFragment();
  frag.append(...nodes);
  return frag;
}

/** Read the databases again: what opening Settings does. */
export function refreshDataStructure() {
  build();
  structure.refresh();
}
