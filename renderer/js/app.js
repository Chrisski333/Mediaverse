// Einstiegspunkt der Oberfläche.
import * as api from './api.js';
import { confirmDialog, modal, prompt, showMenu, toast } from './components.js';
import { icon, installIcons } from './icons.js';
import { Player } from './player.js';
import { PlayerBar } from './playerbar.js';
import { openSettings } from './settings.js';
import { DiscPage } from './pages/disc.js';
import { AlbumsPage, ArtistsPage, PlaylistPage, SongsPage, VideosPage } from './pages/library.js';
import { NowPlayingPage } from './pages/nowplaying.js';
import { RadioPage, TvPage } from './pages/streams.js';
import { OnlinePage } from './pages/online.js';
import { AntennaPage } from './pages/antenna.js';
import { $, debounce, esc, formatDuration, h } from './util.js';

const LIBRARY_PAGES = new Set(['recent', 'songs', 'albums', 'artists', 'videos']);

const NAV = [
  { section: 'Wiedergabe' },
  { page: 'now', label: 'Aktuelle Wiedergabe', icon: 'play' },
  { section: 'Mediathek' },
  { page: 'recent', label: 'Zuletzt hinzugefügt', icon: 'clock' },
  { page: 'songs', label: 'Titel', icon: 'music' },
  { page: 'albums', label: 'Alben', icon: 'album' },
  { page: 'artists', label: 'Interpreten', icon: 'artist' },
  { page: 'videos', label: 'Videos', icon: 'video' },
  { section: 'Geräte' },
  { page: 'disc', label: 'Disc-Laufwerk', icon: 'disc', id: 'nav-disc' },
  { page: 'antenna', label: 'DAB+ & DVB-T2', icon: 'antenna' },
  { section: 'Internet' },
  { page: 'radio', label: 'Radio', icon: 'radio' },
  { page: 'tv', label: 'Fernsehen', icon: 'tv' },
  { page: 'online', label: 'Mediatheken & Portale', icon: 'video' },
  { section: 'Wiedergabelisten' },
];

class App {
  async start() {
    installIcons();
    await api.connect();
    this.state = await api.get('/api/state');
    this.applyTheme();
    this.player = new Player(this.state.settings);
    this.playlists = [];
    this.pages = {};
    this.currentPage = null;
    this.currentPlaylist = null;
    const ctx = this.ctx();
    this.pages = {
      now: new NowPlayingPage(ctx),
      recent: new SongsPage(ctx, { title: 'Zuletzt hinzugefügt', recent: true }),
      songs: new SongsPage(ctx),
      albums: new AlbumsPage(ctx),
      artists: new ArtistsPage(ctx),
      videos: new VideosPage(ctx),
      playlist: new PlaylistPage(ctx),
      disc: new DiscPage(ctx),
      radio: new RadioPage(ctx),
      tv: new TvPage(ctx),
      online: new OnlinePage(ctx),
      antenna: new AntennaPage(ctx),
    };
    const content = $('#content');
    for (const page of Object.values(this.pages)) { page.el.hidden = true; content.appendChild(page.el); }
    this.bar = new PlayerBar($('#playerbar'), ctx);
    this.player.addEventListener('error', (e) => toast(e.detail, true));
    this.player.addEventListener('current', (e) => {
      const item = e.detail;
      document.title = item ? `${item.title || item.display_title} – Mediaverse` : 'Mediaverse';
      if (item && this.player.isVideo && this.currentPage !== 'now') this.showPage('now');
    });
    this.buildNav();
    await this.refreshPlaylists();
    this.bindSearch();
    this.bindKeys();
    this.bindNative();
    this.bindDragDrop();
    this.bindScanEvents();
    this.bindRecordings();
    if (!this.state.audio.available) {
      modal({ title: 'libmpv fehlt', body: `<p>${esc(this.state.audio.error || '')}</p>`, buttons: [{ label: 'OK', primary: true }] });
    }
    await this.showPage('songs');
    const pending = await window.native.pendingPaths();
    if (pending.length) this.openPaths(pending);
  }

