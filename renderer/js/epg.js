// Programme guide (EPG): queries and display.
//
// The backend loads XMLTV sources in the background; the station lists show the
// current programme ("now") and the schedule dialog lists everything known for a
// station. Stations are matched by their EPG ID (tvg-id) or name.
import * as api from './api.js';
import { modal, toast } from './components.js';
import { esc, h } from './util.js';

// Unix time → "20:15" (German time format).
export function fmtTime(ts) {
  return new Date(ts * 1000).toLocaleTimeString('de-DE', { hour: '2-digit', minute: '2-digit' });
}

// Unix time → "Donnerstag, 3. Dezember" (day headings in the schedule).
function fmtDay(ts) {
  return new Date(ts * 1000).toLocaleDateString('de-DE', { weekday: 'long', day: 'numeric', month: 'long' });
}

// One-line text for station lists: current programme, or the next one with its start time.
export function nowText(info) {
  if (!info?.now) return info?.next ? `ab ${fmtTime(info.next.start)} ${info.next.title}` : '';
  return `${fmtTime(info.now.start)} ${info.now.title}`;
}

// Longer text (tooltip/now playing): current programme with end time and the next one.
export function detailText(info) {
  if (!info) return '';
  const parts = [];
  if (info.now) parts.push(`Jetzt: ${fmtTime(info.now.start)}–${fmtTime(info.now.stop)} ${info.now.title}`);
  if (info.next) parts.push(`Danach: ${fmtTime(info.next.start)} ${info.next.title}`);
  return parts.join(' · ');
}

// Now/next information for several stations; the result is keyed by stream URL.
// At most 800 stations are sent to keep the request small.
export function fetchNow(country, stations) {
  return api.post('/api/epg/now', {
    country,
    stations: stations.slice(0, 800).map((s) => ({ url: s.url, name: s.name || s.title || '', epg_id: s.epg_id || '' })),
  });
}

// Shows the schedule of a station in a dialog (scrolled to the current programme).
export async function showSchedule(station) {
  let data;
  try {
    data = await api.get('/api/epg/schedule', { epg_id: station.epg_id || '', name: station.name || station.title || '' });
  } catch (err) {
    toast(err.message, true);
    return;
  }
  const now = Date.now() / 1000;
  let lastDay = '';
  const rows = data.programmes.map((p) => {
    const day = fmtDay(p.start);
    const header = day !== lastDay ? `<div class="epg-day">${esc(day)}</div>` : '';
    lastDay = day;
    const current = p.start <= now && now < p.stop;
    return `${header}<div class="epg-row${current ? ' current' : ''}${p.stop < now ? ' past' : ''}">
      <div class="epg-time">${fmtTime(p.start)}</div>
      <div class="epg-text"><div class="epg-title">${esc(p.title)}${p.subtitle ? ` <span class="dim">– ${esc(p.subtitle)}</span>` : ''}</div>
      ${p.desc ? `<div class="epg-desc">${esc(p.desc)}</div>` : ''}</div></div>`;
  }).join('');
  modal({
    title: `Programm: ${station.name || station.title || data.channel_name}`,
    body: h(`<div class="epg-list">${rows || '<p class="hint">Keine Sendungen im Zeitraum.</p>'}</div>`),
    large: true,
    buttons: [{ label: 'Schließen', primary: true }],
    onOpen: (body) => body.querySelector('.epg-row.current')?.scrollIntoView({ block: 'center' }),
  });
}
