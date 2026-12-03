// Videoportale und Mediatheken: Webseite eingebettet anzeigen, Inhalte im eigenen Player abspielen.
import * as api from '../api.js';
import { pageHeader, toast } from '../components.js';
import { icon } from '../icons.js';
import { esc, h } from '../util.js';

// Farben der Kacheln (nur zur Unterscheidung, keine Markenlogos)
const TILE_COLORS = {
  youtube: '#e62117', dailymotion: '#0066dc', ardmediathek: '#003480', ardsounds: '#1c5aa8',
  zdf: '#fa7d19', orfon: '#c4161c', npo: '#ff6d00',
};

export class OnlinePage {
  constructor(ctx) {
    this.ctx = ctx;
    this.portals = [];
    this.supported = null;
    this.el = h('<section class="page online-page"></section>');
    this.header = pageHeader('Mediatheken & Videoportale',
      'YouTube, Dailymotion, ARD Mediathek, ARD Sounds, ZDF, ORF ON und NPO Start – im eigenen Player abspielen');
    this.tiles = h('<div class="portal-tiles"></div>');
    this.toolbar = h(`<div class="browser-bar" hidden>
      <button class="icon-btn" data-a="home" title="Übersicht">${icon('queue')}</button>
      <button class="icon-btn" data-a="back" title="Zurück">${icon('prev')}</button>
      <button class="icon-btn" data-a="forward" title="Vor">${icon('next')}</button>
      <button class="icon-btn" data-a="reload" title="Neu laden">${icon('refresh')}</button>
      <input type="url" class="address" spellcheck="false" placeholder="Adresse einer Sendung oder eines Videos">
      <button class="btn primary" data-a="play" title="Video bzw. Sendung dieser Seite im Mediaverse-Player abspielen">${icon('play')}In Mediaverse abspielen</button>
      <button class="btn" data-a="queue" title="Zur Warteschlange hinzufügen">${icon('add')}Warteschlange</button>
    </div>`);
    this.hint = h('<p class="hint browser-hint" hidden></p>');
    this.view = null;   // <webview> wird erst beim ersten Öffnen eines Portals erzeugt
    this.viewHost = h('<div class="webview-host" hidden></div>');
    this.el.append(this.header.el, this.toolbar, this.hint, this.tiles, this.viewHost);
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
      } catch (err) { toast(err.message, true); return; }
      this.renderTiles();
    }
  }

  renderTiles() {
    this.tiles.innerHTML = this.portals.map((p) => `
      <button class="portal-tile" data-url="${esc(p.url)}" style="--tile:${TILE_COLORS[p.key] || 'var(--accent)'}">
        <span class="portal-mark">${icon(p.kind === 'audio' ? 'radio' : 'video')}</span>
        <span class="portal-name">${esc(p.label)}</span>
        <span class="portal-url">${esc(p.url.replace(/^https:\/\/(www\.)?/, '').replace(/\/$/, ''))}</span>
      </button>`).join('') + `<p class="hint portal-note">Inhalte mit Kopierschutz (DRM) – z. B. viele Sendungen bei NPO
      Start – lassen sich weder im eingebetteten Browser noch in Mediaverse abspielen.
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
    view.setAttribute('useragent', navigator.userAgent.replace(/ (Electron|mediaverse-player)\/\S+/g, ''));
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

  open(url) {
    this.tiles.hidden = true;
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
    if (action === 'home') {
      this.tiles.hidden = false; this.toolbar.hidden = true; this.viewHost.hidden = true; this.hint.hidden = true;
      this.header.setSub('YouTube, Dailymotion, ARD Mediathek, ARD Sounds, ZDF, ORF ON und NPO Start – im eigenen Player abspielen');
      return;
    }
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