  // ------------------------------------------------------------ Kontext für Seiten
  ctx() {
    return {
      get state() { return app.state; },
      get player() { return app.player; },
      showPage: (name) => this.showPage(name),
      toggleFullscreen: () => this.toggleFullscreen(),
      trackMenu: (rows, e, extra) => this.trackMenu(rows, e, extra),
      addLibraryFolder: () => this.addLibraryFolder(),
      refreshLibrary: () => this.refreshLibrary(),
      refreshPlaylists: () => this.refreshPlaylists(),
      renamePlaylist: (id) => this.renamePlaylist(id),
      exportPlaylist: (id) => this.exportPlaylist(id),
      deletePlaylist: (id) => this.deletePlaylist(id),
      onDrivesChanged: (drives) => this.onDrivesChanged(drives),
      applyTheme: () => this.applyTheme(),
      toggleRecording: () => this.toggleRecording(),
      recordingFor: (url) => this.recordingFor(url),
    };
  }

  applyTheme() {
    const mode = this.state.settings.theme || 'system';
    const dark = mode === 'dark' || (mode === 'system' && window.matchMedia('(prefers-color-scheme: dark)').matches);
    document.documentElement.dataset.theme = dark ? 'dark' : 'light';
    window.native.setTheme(mode);
    if (!this.themeListener) {
      this.themeListener = true;
      window.matchMedia('(prefers-color-scheme: dark)').addEventListener('change', () => this.applyTheme());
    }
  }

  // ------------------------------------------------------------ Navigation
  buildNav() {
    const nav = $('#nav');
    nav.innerHTML = NAV.map((n) => (n.section
      ? `<div class="nav-section">${esc(n.section)}</div>`
      : `<div class="nav-item" data-page="${n.page}" ${n.id ? `id="${n.id}"` : ''}>${icon(n.icon)}<span>${esc(n.label)}</span></div>`)).join('')
      + '<div id="nav-playlists"></div>';
    nav.addEventListener('click', (e) => {
      const it = e.target.closest('.nav-item');
      if (!it) return;
      if (it.dataset.action === 'new-playlist') { this.newPlaylist(); return; }
      if (it.dataset.playlist) { this.showPlaylist(Number(it.dataset.playlist)); return; }
      this.showPage(it.dataset.page);
    });
    nav.addEventListener('contextmenu', (e) => {
      const it = e.target.closest('[data-playlist]');
      if (!it) return;
      e.preventDefault();
      const id = Number(it.dataset.playlist);
      showMenu([
        { label: 'Abspielen', action: async () => {
          const rows = await api.get(`/api/playlists/${id}`);
          this.player.playItems(rows.map((r) => r.item), 0);
        } },
        { label: 'Umbenennen …', action: () => this.renamePlaylist(id) },
        { label: 'Als M3U exportieren …', action: () => this.exportPlaylist(id) },
        { label: 'Löschen', action: () => this.deletePlaylist(id) },
      ], e.clientX, e.clientY);
    });
  }

  markNav() {
    for (const el of document.querySelectorAll('#nav .nav-item')) {
      const active = this.currentPage === 'playlist'
        ? Number(el.dataset.playlist) === this.currentPlaylist?.id
        : el.dataset.page === this.currentPage;
      el.classList.toggle('active', active);
    }
  }

  async showPage(name) {
    const page = this.pages[name];
    if (!page) return;
    if (this.currentPage && this.currentPage !== name) {
      const old = this.pages[this.currentPage];
      old.el.hidden = true;
      old.onHide?.();
    }
    this.currentPage = name;
    page.el.hidden = false;
    this.markNav();
    try {
      if (LIBRARY_PAGES.has(name)) await page.setSearch($('#search').value.trim());
      else await page.onShow();
    } catch (err) {
      toast(err.message, true);
    }
  }

  async showPlaylist(id) {
    const pl = this.playlists.find((p) => p.id === id);
    if (!pl) return;
    this.currentPlaylist = pl;
    await this.showPage('playlist');
    await this.pages.playlist.show(pl);
  }

