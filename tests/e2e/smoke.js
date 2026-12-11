// End-to-end test of the Electron app with Playwright.
//   node tests/e2e/smoke.js            (needs ffmpeg, libmpv and the Python dependencies)
// Optional: SCREENSHOT_DIR=/path for screenshots of all pages.
'use strict';

const { _electron: electron } = require('playwright');
const { execFileSync } = require('child_process');
const fs = require('fs');
const os = require('os');
const path = require('path');

const ROOT = path.join(__dirname, '..', '..');
const shotsDir = process.env.SCREENSHOT_DIR;

function ffmpeg(args) { execFileSync('ffmpeg', ['-loglevel', 'error', '-y', ...args]); }

function makeMedia(dir) {
  const music = path.join(dir, 'Musik', 'Testband', 'Testalbum');
  const videos = path.join(dir, 'Videos');
  fs.mkdirSync(music, { recursive: true });
  fs.mkdirSync(videos, { recursive: true });
  const cover = path.join(dir, 'cover.jpg');
  ffmpeg(['-f', 'lavfi', '-i', 'gradients=s=400x400:c0=0xfa2d48:c1=0x5a1fd1:duration=1', '-frames:v', '1', cover]);
  ['Erster Schritt', 'Morgenrot', 'Heimweg'].forEach((title, i) => {
    ffmpeg(['-f', 'lavfi', '-i', `sine=frequency=${300 + i * 100}:duration=30`, '-i', cover, '-map', '0:a', '-map', '1:v',
      '-c:v', 'mjpeg', '-disposition:v', 'attached_pic', '-ac', '2', '-b:a', '96k',
      '-metadata', `title=${title}`, '-metadata', 'artist=Testband', '-metadata', 'album=Testalbum',
      '-metadata', `track=${i + 1}`, '-metadata', 'date=2024', '-metadata', 'genre=Pop',
      path.join(music, `0${i + 1} ${title}.mp3`)]);
  });
  // MKV with MPEG-4 + AC3 + subtitles → must be converted
  const srt = path.join(dir, 'sub.srt');
  fs.writeFileSync(srt, '1\n00:00:00,500 --> 00:00:20,000\nUntertitel-Test\n');
  ffmpeg(['-f', 'lavfi', '-i', 'testsrc2=s=1280x720:d=20:r=25', '-f', 'lavfi', '-i', 'sine=frequency=500:duration=20',
    '-i', srt, '-map', '0', '-map', '1', '-map', '2', '-c:v', 'mpeg4', '-q:v', '4', '-c:a', 'ac3', '-c:s', 'srt',
    path.join(videos, 'Umwandlung.mkv')]);
  // MP4 with H.264 + AAC → direct playback in Chromium
  ffmpeg(['-f', 'lavfi', '-i', 'mandelbrot=s=1280x720:r=25', '-f', 'lavfi', '-i', 'sine=frequency=700:duration=20',
    '-t', '20', '-c:v', 'libx264', '-preset', 'ultrafast', '-pix_fmt', 'yuv420p', '-c:a', 'aac', '-shortest',
    path.join(videos, 'Direkt.mp4')]);
  // HLS live stream (like TV stations) and MP3 stream (like radio)
  const hls = path.join(dir, '..', 'streams');
  fs.mkdirSync(hls);
  ffmpeg(['-f', 'lavfi', '-i', 'testsrc=s=640x360:d=30:r=25', '-f', 'lavfi', '-i', 'sine=frequency=440:duration=30',
    '-c:v', 'libx264', '-preset', 'ultrafast', '-pix_fmt', 'yuv420p', '-g', '50', '-c:a', 'aac', '-shortest',
    '-f', 'hls', '-hls_time', '2', '-hls_playlist_type', 'vod', path.join(hls, 'live.m3u8')]);
  ffmpeg(['-f', 'lavfi', '-i', 'sine=frequency=600:duration=60', '-ac', '2', '-b:a', '128k', path.join(hls, 'radio.mp3')]);
  // Test pages like a broadcaster library: embedded video or podcast
  ffmpeg(['-f', 'lavfi', '-i', 'testsrc2=s=640x360:d=20:r=25', '-f', 'lavfi', '-i', 'sine=frequency=520:duration=20',
    '-c:v', 'libx264', '-preset', 'ultrafast', '-pix_fmt', 'yuv420p', '-c:a', 'aac', '-shortest',
    // faststart: index (moov) at the beginning like real library downloads – the test server
    // does not support range requests, so an index at the end could not be read
    '-movflags', '+faststart', path.join(hls, 'sendung.mp4')]);
  ffmpeg(['-f', 'lavfi', '-i', 'sine=frequency=440:duration=30', '-c:a', 'libmp3lame', path.join(hls, 'folge.mp3')]);
  fs.writeFileSync(path.join(hls, 'sendung.html'), '<html><head><title>Testsendung</title></head><body>'
    + '<h1>Testsendung</h1><video controls src="sendung.mp4"></video></body></html>');
  fs.writeFileSync(path.join(hls, 'podcast.html'), '<html><head><title>Podcastfolge</title></head><body>'
    + '<h1>Podcastfolge</h1><audio controls src="folge.mp3"></audio></body></html>');
  // HLS with audio only (e.g. a radio station in a TV list)
  ffmpeg(['-f', 'lavfi', '-i', 'sine=frequency=330:duration=30', '-c:a', 'aac', '-f', 'hls', '-hls_time', '2',
    '-hls_playlist_type', 'vod', path.join(hls, 'nurton.m3u8')]);
  // HLS with MPEG-2 video and MP2 audio (like some TV stations) – Chromium cannot decode it
  ffmpeg(['-f', 'lavfi', '-i', 'testsrc2=s=720x576:d=30:r=25', '-f', 'lavfi', '-i', 'sine=frequency=500:duration=30',
    '-c:v', 'mpeg2video', '-b:v', '3M', '-g', '25', '-c:a', 'mp2', '-shortest',
    '-f', 'hls', '-hls_time', '2', '-hls_playlist_type', 'vod', path.join(hls, 'mpeg2.m3u8')]);
  // Video DVD (VIDEO_TS), if dvdauthor is installed: main film (100 s, 3 chapters, English
  // and German audio – English first, to test the preferred language) and a short extra
  try {
    const dvd = path.join(dir, '..', 'dvd');
    fs.mkdirSync(dvd);
    ffmpeg(['-f', 'lavfi', '-i', 'testsrc2=s=720x576:d=100:r=25', '-f', 'lavfi', '-i', 'sine=frequency=330:duration=100',
      '-f', 'lavfi', '-i', 'sine=frequency=550:duration=100', '-map', '0', '-map', '1', '-map', '2',
      '-target', 'pal-dvd', '-aspect', '16:9', path.join(dvd, 'film.mpg')]);
    ffmpeg(['-f', 'lavfi', '-i', 'smptebars=s=720x576:d=8:r=25', '-f', 'lavfi', '-i', 'sine=frequency=440:duration=8',
      '-target', 'pal-dvd', '-aspect', '16:9', path.join(dvd, 'extra.mpg')]);
    fs.writeFileSync(path.join(dvd, 'dvd.xml'), `<dvdauthor dest="${path.join(dvd, 'DVD')}"><vmgm/><titleset><titles>
      <video format="pal" aspect="16:9"/><audio lang="en"/><audio lang="de"/>
      <pgc><vob file="${path.join(dvd, 'film.mpg')}" chapters="0,0:30,1:00"/></pgc>
      <pgc><vob file="${path.join(dvd, 'extra.mpg')}"/></pgc>
      </titles></titleset></dvdauthor>`);
    execFileSync('dvdauthor', ['-x', path.join(dvd, 'dvd.xml')], { stdio: 'ignore', env: { ...process.env, VIDEO_FORMAT: 'PAL' } });
  } catch (_) { /* dvdauthor missing → the DVD test is skipped */ }
  return dir;
}

