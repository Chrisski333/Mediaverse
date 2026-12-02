// Internetradio (radio-browser.info) und frei empfangbares Fernsehen (iptv-org).
import * as api from '../api.js';
import { VirtualTable, emptyState, loadingState, pageHeader, prompt, showMenu, toast } from '../components.js';
import { icon } from '../icons.js';
import { debounce, esc, h } from '../util.js';

const RADIO_COUNTRIES = { '': 'Weltweit', DE: 'Deutschland', AT: 'Österreich', CH: 'Schweiz', GB: 'Vereinigtes Königreich',
  US: 'USA', FR: 'Frankreich', IT: 'Italien', ES: 'Spanien', NL: 'Niederlande', PL: 'Polen', TR: 'Türkei' };
const RADIO_TAGS = ['', 'pop', 'rock', 'news', 'jazz', 'classical', 'electronic', 'hits', '80s', '90s', 'oldies',
  'schlager', 'hip hop', 'chillout', 'talk', 'sport', 'kinder'];

class StationsPage {
  constructor(ctx, { kind, title, subtitle, favKey }) {
    this.ctx = ctx;
    this.kind = kind;
    this.favKey = favKey;
    this.stations = [];
    this.tab = 'discover';
    this.loaded = false;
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
        { key: 'country', label: 'Land', width: '70px', render: (s) => esc((s.country || '').toUpperCase()) },
        { key: 'tags', label: 'Kategorie', width: '1.3fr', render: (s) => esc((s.tags || '').replace(/,/g, ', ').slice(0, 120)) },
        { key: 'codec', label: 'Format', width: '130px', render: (s) => esc(`${s.codec || ''}${s.bitrate ? ` ${s.bitrate} kbit/s` : ''}`) },
      ],
      onActivate: (rows, i) => this.play(rows[i]),
      onContext: (rows, _idx, e) => this.menu(rows[0], e),
    });
    this.status = h('<div class="page"></div>');
    this.el.append(this.header.el, this.tabsRow, this.table.el, this.status);
  }

  nameCell(s) {
    const fav = this.isFav(s) ? `<span class="fav">★ </span>` : '';
    const logo = s.logo && /^https?:/.test(s.logo)
      ? `<img class="station-logo" src="${esc(s.logo)}" loading="lazy" alt="" data-ph="${this.kind === 'tv' ? 'tv' : 'radio'}">`
      : `<span class="station-ph">${icon(this.kind === 'tv' ? 'tv' : 'radio')}</span>`;
    return `${logo}${fav}${esc(s.name)}`;
  }

  favorites() { return this.ctx.state.settings[this.favKey] || []; }
  isFav(s) { return this.favorites().some((f) => f.url === s.url); }

  async saveFavorites(list) {
    this.ctx.state.settings[this.favKey] = list;
    await api.post('/api/settings', { values: { [this.favKey]: list } });
  }

  async toggleFav(s) {
    const favs = this.favorites();
    if (this.isFav(s)) {
      await this.saveFavorites(favs.filter((f) => f.url !== s.url));
      toast(`„${s.name}“ aus Favoriten entfernt`);
    } else {
      await this.saveFavorites([...favs, s]);
      toast(`„${s.name}“ zu Favoriten hinzugefügt`);
    }
    this.show();
  }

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

  setStatus(node) {
    this.status.innerHTML = '';
    if (node) this.status.append(node);
    this.status.hidden = !node;
    this.table.el.hidden = !!node;
  }

  async load() {
    if (this.tab !== 'discover') this.setTab('discover');
    this.setStatus(loadingState('Sender werden geladen …'));
    try {
      this.stations = await this.fetch();
      this.show();
    } catch (err) {
      this.setStatus(emptyState(this.kind === 'tv' ? 'tv' : 'radio', 'Senderliste konnte nicht geladen werden',
        `Bitte prüfe die Internetverbindung. (${err.message})`, [{ label: 'Erneut versuchen', action: () => this.load() }]));
    }
  }

  filterText() { return ''; }

  show() {
    let rows = this.tab === 'fav' ? this.favorites() : this.stations;
    const f = this.filterText().toLowerCase();
    if (f && this.tab === 'discover') rows = rows.filter((s) => s.name.toLowerCase().includes(f) || (s.tags || '').toLowerCase().includes(f));
    if (!rows.length) {
      this.setStatus(this.tab === 'fav'
        ? emptyState('star_border', 'Noch keine Favoriten', 'Klicke mit der rechten Maustaste auf einen Sender, um ihn zu den Favoriten hinzuzufügen.')
        : emptyState('search', 'Keine Sender gefunden', ''));
      return;
    }
    this.setStatus(null);
    this.table.setRows(rows);
  }

  play(s) {
    this.ctx.player.playItems([{ url: s.url, title: s.name, artist: '', album: (s.country || '').toUpperCase(),
      duration: null, cover: null, kind: this.kind, media_id: null, options: {}, display_title: s.name }], 0);
    if (this.kind === 'radio' && s.uuid) api.post('/api/radio/click', { uuid: s.uuid }).catch(() => {});
  }

  menu(s, e) {
    showMenu([
      { label: 'Abspielen', action: () => this.play(s) },
      { label: this.isFav(s) ? 'Aus Favoriten entfernen' : 'Zu Favoriten hinzufügen', action: () => this.toggleFav(s) },
      { label: 'Stream-Adresse kopieren', action: () => navigator.clipboard.writeText(s.url) },
    ], e.clientX, e.clientY);
  }
}

