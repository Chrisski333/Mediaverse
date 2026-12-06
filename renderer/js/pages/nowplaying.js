// "Aktuelle Wiedergabe" (now playing): large cover or the video, track/chapter
// selection and the queue. The page owns the <video> element of the video engine,
// so videos are always shown here (also in full screen).
import { coverHtml, menuButton, showMenu } from '../components.js';
import { icon } from '../icons.js';
import { esc, formatDuration, h, languageName } from '../util.js';
import { detailText, fetchNow, showSchedule } from '../epg.js';

// Menu label of an audio/subtitle track: language – title (codec, channels).
function trackLabel(t) {
  const bits = [];
  const lang = languageName(t.lang);
  if (lang) bits.push(lang);
  if (t.title && t.title !== lang) bits.push(t.title);
  const tech = [t.codec, t['demux-channel-count'] > 2 ? `${t['demux-channel-count']} Kanäle` : ''].filter(Boolean);
  return `${bits.join(' – ') || `Spur ${t.id}`}${tech.length ? ` (${tech.join(', ')})` : ''}`;
}

export class NowPlayingPage {
  constructor(ctx) {
    this.ctx = ctx;
    const p = ctx.player;
    this.player = p;
    this.el = h(`<section class="page">
      <div class="np-toolbar">
        <button class="btn" data-m="titles">${icon('disc')}Titel</button>
        <button class="icon-btn" data-a="chapter-prev" title="Vorheriges Kapitel (Bild ↑)">${icon('prev')}</button>
        <button class="btn" data-m="chapters">${icon('queue')}<span>Kapitel</span></button>
        <button class="icon-btn" data-a="chapter-next" title="Nächstes Kapitel (Bild ↓)">${icon('next')}</button>
        <button class="btn" data-m="audio">${icon('volume')}Audio</button>
        <button class="btn" data-m="subs">${icon('subtitles')}Untertitel</button>
        <button class="btn" data-m="speed">${icon('speed')}<span>Tempo 1×</span></button>
        <button class="btn" data-a="pip" title="Video in einem kleinen, schwebenden Fenster zeigen (P)">${icon('pip')}Bild-in-Bild</button>
        <button class="btn" data-a="epg" hidden title="Programm dieses Senders">${icon('clock')}Programm</button>
        <span class="np-epg"></span>
        <span style="flex:1"></span>
        <button class="icon-btn on" data-a="queue" title="Warteschlange ein-/ausblenden">${icon('queue')}</button>
      </div>
      <div class="np-body">
        <div class="np-stage">
          <div class="np-audio"></div>
          <div class="np-video" hidden><div class="video-msg" hidden><div class="spinner"></div><div class="msg-text"></div></div>
          <div class="pip-msg">${icon('pip')}<div>Das Video wird im Bild-in-Bild-Fenster abgespielt.</div></div></div>
        </div>
        <aside class="np-queue">
          <header><h3>Als Nächstes</h3><button class="btn" data-a="clear">Leeren</button></header>
          <div class="list queue-list"></div>
        </aside>
      </div></section>`);
    this.audioView = this.el.querySelector('.np-audio');
    this.videoView = this.el.querySelector('.np-video');
    this.videoMsg = this.el.querySelector('.video-msg');
    this.videoView.prepend(p.video.el);
    this.queueEl = this.el.querySelector('.queue-list');
    this.queuePanel = this.el.querySelector('.np-queue');
    this.btn = Object.fromEntries([...this.el.querySelectorAll('[data-m]')].map((b) => [b.dataset.m, b]));

    // Toolbar menus; their entries are built when the menu opens
    menuButton(this.btn.titles, () => this.titleMenu());
    menuButton(this.btn.chapters, () => {
      const current = p.currentChapter();
      return (p.info?.chapters || []).map((c, i) => ({
        label: `${c.title || `Kapitel ${i + 1}`}  (${formatDuration(c.time)})`, checked: i === current,
        action: () => p.selectChapter(i),
      }));
    });
    this.chapterPrev = this.el.querySelector('[data-a="chapter-prev"]');
    this.chapterNext = this.el.querySelector('[data-a="chapter-next"]');
    this.chapterPrev.addEventListener('click', () => p.previousChapter());
    this.chapterNext.addEventListener('click', () => p.nextChapter());
    // "Kapitel 3/12" on the button, updated with the position
    p.addEventListener('position', () => this.updateChapterLabel());
    // Without explicit selection the first audio track is the active one
    menuButton(this.btn.audio, () => (p.info?.tracks || []).filter((t) => t.type === 'audio').map((t, i) => ({
      label: trackLabel(t), checked: (p.video.aid ?? (i === 0 ? t.id : null)) === t.id, action: () => p.selectAudioTrack(t.id),
    })));
    menuButton(this.btn.subs, () => [
      { label: 'Aus', checked: !p.video.sid, action: () => p.selectSubtitle(null) },
      ...(p.info?.tracks || []).filter((t) => t.type === 'sub').map((t) => ({
        label: trackLabel(t), checked: p.video.sid === t.id, action: () => p.selectSubtitle(t.id),
      })),
    ]);
    menuButton(this.btn.speed, () => [0.5, 0.75, 1, 1.25, 1.5, 2].map((s) => ({
      label: `${s.toLocaleString('de')}×`, checked: p.speed === s, action: () => p.setSpeed(s),
    })));

    this.el.querySelector('[data-a="queue"]').addEventListener('click', (e) => {
      this.queuePanel.hidden = !this.queuePanel.hidden;
      e.currentTarget.classList.toggle('on', !this.queuePanel.hidden);
    });
    this.el.querySelector('[data-a="clear"]').addEventListener('click', () => p.clearQueue());
    // Programme guide line for stations, refreshed every minute
    this.epgBtn = this.el.querySelector('[data-a="epg"]');
    this.epgLine = this.el.querySelector('.np-epg');
    this.epgBtn.addEventListener('click', () => {
      const item = p.current;
      if (item) showSchedule({ name: item.title, epg_id: item.epg_id });
    });
    p.addEventListener('current', () => this.updateEpg());
    setInterval(() => this.updateEpg(), 60000);
    this.pipBtn = this.el.querySelector('[data-a="pip"]');
    this.pipBtn.addEventListener('click', () => p.togglePip());
    p.addEventListener('pip', (e) => {
      this.pipBtn.classList.toggle('on', e.detail);
      this.videoView.classList.toggle('pip-active', e.detail);
    });
    // Queue: double click plays, click/Ctrl+click selects, right click opens a menu
    this.queueEl.addEventListener('dblclick', (e) => {
      const it = e.target.closest('.queue-item');
      if (it) p.jumpTo(Number(it.dataset.i));
    });
    this.queueEl.addEventListener('click', (e) => {
      const it = e.target.closest('.queue-item');
      if (!it) return;
      if (!(e.ctrlKey || e.metaKey)) for (const el of this.queueEl.children) el.classList.remove('selected');
      it.classList.toggle('selected');
    });
    this.queueEl.addEventListener('contextmenu', (e) => {
      const it = e.target.closest('.queue-item');
      if (!it) return;
      e.preventDefault();
      if (!it.classList.contains('selected')) {
        for (const el of this.queueEl.children) el.classList.remove('selected');
        it.classList.add('selected');
      }
      const rows = [...this.queueEl.querySelectorAll('.queue-item.selected')].map((el) => Number(el.dataset.i));
      showMenu([
        { label: 'Abspielen', action: () => p.jumpTo(rows[0]) },
        { label: 'Aus Warteschlange entfernen', action: () => p.removeFromQueue(rows) },
      ], e.clientX, e.clientY);
    });
    // Like common players: click = play/pause, double click = full screen
    p.video.el.addEventListener('dblclick', () => ctx.toggleFullscreen());
    p.video.el.addEventListener('click', () => p.playPause());

    p.addEventListener('current', () => this.renderCurrent());
    p.addEventListener('queue', () => this.renderQueue());
    p.addEventListener('info', () => this.updateButtons());
    p.addEventListener('title', (e) => this.onMediaTitle(e.detail));
    p.addEventListener('speed', (e) => { this.btn.speed.querySelector('span').textContent = `Tempo ${e.detail.toLocaleString('de')}×`; });
    // Status text with spinner over the video ("Wird geöffnet …" etc.)
    p.addEventListener('video-status', (e) => {
      this.videoMsg.hidden = !e.detail;
      this.videoMsg.querySelector('.msg-text').textContent = e.detail || '';
    });
    this.renderCurrent();
    this.renderQueue();
  }

