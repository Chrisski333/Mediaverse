// Reusable building blocks: table, cover, grid, menus, dialogs, notifications.
// All UI is built from HTML strings (escaped with esc()) and plain DOM APIs.
import { icon } from './icons.js';
import { esc, h, KIND_ICON } from './util.js';
import { mediaUrl } from './api.js';

// ------------------------------------------------------------------ cover

// HTML of a cover image, or of a placeholder icon for the item kind if there is no image.
// `data-ph` names the placeholder icon used if the image fails to load (see below).
export function coverHtml(path, kind = 'music', cls = 'cover', size = null) {
  const style = size ? ` style="width:${size}px;height:${size}px"` : '';
  const ic = KIND_ICON[kind] || kind;
  if (path) {
    return `<img class="${cls}" src="${esc(mediaUrl(path))}"${style} loading="lazy" alt="" data-ph="${esc(ic)}">`;
  }
  return `<div class="cover-ph ${cls}"${style}>${icon(ic)}</div>`;
}

// The CSP does not allow inline handlers (onerror="…"), so image errors are handled
// globally: a broken cover is replaced by its placeholder (capture phase, because
// "error" events of images do not bubble).
document.addEventListener('error', (e) => {
  const img = e.target;
  if (!(img instanceof HTMLImageElement) || !img.dataset.ph) return;
  const ph = document.createElement('div');
  ph.className = `cover-ph ${img.className}`;
  ph.style.cssText = img.style.cssText;
  ph.innerHTML = icon(img.dataset.ph);
  img.replaceWith(ph);
}, true);

// ------------------------------------------------------------------ virtualised table

// Table that renders only the visible rows (plus a margin), so that libraries with
// tens of thousands of tracks scroll smoothly. Rows are absolutely positioned inside
// a spacer whose height corresponds to all rows.
//
// columns: [{ key, label, width, num, nosort, render(row, i), sort(row) }]
// onActivate(rows, index)          – double click / Enter
// onContext(selectedRows, indices, event) – context menu
// isPlaying(row)                   – marks the row that is currently playing
export class VirtualTable {
  constructor({ columns, rowHeight = 32, onActivate, onContext, isPlaying, sortable = true, className = '', parentOf = null }) {
    this.columns = columns;
    this.rowHeight = rowHeight;
    this.onActivate = onActivate;
    this.onContext = onContext;
    this.isPlaying = isPlaying || (() => false);
    this.sortable = sortable;
    // Tree rows (e.g. the streams below an expanded station): parentOf(row) returns the
    // row a child belongs to; sorting then moves children together with their parent.
    this.parentOf = parentOf;
    this.rows = [];
    this.selection = new Set();   // indices of selected rows
    this.anchor = null;           // start of a Shift selection / keyboard cursor
    this.sortKey = null;
    this.sortDesc = false;
    this.el = h(`<div class="vtable ${className}"><div class="thead"></div><div class="body" tabindex="0"><div class="spacer"></div></div></div>`);
    this.head = this.el.querySelector('.thead');
    this.body = this.el.querySelector('.body');
    this.spacer = this.el.querySelector('.spacer');
    const template = columns.map((c) => c.width || '1fr').join(' ');
    this.head.style.gridTemplateColumns = template;
    this.template = template;
    this.head.innerHTML = columns.map((c) => `<div class="${c.num ? 'num' : ''}" data-key="${c.key}">${esc(c.label)}</div>`).join('');
    if (sortable) {
      // Click on a column header: sort by it, a second click reverses the order
      this.head.addEventListener('click', (e) => {
        const key = e.target.closest('[data-key]')?.dataset.key;
        const col = columns.find((c) => c.key === key);
        if (!col || col.nosort) return;
        this.sortDesc = this.sortKey === key ? !this.sortDesc : false;
        this.sortKey = key;
        this.applySort();
      });
    }
    this.body.addEventListener('scroll', () => this.render());
    new ResizeObserver(() => this.render()).observe(this.body);
    this.body.addEventListener('mousedown', (e) => this.onMouse(e));
    this.body.addEventListener('dblclick', (e) => {
      const i = this.indexFromEvent(e);
      if (i != null && this.onActivate && !e.target.closest('input, button')) this.onActivate(this.rows, i);
    });
    this.body.addEventListener('contextmenu', (e) => {
      const i = this.indexFromEvent(e);
      if (i == null) return;
      e.preventDefault();
      if (!this.selection.has(i)) { this.selection = new Set([i]); this.anchor = i; this.render(); }
      if (this.onContext) this.onContext(this.selectedRows(), [...this.selection].sort((a, b) => a - b), e);
    });
    this.body.addEventListener('keydown', (e) => this.onKey(e));
  }

