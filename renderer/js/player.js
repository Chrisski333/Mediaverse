// Wiedergabe-Steuerung: Warteschlange, Zufall/Wiederholen und zwei Wiedergabe-Engines.
//  * AudioEngine – Musik, Audio-CD und Radio über libmpv im Backend (alle Formate, lückenlos)
//  * VideoEngine – Videos, DVD, Blu-ray und TV im <video>-Element: direkt, per hls.js
//    oder über die Live-Umwandlung des Backends (fragmentiertes MP4)
import * as api from './api.js';
import { shuffled, VIDEO_KINDS } from './util.js';

// Anfrage-Header von yt-dlp als mpv-Optionen
function headerOptions(stream) {
  const h = stream?.headers || {};
  const opts = {};
  for (const [k, v] of Object.entries(h)) {
    if (k.toLowerCase() === 'user-agent') opts['user-agent'] = v;
    else if (k.toLowerCase() === 'referer') opts.referrer = v;
  }
  return opts;
}

class AudioEngine {
  constructor(player) {
    this.player = player;
    this.token = null;
    const active = () => this.player.engine === this;
    api.on('audio.position', (pos) => active() && this.player.onPosition(pos));
    api.on('audio.duration', (dur) => active() && dur > 0 && this.player.onDuration(dur));
    api.on('audio.paused', (p) => active() && this.player.onPaused(p));
    api.on('audio.buffering', (b) => active() && this.player.emit('buffering', b));
    api.on('audio.title', (t) => active() && this.player.onMediaTitle(t));
    api.on('audio.ended', (d) => active() && d.token === this.token && this.player.onEnded());
    api.on('audio.error', (d) => active() && d.token === this.token && this.player.onError(d.message));
    api.on('audio.hasVideo', (has) => {
      if (active() && has && this.player.current?.kind === 'stream') this.player.switchToVideo();
    });
    api.on('audio.volume', (v) => active() && this.player.onVolume(v));
  }

  async load(item) {
    const url = item.stream?.url || item.url;
    const res = await api.post('/api/audio/load', { url, options: { ...(item.options || {}), ...headerOptions(item.stream) } });
    this.token = res.token;
  }

  setPaused(paused) { api.post('/api/audio/pause', { paused }).catch(() => {}); }
  seek(pos) { api.post('/api/audio/seek', { position: pos }).catch(() => {}); }
  stop() { this.token = null; api.post('/api/audio/stop').catch(() => {}); }
  setVolume(v) { api.post('/api/audio/volume', { volume: v }).catch(() => {}); }
  setMute(m) { api.post('/api/audio/mute', { mute: m }).catch(() => {}); }
  setSpeed() {}
}

class VideoEngine {
  constructor(player) {
    this.player = player;
    this.el = document.createElement('video');
    this.el.preload = 'auto';
    this.el.playsInline = true;
    this.mode = null;        // direct | hls | transcode
    this.offset = 0;         // Startzeit der laufenden Umwandlung
    this.info = null;        // Ergebnis der Analyse (Spuren, Kapitel, Dauer)
    this.hls = null;
    this.aid = null;
    this.sid = null;
    this.loadId = 0;
    const active = () => this.player.engine === this;
    const v = this.el;
    v.addEventListener('timeupdate', () => active() && this.player.onPosition(this.position()));
    v.addEventListener('durationchange', () => {
      if (active() && this.mode !== 'transcode' && Number.isFinite(v.duration)) this.player.onDuration(v.duration);
    });
    v.addEventListener('play', () => active() && this.player.onPaused(false));
    v.addEventListener('pause', () => active() && !v.ended && this.player.onPaused(true));
    v.addEventListener('playing', () => { if (active()) { this.player.emit('buffering', false); this.status(null); } });
    v.addEventListener('waiting', () => active() && this.player.emit('buffering', true));
    v.addEventListener('ended', () => active() && this.player.onEnded());
    v.addEventListener('error', () => active() && this.onVideoError());
    api.on('video.error', (d) => active() && this.mode === 'transcode' && this.fallback(d.message));
  }

  status(text) { this.player.emit('video-status', text); }

