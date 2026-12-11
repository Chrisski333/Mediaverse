// Entry point of the user interface.
//
// The App class builds the navigation and pages, connects the player, the player bar
// and the backend events, and implements the global commands (menu, keyboard,
// drag and drop, recordings, playlists). Pages receive a small context object
// (ctx()) instead of the App itself.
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
import { ConvertPage } from './pages/convert.js';
import { $, debounce, esc, formatDuration, h } from './util.js';

// Pages that are filtered by the search field in the title bar
const LIBRARY_PAGES = new Set(['recent', 'songs', 'albums', 'artists', 'videos', 'recent-videos']);

// Sidebar: section headings and page entries (the playlists are filled in dynamically)
const NAV = [
  { section: 'Wiedergabe' },
  { page: 'now', label: 'Aktuelle Wiedergabe', icon: 'play' },
  { section: 'Wiedergabelisten' },
  { playlists: true },
  // The media library is split into audio and video
  { section: 'Audio' },
  { page: 'songs', label: 'Titel', icon: 'music' },
  { page: 'albums', label: 'Alben', icon: 'album' },
  { page: 'artists', label: 'Interpreten', icon: 'artist' },
  { page: 'recent', label: 'Zuletzt hinzugefügt', icon: 'clock' },
  { section: 'Video' },
  { page: 'videos', label: 'Alle Videos', icon: 'video' },
  { page: 'recent-videos', label: 'Zuletzt hinzugefügt', icon: 'clock' },
  { section: 'Geräte & Werkzeuge' },
  { page: 'disc', label: 'Disc-Laufwerk', icon: 'disc', id: 'nav-disc' },
  { page: 'convert', label: 'Konvertieren', icon: 'convert' },
  { section: 'Internet' },
  { page: 'radio', label: 'Radio', icon: 'radio' },
  { page: 'tv', label: 'Fernsehen', icon: 'tv' },
  { page: 'online', label: 'Mediatheken & Portale', icon: 'video' },
];

