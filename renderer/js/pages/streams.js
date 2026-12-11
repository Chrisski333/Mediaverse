// Internet radio (radio-browser.info, Kodinerds) and free-to-air TV streams (iptv-org,
// Free-TV, Kodinerds).
//
// RadioPage and TvPage share StationsPage: a "discover" tab with the station list of
// the chosen source and a "favourites" tab. Favourites are stored in the settings
// (radio_favorites / tv_favorites). The "now playing" column comes from the EPG.
//
// The backend groups all streams of a station into one entry (station.streams). A
// station with several streams can be expanded to show them; the user picks the
// default stream (settings.station_defaults) and can hide stations or single streams
// (settings.hidden_stations / hidden_streams, managed in Settings → "Sender").
import * as api from '../api.js';
import { VirtualTable, emptyState, loadingState, pageHeader, prompt, showMenu, toast } from '../components.js';
import { icon } from '../icons.js';
import { debounce, esc, h } from '../util.js';
import { detailText, fetchNow, nowText, showSchedule } from '../epg.js';

// Country filter of the radio page ('' = worldwide)
const RADIO_COUNTRIES = { '': 'Weltweit', DE: 'Deutschland', AT: 'Österreich', CH: 'Schweiz', GB: 'Vereinigtes Königreich', IE: 'Irland',
  US: 'USA', FR: 'Frankreich', IT: 'Italien', ES: 'Spanien', NL: 'Niederlande', PL: 'Polen', TR: 'Türkei' };
// Genre filter of the radio page (radio-browser.info tags; '' = all)
const RADIO_TAGS = ['', 'pop', 'rock', 'news', 'jazz', 'classical', 'electronic', 'hits', '80s', '90s', 'oldies',
  'schlager', 'hip hop', 'chillout', 'talk', 'sport', 'kinder'];

// Streams of a station (stations saved by older versions have none: their own address)
function allStreams(s) {
  return s.streams?.length ? s.streams : [{ name: s.name, url: s.url, user_agent: s.user_agent || '',
    referrer: s.referrer || '', source: s.source || '', codec: s.codec || '', bitrate: s.bitrate || 0, tags: s.tags || '' }];
}

// Key identifying a station in the settings (custom stations have only their address)
export function stationKey(s) { return s.key || `url:${s.url}`; }

// Applies the user's choices to a station from the backend: hidden streams are removed
// and the default stream becomes the station's own address. Returns null if the station
// (or all of its streams) is hidden.
export function stationView(s, settings) {
  const key = stationKey(s);
  if ((settings.hidden_stations || []).some((x) => x.key === key)) return null;
  const hiddenUrls = new Set((settings.hidden_streams || []).filter((x) => x.key === key).map((x) => x.url));
  const streams = allStreams(s).filter((x) => !hiddenUrls.has(x.url));
  if (!streams.length) return null;
  const wanted = (settings.station_defaults || {})[key];
  const def = streams.find((x) => x.url === wanted) || streams[0];
  return { ...s, key, url: def.url, user_agent: def.user_agent || '', referrer: def.referrer || '',
    codec: def.codec || s.codec || '', bitrate: def.bitrate || s.bitrate || 0,
    streams, defaultUrl: def.url, isCustomDefault: def.url === wanted && streams.length > 1 };
}

// Label of a stream in the expanded list: its own name (if it differs from the station),
// otherwise "Stream n", plus its source
function streamLabel(station, stream, index) {
  const name = stream.name && stream.name !== station.name ? stream.name : `Stream ${index + 1}`;
  return stream.source ? `${name} · ${stream.source}` : name;
}

