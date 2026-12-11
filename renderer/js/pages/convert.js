// "Konvertieren": converts media files into another format with ffmpeg.
//
// The user collects files (button, drag and drop onto the page or "Konvertieren …" in
// the context menu of the library), picks the target format, quality, picture size and
// folder, and starts. The backend (server/converter.py) works through the jobs one by
// one and reports the progress as convert.* events; the job list shows them with
// progress bar, "Abbrechen" (cancel) and, when done, "Abspielen" / "Im Ordner anzeigen".
import * as api from '../api.js';
import { emptyState, pageHeader, toast } from '../components.js';
import { icon } from '../icons.js';
import { esc, h } from '../util.js';

// File extensions offered in the "add files" dialog
const MEDIA_EXT = ['mp3', 'm4a', 'aac', 'flac', 'ogg', 'oga', 'opus', 'wav', 'wma', 'aiff', 'aif', 'ape', 'wv', 'mka',
  'mp4', 'm4v', 'mkv', 'webm', 'avi', 'mov', 'wmv', 'mpg', 'mpeg', 'ts', 'm2ts', 'mts', 'flv', '3gp', 'vob', 'ogv'];
const VIDEO_EXT = new Set(['mp4', 'm4v', 'mkv', 'webm', 'avi', 'mov', 'wmv', 'mpg', 'mpeg', 'ts', 'm2ts', 'mts', 'flv',
  '3gp', 'vob', 'ogv']);

const STATUS = { waiting: 'Wartet', running: 'Läuft', done: 'Fertig', failed: 'Fehler', cancelled: 'Abgebrochen' };

const ext = (p) => (p.split('.').pop() || '').toLowerCase();
const baseName = (p) => p.split(/[\\/]/).pop();

export class ConvertPage {
  constructor(ctx) {
    this.ctx = ctx;
    this.files = [];          // paths waiting to be converted
    this.jobs = new Map();    // job id → job (from the backend)
    this.options = null;
    this.el = h('<section class="page convert-page"></section>');
    this.header = pageHeader('Konvertieren', 'Audio- und Videodateien in ein anderes Format umwandeln (mit ffmpeg)');
    this.header.button('Dateien hinzufügen …', 'add', { primary: true, onClick: () => this.pickFiles() });
    this.body = h(`<div class="convert">
      <div class="convert-files">
        <div class="convert-head"><h2>Dateien</h2><span class="hint files-count"></span><span style="flex:1"></span>
          <button class="btn" data-a="clear-files">Liste leeren</button></div>
        <div class="file-list drop-zone"></div>
      </div>
      <div class="convert-form">
        <label class="field">Zielformat</label><select data-o="profile"></select>
        <label class="field" data-q>Qualität</label><select data-o="quality" data-q></select>
        <label class="field" data-v>Bildgröße</label><select data-o="height" data-v></select>
        <label class="field">Speichern in</label>
        <div style="display:flex;gap:8px"><input type="text" data-o="folder" placeholder="Im Ordner der Quelldatei">
          <button class="btn" data-a="folder" title="Ordner wählen">…</button></div>
        <label class="check"><input type="checkbox" data-o="add_to_library">Ergebnis zur Mediathek hinzufügen</label>
        <p class="hint format-hint"></p>
        <div class="actions" style="justify-content:flex-start;margin-top:12px">
          <button class="btn primary" data-a="start">${icon('convert')}<span>Umwandeln</span></button></div>
        <p class="hint no-ffmpeg" hidden>ffmpeg wurde nicht gefunden. Bitte ffmpeg installieren (siehe README), dann
          lässt sich hier umwandeln.</p>
      </div>
      <div class="convert-jobs">
        <div class="convert-head"><h2>Aufträge</h2><span style="flex:1"></span>
          <button class="btn" data-a="clear-jobs">Erledigte entfernen</button></div>
        <div class="job-list"></div>
      </div>
    </div>`);
    this.el.append(this.header.el, this.body);
    this.fileList = this.body.querySelector('.file-list');
    this.jobList = this.body.querySelector('.job-list');
    this.body.addEventListener('click', (e) => this.onClick(e));
    this.body.querySelector('[data-o="profile"]').addEventListener('change', () => this.updateForm());
    // Files dropped onto the page are added to the list (not played)
    this.el.addEventListener('dragover', (e) => { e.preventDefault(); e.stopPropagation(); this.fileList.classList.add('over'); });
    this.el.addEventListener('dragleave', () => this.fileList.classList.remove('over'));
    this.el.addEventListener('drop', (e) => {
      e.preventDefault();
      e.stopPropagation();
      this.fileList.classList.remove('over');
      const paths = [...(e.dataTransfer?.files || [])].map((f) => window.native.pathForFile?.(f) ).filter(Boolean);
      this.addFiles(paths);
    });
    const update = (job) => { this.jobs.set(job.id, job); this.renderJobs(); };
    api.on('convert.started', update);
    api.on('convert.progress', update);
    api.on('convert.finished', (job) => {
      update(job);
      if (job.status === 'done') {
        toast(`Umgewandelt: ${baseName(job.target)}`);
        this.ctx.refreshLibrary?.();
      } else if (job.status === 'failed') toast(`Umwandlung fehlgeschlagen: ${job.name} (${job.error})`, true);
    });
    this.renderFiles();
  }

