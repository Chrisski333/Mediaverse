// Mediatheken & Portale: übergreifend suchen, Webseiten eingebettet anzeigen, im eigenen Player abspielen.
import * as api from '../api.js';
import { pageHeader, showMenu, toast } from '../components.js';
import { icon } from '../icons.js';
import { esc, formatDuration, h } from '../util.js';

// Farben der Kacheln (nur zur Unterscheidung, keine Markenlogos)
const TILE_COLORS = {
  youtube: '#e62117', twitch: '#7a45d6', dailymotion: '#0066dc', vimeo: '#1a9bd7', kick: '#2f9e44',
  archive: '#555c66', peertube: '#e0730a', soundcloud: '#f2600d', mixcloud: '#4d5bd6',
  ardmediathek: '#003480', ardsounds: '#1c5aa8', zdf: '#fa7d19', '3sat': '#b0122c', arte: '#e3420f',
  phoenix: '#2b6cb0', kika: '#58a618', orfon: '#c4161c', playsrf: '#af001d', playrts: '#d0021b',
  playrsi: '#0b5aa6', playsuisse: '#9c1c3c', npo: '#ff6d00', vrtmax: '#5b2d90', francetv: '#1f3f99',
  tv5monde: '#00838f', bbciplayer: '#d6006f', bbcsounds: '#f54997', raiplay: '#0a4ea2', rtveplay: '#d1361f',
  rtpplay: '#bd1f2d', ertflix: '#00609c', svtplay: '#15803d', nrktv: '#b4202a', drtv: '#a3122a',
  yleareena: '#1c7a8c', ctivysilani: '#0a3d91', tvpvod: '#24479a', pbs: '#2638c4', cbcgem: '#c8102e',
  abciview: '#1f2937', sbsondemand: '#b8860b',
};
const SUB = 'Mediatheken und Portale aus aller Welt durchsuchen und im eigenen Player abspielen';