  bindSearch() {
    const input = $('#search');
    input.addEventListener('input', debounce(() => {
      const text = input.value.trim();
      if (!LIBRARY_PAGES.has(this.currentPage)) {
        if (!text) return;
        this.showPage('songs');
        return;
      }
      this.pages[this.currentPage].setSearch(text).catch((e) => toast(e.message, true));
    }, 250));
  }

  onDrivesChanged(drives) {
    const loaded = drives.find((d) => !['empty', 'unknown', 'data'].includes(d.disc_type));
    $('#nav-disc span').textContent = loaded ? (loaded.label || loaded.type_label) : 'Disc-Laufwerk';
  }

  // ------------------------------------------------------------ Mediathek
  async refreshLibrary() {
    if (LIBRARY_PAGES.has(this.currentPage)) await this.pages[this.currentPage].refresh().catch(() => {});
    if (this.currentPage === 'playlist') await this.pages.playlist.refresh().catch(() => {});
  }

  async addLibraryFolder() {
    const paths = await window.native.openDialog({ directory: true, title: 'Ordner zur Mediathek hinzufügen' });
    if (!paths.length) return;
    const folders = [...new Set([...(this.state.settings.library_folders || []), ...paths])];
    this.state = await api.post('/api/settings', { values: { library_folders: folders } });
  }

  bindScanEvents() {
    const box = $('#scan-status');
    const text = $('#scan-text');
    const bar = $('#scan-progress');
    api.on('scan.started', () => { box.hidden = false; text.textContent = 'Mediathek wird aktualisiert …'; bar.removeAttribute('value'); });
    api.on('scan.progress', (d) => {
      box.hidden = false;
      bar.max = d.total; bar.value = d.done;
      text.textContent = `Mediathek wird aktualisiert … ${d.done}/${d.total}`;
    });
    api.on('scan.finished', (d) => {
      box.hidden = true;
      this.refreshLibrary();
      toast(`Mediathek aktualisiert – ${d.count} Mediendateien gefunden.`);
    });
    if (this.state.scanning) { box.hidden = false; text.textContent = 'Mediathek wird aktualisiert …'; }
  }

  // ------------------------------------------------------------ Mitschnitte
  bindRecordings() {
    this.recordings = new Map();          // Job-ID → { job, sourceUrl }
    const update = (job) => {
      const entry = this.recordings.get(job.id) || { sourceUrl: job.url };
      entry.job = job;
      this.recordings.set(job.id, entry);
      this.renderRecordings();
    };
    api.on('record.started', update);
    api.on('record.progress', update);
    api.on('record.stopped', (job) => {
      this.recordings.delete(job.id);
      this.renderRecordings();
      if (job.status === 'stopped') {
        toast(`Mitschnitt gespeichert: ${job.path.split(/[\\/]/).pop()}`, false,
          { label: 'Im Ordner anzeigen', run: () => window.native.showItemInFolder(job.path) });
        this.refreshLibrary();
      } else {
        toast(`Mitschnitt fehlgeschlagen: ${job.error || 'unbekannter Fehler'}`, true);
      }
    });
    $('#recordings').addEventListener('click', (e) => {
      const id = e.target.closest('[data-stop]')?.dataset.stop;
      if (id) api.post('/api/record/stop', { id }).catch((err) => toast(err.message, true));
    });
    api.get('/api/record').then((jobs) => jobs.filter((j) => j.status === 'recording').forEach(update)).catch(() => {});
  }

  recordingFor(url) {
    if (!this.recordings) return null;
    for (const { job, sourceUrl } of this.recordings.values()) {
      if (sourceUrl === url && job.status === 'recording') return job;
    }
    return null;
  }

  renderRecordings() {
    const box = $('#recordings');
    const jobs = [...this.recordings.values()].map((e) => e.job).filter((j) => j.status === 'recording');
    box.hidden = !jobs.length;
    box.innerHTML = jobs.map((j) => `<div class="rec-row" title="${esc(j.path)}"><span class="rec-dot"></span>
      <span class="rec-name">${esc(j.title)}</span><span class="rec-time">${formatDuration(j.seconds)}</span>
      <button class="btn" data-stop="${esc(j.id)}">Stopp</button></div>`).join('');
    this.bar.updateRecord();
  }