// Common base of the radio and TV pages. Subclasses provide fetch() and may override
// filterText(), filterKinds() and epgCountry().
class StationsPage {
  constructor(ctx, { kind, title, subtitle, favKey }) {
    this.ctx = ctx;
    this.kind = kind;          // radio | tv
    this.favKey = favKey;      // settings key of the favourites
    this.stations = [];        // stations of the current source
    this.shown = [];           // rows currently in the table (for the EPG request)
    this.epg = {};             // stream URL → { now, next }
    this.tab = 'discover';     // discover | fav
    this.expanded = new Set(); // keys of the stations whose streams are shown
    this.loaded = false;       // the station list is loaded on first show
    this.el = h('<section class="page"></section>');
    this.header = pageHeader(title, subtitle);
    this.tabsRow = h(`<div class="tabs"><button class="tab active" data-t="discover">Entdecken</button>
      <button class="tab" data-t="fav">Favoriten</button><span style="flex:1"></span><div class="actions filters"></div></div>`);
    this.filters = this.tabsRow.querySelector('.filters');
    this.tabsRow.addEventListener('click', (e) => {
      const t = e.target.closest('[data-t]')?.dataset.t;
      if (t) this.setTab(t);
    });
    this.table = new VirtualTable({
      rowHeight: 38,
      columns: [
        { key: 'name', label: 'Sender', width: '2fr', sort: (s) => s.name.toLowerCase(), render: (s) => this.nameCell(s) },
        { key: 'epg', label: 'Jetzt läuft', width: '1.6fr', nosort: true, render: (s) => (s.parent ? '' : this.epgCell(s)) },
        { key: 'country', label: 'Land', width: '64px', render: (s) => (s.parent ? '' : esc((s.country || '').toUpperCase())) },
        { key: 'tags', label: 'Kategorie', width: '1.1fr', render: (s) => esc((s.tags || '').replace(/,/g, ', ').slice(0, 120)) },
        { key: 'codec', label: 'Format', width: '130px', render: (s) => esc(`${s.codec || ''}${s.bitrate ? ` ${s.bitrate} kbit/s` : ''}`) },
      ],
      parentOf: (r) => r.parent || null,
      onActivate: (rows, i) => this.play(rows[i]),
      onContext: (rows, _idx, e) => this.menu(rows[0], e),
    });
    // Arrow in front of stations with several streams: show/hide the streams
    this.table.body.addEventListener('click', (e) => {
      const btn = e.target.closest('[data-exp]');
      if (!btn) return;
      const row = this.table.rows[Number(btn.closest('.row')?.dataset.i)];
      if (row) this.toggleExpand(row);
    });
    // Right/left arrow keys open/close the selected station
    this.table.body.addEventListener('keydown', (e) => {
      if (e.key !== 'ArrowRight' && e.key !== 'ArrowLeft') return;
      const row = this.table.rows[this.table.anchor];
      const station = row?.parent || row;
      if (!station || station.streams.length < 2) return;
      if ((e.key === 'ArrowRight') !== this.expanded.has(station.key)) { e.preventDefault(); this.toggleExpand(station); }
    });
    this.status = h('<div class="page"></div>');
    this.epgHint = h('<p class="hint epg-hint" hidden></p>');
    this.el.append(this.header.el, this.tabsRow, this.epgHint, this.table.el, this.status);
    // The backend has downloaded new programme data
    api.on('epg.updated', () => { if (!this.el.hidden) this.requestEpg(); });
  }

  // "Now playing" cell; the tooltip shows the details including the next programme.
  epgCell(s) {
    const info = this.epg[s.url];
    if (!info) return '';
    return `<span title="${esc(detailText(info))}">${esc(nowText(info))}</span>`;
  }

  // Country for the EPG sources (overridden in subclasses)
  epgCountry() { return ''; }

  // Fetches the current programme of the shown stations. The backend may still be
  // downloading the guide data; then a hint is shown and epg.updated follows later.
  async requestEpg() {
    const rows = this.shown;
    if (!rows.length || !this.ctx.state.settings.epg_enabled) { this.epgHint.hidden = true; return; }
    const seq = (this.epgSeq = (this.epgSeq || 0) + 1);
    try {
      const res = await fetchNow(this.epgCountry(), rows);
      if (seq !== this.epgSeq) return;
      this.epg = res.items || {};
      const errors = Object.values(res.errors || {});
      if (res.loading?.length) {
        this.epgHint.textContent = 'Programmführer wird geladen …';
      } else if (errors.length && !Object.keys(this.epg).length) {
        this.epgHint.textContent = `Programmführer nicht verfügbar (${errors[0]}).`;
      }
      this.epgHint.hidden = !(res.loading?.length || (errors.length && !Object.keys(this.epg).length));
      this.table.refresh();
    } catch (_) { this.epgHint.hidden = true; }
  }