// Simulated audio CD with many tracks (AIFF files + .TOC.plist as on macOS)
function makeCd(dir, count = 30) {
  fs.mkdirSync(dir, { recursive: true });
  const tracks = [];
  for (let i = 1; i <= count; i += 1) {
    ffmpeg(['-f', 'lavfi', '-i', `sine=frequency=${200 + i * 20}:duration=2`, '-ac', '2', '-ar', '44100',
      path.join(dir, `${i} Audio Track.aiff`)]);
    tracks.push(`<dict><key>Point</key><integer>${i}</integer><key>Start Block</key><integer>${(i - 1) * 150}</integer></dict>`);
  }
  fs.writeFileSync(path.join(dir, '.TOC.plist'), `<?xml version="1.0" encoding="UTF-8"?>
<plist version="1.0"><dict><key>Sessions</key><array><dict>
<key>Leadout Block</key><integer>${count * 150}</integer>
<key>Track Array</key><array>${tracks.join('')}</array></dict></array></dict></plist>`);
  return dir;
}

function serve(dir) {
  const http = require('http');
  const types = { '.m3u8': 'application/vnd.apple.mpegurl', '.ts': 'video/mp2t', '.mp3': 'audio/mpeg',
    '.html': 'text/html; charset=utf-8', '.mp4': 'video/mp4',
    '.m3u': 'audio/x-mpegurl', '.xml': 'application/xml' };
  const server = http.createServer((req, res) => {
    let name = path.basename(decodeURIComponent(req.url.split('?')[0]));
    const host = `http://${req.headers.host}`;
    if (name === 'mvw') {
      // Imitation of the MediathekViewWeb search
      let body = '';
      req.on('data', (c) => { body += c; });
      req.on('end', () => {
        const q = JSON.parse(body).queries[0].query;
        res.writeHead(200, { 'Content-Type': 'application/json' });
        res.end(JSON.stringify({ err: null, result: { results: [{
          channel: 'ZDF', topic: 'Testreihe', title: `Suchtreffer ${q}`, timestamp: 1764000000, duration: 20,
          url_video: `${host}/sendung.mp4`, url_website: `${host}/sendung.html` }] } }));
      });
      return;
    }
    // Like strict broadcaster CDNs: address without .m3u8 extension, only browser requests (Sec-Fetch-*) allowed
    if (name === 'sender-live' || req.url.includes('/cdn/')) {
      if (!req.headers['sec-fetch-mode']) { res.writeHead(403); res.end(); return; }
      if (name === 'sender-live') name = 'live.m3u8';
    }
    const file = path.join(dir, name);
    if (name === 'radio.mp3' && fs.existsSync(file)) {
      // like a live radio station: deliver the data in real time (~128 kbit/s)
      res.writeHead(200, { 'Content-Type': 'audio/mpeg' });
      const data = fs.readFileSync(file);
      let pos = 0;
      const timer = setInterval(() => {
        if (pos >= data.length || res.destroyed) { clearInterval(timer); res.end(); return; }
        res.write(data.subarray(pos, pos + 3200));
        pos += 3200;
      }, 200);
      req.on('close', () => clearInterval(timer));
      return;
    }
    if (!fs.existsSync(file)) { res.writeHead(404); res.end(); return; }
    // /nocors/…: like many broadcaster CDNs without CORS headers
    const cors = req.url.startsWith('/nocors/') ? {} : { 'Access-Control-Allow-Origin': '*' };
    res.writeHead(200, { 'Content-Type': types[path.extname(file)] || 'application/octet-stream', ...cors });
    fs.createReadStream(file).pipe(res);
  });
  return new Promise((resolve) => server.listen(0, '127.0.0.1', () => resolve(server)));
}

function check(cond, message) {
  if (!cond) throw new Error(`Prüfung fehlgeschlagen: ${message}`);
  console.log(`  ✓ ${message}`);
}