  position() { return this.offset + (this.el.currentTime || 0); }

  isHls(url) { return /^https?:/.test(url) && /\.m3u8?(\?|$)|\/hls\//i.test(url); }

  static hlsSupported() { return !!(window.Hls && window.Hls.isSupported()); }

  // Streams, die eigene Anfrage-Header brauchen, kann nur das Backend (libmpv) abrufen
  static needsHeaders(item) {
    const o = item.options || {};
    return !!(o['user-agent'] || o.referrer || o['http-header-fields']);
  }

  async load(item, start = 0) {
    const id = ++this.loadId;
    this.detach();
    this.info = null;
    this.aid = null;
    this.sid = null;
    this.tried = new Set();      // bereits versuchte Wege: hls, direct, transcode, encode
    this.forceEncode = false;
    this.remuxed = false;
    this.lastError = '';
    this.failed = false;
    this.status('Wird geöffnet …');
    this.url = item.stream?.url || item.url;
    this.extra = item.stream ? {
      audio_url: item.stream.audio_url || null,
      headers: item.stream.headers || {},
      video_codec: /^avc1/.test(item.stream.vcodec || '') ? 'h264' : null,
    } : {};
    if (item.stream) {
      // Videoportal/Mediathek: getrennte Bild-/Tonspur → zusammenführen; sonst HLS bzw. direkt
      const st = item.stream;
      const browserCodecs = /^(avc1|vp0?9|av01)/.test(st.vcodec || '') && /^(mp4a|opus|vorbis|none)/.test(st.acodec || 'none');
      if (st.audio_url) { this.tried.add('transcode'); await this.transcode(start); return; }
      if (/^m3u8/.test(st.protocol || '') || this.isHls(this.url)) {
        if (VideoEngine.hlsSupported()) { this.tried.add('hls'); this.playHls(this.url); return; }
      } else if (browserCodecs && ['mp4', 'webm', 'm4v'].includes(st.ext)) {
        this.tried.add('direct'); this.playDirect(this.url, start); return;
      }
    }
    if (item.url.startsWith('srg:')) {
      // SRG-Livestreams (SRF, RTS, RSI): aktuelle Adresse mit Zugangs-Token abrufen
      const res = await api.get('/api/tv/resolve', { url: item.url });
      if (id !== this.loadId) return;
      this.url = res.url;
    }
    const remote = /^https?:/.test(this.url);
    if (remote && !VideoEngine.needsHeaders(item) && this.isHls(this.url) && VideoEngine.hlsSupported()) {
      this.tried.add('hls');
      this.playHls(this.url);
      return;
    }
    try {
      this.info = await api.post('/api/video/probe', { url: this.url, options: item.options || {} });
    } catch (err) {
      if (id !== this.loadId) return;
      if (remote) { this.fallback(err.message); return; }   // z. B. CDN weist ab → andere Wege probieren
      throw err;
    }
    if (id !== this.loadId) return;
    if (!this.info.has_video && this.player.current?.kind === 'tv') { this.player.switchToAudio(); return; }
    this.player.onInfo(this.info);
    if (this.info.duration) this.player.onDuration(this.info.duration);
    if (this.info.direct) {
      this.tried.add('direct');
      this.playDirect(remote ? this.url : api.mediaUrl(this.url), start);
    } else {
      this.tried.add('transcode');
      await this.transcode(start);
    }
  }

  // Nächsten Wiedergabeweg versuchen: hls.js → direkt → Umwandlung im Backend
  fallback(reason) {
    const item = this.player.current;
    if (!item || this.failed) return;
    if (reason) this.lastError = reason;
    const remote = /^https?:/.test(this.url);
    const ways = [];
    if (remote && !VideoEngine.needsHeaders(item)) {
      if (VideoEngine.hlsSupported()) ways.push('hls');
      ways.push('direct');
    }
    ways.push('transcode');
    // Umgepacktes H.264 konnte der Browser nicht abspielen → vollständig neu kodieren
    if (this.tried.has('transcode') && this.remuxed) ways.push('encode');
    const next = ways.find((w) => !this.tried.has(w));
    const pos = this.info?.duration ? this.position() : 0;     // Live-Streams beginnen neu
    if (this.hls) { this.hls.destroy(); this.hls = null; }
    if (!next) {
      this.failed = true;
      this.player.onError(`Video konnte nicht abgespielt werden (${this.lastError || 'unbekannter Fehler'}).`);
      return;
    }
    this.tried.add(next);
    if (next === 'hls') this.playHls(this.url);
    else if (next === 'direct') this.playDirect(remote ? this.url : api.mediaUrl(this.url), pos);
    else this.transcode(pos, next === 'encode').catch((e) => this.fallback(e.message));
  }

  playDirect(src, start = 0) {
    this.mode = 'direct';
    this.offset = 0;
    this.el.src = src;
    if (start) this.el.currentTime = start;
    this.el.play().catch(() => {});
  }

  playHls(url) {
    this.mode = 'hls';
    this.offset = 0;
    const hls = new window.Hls({ enableWorker: true, lowLatencyMode: false });
    this.hls = hls;
    hls.on(window.Hls.Events.ERROR, (_e, data) => {
      // z. B. nicht unterstützte Codecs oder kein HLS → andere Wege probieren
      if (data.fatal && this.hls === hls) this.fallback(`HLS: ${data.details}`);
    });
    hls.on(window.Hls.Events.BUFFER_CODECS, (_e, data) => {
      // hls.js überspringt Videoformate, die es nicht kennt (z. B. MPEG-2), und spielt dann nur den Ton.
      // Bei TV-Sendern und Videos stattdessen über das Backend umwandeln.
      if (this.hls === hls && !data.video && !data.audiovideo && ['tv', 'video'].includes(this.player.current?.kind)) {
        // Kein Bild: entweder ein Videoformat, das hls.js nicht kennt (z. B. MPEG-2) → umwandeln,
        // oder ein reiner Radiostream → als Radio abspielen. libmpv entscheidet.
        const id = this.loadId;
        const item = this.player.current;
        api.post('/api/video/probe', { url: this.url, options: item.options || {} }).then((info) => {
          if (id !== this.loadId) return;
          if (!info.has_video && item.kind === 'tv') this.player.switchToAudio();
          else this.fallback('HLS: Videoformat wird vom Browser nicht unterstützt');
        }).catch(() => { if (id === this.loadId) this.fallback('HLS: Videoformat wird vom Browser nicht unterstützt'); });
      }
    });
    hls.loadSource(url);
    hls.attachMedia(this.el);
    this.el.play().catch(() => {});
  }

  async transcode(start = 0, encode = this.forceEncode) {
    const item = this.player.current;
    if (!item) return;
    this.status('Video wird vorbereitet …');
    const res = await api.post('/api/video/session', {
      url: this.url || item.url, options: item.options || {}, start: start || 0, aid: this.aid, sid: this.sid,
      kind: item.kind, video_codec: this.info?.video_codec || this.extra?.video_codec || null,
      audio_url: this.extra?.audio_url || null, headers: this.extra?.headers || {}, encode: !!encode,
    });
    this.forceEncode = !!encode;
    this.remuxed = !encode && (this.info?.video_codec || this.extra?.video_codec) === 'h264';
    if (this.hls) { this.hls.destroy(); this.hls = null; }
    this.mode = 'transcode';
    this.offset = start || 0;
    this.el.src = api.streamUrl(res.id);
    this.el.play().catch(() => {});
  }

  onVideoError() {
    const err = this.el.error;
    if (!err || !this.el.getAttribute('src')) return;
    if (this.mode === 'hls' && this.hls) return;   // hls.js meldet seine Fehler selbst
    this.fallback(err.message || `Fehler ${err.code}`);
  }

  detach() {
    if (this.hls) { this.hls.destroy(); this.hls = null; }
    this.el.pause();
    this.el.removeAttribute('src');
    this.el.load();
  }

  setPaused(paused) { if (paused) this.el.pause(); else this.el.play().catch(() => {}); }

  seek(pos) {
    if (this.mode === 'transcode') {
      const rel = pos - this.offset;
      const b = this.el.buffered;
      const end = b.length ? b.end(b.length - 1) : 0;
      if (rel >= 0 && rel <= end) { this.el.currentTime = rel; return; }
      if (this.info && this.info.seekable === false) return;
      this.transcode(pos).catch((e) => this.player.onError(e.message));
      return;
    }
    if (Number.isFinite(pos)) this.el.currentTime = pos;
  }

  stop() {
    this.loadId += 1;
    this.detach();
    this.status(null);
    api.post('/api/video/stop').catch(() => {});
  }

  setVolume(v) { this.el.volume = Math.max(0, Math.min(1, v / 100)); }
  setMute(m) { this.el.muted = m; }
  setSpeed(s) { this.el.playbackRate = s; }

  selectAudio(id) {
    this.aid = id;
    this.transcode(this.position()).catch((e) => this.player.onError(e.message));
    this.player.onInfo(this.info);
  }

  selectSub(id) {
    this.sid = id;
    this.transcode(this.position()).catch((e) => this.player.onError(e.message));
    this.player.onInfo(this.info);
  }
}

export class Player extends EventTarget {
  constructor(settings) {
    super();
    this.queue = [];
    this.index = -1;
    this.order = [];
    this.shuffle = !!settings.shuffle;
    this.repeat = settings.repeat || 'off';
    this.volume = Math.min(100, settings.volume ?? 80);
    this.muted = false;
    this.position = 0;
    this.duration = 0;
    this.paused = true;
    this.state = 'stopped';
    this.speed = 1;
    this.info = null;
    this.engine = null;
    this.audio = new AudioEngine(this);
    this.video = new VideoEngine(this);
    this.video.setVolume(this.volume);
    this.video.el.addEventListener('enterpictureinpicture', () => this.emit('pip', true));
    this.video.el.addEventListener('leavepictureinpicture', () => this.emit('pip', false));
    this.setupMediaSession();
  }

