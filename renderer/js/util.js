// Small helpers for DOM and formatting.

// Escapes text for insertion into HTML (also inside attribute values).
export function esc(text) {
  return String(text ?? '').replace(/[&<>"']/g, (c) => ({
    '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;',
  }[c]));
}

// Creates a DOM element from an HTML string (the first element of it).
export function h(html) {
  const t = document.createElement('template');
  t.innerHTML = html.trim();
  return t.content.firstElementChild;
}

// Shorthands for querySelector/querySelectorAll (the latter as array).
export function $(sel, root = document) { return root.querySelector(sel); }
export function $$(sel, root = document) { return [...root.querySelectorAll(sel)]; }

// Seconds → "3:05" or "1:02:05"; unknown/invalid durations → "–:––".
export function formatDuration(seconds) {
  if (seconds == null || Number.isNaN(seconds) || seconds < 0 || !Number.isFinite(seconds)) return '–:––';
  const s = Math.floor(seconds);
  const hh = Math.floor(s / 3600);
  const mm = Math.floor((s % 3600) / 60);
  const ss = String(s % 60).padStart(2, '0');
  return hh ? `${hh}:${String(mm).padStart(2, '0')}:${ss}` : `${mm}:${ss}`;
}

// Calls `fn` only after `ms` milliseconds without further calls (e.g. search while typing).
export function debounce(fn, ms) {
  let t = null;
  return (...args) => { clearTimeout(t); t = setTimeout(() => fn(...args), ms); };
}

// Shuffled copy of a list (Fisher–Yates).
export function shuffled(list) {
  const a = [...list];
  for (let i = a.length - 1; i > 0; i -= 1) {
    const j = Math.floor(Math.random() * (i + 1));
    [a[i], a[j]] = [a[j], a[i]];
  }
  return a;
}

// Placeholder icon per item kind (shown when there is no cover).
export const KIND_ICON = {
  audio: 'music', video: 'video', dvd: 'disc', bluray: 'disc', cd: 'disc', tv: 'tv', radio: 'radio', stream: 'radio',
};

// Item kinds played by the video engine (<video> element); all others go to libmpv.
export const VIDEO_KINDS = new Set(['video', 'tv', 'dvd', 'bluray']);

// Language codes: ISO 639-2 (three letters, as in many video files) → ISO 639-1 (as on DVDs)
const LANG3 = { deu: 'de', ger: 'de', eng: 'en', fra: 'fr', fre: 'fr', spa: 'es', ita: 'it', nld: 'nl', dut: 'nl',
  pol: 'pl', por: 'pt', tur: 'tr', rus: 'ru', jpn: 'ja', zho: 'zh', chi: 'zh', swe: 'sv', dan: 'da', nor: 'no',
  fin: 'fi', ces: 'cs', cze: 'cs', hun: 'hu', gre: 'el', ell: 'el' };

// Normalised two-letter language code of a track ('' if unknown).
export function langCode(lang) {
  const l = (lang || '').toLowerCase();
  return LANG3[l] || (l.length === 2 ? l : '');
}

// German name of a language code ("de" → "Deutsch"); the code itself if unknown.
const LANGUAGE_NAMES = typeof Intl.DisplayNames === 'function' ? new Intl.DisplayNames(['de'], { type: 'language' }) : null;
export function languageName(lang) {
  const code = langCode(lang) || lang;
  if (!code) return '';
  try { return LANGUAGE_NAMES?.of(code) || code; } catch (_) { return code; }
}