  // Station cell: logo (placeholder icon if missing), favourite star and name.
  // Stream rows below an expanded station show the default mark and the stream name.
  nameCell(s) {
    if (s.parent) {
      const def = s.url === s.parent.defaultUrl;
      return `<span class="stream-row${def ? ' default' : ''}">${def
        ? `<span class="default-mark" title="Standard-Stream">${icon('check_circle')}</span>`
        : '<span class="default-mark"></span>'}${esc(s.label)}</span>`;
    }
    const many = s.streams.length > 1;
    const exp = many
      ? `<button class="expander" data-exp title="${this.expanded.has(s.key) ? 'Streams ausblenden' : 'Alle Streams anzeigen'}">${icon(this.expanded.has(s.key) ? 'expand_more' : 'chevron_right')}</button>`
      : '<span class="expander"></span>';
    const fav = this.isFav(s) ? `<span class="fav">★ </span>` : '';
    const logo = s.logo && /^https?:/.test(s.logo)
      ? `<img class="station-logo" src="${esc(s.logo)}" loading="lazy" alt="" data-ph="${this.kind === 'tv' ? 'tv' : 'radio'}">`
      : `<span class="station-ph">${icon(this.kind === 'tv' ? 'tv' : 'radio')}</span>`;
    const count = many ? ` <span class="stream-count" title="${s.streams.length} Streams">${s.streams.length}</span>` : '';
    return `${exp}${logo}${fav}${esc(s.name)}${count}`;
  }

  // Shows or hides the streams of a station.
  toggleExpand(row) {
    const station = row.parent || row;
    if (this.expanded.has(station.key)) this.expanded.delete(station.key); else this.expanded.add(station.key);
    const top = this.table.body.scrollTop;
    this.show();
    this.table.body.scrollTop = top;
    const i = this.table.rows.indexOf(this.table.rows.find((r) => r.key === station.key && !r.parent));
    if (i >= 0) { this.table.selection = new Set([i]); this.table.anchor = i; this.table.render(); }
  }

  favorites() { return this.ctx.state.settings[this.favKey] || []; }
  isFav(s) {
    const st = s.parent || s;
    return this.favorites().some((f) => (f.key && st.key ? f.key === st.key : f.url === st.url));
  }

  // Saves settings values (and keeps the local copy of the state in step).
  async saveSettings(values) {
    Object.assign(this.ctx.state.settings, values);
    await api.post('/api/settings', { values });
  }

  // Makes a stream the one played when the (collapsed) station is started.
  async setDefault(row) {
    const station = row.parent;
    const defaults = { ...(this.ctx.state.settings.station_defaults || {}), [station.key]: row.url };
    await this.saveSettings({ station_defaults: defaults });
    toast(`Standard-Stream für „${station.name}“ festgelegt`);
    this.show();
  }

  // Hides a station or a single stream (they can be shown again in Settings → "Sender").
  async hide(row) {
    const st = this.ctx.state.settings;
    if (row.parent) {
      const station = row.parent;
      const list = [...(st.hidden_streams || []), { key: station.key, station: station.name, name: row.label, url: row.url, kind: this.kind }];
      await this.saveSettings({ hidden_streams: list });
      toast(`Stream von „${station.name}“ ausgeblendet`);
    } else {
      const list = [...(st.hidden_stations || []), { key: row.key, name: row.name, kind: this.kind }];
      await this.saveSettings({ hidden_stations: list });
      toast(`„${row.name}“ ausgeblendet – wieder anzeigen unter Einstellungen → Sender`);
    }
    this.show();
  }

  // Stores the favourites in the settings (and the local copy of the state).
  async saveFavorites(list) {
    this.ctx.state.settings[this.favKey] = list;
    await api.post('/api/settings', { values: { [this.favKey]: list } });
  }

  // Adds a station to or removes it from the favourites.
  async toggleFav(s) {
    const favs = this.favorites();
    s = s.parent || s;
    if (this.isFav(s)) {
      await this.saveFavorites(favs.filter((f) => !(f.key && s.key ? f.key === s.key : f.url === s.url)));
      toast(`„${s.name}“ aus Favoriten entfernt`);
    } else {
      // stored as received from the backend (all streams; the view is applied on display)
      const { parent, label, defaultUrl, isCustomDefault, ...plain } = this.raw.get(s.key) || s;
      await this.saveFavorites([...favs, plain]);
      toast(`„${s.name}“ zu Favoriten hinzugefügt`);
    }
    this.show();
  }

