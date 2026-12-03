// Electron-Hauptprozess: startet das Python-Backend, öffnet das Fenster und stellt
// native Funktionen (Dateidialoge, Menü, Medientasten) für die Oberfläche bereit.
'use strict';

const { app, BrowserWindow, Menu, dialog, ipcMain, shell, globalShortcut, nativeTheme } = require('electron');
const { spawn } = require('child_process');
const crypto = require('crypto');
const fs = require('fs');
const path = require('path');
const readline = require('readline');

const ROOT = path.join(__dirname, '..');
let backend = null;          // { port, token }
let backendProc = null;
let mainWindow = null;
// Zu öffnende Dateien/URLs aus der Befehlszeile (ohne Programm- und App-Pfad sowie Schalter)
function pathsFromArgv(argv, cwd = process.cwd()) {
  const appPath = path.resolve(app.getAppPath());
  return argv.slice(1).filter((a) => {
    if (!a || a.startsWith('-')) return false;
    if (/^[a-z][a-z0-9+.-]*:\/\//i.test(a)) return true;
    const full = path.resolve(cwd, a);
    return full !== appPath && full !== path.resolve(ROOT) && fs.existsSync(full);
  }).map((a) => (/^[a-z][a-z0-9+.-]*:\/\//i.test(a) ? a : path.resolve(cwd, a)));
}
let pendingPaths = pathsFromArgv(process.argv);

if (!app.requestSingleInstanceLock()) {
  app.quit();
}

// ----------------------------------------------------------------- Backend

function backendCommand() {
  if (process.env.MEDIAVERSE_BACKEND) {
    return { cmd: process.env.MEDIAVERSE_BACKEND, args: ['--watch-stdin'], cwd: ROOT };
  }
  if (app.isPackaged) {
    const exe = process.platform === 'win32' ? 'mediaverse-backend.exe' : 'mediaverse-backend';
    const dir = path.join(process.resourcesPath, 'backend');
    return { cmd: path.join(dir, exe), args: ['--watch-stdin'], cwd: dir };
  }
  const python = process.env.MEDIAVERSE_PYTHON || (process.platform === 'win32' ? 'python' : 'python3');
  return { cmd: python, args: ['-m', 'mediaverse.server', '--watch-stdin'], cwd: ROOT };
}

function startBackend() {
  return new Promise((resolve, reject) => {
    const token = crypto.randomBytes(24).toString('hex');
    const { cmd, args, cwd } = backendCommand();
    let settled = false;
    const env = {
      ...process.env, MEDIAVERSE_TOKEN: token, PYTHONUNBUFFERED: '1', PYTHONIOENCODING: 'utf-8',
      // Electron (Node 22) dient yt-dlp als JavaScript-Laufzeit für YouTube. ELECTRON_RUN_AS_NODE wirkt
      // nur auf Prozesse, die das Backend startet – das Backend selbst ist Python.
      MEDIAVERSE_NODE: process.execPath, ELECTRON_RUN_AS_NODE: '1',
    };
    if (process.platform === 'darwin') {
      // Aus dem Finder gestartete Apps kennen die Homebrew-Pfade nicht (ffmpeg, welle-cli …)
      const extra = ['/opt/homebrew/bin', '/usr/local/bin'].filter((d) => !(env.PATH || '').split(':').includes(d));
      env.PATH = [env.PATH || '/usr/bin:/bin:/usr/sbin:/sbin', ...extra].join(':');
    }
    try {
      backendProc = spawn(cmd, args, { cwd, env, stdio: ['pipe', 'pipe', 'pipe'], windowsHide: true });
    } catch (err) {
      reject(err);
      return;
    }
    const errors = [];
    backendProc.stderr.on('data', (d) => {
      const text = d.toString();
      errors.push(text);
      if (errors.length > 50) errors.shift();
      if (process.env.MEDIAVERSE_DEBUG) process.stderr.write(text);
    });
    readline.createInterface({ input: backendProc.stdout }).on('line', (line) => {
      if (!settled && line.startsWith('MEDIAVERSE_READY ')) {
        settled = true;
        const info = JSON.parse(line.slice('MEDIAVERSE_READY '.length));
        resolve({ port: info.port, token: info.token || token });
      } else if (process.env.MEDIAVERSE_DEBUG) {
        console.log('[backend]', line);
      }
    });
    backendProc.on('error', (err) => { if (!settled) { settled = true; reject(err); } });
    backendProc.on('exit', (code) => {
      if (!settled) {
        settled = true;
        reject(new Error(`Backend beendet (Code ${code}).\n${errors.join('').slice(-2000)}`));
      } else if (!app.isQuitting && mainWindow) {
        mainWindow.webContents.send('backend:died', errors.join('').slice(-2000));
      }
    });
    setTimeout(() => {
      if (!settled) { settled = true; reject(new Error('Zeitüberschreitung beim Start des Backends.')); }
    }, 45000);
  });
}

function stopBackend() {
  if (!backendProc) return;
  try { backendProc.stdin.end(); } catch (_) { /* bereits beendet */ }
  const proc = backendProc;
  backendProc = null;
  setTimeout(() => { try { proc.kill(); } catch (_) { /* egal */ } }, 1500);
}

// ----------------------------------------------------------------- Fenster

function send(channel, ...args) {
  if (mainWindow && !mainWindow.isDestroyed()) mainWindow.webContents.send(channel, ...args);
}

function buildMenu() {
  const cmd = (name) => () => send('menu', name);
  const isMac = process.platform === 'darwin';
  const template = [
    ...(isMac ? [{ role: 'appMenu' }] : []),
    {
      label: 'Datei',
      submenu: [
        { label: 'Dateien öffnen …', accelerator: 'CmdOrCtrl+O', click: cmd('open-files') },
        { label: 'Ordner abspielen …', click: cmd('open-folder') },
        { label: 'Adresse (URL) öffnen …', accelerator: 'CmdOrCtrl+U', click: cmd('open-url') },
        { label: 'DVD/Blu-ray-Ordner oder ISO öffnen …', click: cmd('open-disc') },
        { type: 'separator' },
        { label: 'Ordner zur Mediathek hinzufügen …', click: cmd('add-folder') },
        { label: 'Mediathek aktualisieren', accelerator: 'F5', click: cmd('rescan') },
        { label: 'Neue Wiedergabeliste …', accelerator: 'CmdOrCtrl+N', click: cmd('new-playlist') },
        { type: 'separator' },
        { label: 'Einstellungen …', accelerator: 'CmdOrCtrl+,', click: cmd('settings') },
        ...(isMac ? [] : [{ type: 'separator' }, { label: 'Beenden', role: 'quit' }]),
      ],
    },
    { label: 'Bearbeiten', submenu: [{ role: 'undo', label: 'Rückgängig' }, { role: 'redo', label: 'Wiederholen' },
      { type: 'separator' }, { role: 'cut', label: 'Ausschneiden' }, { role: 'copy', label: 'Kopieren' },
      { role: 'paste', label: 'Einfügen' }, { role: 'selectAll', label: 'Alles auswählen' }] },
    {
      label: 'Wiedergabe',
      submenu: [
        { label: 'Wiedergabe/Pause', click: cmd('play-pause') },
        { label: 'Stopp', accelerator: 'CmdOrCtrl+.', click: cmd('stop') },
        { label: 'Nächster Titel', accelerator: 'CmdOrCtrl+Right', click: cmd('next') },
        { label: 'Vorheriger Titel', accelerator: 'CmdOrCtrl+Left', click: cmd('previous') },
        { type: 'separator' },
        { label: 'Lauter', accelerator: 'CmdOrCtrl+Up', click: cmd('volume-up') },
        { label: 'Leiser', accelerator: 'CmdOrCtrl+Down', click: cmd('volume-down') },
        { type: 'separator' },
        { label: 'Zufallswiedergabe', accelerator: 'CmdOrCtrl+S', click: cmd('shuffle') },
        { label: 'Wiederholen umschalten', accelerator: 'CmdOrCtrl+R', click: cmd('repeat') },
      ],
    },
    {
      label: 'Ansicht',
      submenu: [
        { label: 'Aktuelle Wiedergabe', accelerator: 'CmdOrCtrl+1', click: cmd('page:now') },
        { label: 'Mediathek', accelerator: 'CmdOrCtrl+2', click: cmd('page:songs') },
        { label: 'Disc', accelerator: 'CmdOrCtrl+3', click: cmd('page:disc') },
        { label: 'Radio', accelerator: 'CmdOrCtrl+4', click: cmd('page:radio') },
        { label: 'Fernsehen', accelerator: 'CmdOrCtrl+5', click: cmd('page:tv') },
        { label: 'Mediatheken & Portale', accelerator: 'CmdOrCtrl+6', click: cmd('page:online') },
        { label: 'DAB+ & DVB-T2', accelerator: 'CmdOrCtrl+7', click: cmd('page:antenna') },
        { type: 'separator' },
        { label: 'Vollbild', accelerator: 'F11', click: cmd('fullscreen') },
        { label: 'Suchen', accelerator: 'CmdOrCtrl+F', click: cmd('search') },
        { type: 'separator' },
        { role: 'zoomIn', label: 'Vergrößern' }, { role: 'zoomOut', label: 'Verkleinern' },
        { role: 'resetZoom', label: 'Originalgröße' },
        { role: 'toggleDevTools', label: 'Entwicklerwerkzeuge' },
      ],
    },
    { label: 'Hilfe', submenu: [
      { label: 'Fehlerprotokoll anzeigen', click: cmd('show-log') },
      { type: 'separator' },
      { label: 'Über Mediaverse', click: cmd('about') },
    ] },
  ];
  Menu.setApplicationMenu(Menu.buildFromTemplate(template));
}

function createWindow() {
  mainWindow = new BrowserWindow({
    width: 1280,
    height: 820,
    minWidth: 900,
    minHeight: 600,
    title: 'Mediaverse',
    icon: path.join(ROOT, 'assets', 'icon.png'),
    backgroundColor: nativeTheme.shouldUseDarkColors ? '#1c1c1e' : '#ffffff',
    show: false,
    webPreferences: {
      preload: path.join(__dirname, 'preload.js'),
      contextIsolation: true,
      nodeIntegration: false,
      sandbox: true,
      autoplayPolicy: 'no-user-gesture-required',
      webviewTag: true,          // eingebettete Videoportale und Mediatheken
    },
  });
  mainWindow.once('ready-to-show', () => mainWindow.show());
  mainWindow.webContents.setWindowOpenHandler(({ url }) => {
    if (/^https?:\/\//.test(url)) shell.openExternal(url);
    return { action: 'deny' };
  });
  mainWindow.webContents.on('will-navigate', (e) => e.preventDefault());
  mainWindow.loadFile(path.join(ROOT, 'renderer', 'index.html'));
  mainWindow.on('closed', () => { mainWindow = null; });
}

// ----------------------------------------------------------------- Eingebettete Webseiten (Mediatheken)

app.on('web-contents-created', (_e, contents) => {
  // Absichern, bevor ein <webview> angehängt wird: keine Node-Rechte, keine eigenen Preload-Skripte
  contents.on('will-attach-webview', (event, webPreferences, params) => {
    delete webPreferences.preload;
    webPreferences.nodeIntegration = false;
    webPreferences.contextIsolation = true;
    webPreferences.sandbox = true;
    if (!/^https?:\/\//.test(params.src || 'about:blank') && params.src !== 'about:blank') event.preventDefault();
  });
  if (contents.getType() === 'webview') {
    // Links mit target=_blank bzw. Pop-ups in derselben Ansicht öffnen
    contents.setWindowOpenHandler(({ url }) => {
      if (/^https?:\/\//.test(url)) contents.loadURL(url);
      return { action: 'deny' };
    });
    contents.on('will-navigate', (ev, url) => { if (!/^https?:\/\//.test(url)) ev.preventDefault(); });
  }
});

// ----------------------------------------------------------------- IPC

ipcMain.handle('backend:info', () => backend);
ipcMain.handle('app:pending-paths', () => { const p = pendingPaths; pendingPaths = []; return p; });
ipcMain.handle('app:info', () => ({ version: app.getVersion(), platform: process.platform,
  electron: process.versions.electron, chrome: process.versions.chrome }));

ipcMain.handle('dialog:open', async (_e, opts = {}) => {
  const props = [];
  if (opts.directory) props.push('openDirectory'); else props.push('openFile');
  if (opts.multiple) props.push('multiSelections');
  const result = await dialog.showOpenDialog(mainWindow, {
    title: opts.title, defaultPath: opts.defaultPath, properties: props, filters: opts.filters,
  });
  return result.canceled ? [] : result.filePaths;
});

ipcMain.handle('dialog:save', async (_e, opts = {}) => {
  const result = await dialog.showSaveDialog(mainWindow, {
    title: opts.title, defaultPath: opts.defaultPath, filters: opts.filters,
  });
  return result.canceled ? null : result.filePath;
});

ipcMain.handle('shell:show-item', (_e, p) => { if (p && fs.existsSync(p)) shell.showItemInFolder(p); });
ipcMain.handle('shell:open-external', (_e, url) => { if (/^https?:\/\//.test(url)) shell.openExternal(url); });
ipcMain.handle('window:set-fullscreen', (_e, on) => { if (mainWindow) mainWindow.setFullScreen(!!on); });
ipcMain.handle('window:is-fullscreen', () => !!(mainWindow && mainWindow.isFullScreen()));
ipcMain.handle('theme:set', (_e, mode) => { nativeTheme.themeSource = ['dark', 'light'].includes(mode) ? mode : 'system'; });

// ----------------------------------------------------------------- Lebenszyklus

app.on('second-instance', (_e, argv, cwd) => {
  const paths = pathsFromArgv(argv, cwd);
  if (paths.length) send('open-paths', paths);
  if (mainWindow) { if (mainWindow.isMinimized()) mainWindow.restore(); mainWindow.focus(); }
});

app.on('open-file', (e, p) => {   // macOS: Dateien auf das Dock-Symbol ziehen
  e.preventDefault();
  if (mainWindow) send('open-paths', [p]); else pendingPaths.push(p);
});

app.whenReady().then(async () => {
  if (process.platform === 'darwin' && !app.isPackaged) app.dock.setIcon(path.join(ROOT, 'assets', 'icon.png'));
  buildMenu();
  try {
    backend = await startBackend();
  } catch (err) {
    dialog.showErrorBox('Mediaverse', 'Das Backend konnte nicht gestartet werden.\n\n'
      + 'Für die Entwicklungsversion werden Python 3.10+ und die Pakete aus requirements.txt benötigt '
      + '(pip install -r requirements.txt).\n\n' + err.message);
    app.quit();
    return;
  }
  createWindow();
  mainWindow.on('enter-full-screen', () => send('window:fullscreen', true));
  mainWindow.on('leave-full-screen', () => send('window:fullscreen', false));
  for (const [key, name] of [['MediaPlayPause', 'play-pause'], ['MediaNextTrack', 'next'],
    ['MediaPreviousTrack', 'previous'], ['MediaStop', 'stop']]) {
    try { globalShortcut.register(key, () => send('menu', name)); } catch (_) { /* nicht verfügbar */ }
  }
  app.on('activate', () => { if (BrowserWindow.getAllWindows().length === 0) createWindow(); });
});

app.on('before-quit', () => { app.isQuitting = true; });
app.on('will-quit', () => { globalShortcut.unregisterAll(); stopBackend(); });
app.on('window-all-closed', () => { app.quit(); });