  // Replaces the rows (clears the selection; keeps the current sort order).
  setRows(rows, keepSort = true) {
    this.rows = [...rows];
    this.selection.clear();
    this.anchor = null;
    if (keepSort && this.sortKey) this.applySort(false);
    this.spacer.style.height = `${this.rows.length * this.rowHeight}px`;
    this.render(true);
  }

  // Sorts by sortKey; empty values always go to the end, strings are compared
  // naturally in German ("Titel 2" before "Titel 10", case-insensitive).
  applySort(rerender = true) {
    const col = this.columns.find((c) => c.key === this.sortKey);
    if (!col) return;
    const val = col.sort || ((r) => r[col.key]);
    const dir = this.sortDesc ? -1 : 1;
    const compare = (a, b) => {
      const va = val(a); const vb = val(b);
      if (va == null || va === '') return 1;
      if (vb == null || vb === '') return -1;
      if (typeof va === 'string') return va.localeCompare(vb, 'de', { sensitivity: 'base', numeric: true }) * dir;
      return (va - vb) * dir;
    };
    if (this.parentOf) {
      // sort the top-level rows only; children follow their parent in their own order
      const children = new Map();
      const top = [];
      for (const r of this.rows) {
        const p = this.parentOf(r);
        if (p) { if (!children.has(p)) children.set(p, []); children.get(p).push(r); } else top.push(r);
      }
      top.sort(compare);
      this.rows = top.flatMap((r) => [r, ...(children.get(r) || [])]);
    } else {
      this.rows.sort(compare);
    }
    for (const d of this.head.children) {
      d.classList.toggle('sorted', d.dataset.key === this.sortKey);
      d.classList.toggle('desc', d.dataset.key === this.sortKey && this.sortDesc);
    }
    if (rerender) { this.selection.clear(); this.render(true); }
  }

  // Selected rows in table order.
  selectedRows() {
    return [...this.selection].sort((a, b) => a - b).map((i) => this.rows[i]);
  }

  // Row index of the element an event happened on (null outside rows).
  indexFromEvent(e) {
    const row = e.target.closest('.row');
    return row ? Number(row.dataset.i) : null;
  }

  // Selection like in a file manager: click, Shift+click (range), Ctrl/Cmd+click (toggle).
  onMouse(e) {
    if (e.button !== 0 || e.target.closest('input, select, button')) return;
    const i = this.indexFromEvent(e);
    if (i == null) return;
    if (e.shiftKey && this.anchor != null) {
      const [a, b] = [Math.min(this.anchor, i), Math.max(this.anchor, i)];
      this.selection = new Set(Array.from({ length: b - a + 1 }, (_, k) => a + k));
    } else if (e.ctrlKey || e.metaKey) {
      if (this.selection.has(i)) this.selection.delete(i); else this.selection.add(i);
      this.anchor = i;
    } else {
      this.selection = new Set([i]);
      this.anchor = i;
    }
    this.render();
  }