  // Steuerung über Medientasten, Systemoberfläche und das Bild-in-Bild-Fenster
  setupMediaSession() {
    const ms = navigator.mediaSession;
    if (!ms) return;
    const handlers = {
      play: () => this.paused && this.playPause(),
      pause: () => !this.paused && this.playPause(),
      previoustrack: () => this.previous(),
      nexttrack: () => this.next(),
      seekbackward: () => this.seekRelative(-10),
      seekforward: () => this.seekRelative(10),
      seekto: (d) => d.seekTime != null && this.seek(d.seekTime),
    };
    for (const [action, fn] of Object.entries(handlers)) {
      try { ms.setActionHandler(action, fn); } catch (_) { /* Aktion nicht unterstützt */ }
    }
    this.addEventListener('current', (e) => {
      const item = e.detail;
      if (!item) { ms.metadata = null; return; }
      const artwork = item.cover && /^https?:/.test(item.cover) ? [{ src: item.cover, sizes: '384x216' }]
        : item.cover ? [{ src: api.mediaUrl(item.cover), sizes: '512x512' }] : [];
      ms.metadata = new window.MediaMetadata({
        title: item.title || item.display_title || '', artist: item.artist || '', album: item.album || '', artwork,
      });
    });
    this.addEventListener('state', (e) => {
      ms.playbackState = e.detail === 'playing' ? 'playing' : (e.detail === 'paused' ? 'paused' : 'none');
    });
  }