  // Adds a station by its stream address (stored as favourite).
  async addCustom() {
    const url = await prompt('Eigenen Sender hinzufügen', 'Stream-Adresse (URL):', '', 'https://…');
    if (!url) return;
    const name = await prompt('Eigenen Sender hinzufügen', 'Name des Senders:');
    await this.saveFavorites([...this.favorites(), { name: name || url, url, kind: this.kind, country: '', tags: '', logo: '' }]);
    this.setTab('fav');
  }

  setTab(tab) {
    this.tab = tab;
    for (const b of this.tabsRow.querySelectorAll('.tab')) b.classList.toggle('active', b.dataset.t === tab);
    this.show();
  }

  onShow() {
    if (!this.loaded) {
      this.loaded = true;
      if (this.favorites().length) this.setTab('fav');
      this.load();
    }
    return Promise.resolve();
  }

  // Shows a loading/empty/error state instead of the table (null shows the table).
  setStatus(node) {
    this.status.innerHTML = '';
    if (node) this.status.append(node);
    this.status.hidden = !node;
    this.table.el.hidden = !!node;
  }

  // Loads the station list of the current source (switches to the "discover" tab).
  async load() {
    if (this.tab !== 'discover') this.setTab('discover');
    this.setStatus(loadingState('Sender werden geladen …'));
    const seq = (this.loadSeq = (this.loadSeq || 0) + 1);   // only the newest request counts
    try {
      const stations = await this.fetch();
      if (seq !== this.loadSeq) return;
      this.stations = stations;
      this.show();
    } catch (err) {
      if (seq !== this.loadSeq) return;
      this.setStatus(emptyState(this.kind === 'tv' ? 'tv' : 'radio', 'Senderliste konnte nicht geladen werden',
        `Bitte prüfe die Internetverbindung. (${err.message})`, [{ label: 'Erneut versuchen', action: () => this.load() }]));
    }
  }

  // Text filter applied locally to the loaded list (see subclasses).
  filterText() { return ''; }

  // Renders the rows of the active tab (with local filters) and requests the EPG.
  show() {
    const settings = this.ctx.state.settings;
    const source = this.tab === 'fav' ? this.favorites() : this.stations;
    this.raw = new Map(source.map((s) => [stationKey(s), s]));
    // favourites stay visible even if hidden in the lists
    let rows = source.map((s) => (this.tab === 'fav'
      ? stationView(s, { ...settings, hidden_stations: [] }) || stationView(s, {})
      : stationView(s, settings))).filter(Boolean);
    const f = this.filterText().toLowerCase();
    if (f && this.tab === 'discover') {
      rows = rows.filter((s) => s.name.toLowerCase().includes(f) || (s.tags || '').toLowerCase().includes(f)
        || s.streams.some((x) => (x.name || '').toLowerCase().includes(f)));
    }
    if (this.tab === 'discover') rows = this.filterKinds(rows);
    if (!rows.length) {
      this.setStatus(this.tab === 'fav'
        ? emptyState('star_border', 'Noch keine Favoriten', 'Klicke mit der rechten Maustaste auf einen Sender, um ihn zu den Favoriten hinzuzufügen.')
        : emptyState('search', 'Keine Sender gefunden', ''));
      return;
    }
    this.setStatus(null);
    this.shown = rows;
    // expanded stations are followed by one row per stream
    const table = rows.flatMap((s) => (s.streams.length > 1 && this.expanded.has(s.key)
      ? [s, ...s.streams.map((x, i) => ({ ...x, parent: s, key: s.key, label: streamLabel(s, x, i),
        name: s.name, tags: x.tags && x.tags !== s.tags ? x.tags : '' }))]
      : [s]));
    this.table.setRows(table);
    this.requestEpg();
  }

  // Additional filter of the "discover" tab (see TvPage).
  filterKinds(rows) { return rows; }