  async onShow() {
    if (!this.options) {
      this.options = await api.get('/api/convert/options');
      const s = this.ctx.state.settings;
      const sel = (k) => this.body.querySelector(`[data-o="${k}"]`);
      const group = (kind, label) => `<optgroup label="${label}">${this.options.profiles.filter((p) => p.kind === kind)
        .map((p) => `<option value="${p.key}">${esc(p.label)}</option>`).join('')}</optgroup>`;
      sel('profile').innerHTML = group('audio', 'Audio (bei Videos: Ton extrahieren)') + group('video', 'Video');
      sel('quality').innerHTML = Object.entries(this.options.qualities).map(([k, v]) => `<option value="${k}">${esc(v)}</option>`).join('');
      sel('height').innerHTML = Object.entries(this.options.heights).map(([k, v]) => `<option value="${k}">${esc(v)}</option>`).join('');
      sel('profile').value = s.convert_profile || 'mp3';
      sel('quality').value = s.convert_quality || 'medium';
      sel('height').value = s.convert_height || '';
      sel('folder').value = s.convert_folder || '';
      sel('add_to_library').checked = !!s.convert_add_to_library;
      this.body.querySelector('.no-ffmpeg').hidden = this.options.available;
      this.body.querySelector('[data-a="start"]').disabled = !this.options.available;
      this.updateForm();
    }
    for (const job of await api.get('/api/convert')) this.jobs.set(job.id, job);
    this.renderJobs();
  }

  // Shows quality/size only where they apply and explains the chosen format.
  updateForm() {
    const key = this.body.querySelector('[data-o="profile"]').value;
    const prof = this.options?.profiles.find((p) => p.key === key);
    if (!prof) return;
    for (const el of this.body.querySelectorAll('[data-q]')) el.hidden = prof.lossless;
    for (const el of this.body.querySelectorAll('[data-v]')) el.hidden = prof.kind !== 'video' || prof.lossless;
    const hints = {
      audio: 'Aus Videos wird nur die (erste) Tonspur übernommen. Titel, Interpret usw. bleiben erhalten.',
      video: 'Videos werden neu kodiert; das kann je nach Länge und Rechner eine Weile dauern. Audiodateien lassen sich nicht in Videos umwandeln.',
      remux: 'Bild und Ton werden unverändert in einen anderen Container kopiert – schnell und ohne Qualitätsverlust. Klappt nur, wenn der Zielcontainer die Codecs der Quelle unterstützt.',
    };
    this.body.querySelector('.format-hint').textContent = key.startsWith('remux') ? hints.remux : hints[prof.kind];
  }

  // Adds files to the list (from the dialog, drag and drop or the library context menu).
  addFiles(paths) {
    for (const p of paths) if (p && !this.files.includes(p)) this.files.push(p);
    this.renderFiles();
  }

  async pickFiles() {
    const paths = await window.native.openDialog({ title: 'Dateien zum Umwandeln', multiple: true,
      filters: [{ name: 'Mediendateien', extensions: MEDIA_EXT }, { name: 'Alle Dateien', extensions: ['*'] }] });
    this.addFiles(paths);
  }

  renderFiles() {
    this.body.querySelector('.files-count').textContent = this.files.length ? `${this.files.length} Datei(en)` : '';
    if (!this.files.length) {
      this.fileList.innerHTML = '';
      this.fileList.append(emptyState('convert', 'Noch keine Dateien',
        'Dateien über „Dateien hinzufügen …“ wählen, hierher ziehen oder in der Mediathek per Rechtsklick „Konvertieren …“ wählen.'));
      return;
    }
    this.fileList.innerHTML = this.files.map((p, i) => `<div class="list-item" title="${esc(p)}">
      ${icon(VIDEO_EXT.has(ext(p)) ? 'video' : 'music')}<span>${esc(baseName(p))}</span>
      <button class="btn small" data-remove="${i}" title="Aus der Liste entfernen">Entfernen</button></div>`).join('');
  }

