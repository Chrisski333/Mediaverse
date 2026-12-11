// Settings dialog.
//
// One dialog with tabs (library folders, appearance, CD ripping, programme guide,
// recordings, hidden stations). Form fields are bound to setting keys via data-k attributes; on
// "Übernehmen" (apply) all values are collected and sent to the backend at once.
import * as api from './api.js';
import { modal } from './components.js';
import { icon } from './icons.js';
import { esc, h, languageName } from './util.js';

// Languages offered for the preferred audio/subtitle track
const LANGS = ['de', 'en', 'fr', 'es', 'it', 'nl', 'pl', 'pt', 'tr', 'ru', 'sv', 'da', 'ja'];

// Opens the dialog; `ctx` is the page context of app.js (state, applyTheme, refreshLibrary).
export async function openSettings(ctx) {
  const st = ctx.state;
  const s = st.settings;
  const folders = [...(s.library_folders || [])];
  // hidden stations/streams (see pages/streams.js); removed entries are shown again
  const hiddenStations = [...(s.hidden_stations || [])];
  const hiddenStreams = [...(s.hidden_streams || [])];
  let defaults = { ...(s.station_defaults || {}) };
  const body = h(`<div>
    <div class="tabs" style="padding:0 0 8px">
      <button class="tab active" data-t="lib">Mediathek</button><button class="tab" data-t="play">Darstellung &amp; Sprache</button>
      <button class="tab" data-t="rip">CD rippen</button><button class="tab" data-t="epg">Programmführer</button><button class="tab" data-t="rec">Mitschnitte &amp; Downloads</button>
      <button class="tab" data-t="stations">Sender</button></div>
    <div data-p="stations" hidden>
      <p class="hint">Ausgeblendete Sender und Streams erscheinen nicht in den Senderlisten von Radio und Fernsehen.
        Ausblenden lassen sie sich dort über das Kontextmenü (rechte Maustaste).</p>
      <label class="field">Ausgeblendete Sender</label>
      <div class="hidden-list" data-l="stations"></div>
      <label class="field">Ausgeblendete Streams</label>
      <div class="hidden-list" data-l="streams"></div>
      <div class="actions" style="justify-content:flex-start;margin-top:12px">
        <button class="btn" data-a="show-all">Alle wieder anzeigen</button>
        <button class="btn" data-a="reset-defaults">Standard-Streams zurücksetzen (<span class="def-count"></span>)</button></div>
    </div>
    <div data-p="lib">
      <p class="hint">Diese Ordner werden nach Musik und Videos durchsucht:</p>
      <div class="folder-list"></div>
      <div class="actions" style="justify-content:flex-start;margin-top:8px">
        <button class="btn" data-a="add">${icon('add')}Ordner hinzufügen …</button>
        <button class="btn" data-a="remove">Entfernen</button></div>
    </div>
    <div data-p="play" hidden>
      <label class="field">Erscheinungsbild</label>
      <select data-k="theme"><option value="system">Wie System</option><option value="dark">Dunkel</option><option value="light">Hell</option></select>
      <label class="field">Bevorzugte Tonspur (Videos und DVDs)</label>
      <select data-k="audio_language"><option value="">Wie auf der Disc bzw. in der Datei</option>${LANGS.map((l) => `<option value="${l}">${esc(languageName(l))}</option>`).join('')}</select>
      <label class="field">Untertitel</label>
      <select data-k="subtitle_language"><option value="">Aus</option>${LANGS.map((l) => `<option value="${l}">${esc(languageName(l))}</option>`).join('')}</select>
      <p class="hint">Gibt es die gewählte Sprache nicht, bleibt es bei der ersten Tonspur bzw. ohne Untertitel.
        Während der Wiedergabe lassen sich Ton und Untertitel jederzeit umschalten.</p>
    </div>
    <div data-p="epg" hidden>
      <label class="check"><input type="checkbox" data-k="epg_enabled">Programmführer (EPG) für TV- und Radiosender laden</label>
      <p class="hint">Für Deutschland, Österreich, die Schweiz, das Vereinigte Königreich und Irland werden freie
        XMLTV-Daten (epgshare01) verwendet. M3U-Senderlisten mit eigener EPG-Adresse (x-tvg-url) werden automatisch
        berücksichtigt. Die Daten werden alle 12 Stunden aktualisiert.</p>
      <label class="field">Weitere XMLTV-Quellen (eine Adresse pro Zeile, .xml oder .xml.gz)</label>
      <textarea data-k="epg_sources" rows="4" style="width:100%" spellcheck="false"></textarea>
    </div>
    <div data-p="rec" hidden>
      <label class="field">Ordner für Mitschnitte von Radio- und TV-Sendern</label>
      <div style="display:flex;gap:8px"><input type="text" data-k="record_folder"><button class="btn" data-a="recdir">…</button></div>
      <p class="hint">Mitschnitte starten mit dem Aufnahmeknopf in der Player-Leiste oder der Taste R. Der Stream wird
        ohne Qualitätsverlust gespeichert (Radio meist als MP3/AAC, TV als MPEG-TS). Mitschnitte sind nur für den
        privaten Gebrauch erlaubt; manche Sender schließen Aufnahmen technisch oder rechtlich aus.</p>
      <label class="field">Ordner für Downloads aus Mediatheken und Portalen</label>
      <div style="display:flex;gap:8px"><input type="text" data-k="download_folder"><button class="btn" data-a="dldir">…</button></div>
      <label class="check"><input type="checkbox" data-k="download_add_to_library">Heruntergeladene Dateien zur Mediathek hinzufügen</label>
      <p class="hint">Downloads starten auf der Seite „Mediatheken &amp; Portale“ (Knopf „Herunterladen“ bzw. in den
        Suchergebnissen). Videos werden als MP4 gespeichert, „Nur Ton“ als M4A. Bitte die Nutzungsbedingungen der
        Portale und das Urheberrecht beachten; kopiergeschützte Inhalte lassen sich nicht herunterladen.</p>
    </div>
    <div data-p="rip" hidden>
      <label class="field">Standardformat</label>
      <select data-k="rip_format">${st.rip_formats.map((f) => `<option value="${f.key}">${esc(f.label)}</option>`).join('')}</select>
      <label class="field">Qualität</label>
      <select data-k="rip_quality">${Object.entries(st.rip_qualities).map(([k, v]) => `<option value="${k}">${esc(v)}</option>`).join('')}</select>
      <label class="field">Zielordner</label>
      <div style="display:flex;gap:8px"><input type="text" data-k="rip_folder"><button class="btn" data-a="ripdir">…</button></div>
      <label class="field">Dateiname (Vorlage)</label><input type="text" data-k="rip_template" placeholder="{albumartist}/{album}/{title}">
      <p class="hint">Standard: <code>{albumartist}/{album}/{title}</code> – die Datei heißt wie der Titel.
        Platzhalter: {albumartist} {artist} {album} {title} {track:02d} {year} {genre}; „/“ trennt Ordner.
        Beispiel: <code>{album}/{track:02d} - {title}</code>. In Dateinamen unzulässige Zeichen werden
        automatisch entfernt bzw. durch Leerzeichen ersetzt.</p>
      <label class="check"><input type="checkbox" data-k="musicbrainz_lookup">Titelinformationen automatisch bei MusicBrainz suchen</label>
      <label class="check"><input type="checkbox" data-k="rip_add_to_library">Gerippte Titel zur Mediathek hinzufügen</label>
      <label class="check"><input type="checkbox" data-k="rip_eject_when_done">CD nach dem Rippen auswerfen</label>
    </div></div>`);
  // Library folder list with single selection (for "Entfernen" = remove)
  const list = body.querySelector('.folder-list');
  let selected = -1;
  const renderFolders = () => {
    list.innerHTML = folders.map((f, i) => `<div class="list-item${i === selected ? ' active' : ''}" data-i="${i}">${icon('folder')}<span>${esc(f)}</span></div>`).join('')
      || '<p class="hint" style="padding:8px">Noch keine Ordner.</p>';
  };
  renderFolders();
  // Lists of hidden stations and streams, each entry with a "show again" button
  const kindLabel = (k) => (k === 'tv' ? 'Fernsehen' : 'Radio');
  const renderHidden = () => {
    body.querySelector('[data-l="stations"]').innerHTML = hiddenStations.map((x, i) => `<div class="list-item">
      ${icon(x.kind === 'tv' ? 'tv' : 'radio')}<span>${esc(x.name)} <span class="hint">· ${kindLabel(x.kind)}</span></span>
      <button class="btn small" data-unhide-station="${i}">Wieder anzeigen</button></div>`).join('')
      || '<p class="hint" style="padding:8px">Keine ausgeblendeten Sender.</p>';
    body.querySelector('[data-l="streams"]').innerHTML = hiddenStreams.map((x, i) => `<div class="list-item">
      ${icon(x.kind === 'tv' ? 'tv' : 'radio')}<span>${esc(x.station)}: ${esc(x.name)}
      <span class="hint" title="${esc(x.url)}">· ${kindLabel(x.kind)}</span></span>
      <button class="btn small" data-unhide-stream="${i}">Wieder anzeigen</button></div>`).join('')
      || '<p class="hint" style="padding:8px">Keine ausgeblendeten Streams.</p>';
    body.querySelector('.def-count').textContent = Object.keys(defaults).length;
  };
  renderHidden();
  list.addEventListener('click', (e) => { const it = e.target.closest('[data-i]'); if (it) { selected = Number(it.dataset.i); renderFolders(); } });
  // Fill the form fields from the current settings (lists as one entry per line)
  for (const el of body.querySelectorAll('[data-k]')) {
    const v = s[el.dataset.k];
    if (el.type === 'checkbox') el.checked = !!v;
    else if (Array.isArray(v)) el.value = v.join('\n');
    else el.value = v ?? '';
  }
  // Tab switching (data-t) and buttons (data-a)
  body.addEventListener('click', async (e) => {
    const t = e.target.closest('[data-t]')?.dataset.t;
    if (t) {
      for (const b of body.querySelectorAll('.tab')) b.classList.toggle('active', b.dataset.t === t);
      for (const p of body.querySelectorAll('[data-p]')) p.hidden = p.dataset.p !== t;
    }
    const un = e.target.closest('[data-unhide-station], [data-unhide-stream]');
    if (un) {
      if (un.dataset.unhideStation != null) hiddenStations.splice(Number(un.dataset.unhideStation), 1);
      else hiddenStreams.splice(Number(un.dataset.unhideStream), 1);
      renderHidden();
    }
    const a = e.target.closest('[data-a]')?.dataset.a;
    if (a === 'show-all') { hiddenStations.length = 0; hiddenStreams.length = 0; renderHidden(); }
    if (a === 'reset-defaults') { defaults = {}; renderHidden(); }
    if (a === 'add') {
      const paths = await window.native.openDialog({ directory: true, title: 'Ordner zur Mediathek hinzufügen' });
      for (const p of paths) if (!folders.includes(p)) folders.push(p);
      renderFolders();
    }
    if (a === 'remove' && selected >= 0) { folders.splice(selected, 1); selected = -1; renderFolders(); }
    if (a === 'dldir') {
      const inp = body.querySelector('[data-k="download_folder"]');
      const paths = await window.native.openDialog({ directory: true, title: 'Ordner für Downloads', defaultPath: inp.value });
      if (paths.length) inp.value = paths[0];
    }
    if (a === 'recdir') {
      const inp = body.querySelector('[data-k="record_folder"]');
      const paths = await window.native.openDialog({ directory: true, title: 'Ordner für Mitschnitte', defaultPath: inp.value });
      if (paths.length) inp.value = paths[0];
    }
    if (a === 'ripdir') {
      const inp = body.querySelector('[data-k="rip_folder"]');
      const paths = await window.native.openDialog({ directory: true, title: 'Zielordner', defaultPath: inp.value });
      if (paths.length) inp.value = paths[0];
    }
  });
  const result = await modal({
    title: 'Einstellungen', body, large: true,
    buttons: [{ label: 'Abbrechen', value: null }, {
      label: 'Übernehmen', primary: true,
      // Collect all fields; EPG sources: only http(s) addresses, separated by whitespace
      collect: (b) => {
        const values = { library_folders: folders, hidden_stations: hiddenStations, hidden_streams: hiddenStreams,
          station_defaults: defaults };
        for (const el of b.querySelectorAll('[data-k]')) {
          if (el.type === 'checkbox') values[el.dataset.k] = el.checked;
          else if (el.dataset.k === 'epg_sources') values.epg_sources = el.value.split(/\s+/).filter((u) => /^https?:\/\//.test(u));
          else values[el.dataset.k] = el.value;
        }
        return values;
      },
    }],
  });
  if (!result) return;   // cancelled
  // The backend answers with the complete new state (removed folders are pruned,
  // new ones are scanned in the background)
  const newState = await api.post('/api/settings', { values: result });
  Object.assign(ctx.state, newState);
  ctx.applyTheme();
  ctx.refreshLibrary();
  ctx.refreshStations?.();
}