  // Plays a station; user agent/referrer required by some streams are passed on.
  // A station plays its default stream (the other streams are tried if it fails); a
  // stream row plays that stream.
  play(row) {
    const s = row.parent ? { ...row.parent, url: row.url, user_agent: row.user_agent, referrer: row.referrer,
      streams: [row] } : row;
    // Radio stations from TV lists play via audio ("stream" switches to video if a picture appears)
    const kind = this.kind === 'tv' && s.kind === 'radio' ? 'stream' : this.kind;
    this.ctx.player.playItems([{ url: s.url, title: s.name, artist: '', album: (s.country || '').toUpperCase(),
      duration: null, cover: /^https?:/.test(s.logo || '') ? s.logo : null, kind, media_id: null,
      options: {
        ...(s.user_agent ? { 'user-agent': s.user_agent } : {}),
        ...(s.referrer ? { referrer: s.referrer } : {}),
      },
      display_title: s.name, epg_id: s.epg_id || '', epg_country: this.epgCountry(),
      alternatives: (s.streams || []).filter((x) => x.url !== s.url)
        .map((x) => ({ url: x.url, user_agent: x.user_agent || '', referrer: x.referrer || '' })) }], 0);
    // radio-browser.info counts clicks to rank popular stations
    if (this.kind === 'radio' && s.uuid) api.post('/api/radio/click', { uuid: s.uuid }).catch(() => {});
  }

  // Context menu of a station.
  menu(s, e) {
    const copy = { label: 'Stream-Adresse kopieren', action: () => navigator.clipboard.writeText(s.url).catch(() => {}) };
    if (s.parent) {   // a single stream of an expanded station
      const isDefault = s.url === s.parent.defaultUrl;
      showMenu([
        { label: 'Diesen Stream abspielen', action: () => this.play(s) },
        { label: isDefault ? 'Ist Standard-Stream' : 'Als Standard-Stream festlegen', checked: isDefault,
          disabled: isDefault, action: () => this.setDefault(s) },
        'sep',
        { label: 'Stream ausblenden', disabled: s.parent.streams.length < 2, action: () => this.hide(s) },
        copy,
      ], e.clientX, e.clientY);
      return;
    }
    const many = s.streams.length > 1;
    showMenu([
      { label: 'Abspielen', action: () => this.play(s) },
      many ? { label: this.expanded.has(s.key) ? 'Streams ausblenden' : `Alle Streams anzeigen (${s.streams.length})`,
        action: () => this.toggleExpand(s) } : null,
      many ? { label: 'Standard-Stream', submenu: s.streams.map((x, i) => ({ label: streamLabel(s, x, i),
        checked: x.url === s.defaultUrl, action: () => this.setDefault({ ...x, parent: s }) })) } : null,
      { label: 'Programm anzeigen …', disabled: !this.epg[s.url], action: () => showSchedule(s) },
      'sep',
      { label: this.isFav(s) ? 'Aus Favoriten entfernen' : 'Zu Favoriten hinzufügen', action: () => this.toggleFav(s) },
      this.tab === 'discover' ? { label: 'Sender ausblenden', action: () => this.hide(s) } : null,
      copy,
    ], e.clientX, e.clientY);
  }
}

// Internet radio: search by name, country/collection and genre on radio-browser.info.
// "Collections" are curated lists of the backend (e.g. public broadcasters of a country).
export class RadioPage extends StationsPage {
  constructor(ctx) {
    super(ctx, { kind: 'radio', title: 'Radio', favKey: 'radio_favorites',
      subtitle: 'Über 40 000 frei empfangbare Sender (radio-browser.info und Kodinerds-Liste)' });
    this.header.button('Eigener Sender …', 'add', { onClick: () => this.addCustom() });
    this.search = h('<input type="search" placeholder="Sender suchen …" style="width:220px">');
    this.country = h(`<select class="radio-source"><optgroup label="Länder">${Object.entries(RADIO_COUNTRIES).map(([k, v]) => `<option value="${k}" ${k === 'DE' ? 'selected' : ''}>${esc(v)}</option>`).join('')}</optgroup>
      <optgroup label="Sammlungen" class="collections"></optgroup></select>`);
    this.tag = h(`<select>${RADIO_TAGS.map((t) => `<option value="${t}">${t ? esc(t[0].toUpperCase() + t.slice(1)) : 'Alle Genres'}</option>`).join('')}</select>`);
    this.filters.append(this.search, this.country, this.tag);
    // Collections are filtered locally; otherwise the server is searched
    this.search.addEventListener('input', debounce(() => (this.isCollection() ? this.show() : this.load()), 450));
    this.country.addEventListener('change', () => { this.tag.disabled = this.isCollection(); this.load(); });
    this.tag.addEventListener('change', () => this.load());
    api.get('/api/radio/collections').then((cols) => {
      this.country.querySelector('.collections').innerHTML = cols
        .map((c) => `<option value="col:${esc(c.key)}">${esc(c.label)}</option>`).join('');
    }).catch(() => {});
  }

