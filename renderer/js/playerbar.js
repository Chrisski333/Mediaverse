// Steuerleiste am unteren Rand.
import { coverHtml } from './components.js';
import { icon } from './icons.js';
import { esc, formatDuration } from './util.js';

function setRangeFill(input) {
  const max = Number(input.max) || 1;
  input.style.setProperty('--pct', `${(Number(input.value) / max) * 100}%`);
}

export class PlayerBar {
  constructor(el, ctx) {
    this.ctx = ctx;
    const p = ctx.player;
    this.player = p;
    this.el = el;
    el.innerHTML = `
      <div class="pb-now">
        <button class="pb-art" title="Aktuelle Wiedergabe anzeigen"></button>
        <div class="pb-text"><div class="pb-title">Mediaverse</div><div class="pb-artist"></div></div>
      </div>
      <div class="pb-center">
        <div class="pb-buttons">
          <button class="icon-btn" data-a="shuffle" title="Zufallswiedergabe">${icon('shuffle')}</button>
          <button class="icon-btn mid" data-a="prev" title="Vorheriger Titel">${icon('prev')}</button>
          <button class="icon-btn big" data-a="play" title="Wiedergabe/Pause (Leertaste)">${icon('play')}</button>
          <button class="icon-btn mid" data-a="next" title="Nächster Titel">${icon('next')}</button>
          <button class="icon-btn" data-a="repeat" title="Wiederholen">${icon('repeat')}</button>
        </div>
        <div class="pb-seek"><span class="pb-time left">0:00</span>
          <input type="range" id="seek" min="0" max="0" step="0.1" value="0" disabled>
          <span class="pb-time right">0:00</span></div>
      </div>
      <div class="pb-right">
        <button class="icon-btn" data-a="stop" title="Stopp">${icon('stop')}</button>
        <button class="icon-btn" data-a="mute" title="Stumm (M)">${icon('volume')}</button>
        <input type="range" id="volume" min="0" max="100" step="1">
        <button class="icon-btn" data-a="queue" title="Aktuelle Wiedergabe & Warteschlange">${icon('queue')}</button>
        <button class="icon-btn" data-a="pip" title="Bild-in-Bild (P)" disabled>${icon('pip')}</button>
        <button class="icon-btn rec-btn" data-a="record" title="Mitschnitt starten (R)" disabled>${icon('record')}</button>
        <button class="icon-btn" data-a="fullscreen" title="Vollbild (F)">${icon('fullscreen')}</button>
      </div>`;
    this.seek = el.querySelector('#seek');
    this.volume = el.querySelector('#volume');
    this.posLabel = el.querySelector('.pb-time.left');
    this.durLabel = el.querySelector('.pb-time.right');
    this.btn = Object.fromEntries([...el.querySelectorAll('[data-a]')].map((b) => [b.dataset.a, b]));
    this.dragging = false;

    const actions = {
      shuffle: () => p.setShuffle(!p.shuffle), prev: () => p.previous(), play: () => p.playPause(),
      next: () => p.next(), repeat: () => p.cycleRepeat(), stop: () => p.stop(), mute: () => p.toggleMute(),
      queue: () => ctx.showPage('now'), fullscreen: () => ctx.toggleFullscreen(), pip: () => p.togglePip(), record: () => ctx.toggleRecording(),
    };
    for (const [name, fn] of Object.entries(actions)) this.btn[name].addEventListener('click', fn);
    el.querySelector('.pb-art').addEventListener('click', () => ctx.showPage('now'));

    this.seek.addEventListener('input', () => {
      this.dragging = true;
      this.posLabel.textContent = formatDuration(Number(this.seek.value));
      setRangeFill(this.seek);
    });
    this.seek.addEventListener('change', () => { this.dragging = false; p.seek(Number(this.seek.value)); });
    this.volume.value = p.volume;
    setRangeFill(this.volume);
    this.volume.addEventListener('input', () => { p.setVolume(Number(this.volume.value)); setRangeFill(this.volume); });
    this.volume.addEventListener('wheel', (e) => { e.preventDefault(); p.setVolume(p.volume + (e.deltaY < 0 ? 5 : -5)); });

    p.addEventListener('position', (e) => this.onPosition(e.detail));
    p.addEventListener('duration', (e) => this.onDuration(e.detail));
    p.addEventListener('state', (e) => this.onState(e.detail));
    p.addEventListener('current', (e) => this.onCurrent(e.detail));
    p.addEventListener('title', (e) => this.onMediaTitle(e.detail));
    p.addEventListener('volume', (e) => { this.volume.value = e.detail; setRangeFill(this.volume); });
    p.addEventListener('mute', (e) => { this.btn.mute.innerHTML = icon(e.detail ? 'volume_off' : 'volume'); });
    p.addEventListener('shuffle', (e) => this.btn.shuffle.classList.toggle('on', e.detail));
    p.addEventListener('repeat', (e) => this.onRepeat(e.detail));
    p.addEventListener('pip', (e) => this.btn.pip.classList.toggle('on', e.detail));
    this.btn.shuffle.classList.toggle('on', p.shuffle);
    this.onRepeat(p.repeat);
    this.onCurrent(null);
  }