  // Keyboard: arrow keys move the selection, Enter plays, Ctrl/Cmd+A selects all.
  onKey(e) {
    if (e.target.closest('input')) return;
    const n = this.rows.length;
    if (!n) return;
    const cur = this.anchor ?? -1;
    if (e.key === 'ArrowDown' || e.key === 'ArrowUp') {
      e.preventDefault();
      e.stopPropagation();
      const next = Math.max(0, Math.min(n - 1, cur + (e.key === 'ArrowDown' ? 1 : -1)));
      this.selection = new Set([next]);
      this.anchor = next;
      this.scrollTo(next);
      this.render();
    } else if (e.key === 'Enter' && this.selection.size && this.onActivate) {
      this.onActivate(this.rows, Math.min(...this.selection));
    } else if ((e.key === 'a' || e.key === 'A') && (e.ctrlKey || e.metaKey)) {
      e.preventDefault();
      this.selection = new Set(this.rows.map((_, k) => k));
      this.render();
    }
  }

  // Scrolls just enough to make row i visible.
  scrollTo(i) {
    const top = i * this.rowHeight;
    const b = this.body;
    if (top < b.scrollTop) b.scrollTop = top;
    else if (top + this.rowHeight > b.scrollTop + b.clientHeight) b.scrollTop = top + this.rowHeight - b.clientHeight;
  }

  // Renders the visible rows. The HTML is only rebuilt when the visible range changes
  // (or with `force`/after refresh()); otherwise only the state classes are updated.
  render(force = false) {
    const b = this.body;
    const first = Math.max(0, Math.floor(b.scrollTop / this.rowHeight) - 10);
    const last = Math.min(this.rows.length, Math.ceil((b.scrollTop + b.clientHeight) / this.rowHeight) + 10);
    const key = `${first}:${last}`;
    if (!force && key === this.lastKey && !this.dirty) {
      this.updateClasses();
      return;
    }
    this.lastKey = key;
    this.dirty = false;
    const parts = [];
    for (let i = first; i < last; i += 1) {
      const row = this.rows[i];
      const cells = this.columns.map((c) => {
        const content = c.render ? c.render(row, i) : esc(row[c.key] ?? '');
        return `<div class="c-${c.key} ${c.num ? 'num' : ''}">${content}</div>`;
      }).join('');
      parts.push(`<div class="row" data-i="${i}" style="top:${i * this.rowHeight}px;grid-template-columns:${this.template}">${cells}</div>`);
    }
    this.spacer.innerHTML = parts.join('');
    this.spacer.style.height = `${this.rows.length * this.rowHeight}px`;
    this.updateClasses();
  }

  // Updates the "selected" and "playing" classes of the rendered rows.
  updateClasses() {
    for (const el of this.spacer.children) {
      const i = Number(el.dataset.i);
      el.classList.toggle('selected', this.selection.has(i));
      el.classList.toggle('playing', !!this.isPlaying(this.rows[i]));
    }
  }

  // Re-renders the visible rows (e.g. after row data changed).
  refresh() { this.dirty = true; this.render(); }
}

// ------------------------------------------------------------------ grid

// Grid of cards (albums, artists, stations …): items are { title, subtitle, image, icon }.
// onOpen(item) on click, onPlay(item) via the play button on the cover, onContext(item, event).
export function renderGrid(container, items, { wide = false, onOpen, onPlay, onContext } = {}) {
  container.className = `grid${wide ? ' wide' : ''}${container.classList.contains('row-scroll') ? ' row-scroll' : ''}`;
  container.innerHTML = items.map((it, i) => `
    <div class="card" data-i="${i}" title="${esc(it.title)}">
      <div class="art">${it.image ? `<img src="${esc(it.image.startsWith('http') ? it.image : mediaUrl(it.image))}" loading="lazy" alt="" data-ph="${esc(it.icon || 'album')}">`
        : `<div class="ph">${icon(it.icon || 'album')}</div>`}
        ${onPlay ? `<button class="play-overlay" data-play="${i}" title="Abspielen">${icon('play')}</button>` : ''}</div>
      <div class="t">${esc(it.title)}</div><div class="s">${esc(it.subtitle || '')}</div>
    </div>`).join('');
  container.onclick = (e) => {
    const p = e.target.closest('[data-play]');
    if (p) { e.stopPropagation(); onPlay(items[Number(p.dataset.play)]); return; }
    const card = e.target.closest('.card');
    if (card && onOpen) onOpen(items[Number(card.dataset.i)]);
  };
  container.oncontextmenu = (e) => {
    const card = e.target.closest('.card');
    if (card && onContext) { e.preventDefault(); onContext(items[Number(card.dataset.i)], e); }
  };
}

