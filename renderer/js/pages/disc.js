// Optical media: play DVD/Blu-ray, play and rip audio CDs.
//
// The drive list is polled every 5 s while the page is visible (not while ripping).
// DVD/Blu-ray folders and ISO images can be opened like a disc ("fromFolder").
import * as api from '../api.js';
import { VirtualTable, coverHtml, emptyState, loadingState, pageHeader, showMenu, toast } from '../components.js';
import { icon } from '../icons.js';
import { esc, formatDuration, h, languageName } from '../util.js';
import { resumePoint } from '../player.js';

export class DiscPage {
  constructor(ctx) {
    this.ctx = ctx;
    this.drives = [];         // drives reported by /api/discs
    this.drive = null;        // selected drive (or opened folder/image)
    this.cd = null;           // table of contents + metadata of an audio CD (editable)
    this.ripping = false;     // a rip of this page is running
    this.pollTimer = null;
    this.el = h('<section class="page"></section>');
    this.header = pageHeader('Disc', 'CDs, DVDs und Blu-rays abspielen und CDs rippen');
    this.select = h('<select style="min-width:300px"></select>');
    this.select.addEventListener('change', () => this.showDrive(this.drives[this.select.selectedIndex] || null));
    this.header.add(this.select);
    this.header.button('Aktualisieren', 'refresh', { onClick: () => this.loadDrives(true) });
    this.header.button('Auswerfen', 'eject', { onClick: () => this.eject() });
    // DVD/Blu-ray folders and ISO images can also be opened while a disc is inserted
    const openBtn = this.header.button('Öffnen …', 'folder', {
      onClick: () => {
        const r = openBtn.getBoundingClientRect();
        showMenu([
          { label: 'DVD- oder Blu-ray-Ordner …', action: () => this.openFolder(true) },
          { label: 'ISO-Abbild …', action: () => this.openFolder(false) },
        ], r.left, r.bottom + 2);
      },
    });
    openBtn.dataset.a = 'open-disc';
    this.body = h('<div class="page"></div>');
    this.el.append(this.header.el, this.body);

    // Rip progress comes from the backend as events
    api.on('rip.progress', (d) => this.onRipProgress(d));
    api.on('rip.finished', (d) => this.onRipFinished(d));
  }

  onShow() {
    if (!this.pollTimer) this.pollTimer = setInterval(() => !this.ripping && this.loadDrives(false), 5000);
    return this.loadDrives(!this.drives.length);
  }

  // Stop polling while the page is hidden.
  onHide() { clearInterval(this.pollTimer); this.pollTimer = null; }

  // Reloads the drives; without `force` the view is only rebuilt when a disc changed.
  async loadDrives(force) {
    let drives;
    try { drives = await api.get('/api/discs'); } catch (err) { toast(err.message, true); return; }
    // Signature of the drive list: only device, disc type and label matter
    const sig = (list) => JSON.stringify(list.map((d) => [d.device, d.disc_type, d.label]));
    if (!force && sig(drives) === sig(this.drives)) return;
    const prev = this.drive?.device;
    this.drives = drives;
    this.ctx.onDrivesChanged(drives);
    this.select.innerHTML = drives.length
      ? drives.map((d) => `<option>${esc(d.name)} – ${esc(d.type_label)}${d.label ? ` (${esc(d.label)})` : ''}</option>`).join('')
      : '<option>Kein optisches Laufwerk gefunden</option>';
    const idx = Math.max(0, drives.findIndex((d) => d.device === prev));
    this.select.selectedIndex = idx;
    if (!this.ripping && !(this.drive && this.drive.fromFolder)) this.showDrive(drives[idx] || null);
  }

  setBody(node) { this.body.innerHTML = ''; this.body.append(node); }