  get pipActive() { return document.pictureInPictureElement === this.video.el; }

  get pipAvailable() {
    return document.pictureInPictureEnabled && this.isVideo && this.video.el.readyState >= 1
      && this.video.el.videoWidth > 0;
  }

  async togglePip() {
    try {
      if (this.pipActive) await document.exitPictureInPicture();
      else if (this.pipAvailable) await this.video.el.requestPictureInPicture();
      else if (this.isVideo) this.emit('error', 'Bild-in-Bild ist möglich, sobald das Bild erscheint.');
      else this.emit('error', 'Bild-in-Bild ist nur während der Videowiedergabe möglich.');
    } catch (err) {
      this.emit('error', `Bild-in-Bild nicht möglich: ${err.message}`);
    }
  }

  emit(name, detail) { this.dispatchEvent(new CustomEvent(name, { detail })); }
  get current() { return this.queue[this.index] || null; }
  get isVideo() { return this.engine === this.video; }

  // ------------------------------------------------------------ Rückmeldungen der Engines
  onPosition(pos) { this.position = pos; this.emit('position', pos); }
  onDuration(dur) { this.duration = dur; this.emit('duration', dur); }
  onPaused(p) {
    this.paused = p;
    this.state = p ? 'paused' : 'playing';
    this.emit('state', this.state);
  }
  onMediaTitle(t) { this.emit('title', t); }
  onVolume(v) { if (this.engine === this.audio) { this.volume = Math.min(100, v); this.emit('volume', this.volume); } }
  onInfo(info) { this.info = info; this.emit('info', info); }
  onEnded() { this.advance(true); }