export class RadioPage extends StationsPage {
  constructor(ctx) {
    super(ctx, { kind: 'radio', title: 'Radio', favKey: 'radio_favorites',
      subtitle: 'Über 40 000 frei empfangbare Sender aus dem Community-Verzeichnis radio-browser.info' });
    this.header.button('Eigener Sender …', 'add', { onClick: () => this.addCustom() });
    this.search = h('<input type="search" placeholder="Sender suchen …" style="width:220px">');
    this.country = h(`<select>${Object.entries(RADIO_COUNTRIES).map(([k, v]) => `<option value="${k}" ${k === 'DE' ? 'selected' : ''}>${esc(v)}</option>`).join('')}</select>`);
    this.tag = h(`<select>${RADIO_TAGS.map((t) => `<option value="${t}">${t ? esc(t[0].toUpperCase() + t.slice(1)) : 'Alle Genres'}</option>`).join('')}</select>`);
    this.filters.append(this.search, this.country, this.tag);
    this.search.addEventListener('input', debounce(() => this.load(), 450));
    this.country.addEventListener('change', () => this.load());
    this.tag.addEventListener('change', () => this.load());
  }

  fetch() {
    return api.get('/api/radio', { name: this.search.value.trim(), country: this.country.value, tag: this.tag.value });
  }
}

export class TvPage extends StationsPage {
  constructor(ctx) {
    super(ctx, { kind: 'tv', title: 'Fernsehen', favKey: 'tv_favorites',
      subtitle: 'Frei empfangbare Live-Streams von TV-Sendern (Senderlisten von iptv-org)' });
    this.customUrl = null;
    this.header.button('M3U-Liste laden …', 'link', { onClick: () => this.loadM3u() });
    this.header.button('Eigener Sender …', 'add', { onClick: () => this.addCustom() });
    const st = ctx.state;
    const country = st.settings.tv_country || 'de';
    this.filter = h('<input type="search" placeholder="Sender filtern …" style="width:200px">');
    this.source = h(`<select>
      ${Object.entries(st.tv_countries).map(([k, v]) => `<option value="country:${k}" ${k === country ? 'selected' : ''}>Land: ${esc(v)}</option>`).join('')}
      ${Object.entries(st.tv_categories).map(([k, v]) => `<option value="category:${k}">Kategorie: ${esc(v)}</option>`).join('')}
    </select>`);
    this.filters.append(this.filter, this.source);
    this.filter.addEventListener('input', () => this.show());
    this.source.addEventListener('change', () => { this.customUrl = null; this.load(); });
    this.el.append(h(`<p class="hint" style="padding:4px 24px 10px;margin:0">Hinweis: Die Streams stammen von den Sendern selbst.
      Manche sind nur in bestimmten Ländern verfügbar (Geoblocking) oder zeitweise offline.</p>`));
  }

  filterText() { return this.filter.value.trim(); }

  fetch() {
    if (this.customUrl) return api.get('/api/tv', { url: this.customUrl });
    const [type, code] = this.source.value.split(':');
    if (type === 'country') this.ctx.state.settings.tv_country = code;
    return api.get('/api/tv', type === 'country' ? { country: code } : { category: code });
  }

  async loadM3u() {
    const url = await prompt('M3U-Senderliste laden', 'Adresse einer frei zugänglichen M3U/M3U8-Senderliste:', '', 'https://…');
    if (!url) return;
    this.customUrl = url;
    this.load();
  }
}