  // Shows the content of a drive depending on the disc type.
  async showDrive(drive) {
    if (this.ripping) return;
    this.drive = drive;
    this.cd = null;
    if (!drive || ['empty', 'data', 'unknown'].includes(drive.disc_type)) {
      this.setBody(emptyState('disc', 'Keine Disc eingelegt',
        'Lege eine Audio-CD, DVD oder Blu-ray ein. Du kannst auch einen DVD-/Blu-ray-Ordner oder ein ISO-Abbild öffnen.',
        [{ label: 'Ordner öffnen …', action: () => this.openFolder(true) },
          { label: 'ISO-Abbild öffnen …', action: () => this.openFolder(false) }]));
      return;
    }
    if (drive.disc_type === 'dvd' || drive.disc_type === 'bluray') { this.showVideoDisc(drive); return; }
    if (drive.disc_type === 'audio_cd') {
      this.setBody(loadingState('Disc wird gelesen …'));
      try {
        const cd = await api.post('/api/cd/read', { device: drive.device });
        if (this.drive !== drive) return;
        this.cd = cd;
        this.showCd();
        if (this.ctx.state.settings.musicbrainz_lookup) this.lookup();
      } catch (err) {
        this.setBody(emptyState('disc', 'Die CD konnte nicht gelesen werden', err.message));
      }
    }
  }

  // Opens a DVD/Blu-ray folder (VIDEO_TS/BDMV) or an ISO image like a disc.
  async openFolder(directory) {
    const paths = await window.native.openDialog(directory
      ? { directory: true, title: 'DVD- oder Blu-ray-Ordner öffnen' }
      : { title: 'ISO-Abbild öffnen', filters: [{ name: 'Disc-Abbilder', extensions: ['iso'] }] });
    if (!paths.length) return;
    try {
      const drive = await api.post('/api/discs/folder', { path: paths[0] });
      drive.fromFolder = true;
      this.showDrive(drive);
    } catch (err) {
      toast(err.message, true);
    }
  }

  // Ejects the disc and reloads the drive list shortly afterwards.
  async eject() {
    if (!this.drive || this.ripping || this.drive.fromFolder) return;
    await api.post('/api/discs/eject', { device: this.drive.device }).catch((e) => toast(e.message, true));
    setTimeout(() => this.loadDrives(true), 1500);
  }

  // ------------------------------------------------------------ DVD / Blu-ray
  // Panel with title selection; the main title is chosen automatically by libmpv.
  showVideoDisc(drive) {
    const dvd = drive.disc_type === 'dvd';
    const el = h(`<div class="disc-panel"><div class="disc-top">${coverHtml(null, 'disc')}
      <div style="flex:1;display:flex;flex-direction:column;justify-content:center;gap:8px">
        <div class="hint">${esc(drive.type_label)}</div><h1 class="page-title">${esc(drive.label || drive.name)}</h1>
        <div class="disc-actions"><button class="btn primary" data-a="play">${icon('play')}Abspielen</button>
          <button class="btn" data-a="resume" hidden>${icon('play')}<span>Fortsetzen</span></button></div>
        <p class="hint">Kapitel, Tonspuren und Untertitel wählst du während der Wiedergabe in der Leiste über dem Video
        (Kapitel auch mit Bild ↑/↓). Bevorzugte Sprachen für Ton und Untertitel lassen sich in den Einstellungen festlegen.
        Kopiergeschützte Discs benötigen libdvdcss (DVD) bzw. libaacs mit Schlüsseldatei (Blu-ray).
        DVD- und Blu-ray-Menüs werden nicht angezeigt.</p></div></div>
      <div class="disc-titles"></div></div>`);
    const play = async (title, resume = null) => {
      try {
        const item = await api.post('/api/discs/item', { drive, title });
        if (resume) item.resume_at = resume.position;
        this.ctx.player.playItems([item], 0);
      } catch (err) { toast(err.message, true); }
    };
    el.querySelector('[data-a="play"]').addEventListener('click', () => play(null));
    this.setBody(el);
    if (dvd) this.loadTitles(drive, el, play);
  }