  onError(message) {
    this.emit('error', message || 'Wiedergabe fehlgeschlagen');
    this.video.status(null);
    if (this.queue.length > 1 && this.index < this.queue.length - 1) {
      setTimeout(() => this.advance(true), 800);
    } else {
      this.setStopped();
    }
  }

  // ------------------------------------------------------------ Warteschlange
  rebuildOrder(keepCurrent = true) {
    const n = this.queue.length;
    if (this.shuffle) {
      const rest = shuffled([...Array(n).keys()].filter((i) => !(keepCurrent && i === this.index)));
      this.order = (keepCurrent && this.index >= 0 && this.index < n) ? [this.index, ...rest] : rest;
    } else {
      this.order = [...Array(n).keys()];
    }
  }

  playItems(items, start = 0) {
    if (!items || !items.length) return;
    this.queue = items.map((i) => ({ ...i }));
    this.index = Math.max(0, Math.min(start, items.length - 1));
    this.rebuildOrder();
    this.emit('queue');
    this.loadCurrent();
  }

  enqueue(items, nextUp = false) {
    if (!items.length) return;
    if (!this.queue.length) { this.playItems(items); return; }
    const copies = items.map((i) => ({ ...i }));
    if (nextUp) this.queue.splice(this.index + 1, 0, ...copies); else this.queue.push(...copies);
    this.rebuildOrder();
    this.emit('queue');
  }

  removeFromQueue(rows) {
    for (const r of [...new Set(rows)].sort((a, b) => b - a)) {
      if (r === this.index || r < 0 || r >= this.queue.length) continue;
      this.queue.splice(r, 1);
      if (r < this.index) this.index -= 1;
    }
    this.rebuildOrder();
    this.emit('queue');
  }

  clearQueue() {
    const cur = this.current;
    this.queue = cur ? [cur] : [];
    this.index = cur ? 0 : -1;
    this.rebuildOrder();
    this.emit('queue');
  }

  jumpTo(row) {
    if (row < 0 || row >= this.queue.length) return;
    this.index = row;
    this.rebuildOrder();
    this.loadCurrent();
  }

  async loadCurrent(start = 0) {
    const item = this.current;
    if (!item) return;
    if (item.online && !item.direct_stream) {
      // Videoportale/Mediatheken: Stream-Adressen laufen ab → bei jeder Wiedergabe neu ermitteln
      this.emit('current', item);
      this.video.status('Wird aus dem Portal geladen …');
      try {
        const res = await api.post('/api/online/resolve', { url: item.url });
        if (this.current !== item) return;
        Object.assign(item, { stream: res.stream, kind: res.kind, title: item.title || res.title,
          artist: res.artist || item.artist, album: res.album || item.album, cover: res.cover || item.cover,
          duration: res.duration, display_title: res.title });
        item.title = res.title;
      } catch (err) {
        if (this.current === item) { this.video.status(null); this.onError(err.message); }
        return;
      }
    }
    const engine = VIDEO_KINDS.has(item.kind) ? this.video : this.audio;
    if (engine !== this.video && this.pipActive) document.exitPictureInPicture().catch(() => {});
    if (this.engine && this.engine !== engine) this.engine.stop();
    this.engine = engine;
    this.position = 0;
    this.duration = item.duration || 0;
    this.info = null;
    this.emit('current', item);
    this.emit('queue');
    this.emit('info', null);
    this.emit('duration', this.duration);
    this.emit('position', 0);
    engine.setSpeed(1);
    this.speed = 1;
    try {
      await engine.load(item, start);
      if (this.current === item) this.onPaused(false);
    } catch (err) {
      if (this.current === item) this.onError(err.message);
    }
    if (item.media_id != null) api.post('/api/library/played', { id: item.media_id }).catch(() => {});
  }

