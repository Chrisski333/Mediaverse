// Pages of the media library – "Audio" (tracks, recently added, albums, artists) and
// "Video" (all videos, recently added) – and the playlists. The data comes from /api/library/*; every row carries a ready-made
// queue item (`row.item`) that can be handed to the player directly.
import * as api from '../api.js';
import {
  VirtualTable, coverHtml, emptyState, pageHeader, renderGrid, showMenu,
} from '../components.js';
import { icon } from '../icons.js';
import { esc, formatDuration, h, shuffled } from '../util.js';

// Marks the row of the item that is playing (by library ID or path).
const isPlayingRow = (ctx) => (row) => {
  const cur = ctx.player.current;
  if (!cur || !row) return false;
  return (cur.media_id != null && cur.media_id === row.id) || cur.url === row.path;
};

// Column definitions of track tables, selected and ordered by `keys`.
export function trackColumns(keys) {
  const all = {
    track_no: { key: 'track_no', label: '#', width: '46px', num: true,
      render: (r) => esc(r.track_no || '') },
    title: { key: 'title', label: 'Titel', width: '2fr', render: (r) => esc(r.title) },
    artist: { key: 'artist', label: 'Interpret', width: '1.3fr', render: (r) => esc(r.artist) },
    album: { key: 'album', label: 'Album', width: '1.3fr', render: (r) => esc(r.album) },
    duration: { key: 'duration', label: 'Dauer', width: '70px', num: true,
      render: (r) => (r.duration ? formatDuration(r.duration) : '') },
    genre: { key: 'genre', label: 'Genre', width: '110px', render: (r) => esc(r.genre) },
    year: { key: 'year', label: 'Jahr', width: '60px', num: true, render: (r) => esc(r.year || '') },
    play_count: { key: 'play_count', label: 'Wiedergaben', width: '110px', num: true,
      render: (r) => esc(r.play_count || '') },
  };
  return keys.map((k) => all[k]);
}

// Track table: double click/Enter plays the visible rows from the activated one,
// right click opens the track context menu (plus page-specific `extraMenu` entries).
export function makeTrackTable(ctx, keys, { sortable = true, extraMenu } = {}) {
  const table = new VirtualTable({
    columns: trackColumns(keys),
    sortable,
    isPlaying: isPlayingRow(ctx),
    onActivate: (rows, i) => ctx.player.playItems(rows.map((r) => r.item), i),
    onContext: (rows, indices, e) => ctx.trackMenu(rows, e, extraMenu ? extraMenu(rows, indices) : []),
  });
  ctx.player.addEventListener('current', () => table.refresh());
  return table;
}

// Common base of the library pages: the App calls setSearch() for the search field.
class Page {
  constructor(ctx) {
    this.ctx = ctx;
    this.el = h('<section class="page"></section>');
    this.search = '';
  }

  setSearch(text) { this.search = text; return this.refresh(); }
  refresh() { return Promise.resolve(); }
  onShow() { return this.refresh(); }
}

// ------------------------------------------------------------------ tracks

// All music tracks, or (recent = true) the most recently added ones.
export class SongsPage extends Page {
  constructor(ctx, { title = 'Titel', recent = false } = {}) {
    super(ctx);
    this.recent = recent;
    this.header = pageHeader(title);
    this.header.button('Abspielen', 'play', { primary: true, onClick: () => this.playAll(false) });
    this.header.button('Zufällig', 'shuffle', { onClick: () => this.playAll(true) });
    this.table = makeTrackTable(ctx, ['track_no', 'title', 'artist', 'album', 'duration', 'genre', 'year', 'play_count'],
      { sortable: !recent });
    this.empty = emptyState('music', 'Deine Mediathek ist leer',
      'Füge Ordner mit Musik und Videos hinzu – Mediaverse durchsucht sie automatisch.',
      [{ label: 'Ordner hinzufügen …', primary: true, action: () => ctx.addLibraryFolder() }]);
    this.el.append(this.header.el, this.table.el, this.empty);
  }