  async toggleRecording() {
    const item = this.player.current;
    if (!item || !['radio', 'tv', 'stream'].includes(item.kind)) {
      toast('Mitschnitte sind bei Radio- und TV-Sendern möglich.', true);
      return;
    }
    const running = this.recordingFor(item.url);
    try {
      if (running) {
        await api.post('/api/record/stop', { id: running.id });
      } else {
        const job = await api.post('/api/record/start', {
          url: item.url, title: item.title || item.display_title, kind: item.kind === 'tv' ? 'tv' : 'radio',
          options: item.options || {},
        });
        this.recordings.set(job.id, { job, sourceUrl: item.url });
        this.renderRecordings();
        toast(`Mitschnitt von „${job.title}“ gestartet.`);
      }
    } catch (err) {
      toast(err.message, true);
    }
  }

  // ------------------------------------------------------------ Wiedergabelisten
  async refreshPlaylists() {
    this.playlists = await api.get('/api/playlists');
    $('#nav-playlists').innerHTML = this.playlists.map((p) => `<div class="nav-item" data-playlist="${p.id}" title="${p.count} Titel">
      ${icon('playlist')}<span>${esc(p.name)}</span></div>`).join('')
      + `<div class="nav-item muted" data-action="new-playlist">${icon('add')}<span>Neue Wiedergabeliste …</span></div>`;
    this.markNav();
  }

  async newPlaylist(ids = []) {
    const name = await prompt('Neue Wiedergabeliste', 'Name:');
    if (!name) return null;
    const res = await api.post('/api/playlists', { name, ids });
    await this.refreshPlaylists();
    if (ids.length) toast(`${ids.length} Titel zu „${name}“ hinzugefügt.`);
    return res.id;
  }

  async addToPlaylist(ids, playlistId) {
    if (playlistId === -1) { await this.newPlaylist(ids); return; }
    await api.post(`/api/playlists/${playlistId}/add`, { ids });
    await this.refreshPlaylists();
    if (this.currentPage === 'playlist' && this.currentPlaylist?.id === playlistId) this.pages.playlist.refresh();
    toast(`${ids.length} Titel zur Wiedergabeliste hinzugefügt.`);
  }

  async renamePlaylist(id) {
    const pl = this.playlists.find((p) => p.id === id);
    const name = await prompt('Wiedergabeliste umbenennen', 'Name:', pl?.name || '');
    if (!name) return;
    await api.post(`/api/playlists/${id}/rename`, { name });
    await this.refreshPlaylists();
    if (this.currentPlaylist?.id === id) { this.currentPlaylist = this.playlists.find((p) => p.id === id); this.pages.playlist.show(this.currentPlaylist); }
  }

  async deletePlaylist(id) {
    if (!await confirmDialog('Wiedergabeliste löschen', 'Soll die Wiedergabeliste gelöscht werden? Die Dateien bleiben erhalten.', 'Löschen')) return;
    await api.post(`/api/playlists/${id}/delete`);
    await this.refreshPlaylists();
    if (this.currentPage === 'playlist' && this.currentPlaylist?.id === id) this.showPage('songs');
  }

  async exportPlaylist(id) {
    const pl = this.playlists.find((p) => p.id === id);
    const path = await window.native.saveDialog({ title: 'Als M3U exportieren', defaultPath: `${pl?.name || 'Wiedergabeliste'}.m3u`,
      filters: [{ name: 'M3U-Wiedergabeliste', extensions: ['m3u'] }] });
    if (!path) return;
    await api.post(`/api/playlists/${id}/export`, { path });
    toast('Wiedergabeliste exportiert.');
  }

