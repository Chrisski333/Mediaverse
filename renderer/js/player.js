// Playback control: queue, shuffle/repeat and two playback engines.
//  * AudioEngine – music, audio CD and radio via libmpv in the backend (all formats, gapless)
//  * VideoEngine – videos, DVD, Blu-ray and TV in the <video> element: directly, via hls.js
//    or via the backend's live conversion (fragmented MP4)
//
// The Player is an EventTarget; the UI listens to its events: current, queue, state,
// position, duration, volume, mute, info, title, buffering, video-status, error, pip,
// shuffle, repeat and speed.
import * as api from './api.js';
import { langCode, shuffled, VIDEO_KINDS } from './util.js';

// Resume positions of DVDs (localStorage): disc key → { url, position, duration, saved }
const RESUME_KEY = 'mediaverse.dvdResume';

function loadResume() {
  try { return JSON.parse(localStorage.getItem(RESUME_KEY) || '{}'); } catch (_) { return {}; }
}

// Saved position of a DVD (null if none worth resuming).
export function resumePoint(discKey) {
  const r = discKey ? loadResume()[discKey] : null;
  return r && r.position > 30 ? r : null;
}

function saveResume(discKey, entry) {
  const all = loadResume();
  if (entry) all[discKey] = entry; else delete all[discKey];
  // Keep the 50 most recent discs
  const keys = Object.keys(all).sort((a, b) => all[b].saved - all[a].saved);
  for (const k of keys.slice(50)) delete all[k];
  try { localStorage.setItem(RESUME_KEY, JSON.stringify(all)); } catch (_) { /* storage full/disabled */ }
}

// Request headers reported by yt-dlp, converted to mpv options
function headerOptions(stream) {
  const h = stream?.headers || {};
  const opts = {};
  for (const [k, v] of Object.entries(h)) {
    if (k.toLowerCase() === 'user-agent') opts['user-agent'] = v;
    else if (k.toLowerCase() === 'referer') opts.referrer = v;
  }
  return opts;
}

// Plays audio through libmpv in the backend; state changes arrive as SSE events.
// Events of an old file are ignored via the token returned by /api/audio/load.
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
    // A "radio" stream that turns out to carry video is moved to the video engine
    api.on('audio.hasVideo', (has) => {
      if (active() && has && this.player.current?.kind === 'stream') this.player.switchToVideo();
    });
    api.on('audio.volume', (v) => active() && this.player.onVolume(v));
  }

  // Loads and starts an item in the backend player.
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
  setSpeed() {}   // audio always plays at normal speed
}

// Plays video in a <video> element. Several ways are tried one after another
// (see fallback()) until one works: hls.js, direct playback, backend conversion.
class VideoEngine {
  constructor(player) {
    this.player = player;
    this.el = document.createElement('video');
    this.el.preload = 'auto';
    this.el.playsInline = true;
    this.mode = null;        // direct | hls | transcode
    this.offset = 0;         // start time of the running conversion
    this.info = null;        // probe result (tracks, chapters, duration)
    this.hls = null;         // hls.js instance while mode === 'hls'
    this.aid = null;         // selected audio track (conversion only)
    this.sid = null;         // selected subtitle track (conversion only)
    this.loadId = 0;         // incremented per load; stale async results are dropped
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
    // only errors of the conversion currently playing (late errors of an earlier one are ignored)
    api.on('video.error', (d) => active() && this.mode === 'transcode' && d.session === this.sessionId
      && this.fallback(d.message));
  }

  // Status text over the video area (null hides it).
  status(text) { this.player.emit('video-status', text); }

  // Position in the media: a conversion started at `offset` begins at currentTime 0.
  position() { return this.offset + (this.el.currentTime || 0); }