  // Title list of a DVD (from its IFO files) and the "resume" button.
  async loadTitles(drive, el, play) {
    let res;
    try { res = await api.post('/api/discs/titles', { drive }); } catch (_) { return; }
    if (this.drive !== drive || !res.titles) return;   // unreadable (e.g. unmounted): libmpv picks the main title
    // Resume where this disc was left (position saved by the player)
    const point = resumePoint(res.key);
    const resumeBtn = el.querySelector('[data-a="resume"]');
    if (point) {
      const m = /dvd:\/\/(\d+)/.exec(point.url);
      resumeBtn.hidden = false;
      resumeBtn.querySelector('span').textContent = `Fortsetzen bei ${formatDuration(point.position)}`;
      resumeBtn.addEventListener('click', () => play(m ? Number(m[1]) : null, point));
    }
    // Very short titles (logos, warnings, menu backgrounds) are hidden unless wanted
    const shown = res.titles.filter((t) => t.length >= 30 || t.index === res.main);
    const hidden = res.titles.length - shown.length;
    const langs = (list) => [...new Set(list.map(languageName).filter(Boolean))].join(', ');
    const host = el.querySelector('.disc-titles');
    const render = (all) => {
      const titles = all ? res.titles : shown;
      host.innerHTML = `<h2>Titel</h2><div class="list title-list">${titles.map((t) => `
        <div class="list-item title-row${t.index === res.main ? ' main' : ''}" data-i="${t.index}">
          ${icon(t.index === res.main ? 'video' : 'disc')}
          <span class="t-name">Titel ${t.index + 1}${t.index === res.main ? ' · Hauptfilm' : ''}</span>
          <span class="sub">${esc([formatDuration(t.length), t.chapters > 1 ? `${t.chapters} Kapitel` : '',
            t.angles > 1 ? `${t.angles} Blickwinkel` : '', langs(t.audio.map((a) => a.lang)),
            t.subtitles.length ? `UT: ${langs(t.subtitles) || t.subtitles.length}` : ''].filter(Boolean).join(' · '))}</span>
          <button class="icon-btn" data-a="play-title" title="Abspielen">${icon('play')}</button></div>`).join('')}</div>
        ${hidden && !all ? `<button class="btn link" data-a="all-titles">${hidden} kurze Titel anzeigen</button>` : ''}`;
    };
    render(false);
    host.addEventListener('click', (e) => {
      if (e.target.closest('[data-a="all-titles"]')) { render(true); return; }
      const row = e.target.closest('.title-row');
      if (row && e.target.closest('[data-a="play-title"]')) play(Number(row.dataset.i));
    });
    host.addEventListener('dblclick', (e) => {
      const row = e.target.closest('.title-row');
      if (row) play(Number(row.dataset.i));
    });
  }