  switchToVideo() {
    const item = this.current;
    if (!item) return;
    item.kind = 'tv';
    this.loadCurrent(this.position);
  }

  // TV-Stream ohne Bild (z. B. Radiosender in einer TV-Liste) über die Audio-Wiedergabe abspielen
  switchToAudio() {
    const item = this.current;
    if (!item || item.online) return;
    item.kind = 'radio';
    this.loadCurrent();
  }

  advance(auto = false, step = 1) {
    if (!this.queue.length) return;
    if (auto && this.repeat === 'one') { this.loadCurrent(); return; }
    let pos = this.order.indexOf(this.index);
    if (pos < 0) pos = 0;
    let next = pos + step;
    if (next >= this.order.length) {
      if (this.repeat === 'all') {
        if (this.shuffle) this.rebuildOrder(false);
        next = 0;
      } else if (auto) { this.setStopped(); return; } else return;
    } else if (next < 0) {
      next = this.repeat === 'all' ? this.order.length - 1 : 0;
    }
    this.index = this.order[next];
    this.loadCurrent();
  }

  setStopped() {
    this.paused = true;
    this.state = 'stopped';
    this.emit('state', 'stopped');
  }

  // ------------------------------------------------------------ Transport
  playPause() {
    if (!this.current) return;
    if (this.state === 'stopped') { this.loadCurrent(); return; }
    this.engine?.setPaused(!this.paused);
  }

  pause() { if (this.engine && !this.paused) this.engine.setPaused(true); }

  stop() {
    this.engine?.stop();
    this.position = 0;
    this.emit('position', 0);
    this.setStopped();
  }

  next() { this.advance(false, 1); }

  previous() {
    if (this.position > 3 && this.state !== 'stopped') { this.seek(0); return; }
    this.advance(false, -1);
  }

  seek(pos) {
    if (!this.engine || this.state === 'stopped') return;
    pos = Math.max(0, this.duration ? Math.min(pos, this.duration - 0.5) : pos);
    this.position = pos;
    this.engine.seek(pos);
    this.emit('position', pos);
  }

  seekRelative(delta) { this.seek(this.position + delta); }

  setVolume(v) {
    this.volume = Math.max(0, Math.min(100, Math.round(v)));
    this.audio.setVolume(this.volume);
    this.video.setVolume(this.volume);
    this.emit('volume', this.volume);
  }

  toggleMute() {
    this.muted = !this.muted;
    this.audio.setMute(this.muted);
    this.video.setMute(this.muted);
    this.emit('mute', this.muted);
  }

  setShuffle(on) {
    this.shuffle = on;
    this.rebuildOrder();
    api.post('/api/settings', { values: { shuffle: on } }).catch(() => {});
    this.emit('shuffle', on);
  }

  cycleRepeat() {
    this.repeat = { off: 'all', all: 'one', one: 'off' }[this.repeat];
    api.post('/api/settings', { values: { repeat: this.repeat } }).catch(() => {});
    this.emit('repeat', this.repeat);
  }

  setSpeed(s) { this.speed = s; this.engine?.setSpeed(s); this.emit('speed', s); }

  // ------------------------------------------------------------ Spuren, Kapitel, Disc-Titel
  selectAudioTrack(id) { if (this.isVideo) this.video.selectAudio(id); }
  selectSubtitle(id) { if (this.isVideo) this.video.selectSub(id); }

  selectChapter(i) {
    const ch = this.info?.chapters?.[i];
    if (ch && ch.time != null) this.seek(ch.time);
  }

  selectDiscTitle(n) {
    const item = this.current;
    if (!item || !['dvd', 'bluray'].includes(item.kind)) return;
    item.url = `${item.kind === 'dvd' ? 'dvd' : 'bd'}://${n}`;
    this.loadCurrent();
  }
}