  async refresh() {
    let rows;
    if (this.recent) {
      // The backend returns a fixed number of newest tracks; search filters locally
      rows = await api.get('/api/library/recent');
      const s = this.search.toLowerCase();
      if (s) rows = rows.filter((r) => `${r.title} ${r.artist} ${r.album}`.toLowerCase().includes(s));
    } else {
      rows = await api.get('/api/library/tracks', { kind: 'audio', search: this.search });
    }
    this.table.setRows(rows);
    const total = rows.reduce((a, r) => a + (r.duration || 0), 0);
    this.header.setSub(this.recent ? `Die ${rows.length} neuesten Titel deiner Mediathek`
      : `${rows.length} Titel · ${formatDuration(total)}`);
    // "Library is empty" only without search (otherwise the empty table means "no match")
    const showEmpty = !rows.length && !this.search;
    this.empty.hidden = !showEmpty;
    this.table.el.hidden = showEmpty;
  }

  // Plays all visible rows in table order or shuffled.
  playAll(shuffle) {
    const items = this.table.rows.map((r) => r.item);
    this.ctx.player.playItems(shuffle ? shuffled(items) : items, 0);
  }
}

// ------------------------------------------------------------------ albums

// Grid of albums; opening one shows its detail view on the same page.
export class AlbumsPage extends Page {
  constructor(ctx) {
    super(ctx);
    this.header = pageHeader('Alben');
    this.grid = h('<div class="grid"></div>');
    this.listView = h('<div class="page"></div>');
    this.listView.append(this.header.el, this.grid);
    this.empty = emptyState('album', 'Keine Alben', 'Füge Ordner mit Musik zur Mediathek hinzu.',
      [{ label: 'Ordner hinzufügen …', primary: true, action: () => ctx.addLibraryFolder() }]);
    this.detail = h('<div class="page" hidden></div>');
    this.el.append(this.listView, this.empty, this.detail);
    this.detailTable = makeTrackTable(ctx, ['track_no', 'title', 'artist', 'duration']);
  }

  // Queue items of all tracks of an album.
  albumItems(album) {
    return api.get('/api/library/album', { name: album.name, artist: album.artist }).then((rows) => rows.map((r) => r.item));
  }

  async refresh() {
    const albums = await api.get('/api/library/albums', { search: this.search });
    this.header.setSub(`${albums.length} Alben`);
    renderGrid(this.grid, albums.map((a) => ({ title: a.name, subtitle: a.artist, image: a.cover, icon: 'album', album: a })), {
      onOpen: (it) => this.openAlbum(it.album),
      onPlay: async (it) => this.ctx.player.playItems(await this.albumItems(it.album), 0),
      onContext: (it, e) => this.albumMenu(it.album, e),
    });
    const showEmpty = !albums.length && !this.search;
    this.empty.hidden = !showEmpty;
    if (this.detail.hidden) this.listView.hidden = showEmpty;   // keep an open detail view
  }

  // Context menu of an album tile.
  async albumMenu(album, e) {
    const items = await this.albumItems(album);
    const p = this.ctx.player;
    showMenu([
      { label: 'Abspielen', action: () => p.playItems(items, 0) },
      { label: 'Zufällig abspielen', action: () => p.playItems(shuffled(items), 0) },
      { label: 'Als Nächstes abspielen', action: () => p.enqueue(items, true) },
      { label: 'Zur Warteschlange hinzufügen', action: () => p.enqueue(items, false) },
    ], e.clientX, e.clientY);
  }