  // ------------------------------------------------------------ audio CD
  // Editable album/track data, track table with selection and the rip settings.
  showCd() {
    const cd = this.cd;
    const st = this.ctx.state;
    const formats = st.rip_formats.map((f) => `<option value="${f.key}" ${f.key === st.settings.rip_format ? 'selected' : ''}>${esc(f.label)}</option>`).join('');
    const qualities = Object.entries(st.rip_qualities).map(([k, v]) => `<option value="${k}" ${k === st.settings.rip_quality ? 'selected' : ''}>${esc(v)}</option>`).join('');
    const el = h(`<div class="disc-panel">
      <div class="disc-top"><div class="cd-cover">${coverHtml(cd.cover, 'disc')}</div>
        <div class="form-grid">
          <label>Album</label><input type="text" class="wide" data-f="album" value="${esc(cd.album)}">
          <label>Interpret</label><input type="text" class="wide" data-f="artist" value="${esc(cd.artist)}">
          <label>Jahr</label><input type="text" data-f="year" value="${esc(cd.year || '')}" style="width:90px">
          <label>Genre</label><input type="text" data-f="genre" value="${esc(cd.genre)}">
          <div class="row-actions">
            <button class="btn primary" data-a="play">${icon('play')}CD abspielen</button>
            <button class="btn" data-a="lookup">Titelinfos suchen (MusicBrainz)</button>
            <select data-a="release" hidden></select>
          </div>
        </div></div>
      <div class="cd-table-host"></div>
      <fieldset><legend>CD rippen</legend><div class="form-rows">
        <label>Format</label><div class="inline"><select data-r="format">${formats}</select>
          <label>Qualität</label><select data-r="quality">${qualities}</select></div>
        <label>Zielordner</label><div class="inline" style="flex-wrap:nowrap"><input type="text" data-r="folder" value="${esc(st.settings.rip_folder)}">
          <button class="btn" data-a="browse">Durchsuchen …</button></div>
        <label>Dateiname</label><input type="text" data-r="template" value="${esc(st.settings.rip_template)}"
          title="Platzhalter: {albumartist} {artist} {album} {title} {track:02d} {year} {genre}">
        <div class="rip-progress"><progress max="1000" value="0"></progress>
          <button class="btn primary" data-a="rip">${icon('rip')}<span>Ausgewählte Titel rippen</span></button></div>
        <div class="hint rip-status" style="grid-column:1/3"></div>
      </div></fieldset></div>`);
    this.cdEl = el;
    this.subtitle();
    const table = new VirtualTable({
      sortable: false,
      columns: [
        { key: 'sel', label: '', width: '44px', render: (r) => `<input type="checkbox" data-sel="${r.number}" ${r.selected ? 'checked' : ''}>` },
        { key: 'number', label: '#', width: '40px', num: true, render: (r) => r.number },
        { key: 'title', label: 'Titel', width: '2fr', render: (r) => `<input type="text" data-t="${r.number}" value="${esc(r.title)}">` },
        { key: 'artist', label: 'Interpret', width: '1.2fr', render: (r) => `<input type="text" data-ar="${r.number}" value="${esc(r.artist)}" placeholder="${esc(cd.artist)}">` },
        { key: 'duration', label: 'Dauer', width: '70px', num: true, render: (r) => formatDuration(r.duration) },
      ],
      onActivate: (_rows, i) => this.play(i),
    });
    table.el.classList.add('cd-table');
    for (const t of cd.tracks) t.selected = t.selected ?? true;
    table.setRows(cd.tracks);
    this.table = table;
    // Edits in the table are written straight into this.cd (used for playing and ripping)
    table.el.addEventListener('input', (e) => {
      const t = e.target;
      const n = Number(t.dataset.t || t.dataset.ar || t.dataset.sel);
      const track = cd.tracks.find((x) => x.number === n);
      if (!track) return;
      if (t.dataset.t) track.title = t.value;
      if (t.dataset.ar) track.artist = t.value;
      if (t.dataset.sel) track.selected = t.checked;
    });
    el.querySelector('.cd-table-host').append(table.el);
    el.querySelectorAll('[data-f]').forEach((inp) => inp.addEventListener('input', () => { cd[inp.dataset.f] = inp.value; }));
    el.querySelector('[data-r="format"]').addEventListener('change', () => this.updateQuality());
    this.updateQuality();
    el.addEventListener('click', (e) => {
      const a = e.target.closest('[data-a]')?.dataset.a;
      if (a === 'play') this.play(0);
      if (a === 'lookup') this.lookup();
      if (a === 'browse') this.browse();
      if (a === 'rip') this.rip();
    });
    // Several MusicBrainz releases match the disc: let the user pick one
    el.querySelector('[data-a="release"]').addEventListener('change', async (e) => {
      try {
        this.cd = await api.post('/api/cd/release', { device: this.drive.device, index: Number(e.target.value) });
        this.showCd();
      } catch (err) { toast(err.message, true); }
    });
    this.updateReleases();
    this.setBody(el);
  }

  // Page subtitle with number of tracks, total length and disc ID.
  subtitle() {
    const cd = this.cd;
    this.header.setSub(`Audio-CD · ${cd.tracks.length} Titel · ${formatDuration(cd.total_duration)} · Disc-ID ${cd.disc_id}`);
  }

  // Lossless formats (FLAC, WAV …) have no quality setting.
  updateQuality() {
    const fmt = this.cdEl.querySelector('[data-r="format"]').value;
    const lossless = this.ctx.state.rip_formats.find((f) => f.key === fmt)?.lossless;
    this.cdEl.querySelector('[data-r="quality"]').disabled = !!lossless;
  }

  // Release selection is only shown when there is more than one candidate.
  updateReleases() {
    const sel = this.cdEl.querySelector('[data-a="release"]');
    const rel = this.cd.releases || [];
    sel.hidden = rel.length < 2;
    sel.innerHTML = rel.map((r, i) => `<option value="${i}">${esc(r.title)} (${esc([r.country, (r.date || '').slice(0, 4)].filter(Boolean).join(' · '))})</option>`).join('');
  }

  // The user's edits in the format the backend expects for playing and ripping.
  edits() {
    const cd = this.cd;
    return {
      album: cd.album, artist: cd.artist, year: cd.year, genre: cd.genre,
      tracks: cd.tracks.map((t) => ({ title: t.title, artist: t.artist })),
    };
  }