  // ------------------------------------------------------------ Kontextmenü für Titel
  trackMenu(rows, e, extra = []) {
    const items = rows.map((r) => r.item);
    const ids = rows.map((r) => r.id).filter((x) => x != null);
    const p = this.player;
    showMenu([
      { label: 'Abspielen', action: () => p.playItems(items, 0) },
      { label: 'Als Nächstes abspielen', action: () => p.enqueue(items, true) },
      { label: 'Zur Warteschlange hinzufügen', action: () => p.enqueue(items, false) },
      ids.length ? { label: 'Zur Wiedergabeliste hinzufügen', submenu: [
        { label: 'Neue Wiedergabeliste …', action: () => this.addToPlaylist(ids, -1) },
        ...(this.playlists.length ? ['sep'] : []),
        ...this.playlists.map((pl) => ({ label: pl.name, action: () => this.addToPlaylist(ids, pl.id) })),
      ] } : null,
      ...(rows.length === 1 && rows[0].path ? ['sep', { label: 'Im Dateimanager anzeigen', action: () => window.native.showItemInFolder(rows[0].path) }] : []),
      ...(extra.length ? extra : (ids.length && this.currentPage !== 'playlist' ? ['sep', {
        label: 'Aus der Mediathek entfernen',
        action: async () => { await api.post('/api/library/remove', { ids }); this.refreshLibrary(); },
      }] : [])),
    ], e.clientX, e.clientY);
  }

  // ------------------------------------------------------------ Öffnen
  async openPaths(paths) {
    try {
      const items = await api.post('/api/open', { paths });
      if (items.length) this.player.playItems(items, 0);
      else toast('Keine abspielbaren Medien gefunden.', true);
    } catch (err) { toast(err.message, true); }
  }

  async openFiles() {
    const paths = await window.native.openDialog({
      multiple: true, title: 'Dateien öffnen',
      filters: [
        { name: 'Mediendateien', extensions: ['mp3', 'm4a', 'aac', 'flac', 'wav', 'aiff', 'aif', 'ogg', 'oga', 'opus', 'wma', 'ape', 'wv', 'mka',
          'mp4', 'm4v', 'mkv', 'webm', 'avi', 'mov', 'wmv', 'mpg', 'mpeg', 'ts', 'm2ts', 'mts', 'vob', 'flv', 'ogv', '3gp', 'm3u', 'm3u8', 'pls', 'iso'] },
        { name: 'Alle Dateien', extensions: ['*'] },
      ],
    });
    if (paths.length) this.openPaths(paths);
  }

  async openFolder() {
    const paths = await window.native.openDialog({ directory: true, title: 'Ordner abspielen' });
    if (paths.length) this.openPaths(paths);
  }

  async openUrl() {
    const url = await prompt('Adresse öffnen', 'URL eines Streams (Radio, TV, HLS/m3u8, Video-Datei):', '', 'https://…');
    if (url) this.openPaths([url]);
  }

  // ------------------------------------------------------------ Vollbild
  async toggleFullscreen(force) {
    const on = force ?? !document.body.classList.contains('fullscreen');
    if (on && this.currentPage !== 'now') await this.showPage('now');
    document.body.classList.toggle('fullscreen', on);
    document.body.classList.remove('idle');
    await window.native.setFullscreen(on);
    this.bar.setFullscreenIcon(on);
    if (on) this.armIdle();
  }

  armIdle() {
    clearTimeout(this.idleTimer);
    document.body.classList.remove('idle');
    if (!document.body.classList.contains('fullscreen')) return;
    this.idleTimer = setTimeout(() => {
      if (!$('#playerbar').matches(':hover')) document.body.classList.add('idle');
    }, 2500);
  }