// ------------------------------------------------------------------ context menu

let openMenus = [];   // open menu levels (main menu and submenus)

// Closes all open menus.
export function closeMenus() {
  for (const m of openMenus) m.remove();
  openMenus = [];
}

// Shows a context menu at (x, y). items: { label, action, submenu, checked, disabled },
// 'sep' for a separator; falsy entries are skipped (handy for conditional items).
// The menu is moved inside the window if it would overflow.
export function showMenu(items, x, y, level = 0) {
  if (level === 0) closeMenus();
  const menu = h('<div class="menu"></div>');
  items.forEach((it, idx) => {
    if (it === 'sep') { menu.appendChild(h('<div class="sep"></div>')); return; }
    if (!it) return;
    const el = h(`<div class="mi${it.submenu ? ' sub' : ''}${it.checked ? ' checked' : ''}${it.disabled ? ' disabled' : ''}" data-idx="${idx}">${esc(it.label)}</div>`);
    if (it.submenu) {
      el.addEventListener('mouseenter', () => {
        openMenus.slice(level + 1).forEach((m) => m.remove());
        openMenus = openMenus.slice(0, level + 1);
        const r = el.getBoundingClientRect();
        showMenu(it.submenu, r.right - 4, r.top - 4, level + 1);
      });
    } else {
      el.addEventListener('mouseenter', () => {
        openMenus.slice(level + 1).forEach((m) => m.remove());
        openMenus = openMenus.slice(0, level + 1);
      });
      el.addEventListener('click', () => { closeMenus(); it.action?.(); });
    }
    menu.appendChild(el);
  });
  document.body.appendChild(menu);
  openMenus.push(menu);
  const r = menu.getBoundingClientRect();
  menu.style.left = `${Math.min(x, window.innerWidth - r.width - 4)}px`;
  menu.style.top = `${Math.min(y, window.innerHeight - r.height - 4)}px`;
  return menu;
}

// Close menus on a click outside, Escape or when the window loses focus
document.addEventListener('mousedown', (e) => { if (!e.target.closest('.menu')) closeMenus(); }, true);
document.addEventListener('keydown', (e) => { if (e.key === 'Escape') closeMenus(); });
window.addEventListener('blur', closeMenus);

// Opens the menu returned by itemsFn() below a button.
export function menuButton(button, itemsFn) {
  button.addEventListener('click', (e) => {
    e.stopPropagation();
    const r = button.getBoundingClientRect();
    showMenu(itemsFn(), r.left, r.bottom + 2);
  });
}

// ------------------------------------------------------------------ dialogs

// Modal dialog; resolves with the value of the button pressed (null on Escape or a
// click on the backdrop). Buttons: { label, primary, value, collect(bodyEl) } – collect
// reads form values from the dialog. Enter triggers the primary button (except in
// text areas). onOpen(bodyEl, close) runs after the dialog was added.
export function modal({ title, body, buttons = [], large = false, onOpen }) {
  return new Promise((resolve) => {
    const back = h(`<div class="modal-back"><div class="modal${large ? ' large' : ''}" role="dialog">
      <header>${esc(title)}</header><div class="body"></div><footer></footer></div></div>`);
    const bodyEl = back.querySelector('.body');
    if (typeof body === 'string') bodyEl.innerHTML = body; else if (body) bodyEl.appendChild(body);
    const footer = back.querySelector('footer');
    const close = (value) => { back.remove(); document.removeEventListener('keydown', onKey, true); resolve(value); };
    buttons.forEach((b) => {
      const btn = h(`<button class="btn${b.primary ? ' primary' : ''}">${esc(b.label)}</button>`);
      btn.addEventListener('click', () => close(b.value !== undefined ? b.value : (b.collect ? b.collect(bodyEl) : b.label)));
      footer.appendChild(btn);
    });
    const onKey = (e) => {
      if (e.key === 'Escape') { e.stopPropagation(); close(null); }
      if (e.key === 'Enter' && !e.target.closest('textarea')) {
        const primary = buttons.find((b) => b.primary);
        if (primary) { e.preventDefault(); e.stopPropagation(); close(primary.collect ? primary.collect(bodyEl) : primary.value); }
      }
    };
    document.addEventListener('keydown', onKey, true);
    back.addEventListener('mousedown', (e) => { if (e.target === back) close(null); });
    document.getElementById('overlay-root').appendChild(back);
    onOpen?.(bodyEl, close);
    const first = bodyEl.querySelector('input, select');
    if (first) { first.focus(); if (first.select) first.select(); }
  });
}