  onShow() { return Promise.resolve(); }   // everything is updated by player events

  // Current and next programme for TV and radio stations
  async updateEpg() {
    const item = this.player.current;
    const isStation = item && ['tv', 'radio'].includes(item.kind);
    if (!isStation || !this.ctx.state.settings.epg_enabled) {
      this.epgLine.textContent = '';
      this.epgBtn.hidden = true;
      return;
    }
    try {
      const res = await fetchNow(item.epg_country || '', [{ url: item.url, name: item.title, epg_id: item.epg_id }]);
      if (this.player.current !== item) return;
      const info = res.items?.[item.url];
      this.epgLine.textContent = detailText(info);
      this.epgLine.title = info?.now?.desc || '';
      this.epgBtn.hidden = !info;
    } catch (_) {
      this.epgLine.textContent = '';
      this.epgBtn.hidden = true;
    }
  }

  // Menu of the titles of a DVD/Blu-ray with their lengths; the current title is checked.
  // The title table comes from the DVD's IFO files (item.disc_titles); older libmpv
  // versions also report it in the analysis (disc_title_list), which is the fallback.
  titleMenu() {
    const item = this.player.current;
    const info = this.player.info || {};
    const current = /:\/\/(\d+)/.exec(item?.url || '')?.[1];
    const titles = item?.disc_titles || Array.from({ length: info.disc_titles || 0 }, (_, i) => ({
      index: i, length: (info.disc_title_list || []).find((t) => t.id === i)?.length || 0,
    }));
    const main = titles.reduce((m, t) => (t.length > (m?.length || 0) ? t : m), null);
    return titles.map((t) => ({
      label: `Titel ${t.index + 1}${t.length ? `  (${formatDuration(t.length)})` : ''}`
        + `${t.chapters > 1 ? ` · ${t.chapters} Kapitel` : ''}${t === main ? ' · Hauptfilm' : ''}`,
      checked: current != null ? Number(current) === t.index : info.disc_title === t.index,
      action: () => this.player.selectDiscTitle(t.index),
    }));
  }