  // ------------------------------------------------------------ Eingaben
  bindKeys() {
    document.addEventListener('mousemove', () => this.armIdle());
    document.addEventListener('keydown', (e) => {
      if (e.target.closest('input, select, textarea') || document.querySelector('.modal-back')) return;
      const p = this.player;
      const key = e.key;
      if (key === ' ') { e.preventDefault(); p.playPause(); } else if (key === 'ArrowRight' && !e.ctrlKey && !e.metaKey) { p.seekRelative(10); } else if (key === 'ArrowLeft' && !e.ctrlKey && !e.metaKey) { p.seekRelative(-10); } else if (key === 'm' || key === 'M') { p.toggleMute(); } else if (key === 'f' || key === 'F') { this.toggleFullscreen(); } else if (key === 'p' || key === 'P') { p.togglePip(); } else if (key === 'r' || key === 'R') { this.toggleRecording(); } else if (key === 'Escape' && document.body.classList.contains('fullscreen')) { this.toggleFullscreen(false); } else return;
      this.armIdle();
    });
  }

  bindNative() {
    const p = this.player;
    const commands = {
      'open-files': () => this.openFiles(), 'open-folder': () => this.openFolder(), 'open-url': () => this.openUrl(),
      'open-disc': async () => { await this.showPage('disc'); this.pages.disc.openFolder(true); },
      'add-folder': () => this.addLibraryFolder(), rescan: () => api.post('/api/library/scan'),
      'new-playlist': () => this.newPlaylist(), settings: () => openSettings(this.ctx()),
      'play-pause': () => p.playPause(), stop: () => p.stop(), next: () => p.next(), previous: () => p.previous(),
      'volume-up': () => p.setVolume(p.volume + 5), 'volume-down': () => p.setVolume(p.volume - 5),
      shuffle: () => p.setShuffle(!p.shuffle), repeat: () => p.cycleRepeat(),
      fullscreen: () => this.toggleFullscreen(), search: () => $('#search').focus(),
      about: () => this.about(),
      'show-log': () => window.native.showItemInFolder(this.state.log_path),
    };
    window.native.on('menu', (cmd) => {
      if (cmd.startsWith('page:')) this.showPage(cmd.slice(5));
      else commands[cmd]?.();
    });
    window.native.on('open-paths', (paths) => this.openPaths(paths));
    window.native.on('window:fullscreen', (on) => {
      if (!on && document.body.classList.contains('fullscreen')) {
        document.body.classList.remove('fullscreen', 'idle');
        this.bar.setFullscreenIcon(false);
      }
    });
    window.native.on('backend:died', (log) => modal({
      title: 'Backend beendet', body: `<p>Der Hintergrunddienst wurde unerwartet beendet. Bitte starte die App neu.</p><pre style="white-space:pre-wrap;font-size:11px">${esc(log)}</pre>`,
      buttons: [{ label: 'OK', primary: true }],
    }));
  }

  bindDragDrop() {
    document.addEventListener('dragover', (e) => { e.preventDefault(); e.dataTransfer.dropEffect = 'copy'; });
    document.addEventListener('drop', (e) => {
      e.preventDefault();
      const paths = [...e.dataTransfer.files].map((f) => window.native.pathForFile(f)).filter(Boolean);
      const url = e.dataTransfer.getData('text/uri-list') || e.dataTransfer.getData('text/plain');
      if (!paths.length && /^https?:\/\//.test(url)) paths.push(url.trim());
      if (paths.length) this.openPaths(paths);
    });
  }

  async about() {
    const info = await window.native.appInfo();
    modal({
      title: 'Über Mediaverse',
      body: h(`<div><img src="img/icon-256.png" alt="" width="96" height="96" style="float:left;margin:0 16px 8px 0">
        <p><b>Mediaverse ${esc(info.version)}</b><br>Media-Player für Windows, macOS und Linux.</p>
        <p class="hint">Oberfläche: Electron ${esc(info.electron)} (Chromium ${esc(info.chrome)}) · Wiedergabe: libmpv ·
        Backend: Python ${esc(this.state.version)}<br>CD-Daten: MusicBrainz · Radio: radio-browser.info · TV: iptv-org</p></div>`),
      buttons: [{ label: 'OK', primary: true }],
    });
  }
}

const app = new App();
window.addEventListener('DOMContentLoaded', () => {
  app.start().catch((err) => {
    document.body.innerHTML = `<div class="empty"><h2>Mediaverse konnte nicht starten</h2><p>${esc(err.message)}</p></div>`;
  });
});