  // Detail view: cover, metadata and track list of an album.
  async openAlbum(album) {
    const rows = await api.get('/api/library/album', { name: album.name, artist: album.artist });
    const total = rows.reduce((a, r) => a + (r.duration || 0), 0);
    const genre = rows.find((r) => r.genre)?.genre || '';
    const meta = [genre, album.year || '', `${rows.length} Titel, ${formatDuration(total)}`].filter(Boolean).join(' · ');
    this.detail.innerHTML = '';
    const back = h('<div style="padding:12px 24px 0"><button class="btn link">‹ Zurück</button></div>');
    back.querySelector('button').addEventListener('click', () => { this.detail.hidden = true; this.listView.hidden = false; });
    const hero = h(`<div class="album-hero">${coverHtml(album.cover, 'album')}
      <div><h1>${esc(album.name)}</h1><div class="artist">${esc(album.artist)}</div><div class="meta">${esc(meta)}</div>
      <div class="actions" style="justify-content:flex-start">
        <button class="btn primary" data-a="play">${icon('play')}Abspielen</button>
        <button class="btn" data-a="shuffle">${icon('shuffle')}Zufällig</button></div></div></div>`);
    hero.addEventListener('click', (e) => {
      const a = e.target.closest('[data-a]')?.dataset.a;
      const items = rows.map((r) => r.item);
      if (a === 'play') this.ctx.player.playItems(items, 0);
      if (a === 'shuffle') this.ctx.player.playItems(shuffled(items), 0);
    });
    this.detail.append(back, hero, this.detailTable.el);
    this.detailTable.setRows(rows);
    this.listView.hidden = true;
    this.detail.hidden = false;
  }
}

// ------------------------------------------------------------------ artists

// Artist list on the left; albums and tracks of the selected artist on the right.
export class ArtistsPage extends Page {
  constructor(ctx) {
    super(ctx);
    this.current = null;      // name of the selected artist
    const split = h(`<div class="split"><div class="left"></div><div class="right"></div></div>`);
    const left = split.querySelector('.left');
    left.append(pageHeader('Interpreten').el);
    this.list = h('<div class="list"></div>');
    left.append(this.list);
    const right = split.querySelector('.right');
    this.header = pageHeader('');
    this.header.button('Abspielen', 'play', { primary: true, onClick: () => ctx.player.playItems(this.table.rows.map((r) => r.item), 0) });
    this.header.button('Zufällig', 'shuffle', { onClick: () => ctx.player.playItems(shuffled(this.table.rows.map((r) => r.item)), 0) });
    this.albums = h('<div class="grid row-scroll"></div>');
    this.table = makeTrackTable(ctx, ['track_no', 'title', 'album', 'duration', 'year']);
    right.append(this.header.el, this.albums, this.table.el);
    this.list.addEventListener('click', (e) => {
      const it = e.target.closest('.list-item');
      if (it) this.select(it.dataset.name);
    });
    this.el.append(split);
  }

  // Reloads the artist list and keeps the selection if the artist still exists.
  async refresh() {
    const artists = await api.get('/api/library/artists', { search: this.search });
    this.list.innerHTML = artists.map((a) => `<div class="list-item" data-name="${esc(a.name)}">${icon('artist')}
      <span>${esc(a.name)}</span><span class="sub">${a.count}</span></div>`).join('');
    const names = artists.map((a) => a.name);
    if (!names.length) { this.header.setTitle(''); this.header.setSub(''); this.table.setRows([]); this.albums.innerHTML = ''; return; }
    await this.select(names.includes(this.current) ? this.current : names[0]);
  }

  // Shows albums and tracks of an artist; clicking an album tile plays the album.
  async select(name) {
    this.current = name;
    for (const el of this.list.children) el.classList.toggle('active', el.dataset.name === name);
    const [tracks, albums] = await Promise.all([
      api.get('/api/library/artist', { name }), api.get('/api/library/albums', { artist: name })]);
    this.header.setTitle(name);
    this.header.setSub(`${albums.length} Alben · ${tracks.length} Titel`);
    renderGrid(this.albums, albums.map((a) => ({ title: a.name, subtitle: a.year || '', image: a.cover, album: a })), {
      onOpen: async (it) => {
        const rows = await api.get('/api/library/album', { name: it.album.name, artist: it.album.artist });
        this.ctx.player.playItems(rows.map((r) => r.item), 0);
      },
    });
    this.albums.hidden = !albums.length;
    this.table.setRows(tracks);
  }
}

// ------------------------------------------------------------------ videos

// Grid of videos with thumbnails generated by the backend; with recent = true the
// newest videos first ("Video → Zuletzt hinzugefügt").
export class VideosPage extends Page {
  constructor(ctx, { title = 'Alle Videos', recent = false } = {}) {
    super(ctx);
    this.recent = recent;
    this.header = pageHeader(title);
    this.header.button('Abspielen', 'play', { primary: true, onClick: () => this.playAll() });
    this.grid = h('<div class="grid wide"></div>');
    this.empty = emptyState('video', 'Keine Videos', 'Füge Ordner mit Videos zur Mediathek hinzu.',
      [{ label: 'Ordner hinzufügen …', primary: true, action: () => ctx.addLibraryFolder() }]);
    this.el.append(this.header.el, this.grid, this.empty);
  }

