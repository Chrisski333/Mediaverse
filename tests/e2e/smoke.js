// End-to-End-Test der Electron-App mit Playwright.
//   node tests/e2e/smoke.js            (benötigt ffmpeg, libmpv, Python-Abhängigkeiten)
// Optional: SCREENSHOT_DIR=/pfad für Bildschirmfotos aller Seiten.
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
  // MKV mit MPEG-4 + AC3 + Untertitel → muss umgewandelt werden
  const srt = path.join(dir, 'sub.srt');
  fs.writeFileSync(srt, '1\n00:00:00,500 --> 00:00:20,000\nUntertitel-Test\n');
  ffmpeg(['-f', 'lavfi', '-i', 'testsrc2=s=1280x720:d=20:r=25', '-f', 'lavfi', '-i', 'sine=frequency=500:duration=20',
    '-i', srt, '-map', '0', '-map', '1', '-map', '2', '-c:v', 'mpeg4', '-q:v', '4', '-c:a', 'ac3', '-c:s', 'srt',
    path.join(videos, 'Umwandlung.mkv')]);
  // MP4 mit H.264 + AAC → direkte Wiedergabe in Chromium
  ffmpeg(['-f', 'lavfi', '-i', 'mandelbrot=s=1280x720:r=25', '-f', 'lavfi', '-i', 'sine=frequency=700:duration=20',
    '-t', '20', '-c:v', 'libx264', '-preset', 'ultrafast', '-pix_fmt', 'yuv420p', '-c:a', 'aac', '-shortest',
    path.join(videos, 'Direkt.mp4')]);
  // HLS-Live-Stream (wie bei TV-Sendern) und MP3-Stream (wie beim Radio)
  const hls = path.join(dir, '..', 'streams');
  fs.mkdirSync(hls);
  ffmpeg(['-f', 'lavfi', '-i', 'testsrc=s=640x360:d=30:r=25', '-f', 'lavfi', '-i', 'sine=frequency=440:duration=30',
    '-c:v', 'libx264', '-preset', 'ultrafast', '-pix_fmt', 'yuv420p', '-g', '50', '-c:a', 'aac', '-shortest',
    '-f', 'hls', '-hls_time', '2', '-hls_playlist_type', 'vod', path.join(hls, 'live.m3u8')]);
  ffmpeg(['-f', 'lavfi', '-i', 'sine=frequency=600:duration=60', '-ac', '2', '-b:a', '128k', path.join(hls, 'radio.mp3')]);
  // Video-DVD (VIDEO_TS) mit 3 Kapiteln, falls dvdauthor installiert ist
  try {
    const dvd = path.join(dir, '..', 'dvd');
    fs.mkdirSync(dvd);
    ffmpeg(['-f', 'lavfi', '-i', 'testsrc2=s=720x576:d=30:r=25', '-f', 'lavfi', '-i', 'sine=frequency=330:duration=30',
      '-target', 'pal-dvd', '-aspect', '16:9', path.join(dvd, 'film.mpg')]);
    fs.writeFileSync(path.join(dvd, 'dvd.xml'), `<dvdauthor dest="${path.join(dvd, 'DVD')}"><vmgm/><titleset><titles>
      <video format="pal" aspect="16:9"/><pgc><vob file="${path.join(dvd, 'film.mpg')}" chapters="0,0:10,0:20"/></pgc>
      </titles></titleset></dvdauthor>`);
    execFileSync('dvdauthor', ['-x', path.join(dvd, 'dvd.xml')], { stdio: 'ignore', env: { ...process.env, VIDEO_FORMAT: 'PAL' } });
  } catch (_) { /* dvdauthor fehlt → DVD-Test wird übersprungen */ }
  return dir;
}