export class OnlinePage {
  constructor(ctx) {
    this.ctx = ctx;
    this.portals = [];
    this.supported = null;
    this.el = h('<section class="page online-page"></section>');
    this.header = pageHeader('Mediatheken & Portale', SUB);
    this.tiles = h('<div class="portal-home"></div>');
    this.searchBar = h(`<form class="portal-search">
      <input type="search" class="portal-query" placeholder="Sendungen, Filme, Videos suchen …" spellcheck="false">
      <button class="btn primary" type="submit">${icon('search')}Suchen</button>
      <div class="portal-sources"></div>
    </form>`);
    this.results = h('<div class="search-results" hidden></div>');
    this.searchBar.addEventListener('submit', (e) => { e.preventDefault(); this.search(); });
    this.toolbar = h(`<div class="browser-bar" hidden>
      <button class="icon-btn" data-a="home" title="Übersicht">${icon('queue')}</button>
      <button class="icon-btn" data-a="back" title="Zurück">${icon('prev')}</button>
      <button class="icon-btn" data-a="forward" title="Vor">${icon('next')}</button>
      <button class="icon-btn" data-a="reload" title="Neu laden">${icon('refresh')}</button>
      <input type="url" class="address" spellcheck="false" placeholder="Adresse einer Sendung oder eines Videos">
      <button class="btn primary" data-a="play" title="Video bzw. Sendung dieser Seite in Mediaverse abspielen">${icon('play')}In Mediaverse abspielen</button>
      <button class="btn" data-a="queue" title="Zur Warteschlange hinzufügen">${icon('add')}Warteschlange</button>
    </div>`);
    this.hint = h('<p class="hint browser-hint" hidden></p>');
    this.view = null;   // <webview> wird erst beim ersten Öffnen eines Portals erzeugt
    this.viewHost = h('<div class="webview-host" hidden></div>');
    this.el.append(this.header.el, this.searchBar, this.toolbar, this.hint, this.results, this.tiles, this.viewHost);
    this.address = this.toolbar.querySelector('.address');
    this.toolbar.addEventListener('click', (e) => this.onAction(e.target.closest('[data-a]')?.dataset.a));
    this.address.addEventListener('keydown', (e) => {
      if (e.key !== 'Enter') return;
      let url = this.address.value.trim();
      if (!url) return;
      if (!/^https?:\/\//.test(url)) url = `https://${url}`;
      this.open(url);
    });
  }

  async onShow() {
    if (!this.portals.length) {
      try {
        const res = await api.get('/api/online/portals');
        this.portals = res.portals;
        this.available = res.available;
        this.sources = res.search_sources || {};
      } catch (err) { toast(err.message, true); return; }
      this.renderTiles();
    }
  }

  renderTiles() {
    let saved = {};
    try { saved = JSON.parse(localStorage.getItem('mediaverse.searchSources') || '{}'); } catch (_) { /* egal */ }
    this.searchBar.querySelector('.portal-sources').innerHTML = Object.entries(this.sources).map(([k, label]) => `
      <label class="check-inline"><input type="checkbox" value="${esc(k)}" ${saved[k] === false ? '' : 'checked'}> ${esc(label)}</label>`).join('');
    this.searchBar.querySelector('.portal-sources').onchange = () => {
      const state = Object.fromEntries([...this.searchBar.querySelectorAll('.portal-sources input')].map((i) => [i.value, i.checked]));
      try { localStorage.setItem('mediaverse.searchSources', JSON.stringify(state)); } catch (_) { /* egal */ }
    };
    const groups = [];
    for (const p of this.portals) {
      let g = groups.find((x) => x.name === (p.group || 'Weitere'));
      if (!g) groups.push(g = { name: p.group || 'Weitere', items: [] });
      g.items.push(p);
    }
    this.tiles.innerHTML = groups.map((g) => `<h2 class="portal-group">${esc(g.name)}</h2><div class="portal-tiles">
      ${g.items.map((p) => `
      <button class="portal-tile" data-url="${esc(p.url)}" style="--tile:${TILE_COLORS[p.key] || 'var(--accent)'}">
        <span class="portal-mark">${icon(p.kind === 'audio' ? 'radio' : 'video')}</span>
        <span class="portal-name">${esc(p.label)}</span>
        <span class="portal-url">${esc(p.note || p.url.replace(/^https:\/\/(www\.)?/, '').replace(/\/$/, ''))}</span>
      </button>`).join('')}</div>`).join('') + `<p class="hint portal-note">Inhalte mit Kopierschutz (DRM) – z. B. viele Sendungen bei NPO
      Start – lassen sich weder im eingebetteten Browser noch in Mediaverse abspielen. Manche Mediatheken sind nur im
      jeweiligen Land abrufbar.
      ${this.available ? '' : '<br><b>yt-dlp ist nicht installiert – Abspielen in Mediaverse ist nicht möglich.</b>'}</p>`;
    this.tiles.onclick = (e) => {
      const tile = e.target.closest('[data-url]');
      if (tile) this.open(tile.dataset.url);
    };
  }

  createView(url) {
    const view = document.createElement('webview');
    view.setAttribute('partition', 'persist:mediatheken');   // Anmeldungen/Cookies bleiben erhalten
    // wie ein normaler Chrome-Browser auftreten (manche Portale lehnen „Electron“ ab)
    view.setAttribute('useragent', navigator.userAgent.replace(/ (Electron|mediaverse)\/\S+/gi, ''));
    view.setAttribute('src', url);      // Adresse schon beim Erzeugen setzen (vor dem Einhängen)
    this.viewReady = false;
    view.addEventListener('dom-ready', () => { this.viewReady = true; }, { once: true });
    const onNav = () => this.onNavigated();
    view.addEventListener('did-navigate', onNav);
    view.addEventListener('did-navigate-in-page', onNav);
    view.addEventListener('page-title-updated', () => this.updateTitle());
    view.addEventListener('did-fail-load', (e) => {
      if (e.errorCode !== -3 && e.isMainFrame) this.setHint(`Seite konnte nicht geladen werden (${e.errorDescription}).`, true);
    });
    this.viewHost.append(view);
    this.view = view;
    return view;
  }

  showHome() {
    this.tiles.hidden = false; this.toolbar.hidden = true; this.viewHost.hidden = true; this.hint.hidden = true;
    this.results.hidden = true; this.searchBar.hidden = false;
    this.header.setSub(SUB);
  }

  // ------------------------------------------------------------------ Suche
  async search() {
    const query = this.searchBar.querySelector('.portal-query').value.trim();
    if (!query) return;
    const sources = [...this.searchBar.querySelectorAll('.portal-sources input:checked')].map((i) => i.value);
    if (!sources.length) { toast('Bitte mindestens eine Quelle auswählen.', true); return; }
    this.tiles.hidden = true; this.toolbar.hidden = true; this.viewHost.hidden = true; this.hint.hidden = true;
    this.results.hidden = false;
    this.results.innerHTML = `<div class="search-head"><button class="btn" data-a="home">${icon('prev')}Übersicht</button>
      <span class="dim">Suche nach „${esc(query)}“ …</span></div><div class="loading-state">Wird gesucht …</div>`;
    this.results.querySelector('[data-a="home"]').onclick = () => this.showHome();
    const seq = this.searchSeq = (this.searchSeq || 0) + 1;
    let res;
    try {
      res = await api.post('/api/online/search', { query, sources });
    } catch (err) {
      if (seq === this.searchSeq) this.results.querySelector('.loading-state').textContent = err.message;
      return;
    }
    if (seq !== this.searchSeq || this.results.hidden) return;
    this.renderResults(query, res);
  }

  renderResults(query, res) {
    this.found = [];
    const total = Object.values(res.results).reduce((n, l) => n + l.length, 0);
    const sections = Object.entries(res.results).map(([src, list]) => {
      const err = res.errors[src];
      const rows = list.map((r) => {
        const i = this.found.push(r) - 1;
        const meta = [r.subtitle, r.date, r.live ? 'LIVE' : (r.duration ? formatDuration(r.duration) : '')].filter(Boolean);
        return `<div class="result-row" data-i="${i}" title="${esc(r.description || r.title)}">
          <div class="result-thumb">${r.thumbnail ? `<img loading="lazy" src="${esc(r.thumbnail)}" alt="">` : icon(r.kind === 'audio' ? 'radio' : 'video')}</div>
          <div class="result-text"><div class="result-title">${esc(r.title)}</div><div class="result-meta">${esc(meta.join(' · '))}</div></div>
          <button class="icon-btn" data-a="play" title="Abspielen">${icon('play')}</button>
          <button class="icon-btn" data-a="queue" title="Zur Warteschlange hinzufügen">${icon('add')}</button>
          <button class="icon-btn" data-a="page" title="Seite im Portal öffnen">${icon('more')}</button>
        </div>`;
      }).join('');
      return `<section class="result-source"><h2>${esc(this.sources[src] || src)} <span class="dim">(${list.length})</span></h2>
        ${err ? `<p class="hint error-text">Suche nicht möglich: ${esc(err)}</p>` : ''}
        ${rows || (err ? '' : '<p class="hint">Keine Treffer.</p>')}</section>`;
    }).join('');
    this.results.innerHTML = `<div class="search-head"><button class="btn" data-a="home">${icon('prev')}Übersicht</button>
      <span class="dim">${total} Treffer für „${esc(query)}“</span></div>${sections}`;
    this.header.setSub(`Suche: ${query}`);
    this.results.querySelector('[data-a="home"]').onclick = () => this.showHome();
    this.results.onclick = (e) => {
      const row = e.target.closest('.result-row');
      const a = e.target.closest('[data-a]')?.dataset.a;
      if (!row || !a) return;
      this.onResult(this.found[+row.dataset.i], a);
    };
    this.results.ondblclick = (e) => {
      const row = e.target.closest('.result-row');
      if (row && !e.target.closest('[data-a]')) this.onResult(this.found[+row.dataset.i], 'play');
    };
    this.results.oncontextmenu = (e) => {
      const row = e.target.closest('.result-row');
      if (!row) return;
      e.preventDefault();
      const r = this.found[+row.dataset.i];
      showMenu([
        { label: 'Abspielen', icon: 'play', action: () => this.onResult(r, 'play') },
        { label: 'Zur Warteschlange hinzufügen', icon: 'add', action: () => this.onResult(r, 'queue') },
        { label: 'Seite im Portal öffnen', icon: 'video', action: () => this.onResult(r, 'page') },
      ], e.clientX, e.clientY);
    };
  }

  resultItem(r) {
    const item = { url: r.url, title: r.title, artist: r.subtitle || '', album: this.sources[r.source] || '',
      duration: r.duration || null, cover: r.thumbnail || null, kind: r.kind === 'audio' ? 'audio' : 'video',
      online: true, media_id: null, options: {}, display_title: r.title };
    if (r.stream) Object.assign(item, { stream: r.stream, direct_stream: true });   // Mediatheken: direkte Adresse
    return item;
  }

  onResult(r, action) {
    if (!r) return;
    if (action === 'play') this.ctx.player.playItems([this.resultItem(r)], 0);
    else if (action === 'queue') { this.ctx.player.enqueue([this.resultItem(r)], false); toast('Zur Warteschlange hinzugefügt.'); }
    else if (action === 'page') this.open(r.url);
  }

  open(url) {
    this.tiles.hidden = true;
    this.results.hidden = true;
    this.searchBar.hidden = true;
    this.toolbar.hidden = false;
    this.viewHost.hidden = false;
    this.address.value = url;
    if (!this.view) this.createView(url);
    else if (this.viewReady) this.view.loadURL(url).catch(() => {});   // Ladefehler meldet did-fail-load
    else this.view.src = url;
  }

  currentUrl() {
    try { return this.view.getURL(); } catch (_) { return this.address.value; }
  }

  async onNavigated() {
    const url = this.currentUrl();
    if (!url || url === 'about:blank') return;
    if (document.activeElement !== this.address) this.address.value = url;   // nicht beim Tippen überschreiben
    this.supported = null;
    try {
      const res = await api.post('/api/online/check', { url });
      if (this.currentUrl() !== url) return;
      this.supported = res.supported;
      this.setHint(res.supported
        ? 'Diese Seite kann in Mediaverse abgespielt werden.'
        : 'Öffne eine einzelne Sendung bzw. ein Video und wähle dann „In Mediaverse abspielen“.', false);
    } catch (_) { this.setHint('', false); }
  }

  updateTitle() {
    try { this.header.setSub(this.view.getTitle()); } catch (_) { /* noch nicht geladen */ }
  }

  setHint(text, isError) {
    this.hint.textContent = text;
    this.hint.hidden = !text;
    this.hint.classList.toggle('error-text', !!isError);
  }

  item() {
    const url = this.currentUrl();
    let title = '';
    try { title = this.view.getTitle(); } catch (_) { /* egal */ }
    return { url, title, artist: '', album: '', duration: null, cover: null, kind: 'video', online: true,
      media_id: null, options: {}, display_title: title || url };
  }

  pauseWebPlayer() {
    // Läuft das Video schon im Player der Webseite, dort anhalten
    this.view?.executeJavaScript("document.querySelectorAll('video,audio').forEach((m) => m.pause())").catch(() => {});
  }

  onAction(action) {
    const v = this.view;
    if (action === 'home') { this.showHome(); return; }
    if (!v) return;
    if (action === 'back' && v.canGoBack()) v.goBack();
    if (action === 'forward' && v.canGoForward()) v.goForward();
    if (action === 'reload') v.reload();
    if (action === 'play') {
      this.pauseWebPlayer();
      this.ctx.player.playItems([this.item()], 0);
    }
    if (action === 'queue') {
      this.ctx.player.enqueue([this.item()], false);
      toast('Zur Warteschlange hinzugefügt.');
    }
  }
}
