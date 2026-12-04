// Player bar at the bottom of the window: current item, transport buttons, seek bar,
// volume and buttons for queue, picture-in-picture, recording and full screen.
// It only reacts to Player events and calls Player/App methods; it keeps no own state
// apart from whether the seek bar is being dragged.
import { coverHtml } from './components.js';
import { icon } from './icons.js';
import { esc, formatDuration } from './util.js';

// Colours the part of a range slider left of the thumb (CSS variable --pct).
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
    this.dragging = false;   // while dragging, position updates must not move the thumb

    // Button name (data-a) → action
    const actions = {
      shuffle: () => p.setShuffle(!p.shuffle), prev: () => p.previous(), play: () => p.playPause(),
      next: () => p.next(), repeat: () => p.cycleRepeat(), stop: () => p.stop(), mute: () => p.toggleMute(),
      queue: () => ctx.showPage('now'), fullscreen: () => ctx.toggleFullscreen(), pip: () => p.togglePip(), record: () => ctx.toggleRecording(),
    };
    for (const [name, fn] of Object.entries(actions)) this.btn[name].addEventListener('click', fn);
    el.querySelector('.pb-art').addEventListener('click', () => ctx.showPage('now'));

    // Seek only when the thumb is released; while dragging show the target time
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

    // Keep the bar in sync with the player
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

  // Live streams have no duration: seek bar disabled, "LIVE" instead of the length.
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

  // Shows cover, title and artist/album of the current item (null = nothing loaded).
  onCurrent(item) {
    this.el.querySelector('.pb-art').innerHTML = coverHtml(item?.cover, item?.kind || 'music');
    this.el.querySelector('.pb-title').textContent = item ? (item.title || item.display_title) : 'Mediaverse';
    this.el.querySelector('.pb-title').title = item ? (item.title || item.display_title) : '';
    this.el.querySelector('.pb-artist').textContent = item ? [item.artist, item.album].filter(Boolean).join(' — ') : '';
    this.btn.fullscreen.disabled = false;
    this.btn.pip.disabled = !(this.player.isVideo && document.pictureInPictureEnabled);
    this.updateRecord();
  }

  // Stream metadata (e.g. song currently on the radio) replaces the artist line.
  onMediaTitle(text) {
    const item = this.player.current;
    // DAB+: the accompanying text comes via welle-cli; file names taken from the address are no title
    const fileName = decodeURIComponent((item?.url || '').split('?')[0].split('/').pop() || '');
    if (item?.dab || text === fileName) return;
    if (item && ['radio', 'stream', 'tv'].includes(item.kind) && text && text !== item.title) {
      this.el.querySelector('.pb-artist').innerHTML = esc(text);
    }
  }

  // Repeat button: off / all / one.
  onRepeat(mode) {
    this.btn.repeat.classList.toggle('on', mode !== 'off');
    this.btn.repeat.innerHTML = icon(mode === 'one' ? 'repeat_one' : 'repeat');
    this.btn.repeat.title = { off: 'Wiederholen: aus', all: 'Alle wiederholen', one: 'Titel wiederholen' }[mode];
  }

  // Record button: only for radio/TV stations; red while the current station is being recorded
  updateRecord() {
    const item = this.player.current;
    const canRecord = !!item && ['radio', 'tv', 'stream'].includes(item.kind);
    const job = item ? this.ctx.recordingFor(item.url) : null;
    this.btn.record.disabled = !canRecord;
    this.btn.record.classList.toggle('recording', !!job);
    this.btn.record.title = job ? 'Mitschnitt beenden (R)' : 'Mitschnitt starten (R)';
  }

  // Called by the App when full screen is entered or left.
  setFullscreenIcon(on) { this.btn.fullscreen.innerHTML = icon(on ? 'fullscreen_exit' : 'fullscreen'); }
}