  // True when a collection instead of a country is selected.
  isCollection() { return this.country.value.startsWith('col:'); }

  filterText() { return this.isCollection() ? this.search.value.trim() : ''; }

  // Collections are mapped to their country by their key prefix.
  epgCountry() {
    const v = this.country.value;
    if (!v.startsWith('col:')) return v;
    const key = v.slice(4);
    return key.startsWith('de') ? 'DE' : key.startsWith('ie') ? 'IE' : key.startsWith('uk') ? 'GB' : '';
  }

  // Station list of the selected collection or search.
  fetch() {
    if (this.isCollection()) return api.get('/api/radio/collection', { key: this.country.value.slice(4) });
    return api.get('/api/radio', { name: this.search.value.trim(), country: this.country.value, tag: this.tag.value });
  }
}

// Free-to-air TV: station lists per country or category, or a user-supplied M3U list.
export class TvPage extends StationsPage {
  constructor(ctx) {
    super(ctx, { kind: 'tv', title: 'Fernsehen', favKey: 'tv_favorites',
      subtitle: 'Frei empfangbare Live-Streams von TV-Sendern (Senderlisten von iptv-org, Free-TV und Kodinerds)' });
    this.customUrl = null;     // address of a user-loaded M3U list (replaces the source)
    this.header.button('M3U-Liste laden …', 'link', { onClick: () => this.loadM3u() });
    this.header.button('Eigener Sender …', 'add', { onClick: () => this.addCustom() });
    const st = ctx.state;
    const country = st.settings.tv_country || 'de';
    this.filter = h('<input type="search" placeholder="Sender filtern …" style="width:200px">');
    this.radioToggle = h(`<label class="check-inline" title="Reine Radiosender, die in TV-Senderlisten enthalten sind">
      <input type="checkbox"> Radiosender anzeigen</label>`);
    this.radioToggle.querySelector('input').addEventListener('change', () => this.show());
    this.source = h(`<select>
      ${Object.entries(st.tv_countries).map(([k, v]) => `<option value="country:${k}" ${k === country ? 'selected' : ''}>Land: ${esc(v)}</option>`).join('')}
      <option value="country:srg" ${country === 'srg' ? 'selected' : ''}>Schweiz – SRG SSR (SRF, RTS, RSI; nur in der Schweiz)</option>
      ${Object.entries(st.tv_categories).map(([k, v]) => `<option value="category:${k}">Kategorie: ${esc(v)}</option>`).join('')}
    </select>`);
    this.filters.append(this.radioToggle, this.filter, this.source);
    this.filter.addEventListener('input', () => this.show());
    this.source.addEventListener('change', () => { this.customUrl = null; this.load(); });
    this.el.append(h(`<p class="hint" style="padding:4px 24px 10px;margin:0">Hinweis: Die Streams stammen von den Sendern selbst.
      Manche sind nur in bestimmten Ländern verfügbar (Geoblocking) oder zeitweise offline.</p>`));
  }

  filterText() { return this.filter.value.trim(); }

  // Hide pure radio stations of TV lists by default
  filterKinds(rows) {
    const radios = rows.filter((s) => s.kind === 'radio').length;
    const show = this.radioToggle.querySelector('input').checked;
    this.radioToggle.lastChild.textContent = ` Radiosender anzeigen${radios ? ` (${radios})` : ''}`;
    return show ? rows : rows.filter((s) => s.kind !== 'radio');
  }

  // The EPG country is only known for country lists.
  epgCountry() {
    const [type, code] = this.source.value.split(':');
    return !this.customUrl && type === 'country' ? code : '';
  }

  // Station list of the M3U list, the country or the category.
  fetch() {
    if (this.customUrl) return api.get('/api/tv', { url: this.customUrl });
    const [type, code] = this.source.value.split(':');
    if (type === 'country') this.ctx.state.settings.tv_country = code;
    return api.get('/api/tv', type === 'country' ? { country: code } : { category: code });
  }

  // Loads a user-supplied M3U/M3U8 station list.
  async loadM3u() {
    const url = await prompt('M3U-Senderliste laden', 'Adresse einer frei zugänglichen M3U/M3U8-Senderliste:', '', 'https://…');
    if (!url) return;
    this.customUrl = url;
    this.load();
  }
}