  isHls(url) { return /^https?:/.test(url) && /\.m3u8?(\?|$)|\/hls\//i.test(url); }

  // hls.js is loaded as a classic script (window.Hls) and needs Media Source Extensions.
  static hlsSupported() { return !!(window.Hls && window.Hls.isSupported()); }

  // Streams that need their own request headers can only be fetched by the backend (libmpv)
  static needsHeaders(item) {
    const o = item.options || {};
    return !!(o['user-agent'] || o.referrer || o['http-header-fields']);
  }

  // Opens an item and picks the first playback way; `start` is the position in seconds.
  async load(item, start = 0) {
    const id = ++this.loadId;
    this.detach();
    this.info = null;
    this.aid = null;
    this.sid = null;
    this.tried = new Set();      // ways already tried: hls, direct, transcode, encode
    this.sessionId = null;       // backend conversion currently shown
    this.forceEncode = false;
    this.remuxed = false;
    this.lastError = '';
    this.failed = false;
    // Physical discs take long to open (spin-up, CSS keys on the first access)
    const disc = ['dvd', 'bluray'].includes(item.kind);
    this.status(!disc ? 'Wird geöffnet …' : `${item.kind === 'dvd' ? 'DVD' : 'Blu-ray'} wird gelesen … `
      + '(beim ersten Abspielen einer Disc kann das bis zu einer Minute dauern)');
    this.url = item.stream?.url || item.url;
    // Extra data from yt-dlp for the backend conversion
    this.extra = item.stream ? {
      audio_url: item.stream.audio_url || null,
      headers: item.stream.headers || {},
      video_codec: /^avc1/.test(item.stream.vcodec || '') ? 'h264' : null,
    } : {};
    if (item.stream) {
      // Video portal/broadcaster library: separate video/audio → merge in the backend; else HLS or direct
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
      // SRG live streams (SRF, RTS, RSI): fetch the current address with access token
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
      if (remote) { this.fallback(err.message); return; }   // e.g. the CDN refuses → try other ways
      if (disc) {
        // The analysis of a disc failed (e.g. it took too long): the conversion opens the
        // disc again and usually succeeds; only tracks and chapters are then unknown.
        this.info = null;
        this.tried.add('transcode');
        await this.transcode(start);
        return;
      }
      throw err;
    }
    if (id !== this.loadId) return;
    // A "TV" station without picture is played as radio
    if (!this.info.has_video && this.player.current?.kind === 'tv') { this.player.switchToAudio(); return; }
    this.pickTracks(this.info);
    this.player.onInfo(this.info);
    if (this.info.duration) this.player.onDuration(this.info.duration);
    // Direct playback cannot show subtitles: convert if a subtitle track is wanted
    if (this.info.direct && this.sid == null) {
      this.tried.add('direct');
      this.playDirect(remote ? this.url : api.mediaUrl(this.url), start);
    } else {
      this.tried.add('transcode');
      await this.transcode(start);
    }
  }

  // Selects audio and subtitle track by the preferred languages of the settings
  // (e.g. German audio on a DVD whose first track is English).
  pickTracks(info) {
    const prefs = this.player.settings();
    const tracks = info?.tracks || [];
    const want = (type, pref) => {
      const code = langCode(pref);
      return code ? tracks.find((t) => t.type === type && langCode(t.lang) === code) : null;
    };
    const audio = tracks.filter((t) => t.type === 'audio');
    const a = audio.length > 1 ? want('audio', prefs.audio_language) : null;
    if (a) this.aid = a.id;
    const s = want('sub', prefs.subtitle_language);
    if (s) this.sid = s.id;
  }

  // Try the next playback way: hls.js → direct → conversion in the backend.
  // When all ways have failed, the error is reported once (this.failed).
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
    // Remuxed H.264 could not be played by the browser → re-encode completely
    if (this.tried.has('transcode') && this.remuxed) ways.push('encode');
    const next = ways.find((w) => !this.tried.has(w));
    const pos = this.info?.duration ? this.position() : 0;     // live streams start over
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

  // Lets the <video> element play the file/URL itself.
  playDirect(src, start = 0) {
    this.mode = 'direct';
    this.offset = 0;
    this.el.src = src;
    if (start) this.el.currentTime = start;
    this.el.play().catch(() => {});
  }

  // Plays an HLS stream with hls.js.
  playHls(url) {
    this.mode = 'hls';
    this.offset = 0;
    const hls = new window.Hls({ enableWorker: true, lowLatencyMode: false });
    this.hls = hls;
    hls.on(window.Hls.Events.ERROR, (_e, data) => {
      // e.g. unsupported codecs or not HLS at all → try other ways
      if (data.fatal && this.hls === hls) this.fallback(`HLS: ${data.details}`);
    });
    hls.on(window.Hls.Events.BUFFER_CODECS, (_e, data) => {
      // hls.js skips video formats it does not know (e.g. MPEG-2) and then plays only the sound.
      // For TV stations and videos, convert in the backend instead.
      if (this.hls === hls && !data.video && !data.audiovideo && ['tv', 'video'].includes(this.player.current?.kind)) {
        // No picture: either a video format hls.js does not know (e.g. MPEG-2) → convert,
        // or a pure radio stream → play as radio. libmpv decides.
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

  // Starts a conversion session in the backend (remux or, with `encode`, full re-encode)
  // from `start` and plays its fragmented MP4 output.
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
    this.sessionId = res.id;
    this.el.src = api.streamUrl(res.id);
    this.el.play().catch(() => {});
  }

  // Error of the <video> element → next playback way.
  onVideoError() {
    const err = this.el.error;
    if (!err || !this.el.getAttribute('src')) return;
    if (this.mode === 'hls' && this.hls) return;   // hls.js reports its errors itself
    this.fallback(err.message || `Fehler ${err.code}`);
  }

  // Releases the current source (and hls.js) without touching the backend.
  detach() {
    if (this.hls) { this.hls.destroy(); this.hls = null; }
    this.el.pause();
    this.el.removeAttribute('src');
    this.el.load();
  }

  setPaused(paused) { if (paused) this.el.pause(); else this.el.play().catch(() => {}); }

  // During a conversion, positions within the buffer are reached directly; everything
  // else restarts the conversion at the new position (unless the source cannot seek).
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

  // Changing tracks restarts the conversion with the new track at the current position.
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

// Queue and transport; delegates the actual playback to the matching engine.
export class Player extends EventTarget {
  // `getSettings` returns the current settings (they are replaced when the user saves them).
  constructor(settings, getSettings = () => settings) {
    super();
    this.settings = getSettings;
    this.queue = [];          // items (copies, so that resolving does not change the source)
    this.index = -1;          // index of the current item in queue
    this.order = [];          // playing order (queue indices; shuffled if shuffle is on)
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
    this.engine = null;       // audio or video engine of the current item
    this.audio = new AudioEngine(this);
    this.video = new VideoEngine(this);
    this.video.setVolume(this.volume);
    this.video.el.addEventListener('enterpictureinpicture', () => this.emit('pip', true));
    this.video.el.addEventListener('leavepictureinpicture', () => this.emit('pip', false));
    this.setupMediaSession();
    this.setupResume();
  }

  // Remembers the position of DVDs every few seconds, so that playback can continue
  // there next time (see resumePoint() and the disc page).
  setupResume() {
    let last = 0;
    const save = (force = false) => {
      const item = this.current;
      if (!item?.disc_key || item.kind !== 'dvd' || (this.state === 'stopped' && !force)) return;
      // The first half minute is not worth resuming (and stop() resets the position to 0)
      if (this.position < 30) return;
      const dur = this.duration || item.duration || 0;
      // Near the end (last minute, at most the last 5 % for short titles): start over next time
      const nearEnd = dur && this.position > dur - Math.min(60, dur * 0.05);
      saveResume(item.disc_key, nearEnd ? null : { url: item.url, position: this.position, duration: dur,
        saved: Date.now() });
    };
    this.addEventListener('position', () => {
      if (Date.now() - last > 5000) { last = Date.now(); save(); }
    });
    // Stopping or skipping to another item keeps the last position
    this.addEventListener('state', (e) => { if (e.detail === 'paused') save(); });
    this.saveResumePoint = () => save(true);
    window.addEventListener('beforeunload', () => save(true));
  }

  // Control via media keys, the system UI and the picture-in-picture window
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
      try { ms.setActionHandler(action, fn); } catch (_) { /* action not supported */ }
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

  // Toggles picture-in-picture for the video element.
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

  // ------------------------------------------------------------ feedback from the engines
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

  // Reports an error and skips to the next item (if any), otherwise stops.
  onError(message) {
    // Station with further streams (from other station lists): try the next one first
    const item = this.current;
    if (item?.alternatives?.length) {
      const alt = item.alternatives.shift();
      item.url = alt.url;
      item.options = {
        ...(alt.user_agent ? { 'user-agent': alt.user_agent } : {}),
        ...(alt.referrer ? { referrer: alt.referrer } : {}),
      };
      this.video.status('Anderer Stream des Senders wird versucht …');
      this.loadCurrent();
      return;
    }
    this.emit('error', message || 'Wiedergabe fehlgeschlagen');
    this.video.status(null);
    if (this.queue.length > 1 && this.index < this.queue.length - 1) {
      setTimeout(() => this.advance(true), 800);
    } else {
      this.setStopped();
    }
  }

  // ------------------------------------------------------------ queue
  // Recomputes the playing order; with shuffle the current item stays first.
  rebuildOrder(keepCurrent = true) {
    const n = this.queue.length;
    if (this.shuffle) {
      const rest = shuffled([...Array(n).keys()].filter((i) => !(keepCurrent && i === this.index)));
      this.order = (keepCurrent && this.index >= 0 && this.index < n) ? [this.index, ...rest] : rest;
    } else {
      this.order = [...Array(n).keys()];
    }
  }

  // Replaces the queue and plays item `start`.
  playItems(items, start = 0) {
    if (!items || !items.length) return;
    this.queue = items.map((i) => ({ ...i }));
    this.index = Math.max(0, Math.min(start, items.length - 1));
    this.rebuildOrder();
    this.emit('queue');
    this.loadCurrent();
  }

  // Appends items (or inserts them after the current one with `nextUp`).
  enqueue(items, nextUp = false) {
    if (!items.length) return;
    if (!this.queue.length) { this.playItems(items); return; }
    const copies = items.map((i) => ({ ...i }));
    if (nextUp) this.queue.splice(this.index + 1, 0, ...copies); else this.queue.push(...copies);
    this.rebuildOrder();
    this.emit('queue');
  }

  // Removes queue rows (the current item is kept).
  removeFromQueue(rows) {
    for (const r of [...new Set(rows)].sort((a, b) => b - a)) {
      if (r === this.index || r < 0 || r >= this.queue.length) continue;
      this.queue.splice(r, 1);
      if (r < this.index) this.index -= 1;
    }
    this.rebuildOrder();
    this.emit('queue');
  }

  // Clears the queue except for the current item.
  clearQueue() {
    const cur = this.current;
    this.queue = cur ? [cur] : [];
    this.index = cur ? 0 : -1;
    this.rebuildOrder();
    this.emit('queue');
  }

  // Plays a queue row.
  jumpTo(row) {
    if (row < 0 || row >= this.queue.length) return;
    this.index = row;
    this.rebuildOrder();
    this.loadCurrent();
  }

  // Loads the current item into the matching engine and starts it.
  async loadCurrent(start = 0) {
    const item = this.current;
    if (!item) return;
    if (item.online && !item.direct_stream) {
      // Video portals/broadcaster libraries: stream addresses expire → resolve again on every playback
      this.emit('current', item);
      this.video.status('Wird aus dem Portal geladen …');
      try {
        const res = await api.post('/api/online/resolve', { url: item.url });
        if (this.current !== item) return;
        Object.assign(item, { stream: res.stream, kind: res.kind, title: res.title,
          artist: res.artist || item.artist, album: res.album || item.album, cover: res.cover || item.cover,
          duration: res.duration, display_title: res.title });
      } catch (err) {
        if (this.current === item) { this.video.status(null); this.onError(err.message); }
        return;
      }
    }
    // Resume a DVD where it was left (position chosen on the disc page)
    if (!start && item.resume_at) start = item.resume_at;
    delete item.resume_at;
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
    // Library items: update "recently played"
    if (item.media_id != null) api.post('/api/library/played', { id: item.media_id }).catch(() => {});
  }

  // Radio stream with picture: play it with the video engine as TV.
  switchToVideo() {
    const item = this.current;
    if (!item) return;
    item.kind = 'tv';
    this.loadCurrent(this.position);
  }

  // TV stream without picture (e.g. a radio station in a TV list): play it with the audio engine
  switchToAudio() {
    const item = this.current;
    if (!item || item.online) return;
    item.kind = 'radio';
    this.loadCurrent();
  }

  // Moves `step` items in the playing order. `auto` = end of an item (respects repeat
  // "one" and stops at the end of the queue; manual skipping does not stop).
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

  // ------------------------------------------------------------ transport
  playPause() {
    if (!this.current) return;
    if (this.state === 'stopped') { this.loadCurrent(); return; }
    this.engine?.setPaused(!this.paused);
  }

  pause() { if (this.engine && !this.paused) this.engine.setPaused(true); }

  stop() {
    this.saveResumePoint?.();
    this.engine?.stop();
    this.position = 0;
    this.emit('position', 0);
    this.setStopped();
  }

  next() { this.advance(false, 1); }

  // After 3 seconds "previous" restarts the current item, like most players.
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

  // Shuffle and repeat are saved in the settings.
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

  // ------------------------------------------------------------ tracks, chapters, disc titles
  selectAudioTrack(id) { if (this.isVideo) this.video.selectAudio(id); }
  selectSubtitle(id) { if (this.isVideo) this.video.selectSub(id); }

  selectChapter(i) {
    const ch = this.info?.chapters?.[i];
    if (ch && ch.time != null) this.seek(ch.time);
  }

  // Index of the chapter at the current position (-1 without chapters).
  currentChapter() {
    const chapters = this.info?.chapters || [];
    let idx = -1;
    chapters.forEach((c, i) => { if (c.time != null && c.time <= this.position + 0.5) idx = i; });
    return idx;
  }

  // Next/previous chapter (keys Page Down/Page Up). "Previous" within the first
  // seconds of a chapter goes to the chapter before, otherwise to its beginning.
  nextChapter() {
    const chapters = this.info?.chapters || [];
    const i = this.currentChapter();
    if (i + 1 < chapters.length) this.selectChapter(i + 1);
  }

  previousChapter() {
    const chapters = this.info?.chapters || [];
    const i = this.currentChapter();
    if (i < 0) return;
    const into = this.position - (chapters[i].time || 0);
    this.selectChapter(into > 3 || i === 0 ? i : i - 1);
  }

  // Plays another title of the inserted DVD/Blu-ray.
  selectDiscTitle(n) {
    const item = this.current;
    if (!item || !['dvd', 'bluray'].includes(item.kind)) return;
    item.url = `${item.kind === 'dvd' ? 'dvd' : 'bd'}://${n}`;
    // Length from the title table of the DVD (shown before the analysis has finished)
    const t = (item.disc_titles || []).find((x) => x.index === n);
    if (t) item.duration = t.length || null;
    this.loadCurrent();
  }
}