function serve(dir) {
  const http = require('http');
  const types = { '.m3u8': 'application/vnd.apple.mpegurl', '.ts': 'video/mp2t', '.mp3': 'audio/mpeg' };
  const server = http.createServer((req, res) => {
    const file = path.join(dir, path.basename(decodeURIComponent(req.url.split('?')[0])));
    if (!fs.existsSync(file)) { res.writeHead(404); res.end(); return; }
    res.writeHead(200, { 'Content-Type': types[path.extname(file)] || 'application/octet-stream', 'Access-Control-Allow-Origin': '*' });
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
  }));

  const app = await electron.launch({
    // E2E_EXECUTABLE: fertig gebaute App testen (z. B. dist/linux-unpacked/mediaverse-player)
    executablePath: process.env.E2E_EXECUTABLE || require(path.join(ROOT, 'node_modules', 'electron')),
    args: process.env.E2E_EXECUTABLE ? ['--no-sandbox'] : [ROOT, '--no-sandbox'],
    cwd: ROOT,
    env: { ...process.env, MEDIAVERSE_HOME: home, MEDIAVERSE_MPV_OPTS: process.env.MEDIAVERSE_MPV_OPTS || 'ao=null' },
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
    await win.click('.np-toolbar [data-m="subs"]');
    await win.click('.menu .mi:nth-child(2)');
    await win.waitForTimeout(3500);
    const subPos = await win.evaluate(() => Number(document.querySelector('#seek').value));
    check(subPos > 1, `Untertitel eingeschaltet, Position erhalten (${subPos.toFixed(1)} s)`);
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

    console.log('Streams (lokaler Testserver)');
    const server = await serve(path.join(media, '..', 'streams'));
    const base = `http://127.0.0.1:${server.address().port}`;
    const openUrl = (url) => app.evaluate(({ BrowserWindow }, u) => BrowserWindow.getAllWindows()[0].webContents.send('open-paths', [u]), url);
    await openUrl(`${base}/live.m3u8`);
    await win.waitForFunction(() => {
      const v = document.querySelector('.np-video video');
      return v && v.src.startsWith('blob:') && v.videoWidth > 0 && v.currentTime > 1;
    }, null, { timeout: 30000 });
    check(true, 'HLS-Stream läuft über hls.js');
    await openUrl(`${base}/radio.mp3`);
    await win.waitForFunction(() => document.querySelector('.pb-title').textContent.includes('radio.mp3')
      && Number(document.querySelector('#seek').value) > 1.5, null, { timeout: 30000 });
    check(true, 'Audio-Stream (Radio) läuft über das Backend');
    await win.click('#playerbar [data-a="stop"]');
    server.close();

    const dvdDir = path.join(media, '..', 'dvd', 'DVD');
    if (fs.existsSync(path.join(dvdDir, 'VIDEO_TS'))) {
      console.log('DVD (VIDEO_TS-Ordner)');
      await openUrl(dvdDir);
      await win.waitForFunction(() => {
        const v = document.querySelector('.np-video video');
        return v && v.videoWidth > 0 && v.currentTime > 1;
      }, null, { timeout: 60000 });
      check(true, 'DVD wird abgespielt');
      await win.waitForSelector('.np-toolbar [data-m="chapters"]:not([hidden])');
      await win.click('.np-toolbar [data-m="chapters"]');
      await win.locator('.menu .mi').nth(1).click();
      await win.waitForFunction(() => {
        const t = Number(document.querySelector('#seek').value);
        const v = document.querySelector('.np-video video');
        return t >= 11.5 && t < 18 && v.currentTime > 1 && !v.paused;   // läuft ab Kapitel 2 weiter
      }, null, { timeout: 30000 });
      check(true, 'Kapitelsprung auf der DVD');
      await shot('08b-dvd');
      await win.click('#playerbar [data-a="stop"]');
    } else {
      console.log('DVD-Test übersprungen (dvdauthor nicht installiert)');
    }

    console.log('Weitere Seiten');
    await nav('disc');
    await win.waitForSelector('#content > .page:not([hidden]) .empty');
    await shot('09-disc');
    await nav('radio');
    await win.waitForTimeout(4000);
    await shot('10-radio');
    await nav('tv');
    await win.waitForTimeout(4000);
    await shot('11-tv');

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

    // Menübefehl wie aus dem Anwendungsmenü auslösen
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
        t: v.currentTime, w: v.videoWidth, msg: document.querySelector('.video-msg .msg-text')?.textContent, toast: document.querySelector('#toast').textContent } : null;
    }).catch(() => null);
    console.error('Zustand bei Fehler:', JSON.stringify(state), errors);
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