  onPosition(pos) {
    if (this.dragging) return;
    this.seek.value = pos;
    setRangeFill(this.seek);
    this.posLabel.textContent = formatDuration(pos);
  }

  onDuration(dur) {
    const live = !(dur > 0);
    this.seek.disabled = live;
    this.seek.max = live ? 0 : dur;
    setRangeFill(this.seek);
    this.durLabel.textContent = live && this.player.current ? 'LIVE' : formatDuration(dur || 0);
  }

  onState(state) {
    this.btn.play.innerHTML = icon(state === 'playing' ? 'pause' : 'play');
  }

  onCurrent(item) {
    this.el.querySelector('.pb-art').innerHTML = coverHtml(item?.cover, item?.kind || 'music');
    this.el.querySelector('.pb-title').textContent = item ? (item.title || item.display_title) : 'Mediaverse';
    this.el.querySelector('.pb-title').title = item ? (item.title || item.display_title) : '';
    this.el.querySelector('.pb-artist').textContent = item ? [item.artist, item.album].filter(Boolean).join(' — ') : '';
    this.btn.fullscreen.disabled = false;
    this.btn.pip.disabled = !(this.player.isVideo && document.pictureInPictureEnabled);
    this.updateRecord();
  }

  onMediaTitle(text) {
    const item = this.player.current;
    // DAB+: Begleittext kommt über welle-cli; Dateinamen aus der Adresse sind kein Titel
    const fileName = decodeURIComponent((item?.url || '').split('?')[0].split('/').pop() || '');
    if (item?.dab || text === fileName) return;
    if (item && ['radio', 'stream', 'tv'].includes(item.kind) && text && text !== item.title) {
      this.el.querySelector('.pb-artist').innerHTML = esc(text);
    }
  }

  onRepeat(mode) {
    this.btn.repeat.classList.toggle('on', mode !== 'off');
    this.btn.repeat.innerHTML = icon(mode === 'one' ? 'repeat_one' : 'repeat');
    this.btn.repeat.title = { off: 'Wiederholen: aus', all: 'Alle wiederholen', one: 'Titel wiederholen' }[mode];
  }

  // Aufnahmeknopf: nur bei Radio-/TV-Sendern; rot, solange der aktuelle Sender aufgenommen wird
  updateRecord() {
    const item = this.player.current;
    const canRecord = !!item && ['radio', 'tv', 'stream'].includes(item.kind);
    const job = item ? this.ctx.recordingFor(item.url) : null;
    this.btn.record.disabled = !canRecord;
    this.btn.record.classList.toggle('recording', !!job);
    this.btn.record.title = job ? 'Mitschnitt beenden (R)' : 'Mitschnitt starten (R)';
  }

  setFullscreenIcon(on) { this.btn.fullscreen.innerHTML = icon(on ? 'fullscreen_exit' : 'fullscreen'); }
}