async function main() {
  const tmp = fs.mkdtempSync(path.join(os.tmpdir(), 'mediaverse-e2e-'));
  const home = path.join(tmp, 'home');
  fs.mkdirSync(home);
  const media = makeMedia(path.join(tmp, 'media'));
  fs.writeFileSync(path.join(home, 'settings.json'), JSON.stringify({
    library_folders: [media], theme: process.env.E2E_THEME || 'dark', musicbrainz_lookup: false,
    record_folder: path.join(tmp, 'mitschnitte'),
    download_folder: path.join(tmp, 'downloads'), download_add_to_library: false,
  }));

  // Test server for streams and the library search (started before the app: its address goes into the environment)
  const server = await serve(path.join(media, '..', 'streams'));
  const base = `http://127.0.0.1:${server.address().port}`;
  const cdDir = makeCd(path.join(tmp, 'cd'));
  const ripDir = path.join(tmp, 'rips');
  const recDir = path.join(tmp, 'mitschnitte');
  const app = await electron.launch({
    // E2E_EXECUTABLE: test a packaged app (e.g. dist/linux-unpacked/mediaverse)
    executablePath: process.env.E2E_EXECUTABLE || require(path.join(ROOT, 'node_modules', 'electron')),
    args: process.env.E2E_EXECUTABLE ? ['--no-sandbox'] : [ROOT, '--no-sandbox'],
    cwd: ROOT,
    env: { ...process.env, MEDIAVERSE_HOME: home, MEDIAVERSE_TEST_DRIVE: cdDir, MEDIAVERSE_MPV_OPTS: process.env.MEDIAVERSE_MPV_OPTS || 'ao=null',
      MEDIAVERSE_MEDIATHEK_API: `${base}/mvw` },
  });
  if (process.env.E2E_DEBUG) {
    app.process().stderr.on('data', (d) => process.stderr.write(`[main] ${d}`));
    app.process().stdout.on('data', (d) => process.stderr.write(`[main] ${d}`));
  }
  const errors = [];
  const win = await app.firstWindow();
  win.on('pageerror', (e) => errors.push(e.message));
  win.on('console', (m) => { if (m.type() === 'error') errors.push(m.text()); });
  await win.setViewportSize({ width: 1280, height: 800 }).catch(() => {});
  const shot = async (name) => { if (shotsDir) await win.screenshot({ path: path.join(shotsDir, `${name}.png`) }); };
  const nav = (page) => win.click(`#nav [data-page="${page}"]`);
  const pipOn = () => win.evaluate(() => document.pictureInPictureElement === document.querySelector('.np-video video'));
  const enterPip = async (what) => {
    await win.click('#playerbar [data-a="pip"]');
    await win.waitForFunction(() => !!document.pictureInPictureElement, null, { timeout: 10000 });
    check(true, `Bild-in-Bild: ${what}`);
  };
  const leavePip = async () => {
    if (await pipOn()) await win.click('#playerbar [data-a="pip"]');
    await win.waitForFunction(() => !document.pictureInPictureElement, null, { timeout: 10000 });
  };

  try {
    console.log('Mediathek');
    await win.waitForSelector('.vtable .row', { timeout: 60000 });
    await win.waitForFunction(() => document.querySelectorAll('#content > .page:not([hidden]) .vtable .row').length === 3, null, { timeout: 30000 });
    check(true, 'Titel-Ansicht zeigt 3 Titel');
    await shot('01-titel');
    await nav('albums');
    await win.waitForSelector('#content > .page:not([hidden]) .grid .card');
    await shot('02-alben');
    await win.click('#content > .page:not([hidden]) .grid .card');
    await win.waitForSelector('.album-hero');
    await shot('03-album');

    console.log('Audio-Wiedergabe');
    await win.click('.album-hero [data-a="play"]');
    await win.waitForFunction(() => document.querySelector('.pb-title').textContent === 'Erster Schritt');
    await win.waitForFunction(() => {
      const [m, s] = document.querySelector('.pb-time.left').textContent.split(':').map(Number);
      return m * 60 + s >= 2;
    }, null, { timeout: 20000 });
    check(true, 'Audio läuft (Zeit schreitet voran)');
    await win.click('#playerbar [data-a="next"]');
    await win.waitForFunction(() => document.querySelector('.pb-title').textContent === 'Morgenrot');
    check(true, 'Nächster Titel');
    await nav('now');
    await shot('04-wiedergabe');
    await nav('artists');
    await win.waitForSelector('#content > .page:not([hidden]) .list-item.active');
    await shot('05-interpreten');

    console.log('Video – Umwandlung (MKV, MPEG-4, AC3, Untertitel)');
    await nav('videos');
    await win.waitForSelector('#content > .page:not([hidden]) .grid.wide .card');
    await win.waitForTimeout(1500);
    await shot('06-videos');
    await win.click('#content > .page:not([hidden]) .grid.wide .card[title="Umwandlung"]');
    await win.waitForFunction(() => {
      const v = document.querySelector('.np-video video');
      return v && v.videoWidth > 0 && v.currentTime > 1.5;
    }, null, { timeout: 60000 });
    check(true, 'umgewandeltes Video läuft');
    await enterPip('umgewandeltes Video (MKV)');
    await win.click('.np-toolbar [data-m="subs"]');
    await win.click('.menu .mi:nth-child(2)');
    await win.waitForTimeout(3500);
    const subPos = await win.evaluate(() => Number(document.querySelector('#seek').value));
    check(subPos > 1, `Untertitel eingeschaltet, Position erhalten (${subPos.toFixed(1)} s)`);
    await win.waitForFunction(() => document.querySelector('.np-video video').currentTime > 0.5, null, { timeout: 30000 });
    check(await pipOn(), 'Bild-in-Bild bleibt beim Wechsel der Umwandlung (Untertitel) offen');
    await leavePip();
    await shot('07-video-umwandlung');

    console.log('Video – Direktwiedergabe (MP4, H.264)');
    await nav('videos');
    await win.click('#content > .page:not([hidden]) .grid.wide .card[title="Direkt"]');
    await win.waitForFunction(() => {
      const v = document.querySelector('.np-video video');
      return v && v.src.includes('/media?') && v.videoWidth > 0 && v.currentTime > 1;
    }, null, { timeout: 30000 });
    check(true, 'MP4 wird direkt abgespielt');
    await win.evaluate(() => { const s = document.querySelector('#seek'); s.value = 12; s.dispatchEvent(new Event('change')); });
    await win.waitForFunction(() => document.querySelector('.np-video video').currentTime > 11.5, null, { timeout: 10000 });
    check(true, 'Spulen');
    await shot('08-video-direkt');

    console.log('Bild-in-Bild');
    await win.click('.np-toolbar [data-a="pip"]');
    await win.waitForFunction(() => document.pictureInPictureElement === document.querySelector('.np-video video'), null, { timeout: 10000 });
    check(true, 'Video läuft im Bild-in-Bild-Fenster');
    await nav('songs');
    const t0 = await win.evaluate(() => document.querySelector('.np-video video').currentTime);
    await win.waitForTimeout(1500);
    const pipState = await win.evaluate(() => ({
      pip: !!document.pictureInPictureElement, t: document.querySelector('.np-video video').currentTime,
    }));
    check(pipState.pip && pipState.t > t0, 'Bild-in-Bild bleibt beim Seitenwechsel aktiv und das Video läuft weiter');
    await win.click('#playerbar [data-a="pip"]');
    await win.waitForFunction(() => !document.pictureInPictureElement, null, { timeout: 10000 });
    check(true, 'Bild-in-Bild beendet');

    console.log('Streams (lokaler Testserver)');
    const openUrl = (url) => app.evaluate(({ BrowserWindow }, u) => BrowserWindow.getAllWindows()[0].webContents.send('open-paths', [u]), url);
    await openUrl(`${base}/live.m3u8`);
    await win.waitForFunction(() => {
      const v = document.querySelector('.np-video video');
      return v && v.src.startsWith('blob:') && v.videoWidth > 0 && v.currentTime > 1;
    }, null, { timeout: 30000 });
    check(true, 'HLS-Stream läuft über hls.js');
    await openUrl(`${base}/nocors/live.m3u8`);
    await win.waitForFunction(() => {
      const v = document.querySelector('.np-video video');
      return v && v.videoWidth > 0 && v.currentTime > 1;
    }, null, { timeout: 60000 });
    const noCorsMode = await win.evaluate(() => (document.querySelector('.np-video video').src.startsWith('blob:') ? 'hls.js' : 'Umwandlung'));
    check(noCorsMode === 'hls.js', `HLS-Stream ohne CORS-Freigabe läuft direkt über hls.js (nicht über die Umwandlung) – ${noCorsMode}`);
    await openUrl(`${base}/mpeg2.m3u8`);
    await win.waitForFunction(() => {
      const v = document.querySelector('.np-video video');
      return v && v.src.includes('/video/stream/') && v.videoWidth > 0 && v.currentTime > 1;
    }, null, { timeout: 60000 });
    check(true, 'HLS mit MPEG-2 (für Chromium ungeeignet) läuft über die Umwandlung');
    await enterPip('HLS-Stream über die Umwandlung');
    await leavePip();
    await openUrl(`${base}/radio.mp3`);
    await win.waitForFunction(() => {
      const [m, sec] = document.querySelector('.pb-time.left').textContent.split(':').map(Number);
      return document.querySelector('.pb-title').textContent.includes('radio.mp3') && m * 60 + sec >= 2;
    }, null, { timeout: 30000 });
    check(true, 'Audio-Stream (Radio) läuft über das Backend');

    console.log('Mitschnitt');
    await win.click('#playerbar [data-a="record"]');
    await win.waitForSelector('#recordings .rec-row', { timeout: 15000 });
    await win.waitForFunction(() => /0:0[3-9]/.test(document.querySelector('#recordings .rec-time')?.textContent || ''),
      null, { timeout: 20000 });
    check(await win.evaluate(() => document.querySelector('#playerbar [data-a="record"]').classList.contains('recording')),
      'Mitschnitt läuft (Seitenleiste und Aufnahmeknopf)');
    await shot('10b-mitschnitt');
    await win.click('#recordings [data-stop]');
    await win.waitForFunction(() => /Mitschnitt gespeichert/.test(document.querySelector('#toast').textContent), null, { timeout: 20000 });
    const recFiles = fs.readdirSync(recDir).filter((f) => f.endsWith('.mp3'));
    const recDur = recFiles.length ? Number(execFileSync('ffprobe', ['-v', 'error', '-show_entries', 'format=duration',
      '-of', 'csv=p=0', path.join(recDir, recFiles[0])]).toString().trim()) : 0;
    check(recFiles.length === 1 && recDur > 2, `Mitschnitt gespeichert (${recFiles[0]}, ${recDur.toFixed(1)} s)`);
    await win.click('#playerbar [data-a="stop"]');

    console.log('TV mit Programmführer (M3U mit x-tvg-url, XMLTV)');
    const xt = (t) => `${new Date(t * 1000).toISOString().replace(/[-:T]/g, '').slice(0, 14)} +0000`;
    const now = Math.floor(Date.now() / 1000);
    const streamsDir = path.join(media, '..', 'streams');
    fs.writeFileSync(path.join(streamsDir, 'epg.xml'), `<?xml version="1.0" encoding="UTF-8"?><tv>
      <channel id="Test.Eins.de"><display-name>Test Eins</display-name></channel>
      <programme start="${xt(now - 600)}" stop="${xt(now + 1200)}" channel="Test.Eins.de"><title>Nachrichten am Abend</title><desc>Aktuelles aus aller Welt</desc></programme>
      <programme start="${xt(now + 1200)}" stop="${xt(now + 5400)}" channel="Test.Eins.de"><title>Der große Film</title></programme>
    </tv>`);
    fs.writeFileSync(path.join(streamsDir, 'sender.m3u'), `#EXTM3U x-tvg-url="${base}/epg.xml"
#EXTINF:-1 tvg-id="TestEins.de@HD" group-title="Test",Test Eins HD
${base}/live.m3u8
#EXTINF:-1 group-title="Test",Ohne Programm
${base}/live.m3u8?2
#EXTINF:-1 group-title="Test",CDN-Sender
${base}/cdn/sender-live
#EXTINF:-1 group-title="Test",Testradio FM
${base}/radio.mp3
#EXTINF:-1 group-title="Test",Ersatzkanal
${base}/gibt-es-nicht.m3u8
#EXTINF:-1 group-title="Test",Ersatzkanal HD
${base}/live.m3u8
#EXTINF:-1 group-title="Test",Nachrichtenkanal
${base}/nurton.m3u8
`);
    await nav('tv');
    await win.click('#content > .page:not([hidden]) .page-header .btn:has-text("M3U-Liste laden")');
    await win.fill('.modal input', `${base}/sender.m3u`);
    await win.click('.modal .btn.primary');
    await win.waitForFunction(() => [...document.querySelectorAll('#content > .page:not([hidden]) .vtable .row .c-epg')]
      .some((c) => c.textContent.includes('Nachrichten am Abend')), null, { timeout: 30000 });
    check(true, 'Spalte „Jetzt läuft“ zeigt die laufende Sendung');
    await shot('11b-tv-epg');
    await win.dblclick('#content > .page:not([hidden]) .vtable .row:has-text("Test Eins") .c-name');
    await win.waitForFunction(() => /Jetzt: .*Nachrichten am Abend · Danach: .*Der große Film/
      .test(document.querySelector('.np-epg').textContent), null, { timeout: 30000 });
    check(true, 'Aktuelle Wiedergabe zeigt jetzt/danach');
    await win.click('.np-toolbar [data-a="epg"]');
    await win.waitForSelector('.modal .epg-row.current');
    const progs = await win.$$eval('.modal .epg-title', (els) => els.map((e) => e.textContent));
    check(progs.join('|') === 'Nachrichten am Abend|Der große Film', 'Programm-Dialog listet die Sendungen');
    await shot('11c-tv-programm');
    await win.keyboard.press('Escape');
    await win.dblclick('#content > .page:not([hidden]) .vtable .row:has-text("CDN-Sender") .c-name').catch(async () => {
      await nav('tv');
      await win.dblclick('#content > .page:not([hidden]) .vtable .row:has-text("CDN-Sender") .c-name');
    });
    await win.waitForFunction(() => {
      const v = document.querySelector('.np-video video');
      return v && v.videoWidth > 0 && v.currentTime > 1 && document.querySelector('.pb-title').textContent === 'CDN-Sender';
    }, null, { timeout: 60000 });
    check(true, 'TV-Sender ohne .m3u8-Endung hinter einem CDN, das fremde Programme abweist');

    console.log('Ersatz-Streams');
    await nav('tv');
    const ersatz = await win.$$eval('#content > .page:not([hidden]) .vtable .row .c-name', (els) => els.map((e) => e.textContent.trim()).filter((n) => n.startsWith('Ersatzkanal')));
    check(ersatz.length === 1, 'Doppelter Sender erscheint nur einmal');
    await win.dblclick('#content > .page:not([hidden]) .vtable .row:has-text("Ersatzkanal") .c-name');
    await win.waitForFunction(() => {
      const v = document.querySelector('.np-video video');
      return document.querySelector('.pb-title').textContent === 'Ersatzkanal' && v && v.videoWidth > 0 && v.currentTime > 1;
    }, null, { timeout: 120000 });
    check(true, 'Fällt der Stream aus, läuft automatisch der Ersatz-Stream des Senders');
    await win.click('#playerbar [data-a="stop"]');

    console.log('Zusammengefasste Sender');
    await nav('tv');
    const tvRow = (text) => `#content > .page:not([hidden]) .vtable .row:has-text("${text}")`;
    await win.click(`${tvRow('Ersatzkanal')} [data-exp]`);
    await win.waitForFunction(() => document.querySelectorAll('#content > .page:not([hidden]) .vtable .row .stream-row').length === 2);
    const streamRows = await win.$$eval('#content > .page:not([hidden]) .vtable .row .stream-row', (els) => els.map((e) => e.textContent.trim()));
    check(streamRows[0].startsWith('Stream 1') && streamRows[1].startsWith('Ersatzkanal HD'),
      `Sender aufgeklappt: alle Streams sichtbar (${streamRows.join(' | ')})`);
    // the second (working) stream becomes the default via the context menu
    await win.click('#content > .page:not([hidden]) .vtable .row:has(.stream-row:has-text("Ersatzkanal HD"))', { button: 'right' });
    await win.click('.menu .mi:has-text("Als Standard-Stream festlegen")');
    await win.waitForSelector('#content > .page:not([hidden]) .vtable .row .stream-row.default:has-text("Ersatzkanal HD")');
    check(await win.$('#content > .page:not([hidden]) .stream-row.default .default-mark .icon') !== null,
      'Standard-Stream ist mit einem Symbol gekennzeichnet');
    await shot('11d-tv-streams');
    await win.dblclick(`${tvRow('Ersatzkanal')} .c-name:has([data-exp])`);
    await win.waitForFunction(() => {
      const v = document.querySelector('.np-video video');
      return document.querySelector('.pb-title').textContent === 'Ersatzkanal' && v && v.videoWidth > 0 && v.currentTime > 1;
    }, null, { timeout: 20000 });
    check(true, 'Klick auf den Sender spielt sofort den Standard-Stream');
    await win.click('#playerbar [data-a="stop"]');
    // hide a station; it reappears after removing it from the list in Settings → Sender
    await nav('tv');
    await win.click(tvRow('Ohne Programm'), { button: 'right' });
    await win.click('.menu .mi:has-text("Sender ausblenden")');
    await win.waitForFunction(() => ![...document.querySelectorAll('#content > .page:not([hidden]) .vtable .row')]
      .some((r) => r.textContent.includes('Ohne Programm')));
    check(true, 'Sender über das Kontextmenü ausgeblendet');
    await app.evaluate(({ BrowserWindow }) => BrowserWindow.getAllWindows()[0].webContents.send('menu', 'settings'));
    await win.click('.modal .tab[data-t="stations"]');
    const hiddenText = await win.textContent('.modal [data-l="stations"]');
    check(hiddenText.includes('Ohne Programm'), 'Einstellungen → Sender listet den ausgeblendeten Sender');
    await shot('13b-einstellungen-sender');
    await win.click('.modal [data-unhide-station="0"]');
    await win.click('.modal .btn.primary');
    await win.waitForFunction(() => [...document.querySelectorAll('#content > .page:not([hidden]) .vtable .row')]
      .some((r) => r.textContent.includes('Ohne Programm')));
    check(true, 'Ausgeblendeter Sender wird wieder angezeigt');

    console.log('Radiosender in TV-Listen');
    await nav('tv');
    const names = () => win.$$eval('#content > .page:not([hidden]) .vtable .row .c-name', (els) => els.map((e) => e.textContent.trim()));
    check(!(await names()).some((n) => n.includes('Testradio FM')), 'Radiosender sind in der TV-Liste standardmäßig ausgeblendet');
    await win.click('.check-inline input');
    await win.waitForFunction(() => [...document.querySelectorAll('#content > .page:not([hidden]) .vtable .row .c-name')]
      .some((e) => e.textContent.includes('Testradio FM')));
    check(true, 'Schalter „Radiosender anzeigen“ blendet sie ein');
    await win.dblclick('#content > .page:not([hidden]) .vtable .row:has-text("Testradio FM") .c-name');
    await win.waitForFunction(() => {
      const [m, sec] = document.querySelector('.pb-time.left').textContent.split(':').map(Number);
      return document.querySelector('.pb-title').textContent === 'Testradio FM' && m * 60 + sec >= 2
        && document.querySelector('.np-video').hidden;
    }, null, { timeout: 30000 });
    check(true, 'Radiosender aus der TV-Liste läuft über die Audio-Wiedergabe');
    await win.click('.check-inline input');
    await nav('tv');
    await win.dblclick('#content > .page:not([hidden]) .vtable .row:has-text("Nachrichtenkanal") .c-name');
    await win.waitForFunction(() => {
      const [m, sec] = document.querySelector('.pb-time.left').textContent.split(':').map(Number);
      return document.querySelector('.pb-title').textContent === 'Nachrichtenkanal' && m * 60 + sec >= 2
        && document.querySelector('.np-video').hidden;
    }, null, { timeout: 60000 });
    check(true, 'TV-Stream ohne Bild wird automatisch als Radio abgespielt');
    await nav('tv');
    await win.dblclick('#content > .page:not([hidden]) .vtable .row:has-text("CDN-Sender") .c-name');
    await win.waitForFunction(() => {
      const v = document.querySelector('.np-video video');
      return document.querySelector('.pb-title').textContent === 'CDN-Sender' && v && v.currentTime > 1;
    }, null, { timeout: 60000 });

    console.log('Bild-in-Bild beim Fernsehen');
    await win.click('#playerbar [data-a="pip"]');
    await win.waitForFunction(() => !!document.pictureInPictureElement, null, { timeout: 10000 });
    check(true, 'TV-Sender im Bild-in-Bild-Fenster');
    // Change station from the station list while the picture-in-picture window is open
    await nav('tv');
    await win.dblclick('#content > .page:not([hidden]) .vtable .row:has-text("Test Eins") .c-name');
    await win.waitForFunction(() => {
      const v = document.querySelector('.np-video video');
      return document.querySelector('.pb-title').textContent === 'Test Eins' && v.currentTime > 1;
    }, null, { timeout: 60000 });
    await win.waitForTimeout(1000);
    check(await win.evaluate(() => !!document.pictureInPictureElement), 'Bild-in-Bild bleibt beim Senderwechsel offen');
    // Seek during conversion (new source) while the picture-in-picture window is open
    await win.click('#playerbar [data-a="pip"]');
    await win.waitForFunction(() => !document.pictureInPictureElement, null, { timeout: 10000 });
    await win.click('#playerbar [data-a="stop"]');

    console.log('Mediatheken & Videoportale');
    await nav('online');
    await win.waitForSelector('.portal-tile');
    const tiles = await win.$$eval('.portal-tile .portal-name', (els) => els.map((e) => e.textContent));
    const groups = await win.$$eval('.portal-group', (els) => els.map((e) => e.textContent));
    check(['YouTube', 'Twitch', 'ARD Mediathek', 'ZDF Mediathek', 'ORF ON', 'Play SRF', 'BBC iPlayer', 'RaiPlay', 'SVT Play',
      'NPO Start', 'france.tv'].every((t) => tiles.includes(t)) && tiles.length >= 40 && groups.length >= 6,
    `${tiles.length} Kacheln in ${groups.length} Gruppen, darunter Twitch, BBC iPlayer, RaiPlay, SVT Play`);
    await shot('12a-mediatheken');
    await win.click('.portal-tile:has-text("ZDF Mediathek")');
    await win.waitForSelector('.webview-host:not([hidden]) webview');
    check(await win.$eval('.browser-bar .address', (e) => e.value) === 'https://www.zdf.de/', 'Portal im eingebetteten Browser geöffnet');
    await win.fill('.browser-bar .address', `${base}/sendung.html`);
    await win.press('.browser-bar .address', 'Enter');
    await win.waitForFunction((u) => document.querySelector('.browser-bar .address').value === u, `${base}/sendung.html`, { timeout: 20000 });
    await win.waitForTimeout(1500);
    await shot('12b-browser');
    await win.click('.browser-bar [data-a="download"]');
    await win.click('.menu .mi:has-text("Video herunterladen")');
    await win.waitForFunction(() => document.querySelector('#toast').textContent.includes('Heruntergeladen:'), null, { timeout: 60000 });
    const dlFiles = fs.readdirSync(path.join(tmp, 'downloads'));
    check(dlFiles.some((f) => /^Testsendung( \(1\))?\.mp4$/.test(f)), `Download einer Mediatheksseite: ${dlFiles.join(', ')}`);
    await win.click('.browser-bar [data-a="play"]');
    await win.waitForFunction(() => {
      const v = document.querySelector('.np-video video');
      return /^Testsendung/.test(document.querySelector('.pb-title').textContent) && v.videoWidth > 0 && v.currentTime > 1;
    }, null, { timeout: 60000 });
    check(true, 'Video einer Mediatheksseite läuft in Mediaverse');
    await shot('12c-mediathek-video');
    await nav('online');
    await win.fill('.browser-bar .address', `${base}/podcast.html`);
    await win.press('.browser-bar .address', 'Enter');
    await win.waitForFunction((u) => document.querySelector('.browser-bar .address').value === u, `${base}/podcast.html`, { timeout: 20000 });
    await win.click('.browser-bar [data-a="play"]');
    await win.waitForFunction(() => {
      const [m, sec] = document.querySelector('.pb-time.left').textContent.split(':').map(Number);
      return /^Podcastfolge/.test(document.querySelector('.pb-title').textContent) && m * 60 + sec >= 2;
    }, null, { timeout: 60000 });
    check(true, 'Podcast (Audio) einer Mediatheksseite läuft über die Audio-Engine');
    await win.click('#playerbar [data-a="stop"]');

    console.log('Übergreifende Suche');
    await nav('online');
    await win.click('.browser-bar [data-a="home"]');
    await win.evaluate(() => document.querySelectorAll('.portal-sources input').forEach((i) => { i.checked = i.value === 'mediathek'; }));
    await win.fill('.portal-query', 'Alpen');
    await win.press('.portal-query', 'Enter');
    await win.waitForSelector('.result-row:has-text("Suchtreffer Alpen")', { timeout: 30000 });
    check((await win.textContent('.result-row .result-meta')).includes('ZDF · Testreihe'), 'Suche in den Mediatheken liefert Treffer');
    await shot('12d-suche');
    await win.dblclick('.result-row .result-title');
    await win.waitForFunction(() => {
      const v = document.querySelector('.np-video video');
      return document.querySelector('.pb-title').textContent === 'Suchtreffer Alpen' && v.videoWidth > 0 && v.currentTime > 1;
    }, null, { timeout: 60000 });
    check(true, 'Suchtreffer läuft direkt im Player');
    await win.click('#playerbar [data-a="stop"]');

    server.close();

    const dvdDir = path.join(media, '..', 'dvd', 'DVD');
    const hasDvd = fs.existsSync(path.join(dvdDir, 'VIDEO_TS'));
    if (hasDvd) {
      console.log('DVD (VIDEO_TS-Ordner)');
      await openUrl(dvdDir);
      await win.waitForFunction(() => {
        const v = document.querySelector('.np-video video');
        return v && v.videoWidth > 0 && v.currentTime > 1;
      }, null, { timeout: 60000 });
      check(Number(await win.$eval('#seek', (e) => e.max)) === 100, 'DVD wird abgespielt (Hauptfilm mit 100 s gewählt)');
      // Preferred audio language (German) is chosen although English is the first track
      await win.click('.np-toolbar [data-m="audio"]');
      const audioMenu = await win.$$eval('.menu .mi', (els) => els.map((e) => `${e.textContent}${e.classList.contains('checked') ? ' ✓' : ''}`));
      await win.keyboard.press('Escape');
      check(audioMenu.length === 2 && audioMenu.some((t) => /^Deutsch.*✓$/.test(t)) && audioMenu.some((t) => /^Englisch/.test(t)),
        `Tonspuren mit Sprachnamen, Deutsch bevorzugt (${audioMenu.join(' | ')})`);
      await win.click('.np-toolbar [data-m="titles"]');
      const titleMenu = await win.$$eval('.menu .mi', (els) => els.map((e) => e.textContent));
      await win.keyboard.press('Escape');
      check(titleMenu.length === 2 && /Hauptfilm/.test(titleMenu[0]) && /1:40/.test(titleMenu[0]),
        `Titelauswahl aus der DVD (${titleMenu.join(' | ')})`);
      await enterPip('DVD');
      await win.waitForSelector('.np-toolbar [data-m="chapters"]:not([hidden])');
      await win.click('.np-toolbar [data-m="chapters"]');
      await win.locator('.menu .mi').nth(1).click();
      await win.waitForFunction(() => {
        const t = Number(document.querySelector('#seek').value);
        const v = document.querySelector('.np-video video');
        return t >= 31.5 && t < 40 && v.currentTime > 1 && !v.paused;   // continues from chapter 2
      }, null, { timeout: 30000 });
      check(true, 'Kapitelsprung auf der DVD');
      check(await pipOn(), 'Bild-in-Bild bleibt beim Kapitelsprung offen');
      await leavePip();
      await win.keyboard.press('PageDown');
      await win.waitForFunction(() => {
        const t = Number(document.querySelector('#seek').value);
        return t >= 61 && t < 70 && document.querySelector('.np-toolbar [data-m="chapters"] span').textContent === 'Kapitel 3/3';
      }, null, { timeout: 30000 });
      check(true, 'Nächstes Kapitel mit Bild ↓ (Anzeige „Kapitel 3/3“)');
      await shot('08b-dvd');
      await win.waitForTimeout(6000);    // the position is saved every 5 s
      await win.click('#playerbar [data-a="stop"]');
    } else {
      console.log('DVD-Test übersprungen (dvdauthor nicht installiert)');
    }

    console.log('Audio-CD (simuliert, 30 Titel)');
    await nav('disc');
    await win.waitForSelector('#content > .page:not([hidden]) .cd-table .row');
    const overlap = await win.evaluate(() => {
      const bar = document.querySelector('#playerbar').getBoundingClientRect().top;
      const visible = [...document.querySelectorAll('#content > .page:not([hidden]) .cd-table .row')]
        .filter((r) => r.getBoundingClientRect().height > 0 && r.checkVisibility());
      const host = document.querySelector('.cd-table-host').getBoundingClientRect();
      const panel = document.querySelector('.disc-panel').getBoundingClientRect();
      return { bar, hostBottom: host.bottom, panelBottom: panel.bottom, rows: visible.length };
    });
    check(overlap.panelBottom <= overlap.bar + 1 && overlap.hostBottom <= overlap.bar + 1,
      `CD-Titelliste bleibt oberhalb der Player-Leiste (${JSON.stringify(overlap)})`);
    await shot('09-cd');
    await win.dblclick('.cd-table .row[data-i="2"] .c-number');
    await win.waitForFunction(() => document.querySelector('.pb-title').textContent === 'Titel 3', null, { timeout: 15000 });
    check(true, 'CD-Titel wird abgespielt');
    await win.click('#playerbar [data-a="stop"]');
    // rip tracks 1 and 2 only
    await win.evaluate(() => {
      document.querySelectorAll('.cd-table input[data-sel]').forEach((c) => {
        if (Number(c.dataset.sel) > 2 && c.checked) c.click();
      });
    });
    await win.fill('[data-r="folder"]', ripDir);
    await win.selectOption('[data-r="format"]', 'mp3');
    await win.click('[data-a="rip"]');
    await win.waitForFunction(() => /^Fertig/.test(document.querySelector('.rip-status').textContent), null, { timeout: 60000 });
    const ripped = fs.readdirSync(ripDir, { recursive: true }).filter((f) => String(f).endsWith('.mp3'));
    check(ripped.length >= 2, `CD gerippt (${ripped.length} Dateien)`);
    await shot('09b-cd-gerippt');

    if (hasDvd) {
      console.log('DVD auf der Disc-Seite');
      // Answer the folder dialog of "Ordner öffnen …" with the DVD folder
      await app.evaluate(({ dialog }, dir) => {
        dialog.showOpenDialog = async () => ({ canceled: false, filePaths: [dir] });
      }, dvdDir);
      await win.click('#playerbar [data-a="stop"]');
      await win.click('#content > .page:not([hidden]) [data-a="open-disc"]');
      await win.click('.menu .mi:has-text("DVD- oder Blu-ray-Ordner")');
      await win.waitForSelector('.title-list .title-row', { timeout: 15000 });
      const rows = await win.$$eval('.title-list .title-row', (els) => els.map((e) => e.textContent.replace(/\s+/g, ' ').trim()));
      check(rows.length === 1 && /Hauptfilm/.test(rows[0]) && /3 Kapitel/.test(rows[0]) && /Englisch, Deutsch/.test(rows[0]),
        `Titelliste der DVD (${rows.join(' | ')}; kurzer Titel ausgeblendet)`);
      const resume = await win.textContent('.disc-actions [data-a="resume"]');
      check(/Fortsetzen bei 1:0\d/.test(resume), `Fortsetzen angeboten (${resume.trim()})`);
      await shot('09c-dvd-titel');
      await win.click('.disc-actions [data-a="resume"]');
      await win.waitForFunction(() => {
        const t = Number(document.querySelector('#seek').value);
        const v = document.querySelector('.np-video video');
        return t >= 62 && v.currentTime > 1 && !v.paused;
      }, null, { timeout: 60000 });
      check(true, 'DVD wird an der gespeicherten Stelle fortgesetzt');
      await win.click('#playerbar [data-a="stop"]');
    }

    console.log('Weitere Seiten');
    await nav('radio');
    await win.waitForTimeout(4000);
    const collections = await win.$$eval('.radio-source .collections option', (els) => els.map((e) => e.textContent));
    check(collections.includes('Hochschulradios (Deutschland)') && collections.includes('Lokalradios NRW')
      && collections.includes('Irland') && collections.includes('Vereinigtes Königreich'), `Radio-Sammlungen: ${collections.join(', ')}`);
    await shot('10-radio');
    await nav('tv');
    await win.waitForTimeout(4000);
    await shot('11-tv');

    console.log('Video-Bereich und Konvertieren');
    await nav('recent-videos');
    await win.waitForSelector('#content > .page:not([hidden]) .grid.wide .card');
    check(true, 'Video → Zuletzt hinzugefügt');
    await nav('songs');
    await win.click('#content > .page:not([hidden]) .vtable .row[data-i="0"]', { button: 'right' });
    await win.click('.menu .mi:has-text("Konvertieren")');
    await win.waitForSelector('#content > .page:not([hidden]) .convert .file-list .list-item');
    const convDir = path.join(tmp, 'umgewandelt');
    await win.selectOption('[data-o="profile"]', 'flac');
    await win.fill('[data-o="folder"]', convDir);
    await shot('14-konvertieren');
    await win.click('.convert [data-a="start"]');
    await win.waitForSelector('.convert .job.done', { timeout: 60000 });
    const converted = fs.readdirSync(convDir).filter((f) => f.endsWith('.flac'));
    check(converted.length === 1, `Datei nach FLAC umgewandelt (${converted.join(', ')})`);

    console.log('Wiedergabeliste');
    await nav('songs');
    await win.click('#content > .page:not([hidden]) .vtable .row[data-i="0"]', { button: 'right' });
    await win.hover('.menu .mi.sub');
    await win.locator('.menu').nth(1).locator('.mi').first().click();
    await win.fill('.modal input', 'Lieblingslieder');
    await win.click('.modal .btn.primary');
    await win.waitForSelector('#nav [data-playlist]');
    await win.click('#nav [data-playlist]');
    await win.waitForFunction(() => document.querySelectorAll('#content > .page:not([hidden]) .vtable .row').length === 1);
    check(true, 'Wiedergabeliste angelegt und befüllt');
    await shot('12-wiedergabeliste');

    // Trigger a menu command as if from the application menu
    await app.evaluate(({ BrowserWindow }) => BrowserWindow.getAllWindows()[0].webContents.send('menu', 'settings'));
    await win.waitForSelector('.modal');
    await shot('13-einstellungen');
    await win.keyboard.press('Escape');

    const relevant = errors.filter((e) => !/Failed to load resource|ERR_|net::/.test(e));
    check(relevant.length === 0, `keine JavaScript-Fehler${relevant.length ? `: ${relevant.join(' | ')}` : ''}`);
  } catch (err) {
    const state = await win.evaluate(() => {
      const v = document.querySelector('.np-video video');
      return v ? { src: v.src, err: v.error && v.error.message, ready: v.readyState, net: v.networkState,
        t: v.currentTime, w: v.videoWidth, paused: v.paused, buf: v.buffered.length ? v.buffered.end(0) : 0, msg: document.querySelector('.video-msg .msg-text')?.textContent, toast: document.querySelector('#toast').textContent } : null;
    }).catch(() => null);
    console.error('Zustand bei Fehler:', JSON.stringify(state), errors);
    try {
      const logText = fs.readFileSync(path.join(home, 'mediaverse.log'), 'utf8').split('\n').slice(-25).join('\n');
      console.error('Fehlerprotokoll (Ende):\n' + logText.replace(/token=[^&\s]+/g, 'token=…'));
    } catch { /* no log */ }
    if (process.env.E2E_DEBUG) {
      const info = await win.evaluate(() => window.native.backendInfo());
      const t0 = Date.now();
      const r = await fetch(`http://127.0.0.1:${info.port}/api/state`, { headers: { 'X-Token': info.token } }).then((x) => x.status).catch((e) => e.message);
      console.error('Backend direkt:', r, `${Date.now() - t0} ms`);
      const entries = await win.evaluate(() => performance.getEntriesByType('resource').slice(-15).map((e) => `${e.name.replace(/token=[^&]+/, '')} ${Math.round(e.duration)}ms`));
      console.error(entries.join('\n'));
    }
    await shot('fehler');
    throw err;
  } finally {
    await app.close();
    fs.rmSync(tmp, { recursive: true, force: true });
  }
  console.log('E2E-Test erfolgreich.');
}

main().catch((err) => { console.error(err); process.exit(1); });