  // Plays the CD starting at track `index` (the backend builds the queue items).
  async play(index) {
    try {
      const items = await api.post('/api/cd/items', { device: this.drive.device, edits: this.edits() });
      this.ctx.player.playItems(items, index);
    } catch (err) { toast(err.message, true); }
  }

  // Looks the disc up at MusicBrainz; the track selection is kept.
  async lookup() {
    const btn = this.cdEl?.querySelector('[data-a="lookup"]');
    if (btn) { btn.disabled = true; btn.textContent = 'Suche …'; }
    try {
      const res = await api.post('/api/cd/lookup', { device: this.drive.device });
      if (!res.found) {
        toast('Diese CD ist bei MusicBrainz nicht bekannt – Titel können manuell eingetragen werden.');
      } else {
        const selected = new Map(this.cd.tracks.map((t) => [t.number, t.selected]));
        this.cd = res.cd;
        for (const t of this.cd.tracks) t.selected = selected.get(t.number) ?? true;
        this.showCd();
        toast(`Titelinformationen gefunden: ${this.cd.artist} – ${this.cd.album}`);
      }
    } catch (err) {
      toast(err.message, true);
    } finally {
      const b = this.cdEl?.querySelector('[data-a="lookup"]');
      if (b) { b.disabled = false; b.textContent = 'Titelinfos suchen (MusicBrainz)'; }
    }
  }

  // Chooses the rip target folder.
  async browse() {
    const input = this.cdEl.querySelector('[data-r="folder"]');
    const paths = await window.native.openDialog({ directory: true, title: 'Zielordner wählen', defaultPath: input.value });
    if (paths.length) input.value = paths[0];
  }

  // Starts ripping the selected tracks; while ripping the same button cancels.
  async rip() {
    if (this.ripping) { api.post('/api/cd/rip/cancel').catch((e) => toast(e.message, true)); return; }
    const r = (k) => this.cdEl.querySelector(`[data-r="${k}"]`).value;
    const tracks = this.cd.tracks.filter((t) => t.selected).map((t) => t.number);
    if (!tracks.length) { toast('Keine Titel ausgewählt.', true); return; }
    try {
      await api.post('/api/cd/rip', {
        device: this.drive.device, tracks, format: r('format'), quality: r('quality'), folder: r('folder'),
        template: r('template'), edits: this.edits(),
      });
      // The backend stores the rip settings; keep the local copy in sync
      Object.assign(this.ctx.state.settings, { rip_format: r('format'), rip_quality: r('quality'),
        rip_folder: r('folder'), rip_template: r('template') });
      this.ripping = true;
      this.cdEl.querySelector('[data-a="rip"] span').textContent = 'Abbrechen';
      this.cdEl.querySelector('.rip-status').textContent = 'Rippen wird gestartet …';
    } catch (err) { toast(err.message, true); }
  }

  // Progress over all tracks (index = finished tracks, fraction = current track).
  onRipProgress(d) {
    if (!this.cdEl) return;
    this.cdEl.querySelector('progress').value = Math.round(((d.index + d.fraction) / Math.max(1, d.total)) * 1000);
    this.cdEl.querySelector('.rip-status').textContent = `Rippe ${d.index + 1}/${d.total} – Titel ${d.number}: ${d.title}`;
  }

  // Rip finished, cancelled or failed; the ripped files are added to the library.
  onRipFinished(d) {
    this.ripping = false;
    if (this.cdEl) {
      this.cdEl.querySelector('[data-a="rip"] span').textContent = 'Ausgewählte Titel rippen';
      const status = this.cdEl.querySelector('.rip-status');
      if (d.error) status.textContent = `Fehler beim Rippen: ${d.error}`;
      else if (d.cancelled) status.textContent = `Abgebrochen – ${d.files.length} Titel gespeichert.`;
      else {
        status.textContent = `Fertig – ${d.files.length} Titel gespeichert in ${d.folder}`;
        this.cdEl.querySelector('progress').value = 1000;
      }
    }
    if (d.error) toast(`Rippen fehlgeschlagen: ${d.error}`, true);
    this.ctx.refreshLibrary();
  }
}
