// What both phone pages (play.js, form.js) need identically. Participant text reaches innerHTML only
// through `esc`, the XSS guard, so there is one copy of it.

export const esc = (s) => String(s ?? '').replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' })[c]);

export const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