  async refresh() {
    let videos = await api.get('/api/library/tracks', { kind: 'video', search: this.search,
      order: this.recent ? 'added' : 'title' });
    if (this.recent) videos = videos.slice(0, 100);
    this.videos = videos;
    const total = videos.reduce((a, v) => a + (v.duration || 0), 0);
    this.header.setSub(this.recent ? `Die ${videos.length} neuesten Videos deiner Mediathek`
      : `${videos.length} Videos${total ? ` · ${formatDuration(total)}` : ''}`);
    renderGrid(this.grid, videos.map((v) => ({
      title: v.title, subtitle: v.duration ? formatDuration(v.duration) : '', icon: 'video',
      image: api.thumbUrl(v.path, v.duration), video: v,
    })), {
      wide: true,
      // The thumbnail doubles as cover (player bar, media session)
      onOpen: (it) => this.ctx.player.playItems([{ ...it.video.item, cover: it.image }], 0),
      onPlay: (it) => this.ctx.player.playItems([{ ...it.video.item, cover: it.image }], 0),
      onContext: (it, e) => this.ctx.trackMenu([it.video], e),
    });
    const showEmpty = !videos.length && !this.search;
    this.empty.hidden = !showEmpty;
    this.grid.hidden = showEmpty;
  }

  // Plays all shown videos in order.
  playAll() {
    const items = (this.videos || []).map((v) => ({ ...v.item, cover: api.thumbUrl(v.path, v.duration) }));
    if (items.length) this.ctx.player.playItems(items, 0);
  }
}

// ------------------------------------------------------------------ playlist

// One user playlist (the App reuses this page for every playlist).
export class PlaylistPage extends Page {
  constructor(ctx) {
    super(ctx);
    this.playlist = null;
    this.header = pageHeader('Wiedergabeliste');
    this.header.button('Abspielen', 'play', { primary: true, onClick: () => ctx.player.playItems(this.table.rows.map((r) => r.item), 0) });
    this.header.button('Zufällig', 'shuffle', { onClick: () => ctx.player.playItems(shuffled(this.table.rows.map((r) => r.item)), 0) });
    // "…" button: rename, export, delete
    const more = this.header.button('', 'more');
    more.title = 'Weitere Aktionen';
    more.addEventListener('click', (e) => {
      const r = more.getBoundingClientRect();
      const id = this.playlist?.id;
      showMenu([
        { label: 'Umbenennen …', action: () => ctx.renamePlaylist(id) },
        { label: 'Als M3U exportieren …', action: () => ctx.exportPlaylist(id) },
        'sep',
        { label: 'Löschen', action: () => ctx.deletePlaylist(id) },
      ], r.left, r.bottom + 2);
      e.stopPropagation();
    });
    this.table = makeTrackTable(ctx, ['title', 'artist', 'album', 'duration'], {
      sortable: false,
      extraMenu: (_rows, indices) => ['sep', { label: 'Aus Wiedergabeliste entfernen', action: () => this.remove(indices) }],
    });
    this.el.append(this.header.el, this.table.el);
  }

  // Switches the page to another playlist.
  show(playlist) { this.playlist = playlist; return this.refresh(); }

  async refresh() {
    if (!this.playlist) return;
    const rows = await api.get(`/api/playlists/${this.playlist.id}`);
    this.header.setTitle(this.playlist.name);
    const total = rows.reduce((a, r) => a + (r.duration || 0), 0);
    this.header.setSub(`${rows.length} Titel · ${formatDuration(total)}`);
    this.table.setRows(rows);
  }

  // Removes entries by their position in the list (a track may occur more than once).
  async remove(indices) {
    await api.post(`/api/playlists/${this.playlist.id}/remove`, { positions: indices });
    await this.refresh();
    this.ctx.refreshPlaylists();
  }
}