  renderJobs() {
    const jobs = [...this.jobs.values()].reverse();
    if (!jobs.length) { this.jobList.innerHTML = '<p class="hint" style="padding:8px">Noch keine Aufträge.</p>'; return; }
    this.jobList.innerHTML = jobs.map((j) => {
      const pct = Math.round((j.progress || 0) * 100);
      const state = j.status === 'running'
        ? (j.duration ? `${pct} %${j.speed ? ` · ${esc(j.speed)}` : ''}` : `Läuft${j.speed ? ` · ${esc(j.speed)}` : ''}`)
        : STATUS[j.status] || j.status;
      const actions = j.status === 'waiting' || j.status === 'running'
        ? `<button class="btn small" data-cancel="${j.id}">Abbrechen</button>`
        : j.status === 'done'
          ? `<button class="btn small" data-play="${j.id}">Abspielen</button><button class="btn small" data-show="${j.id}">Im Ordner anzeigen</button>`
          : '';
      return `<div class="job ${j.status}" title="${esc(j.error || j.target)}">
        <div class="job-line"><span class="job-name">${esc(j.name)} → ${esc(baseName(j.target))}</span>
          <span class="hint">${esc(j.label)}</span><span class="job-state">${state}</span>${actions}</div>
        ${j.status === 'running' ? `<div class="progress"><div style="width:${j.duration ? pct : 100}%"
          class="${j.duration ? '' : 'indeterminate'}"></div></div>` : ''}
        ${j.status === 'failed' ? `<div class="hint job-error">${esc(j.error)}</div>` : ''}</div>`;
    }).join('');
  }

  async onClick(e) {
    const t = e.target.closest('[data-remove], [data-cancel], [data-play], [data-show], [data-a]');
    if (!t) return;
    const d = t.dataset;
    if (d.remove != null) { this.files.splice(Number(d.remove), 1); this.renderFiles(); }
    if (d.cancel) api.post('/api/convert/cancel', { id: d.cancel }).catch((err) => toast(err.message, true));
    if (d.play) {
      const j = this.jobs.get(d.play);
      const video = VIDEO_EXT.has(ext(j.target));
      this.ctx.player.playItems([{ url: j.target, title: baseName(j.target), artist: '', album: '', duration: j.duration || null,
        cover: null, kind: video ? 'video' : 'audio', media_id: null }], 0);
    }
    if (d.show) window.native.showItemInFolder(this.jobs.get(d.show).target);
    if (d.a === 'clear-files') { this.files = []; this.renderFiles(); }
    if (d.a === 'clear-jobs') {
      await api.post('/api/convert/clear', {});
      for (const [id, j] of this.jobs) if (!['waiting', 'running'].includes(j.status)) this.jobs.delete(id);
      this.renderJobs();
    }
    if (d.a === 'folder') {
      const inp = this.body.querySelector('[data-o="folder"]');
      const paths = await window.native.openDialog({ directory: true, title: 'Zielordner', defaultPath: inp.value || undefined });
      if (paths.length) inp.value = paths[0];
    }
    if (d.a === 'start') this.start();
  }

  // Starts converting all files of the list with the chosen settings.
  async start() {
    if (!this.files.length) { toast('Bitte zuerst Dateien hinzufügen.', true); return; }
    const v = (k) => this.body.querySelector(`[data-o="${k}"]`);
    const values = { convert_profile: v('profile').value, convert_quality: v('quality').value,
      convert_height: v('height').value, convert_folder: v('folder').value.trim(),
      convert_add_to_library: v('add_to_library').checked };
    Object.assign(this.ctx.state.settings, values);
    api.post('/api/settings', { values }).catch(() => {});
    try {
      const jobs = await api.post('/api/convert/start', { paths: this.files, profile: values.convert_profile,
        quality: values.convert_quality, height: values.convert_height, folder: values.convert_folder,
        add_to_library: values.convert_add_to_library });
      for (const j of jobs) this.jobs.set(j.id, j);
      this.files = [];
      this.renderFiles();
      this.renderJobs();
    } catch (err) {
      toast(err.message, true);
    }
  }
}