// Text input dialog; resolves with the entered text or null.
export function prompt(title, label, value = '', placeholder = '') {
  return modal({
    title,
    body: `<label class="field">${esc(label)}</label><input type="text" value="${esc(value)}" placeholder="${esc(placeholder)}">`,
    buttons: [{ label: 'Abbrechen', value: null },
      { label: 'OK', primary: true, collect: (b) => b.querySelector('input').value.trim() || null }],
  });
}

// Yes/no dialog; resolves with true or false.
export function confirmDialog(title, text, okLabel = 'OK') {
  return modal({
    title, body: `<p>${esc(text)}</p>`,
    buttons: [{ label: 'Abbrechen', value: false }, { label: okLabel, primary: true, value: true }],
  });
}

// ------------------------------------------------------------------ notifications

let toastTimer = null;
// Short notification at the bottom of the window; errors stay longer.
// action: optional button in the notification, e.g. { label: 'Im Ordner anzeigen', run: () => … }
export function toast(text, isError = false, action = null) {
  const el = document.getElementById('toast');
  el.textContent = text;
  if (action) {
    const btn = document.createElement('button');
    btn.className = 'btn link toast-action';
    btn.textContent = action.label;
    btn.addEventListener('click', () => { el.hidden = true; action.run(); });
    el.append(' ', btn);
  }
  el.classList.toggle('error', isError);
  el.hidden = false;
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => { el.hidden = true; }, isError ? 7000 : (action ? 8000 : 3500));
}

// Placeholder for empty pages (icon, heading, text and optional buttons).
export function emptyState(iconName, title, text, buttons = []) {
  const el = h(`<div class="empty">${icon(iconName)}<h2>${esc(title)}</h2><p>${esc(text)}</p><div class="actions"></div></div>`);
  const row = el.querySelector('.actions');
  for (const b of buttons) {
    const btn = h(`<button class="btn${b.primary ? ' primary' : ''}">${esc(b.label)}</button>`);
    btn.addEventListener('click', b.action);
    row.appendChild(btn);
  }
  return el;
}

// Loading indicator with text.
export function loadingState(text = 'Wird geladen …') {
  return h(`<div class="empty"><div class="spinner"></div><p>${esc(text)}</p></div>`);
}

// Page header with title, subtitle and a button area; returns helpers to change them.
export function pageHeader(title, sub = '') {
  const el = h(`<div class="page-header"><div class="titles"><h1 class="page-title">${esc(title)}</h1>
    <div class="page-sub">${esc(sub)}</div></div><div class="actions"></div></div>`);
  return {
    el,
    setTitle: (t) => { el.querySelector('.page-title').textContent = t; },
    setSub: (t) => { el.querySelector('.page-sub').textContent = t; },
    button(label, iconName, { primary = false, onClick } = {}) {
      const b = h(`<button class="btn${primary ? ' primary' : ''}">${iconName ? icon(iconName) : ''}<span>${esc(label)}</span></button>`);
      if (onClick) b.addEventListener('click', onClick);
      el.querySelector('.actions').appendChild(b);
      return b;
    },
    add(node) { el.querySelector('.actions').appendChild(node); return node; },
  };
}