  // Shows the current chapter on the chapter button ("Kapitel 3/12").
  updateChapterLabel() {
    const chapters = this.player.info?.chapters || [];
    const label = this.btn.chapters.querySelector('span');
    const i = this.player.currentChapter();
    const text = chapters.length > 1 && i >= 0 ? `Kapitel ${i + 1}/${chapters.length}` : 'Kapitel';
    if (label.textContent !== text) label.textContent = text;
  }

  // Switches between video and cover view and shows title/artist/album.
  renderCurrent() {
    const item = this.player.current;
    const video = this.player.isVideo && !!item;
    this.videoView.hidden = !video;
    this.audioView.hidden = video;
    this.audioView.innerHTML = `${coverHtml(item?.cover, item?.kind || 'music')}
      <h1>${esc(item ? (item.title || item.display_title) : 'Nichts wird abgespielt')}</h1>
      <div class="artist">${esc(item?.artist || '')}</div>
      <div class="album">${esc(item ? item.album : 'Wähle Musik, ein Video, eine Disc oder einen Sender.')}</div>`;
    this.updateButtons();
  }

  // Stream metadata (song currently on the radio) replaces the artist line.
  onMediaTitle(title) {
    const item = this.player.current;
    if (item && ['radio', 'stream'].includes(item.kind) && title && title !== item.title) {
      this.audioView.querySelector('.artist').textContent = title;
    }
  }

  // Renders the queue (the current item is marked and scrolled into view).
  renderQueue() {
    const p = this.player;
    this.queueEl.innerHTML = p.queue.map((item, i) => `
      <div class="queue-item${i === p.index ? ' current' : ''}" data-i="${i}" title="${esc(item.duration ? formatDuration(item.duration) : '')}">
        ${coverHtml(item.cover, item.kind, 'qi-art')}
        <div class="qi-text"><div class="qi-t">${i === p.index ? '▶ ' : ''}${esc(item.title || item.display_title)}</div>
        <div class="qi-s">${esc(item.artist || item.album || '')}</div></div></div>`).join('');
    this.queueEl.querySelector('.current')?.scrollIntoView({ block: 'nearest' });
  }

  // Toolbar buttons are only shown when they have something to offer.
  updateButtons() {
    const info = this.player.info;
    const video = this.player.isVideo;
    const tracks = info?.tracks || [];
    const item = this.player.current;
    this.btn.titles.hidden = !((item?.disc_titles?.length || info?.disc_titles || 0) > 1);
    this.btn.chapters.hidden = !(info?.chapters?.length > 1);
    this.chapterPrev.hidden = this.btn.chapters.hidden;
    this.chapterNext.hidden = this.btn.chapters.hidden;
    this.updateChapterLabel();
    this.btn.audio.hidden = !video || tracks.filter((t) => t.type === 'audio').length < 2;
    this.btn.subs.hidden = !video || !tracks.some((t) => t.type === 'sub');
    this.btn.speed.hidden = !video;
    this.pipBtn.hidden = !video || !document.pictureInPictureEnabled;
  }
}