class App {
  // Starts the UI: connects to the backend, loads the state and creates all pages.
  async start() {
    installIcons();
    await api.connect();
    this.state = await api.get('/api/state');
    this.applyTheme();
    this.player = new Player(this.state.settings, () => this.state.settings);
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
      'recent-videos': new VideosPage(ctx, { title: 'Zuletzt hinzugefügte Videos', recent: true }),
      convert: new ConvertPage(ctx),
      playlist: new PlaylistPage(ctx),
      disc: new DiscPage(ctx),
      radio: new RadioPage(ctx),
      tv: new TvPage(ctx),
      online: new OnlinePage(ctx),
    };
    // All pages stay in the DOM; only the current one is visible
    const content = $('#content');
    for (const page of Object.values(this.pages)) { page.el.hidden = true; content.appendChild(page.el); }
    this.bar = new PlayerBar($('#playerbar'), ctx);
    this.player.addEventListener('error', (e) => toast(e.detail, true));
    // Window title follows the current item; videos switch to the "now playing" page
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
    this.bindDownloads();
    if (!this.state.audio.available) {
      modal({ title: 'libmpv fehlt', body: `<p>${esc(this.state.audio.error || '')}</p>`, buttons: [{ label: 'OK', primary: true }] });
    }
    await this.showPage('songs');
    // Files passed on the command line / opened with the app before the UI was ready
    const pending = await window.native.pendingPaths();
    if (pending.length) this.openPaths(pending);
  }

  // ------------------------------------------------------------ context for pages
  // The interface pages use to reach the app (state and player as live getters).
  ctx() {
    return {
      get state() { return app.state; },
      get player() { return app.player; },
      showPage: (name) => this.showPage(name),
      toggleFullscreen: () => this.toggleFullscreen(),
      trackMenu: (rows, e, extra) => this.trackMenu(rows, e, extra),
      addLibraryFolder: () => this.addLibraryFolder(),
      refreshLibrary: () => this.refreshLibrary(),
      refreshStations: () => { this.pages.radio.show(); this.pages.tv.show(); },
      refreshPlaylists: () => this.refreshPlaylists(),
      renamePlaylist: (id) => this.renamePlaylist(id),
      exportPlaylist: (id) => this.exportPlaylist(id),
      deletePlaylist: (id) => this.deletePlaylist(id),
      onDrivesChanged: (drives) => this.onDrivesChanged(drives),
      applyTheme: () => this.applyTheme(),
      toggleRecording: () => this.toggleRecording(),
      recordingFor: (url) => this.recordingFor(url),
      download: (url, mode, title) => this.download(url, mode, title),
    };
  }

  // Applies the theme setting (system/dark/light) to the page and to native UI parts.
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

  // ------------------------------------------------------------ navigation
  // Builds the sidebar; clicks and context menus are handled by delegation.
  buildNav() {
    const nav = $('#nav');
    nav.innerHTML = NAV.map((n) => {
      if (n.playlists) return '<div id="nav-playlists"></div>';
      if (n.section) return `<div class="nav-section">${esc(n.section)}</div>`;
      return `<div class="nav-item" data-page="${n.page}" ${n.id ? `id="${n.id}"` : ''}>${icon(n.icon)}<span>${esc(n.label)}</span></div>`;
    }).join('');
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

  // Highlights the entry of the current page (or playlist).
  markNav() {
    for (const el of document.querySelectorAll('#nav .nav-item')) {
      const active = this.currentPage === 'playlist'
        ? Number(el.dataset.playlist) === this.currentPlaylist?.id
        : el.dataset.page === this.currentPage;
      el.classList.toggle('active', active);
    }
  }

  // Shows a page; library pages are (re)loaded with the current search text.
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

  // Shows one of the user's playlists.
  async showPlaylist(id) {
    const pl = this.playlists.find((p) => p.id === id);
    if (!pl) return;
    this.currentPlaylist = pl;
    await this.showPage('playlist');
    await this.pages.playlist.show(pl);
  }

  // Search field: filters library pages; typing elsewhere switches to the track list.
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

  // Shows the name of an inserted disc in the sidebar.
  onDrivesChanged(drives) {
    const loaded = drives.find((d) => !['empty', 'unknown', 'data'].includes(d.disc_type));
    $('#nav-disc span').textContent = loaded ? (loaded.label || loaded.type_label) : 'Disc-Laufwerk';
  }

  // ------------------------------------------------------------ media library
  // Reloads the visible library page (e.g. after a scan or a change of settings).
  async refreshLibrary() {
    if (LIBRARY_PAGES.has(this.currentPage)) await this.pages[this.currentPage].refresh().catch(() => {});
    if (this.currentPage === 'playlist') await this.pages.playlist.refresh().catch(() => {});
  }

  // Adds folders to the library (the backend starts a scan for new folders).
  async addLibraryFolder() {
    const paths = await window.native.openDialog({ directory: true, title: 'Ordner zur Mediathek hinzufügen' });
    if (!paths.length) return;
    const folders = [...new Set([...(this.state.settings.library_folders || []), ...paths])];
    this.state = await api.post('/api/settings', { values: { library_folders: folders } });
  }

  // Progress display of library scans in the sidebar.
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

  // ------------------------------------------------------------ recordings
  // Keeps the list of running recordings up to date from the backend events.
  bindRecordings() {
    this.recordings = new Map();          // job ID → { job, sourceUrl }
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
    // Recordings that were already running when the UI was (re)loaded
    api.get('/api/record').then((jobs) => jobs.filter((j) => j.status === 'recording').forEach(update)).catch(() => {});
  }

  // ------------------------------------------------------------ downloads
  // Running downloads (yt-dlp) with progress and cancel buttons below the recordings.
  bindDownloads() {
    this.downloads = new Map();
    const update = (job) => { this.downloads.set(job.id, job); this.renderDownloads(); };
    api.on('download.started', update);
    api.on('download.progress', update);
    api.on('download.finished', (job) => {
      this.downloads.delete(job.id);
      this.renderDownloads();
      if (job.status === 'done') {
        toast(`Heruntergeladen: ${job.path.split(/[\\/]/).pop()}`, false,
          { label: 'Im Ordner anzeigen', run: () => window.native.showItemInFolder(job.path) });
        this.refreshLibrary();
      } else if (job.status === 'failed') {
        toast(`Download fehlgeschlagen: ${job.error || 'unbekannter Fehler'}`, true);
      }
    });
    $('#downloads').addEventListener('click', (e) => {
      const id = e.target.closest('[data-cancel]')?.dataset.cancel;
      if (id) api.post('/api/download/cancel', { id }).catch((err) => toast(err.message, true));
    });
    api.get('/api/download').then((jobs) => jobs.filter((j) => !['done', 'failed', 'cancelled'].includes(j.status))
      .forEach(update)).catch(() => {});
  }

  renderDownloads() {
    const box = $('#downloads');
    const jobs = [...this.downloads.values()];
    box.hidden = !jobs.length;
    box.innerHTML = jobs.map((j) => {
      const pct = Math.round((j.progress || 0) * 100);
      const state = j.status === 'processing' ? 'wird verarbeitet' : j.status === 'starting' ? 'startet' : `${pct} %`;
      return `<div class="dl-row" title="${esc(j.title)}">${icon('rip')}
        <div class="dl-text"><span class="dl-name">${esc(j.title)}</span><progress max="100" value="${pct}"></progress></div>
        <span class="dl-state">${esc(state)}</span><button class="btn" data-cancel="${esc(j.id)}">Abbrechen</button></div>`;
    }).join('');
  }

  // Starts a download (page address of a portal or a direct address).
  async download(url, mode = 'video', title = '') {
    try {
      await api.post('/api/download/start', { url, mode, title });
      toast(mode === 'audio' ? 'Download (nur Ton) gestartet.' : 'Download gestartet.');
    } catch (err) { toast(err.message, true); }
  }

  // Running recording of a station (by its URL) or null.
  recordingFor(url) {
    if (!this.recordings) return null;
    for (const { job, sourceUrl } of this.recordings.values()) {
      if (sourceUrl === url && job.status === 'recording') return job;
    }
    return null;
  }

  // List of running recordings with stop buttons (sidebar).
  renderRecordings() {
    const box = $('#recordings');
    const jobs = [...this.recordings.values()].map((e) => e.job).filter((j) => j.status === 'recording');
    box.hidden = !jobs.length;
    box.innerHTML = jobs.map((j) => `<div class="rec-row" title="${esc(j.path)}"><span class="rec-dot"></span>
      <span class="rec-name">${esc(j.title)}</span><span class="rec-time">${formatDuration(j.seconds)}</span>
      <button class="btn" data-stop="${esc(j.id)}">Stopp</button></div>`).join('');
    this.bar.updateRecord();
  }

  // Starts or stops recording the current radio/TV station (button in the player bar, key R).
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

  // ------------------------------------------------------------ playlists
  // Reloads the playlists in the sidebar.
  async refreshPlaylists() {
    this.playlists = await api.get('/api/playlists');
    $('#nav-playlists').innerHTML = this.playlists.map((p) => `<div class="nav-item" data-playlist="${p.id}" title="${p.count} Titel">
      ${icon('playlist')}<span>${esc(p.name)}</span></div>`).join('')
      + `<div class="nav-item muted" data-action="new-playlist">${icon('add')}<span>Neue Wiedergabeliste …</span></div>`;
    this.markNav();
  }

  // Asks for a name and creates a playlist (optionally with tracks); returns its ID.
  async newPlaylist(ids = []) {
    const name = await prompt('Neue Wiedergabeliste', 'Name:');
    if (!name) return null;
    const res = await api.post('/api/playlists', { name, ids });
    await this.refreshPlaylists();
    if (ids.length) toast(`${ids.length} Titel zu „${name}“ hinzugefügt.`);
    return res.id;
  }

  // Adds tracks to a playlist; -1 creates a new one.
  async addToPlaylist(ids, playlistId) {
    if (playlistId === -1) { await this.newPlaylist(ids); return; }
    await api.post(`/api/playlists/${playlistId}/add`, { ids });
    await this.refreshPlaylists();
    if (this.currentPage === 'playlist' && this.currentPlaylist?.id === playlistId) this.pages.playlist.refresh();
    toast(`${ids.length} Titel zur Wiedergabeliste hinzugefügt.`);
  }

  // Renames a playlist.
  async renamePlaylist(id) {
    const pl = this.playlists.find((p) => p.id === id);
    const name = await prompt('Wiedergabeliste umbenennen', 'Name:', pl?.name || '');
    if (!name) return;
    await api.post(`/api/playlists/${id}/rename`, { name });
    await this.refreshPlaylists();
    if (this.currentPlaylist?.id === id) { this.currentPlaylist = this.playlists.find((p) => p.id === id); this.pages.playlist.show(this.currentPlaylist); }
  }

  // Deletes a playlist after confirmation (the files are kept).
  async deletePlaylist(id) {
    if (!await confirmDialog('Wiedergabeliste löschen', 'Soll die Wiedergabeliste gelöscht werden? Die Dateien bleiben erhalten.', 'Löschen')) return;
    await api.post(`/api/playlists/${id}/delete`);
    await this.refreshPlaylists();
    if (this.currentPage === 'playlist' && this.currentPlaylist?.id === id) this.showPage('songs');
  }

  // Exports a playlist as M3U file.
  async exportPlaylist(id) {
    const pl = this.playlists.find((p) => p.id === id);
    const path = await window.native.saveDialog({ title: 'Als M3U exportieren', defaultPath: `${pl?.name || 'Wiedergabeliste'}.m3u`,
      filters: [{ name: 'M3U-Wiedergabeliste', extensions: ['m3u'] }] });
    if (!path) return;
    await api.post(`/api/playlists/${id}/export`, { path });
    toast('Wiedergabeliste exportiert.');
  }

  // ------------------------------------------------------------ context menu for tracks
  // Context menu for library rows; `extra` replaces the "remove from library" entry
  // (used by playlist pages for "remove from playlist").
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
      rows.some((r) => r.path) ? { label: 'Konvertieren …', action: () => {
        this.pages.convert.addFiles(rows.map((r) => r.path).filter(Boolean));
        this.showPage('convert');
      } } : null,
      ...(rows.length === 1 && rows[0].path ? ['sep', { label: 'Im Dateimanager anzeigen', action: () => window.native.showItemInFolder(rows[0].path) }] : []),
      ...(extra.length ? extra : (ids.length && this.currentPage !== 'playlist' ? ['sep', {
        label: 'Aus der Mediathek entfernen',
        action: async () => { await api.post('/api/library/remove', { ids }); this.refreshLibrary(); },
      }] : [])),
    ], e.clientX, e.clientY);
  }

  // ------------------------------------------------------------ opening
  // Opens files, folders, playlists or URLs and plays them.
  async openPaths(paths) {
    try {
      const items = await api.post('/api/open', { paths });
      if (items.length) this.player.playItems(items, 0);
      else toast('Keine abspielbaren Medien gefunden.', true);
    } catch (err) { toast(err.message, true); }
  }

  // "Dateien öffnen" (open files) dialog.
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

  // Plays all media of a folder.
  async openFolder() {
    const paths = await window.native.openDialog({ directory: true, title: 'Ordner abspielen' });
    if (paths.length) this.openPaths(paths);
  }

  // Plays a stream or file URL entered by the user.
  async openUrl() {
    const url = await prompt('Adresse öffnen', 'URL eines Streams (Radio, TV, HLS/m3u8, Video-Datei):', '', 'https://…');
    if (url) this.openPaths([url]);
  }

  // ------------------------------------------------------------ full screen
  // Full screen shows the "now playing" page with auto-hiding controls.
  async toggleFullscreen(force) {
    const on = force ?? !document.body.classList.contains('fullscreen');
    if (on && this.currentPage !== 'now') await this.showPage('now');
    document.body.classList.toggle('fullscreen', on);
    document.body.classList.remove('idle');
    await window.native.setFullscreen(on);
    this.bar.setFullscreenIcon(on);
    if (on) this.armIdle();
  }

  // Hides cursor and controls after 2.5 s without mouse movement (full screen only).
  armIdle() {
    clearTimeout(this.idleTimer);
    document.body.classList.remove('idle');
    if (!document.body.classList.contains('fullscreen')) return;
    this.idleTimer = setTimeout(() => {
      if (!$('#playerbar').matches(':hover')) document.body.classList.add('idle');
    }, 2500);
  }

  // ------------------------------------------------------------ input
  // Keyboard shortcuts of the player (not while typing or while a dialog is open):
  // Space play/pause, ←/→ seek 10 s, Page Down/Up next/previous chapter, M mute, F full screen, P picture-in-picture,
  // R record, Escape leave full screen.
  bindKeys() {
    document.addEventListener('mousemove', () => this.armIdle());
    document.addEventListener('keydown', (e) => {
      if (e.target.closest('input, select, textarea') || document.querySelector('.modal-back')) return;
      const p = this.player;
      const key = e.key;
      // Shortcuts with Ctrl/Cmd/Alt belong to the menu (e.g. Ctrl+F = search, Ctrl+R = repeat);
      // earlier versions also triggered the single-letter action (full screen, recording …).
      const plain = !e.ctrlKey && !e.metaKey && !e.altKey;
      if (key === ' ' && plain) {
        e.preventDefault();
        p.playPause();
      } else if (key === 'ArrowRight' && !e.ctrlKey && !e.metaKey) {
        p.seekRelative(10);
      } else if (key === 'ArrowLeft' && !e.ctrlKey && !e.metaKey) {
        p.seekRelative(-10);
      } else if (key === 'PageDown' && plain && p.info?.chapters?.length > 1) {
        e.preventDefault();
        p.nextChapter();
      } else if (key === 'PageUp' && plain && p.info?.chapters?.length > 1) {
        e.preventDefault();
        p.previousChapter();
      } else if ((key === 'm' || key === 'M') && plain) {
        p.toggleMute();
      } else if ((key === 'f' || key === 'F') && plain) {
        this.toggleFullscreen();
      } else if ((key === 'p' || key === 'P') && plain) {
        p.togglePip();
      } else if ((key === 'r' || key === 'R') && plain) {
        this.toggleRecording();
      } else if (key === 'Escape' && document.body.classList.contains('fullscreen')) {
        this.toggleFullscreen(false);
      } else {
        return;
      }
      this.armIdle();
    });
  }

  // Commands from the application menu, media keys and file associations (main process).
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
    // Full screen left via the window manager (e.g. macOS green button): sync the UI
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

  // Files, folders or URLs dropped anywhere onto the window are played.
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

  // "Über Mediaverse" (about) dialog with the versions of the components.
  async about() {
    const info = await window.native.appInfo();
    modal({
      title: 'Über Mediaverse',
      body: h(`<div><img src="img/icon-256.png" alt="" width="96" height="96" style="float:left;margin:0 16px 8px 0">
        <p><b>Mediaverse ${esc(info.version)}</b><br>Media-Player für Windows, macOS und Linux.</p>
        <p class="hint">Oberfläche: Electron ${esc(info.electron)} (Chromium ${esc(info.chrome)}) · Wiedergabe: libmpv ·
        Backend: Python ${esc(this.state.python || '')}<br>CD-Daten: MusicBrainz · Radio: radio-browser.info · TV: iptv-org</p></div>`),
      buttons: [{ label: 'OK', primary: true }],
    });
  }
}

// The single App instance (also referenced by ctx() for its live getters)
const app = new App();
window.addEventListener('DOMContentLoaded', () => {
  app.start().catch((err) => {
    document.body.innerHTML = `<div class="empty"><h2>Mediaverse konnte nicht starten</h2><p>${esc(err.message)}</p></div>`;
  });
});
