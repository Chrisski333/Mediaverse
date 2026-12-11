// Electron main process: starts the Python backend, opens the window and provides
// native functions (file dialogs, menu, media keys) to the user interface.
//
// Overview:
//   * Backend    – spawns `python -m mediaverse.server` (or the bundled PyInstaller
//                  executable) and waits for its "MEDIAVERSE_READY {port, token}" line.
//   * Window     – a single BrowserWindow showing renderer/index.html (sandboxed,
//                  context isolation; the renderer talks to the backend over HTTP).
//   * Webviews   – embedded video portals are locked down before they are attached.
//   * IPC        – small set of handlers exposed through preload.js (dialogs, shell …).
'use strict';

const { app, BrowserWindow, Menu, dialog, ipcMain, shell, globalShortcut, nativeTheme } = require('electron');
const { spawn } = require('child_process');
const crypto = require('crypto');
const fs = require('fs');
const path = require('path');
const readline = require('readline');

const ROOT = path.join(__dirname, '..');   // project root (app.asar root when packaged)
let backend = null;          // { port, token } once the backend is ready
let backendProc = null;      // child process of the backend
let mainWindow = null;
// Folder of the last file dialog. Since Electron 43 dialogs without defaultPath open in
// the Downloads folder instead of the last used folder, so the app remembers it itself.
let lastDialogDir = null;

// Files/URLs to open from the command line (without program and app path and switches)
function pathsFromArgv(argv, cwd = process.cwd()) {
  const appPath = path.resolve(app.getAppPath());
  return argv.slice(1).filter((a) => {
    if (!a || a.startsWith('-')) return false;
    if (/^[a-z][a-z0-9+.-]*:\/\//i.test(a)) return true;
    const full = path.resolve(cwd, a);
    return full !== appPath && full !== path.resolve(ROOT) && fs.existsSync(full);
  }).map((a) => (/^[a-z][a-z0-9+.-]*:\/\//i.test(a) ? a : path.resolve(cwd, a)));
}
// Paths passed at startup; the renderer fetches them once it is ready
let pendingPaths = pathsFromArgv(process.argv);

// Only one instance: a second start passes its files to the running instance
// ('second-instance' below) and exits. app.quit() does not stop the startup
// immediately, so the result is also checked in whenReady() – earlier versions
// still started a second backend there before quitting.
const hasSingleInstanceLock = app.requestSingleInstanceLock();
if (!hasSingleInstanceLock) {
  app.quit();
}

// ----------------------------------------------------------------- backend

// How to start the backend: explicit command (tests), bundled executable, or the
// Python module from the source checkout (development).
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

// Starts the backend and resolves with { port, token } when it reports readiness.
function startBackend() {
  return new Promise((resolve, reject) => {
    const token = crypto.randomBytes(24).toString('hex');
    const { cmd, args, cwd } = backendCommand();
    let settled = false;
    const env = {
      ...process.env, MEDIAVERSE_TOKEN: token, PYTHONUNBUFFERED: '1', PYTHONIOENCODING: 'utf-8',
      // Electron (Node 24) serves yt-dlp as JavaScript runtime for YouTube. ELECTRON_RUN_AS_NODE only
      // affects processes started by the backend – the backend itself is Python.
      MEDIAVERSE_NODE: process.execPath, ELECTRON_RUN_AS_NODE: '1',
    };
    if (process.platform === 'darwin') {
      // Apps started from the Finder do not know the Homebrew paths (ffmpeg …)
      const extra = ['/opt/homebrew/bin', '/usr/local/bin'].filter((d) => !(env.PATH || '').split(':').includes(d));
      env.PATH = [env.PATH || '/usr/bin:/bin:/usr/sbin:/sbin', ...extra].join(':');
    }
    try {
      // stdin stays open: the backend exits when it is closed (--watch-stdin), even if we crash
      backendProc = spawn(cmd, args, { cwd, env, stdio: ['pipe', 'pipe', 'pipe'], windowsHide: true });
    } catch (err) {
      reject(err);
      return;
    }
    const errors = [];   // last stderr chunks, shown if the backend fails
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
        mainWindow.webContents.send('backend:died', errors.join('').slice(-2000));   // UI shows an error
      }
    });
    setTimeout(() => {
      if (!settled) { settled = true; reject(new Error('Zeitüberschreitung beim Start des Backends.')); }
    }, 45000);
  });
}

// Asks the backend to exit (closing stdin) and kills it if it is still running after 1.5 s.
function stopBackend() {
  if (!backendProc) return;
  try { backendProc.stdin.end(); } catch (_) { /* already ended */ }
  const proc = backendProc;
  backendProc = null;
  setTimeout(() => { try { proc.kill(); } catch (_) { /* already gone */ } }, 1500);
}

// ----------------------------------------------------------------- window

// Sends a message to the renderer if the window still exists.
function send(channel, ...args) {
  if (mainWindow && !mainWindow.isDestroyed()) mainWindow.webContents.send(channel, ...args);
}

// Application menu (German labels). Menu items only send a command name to the
// renderer, which implements the actual behaviour (see app.js → menuCommand).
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
        { label: 'Audio', accelerator: 'CmdOrCtrl+2', click: cmd('page:songs') },
        { label: 'Video', accelerator: 'CmdOrCtrl+3', click: cmd('page:videos') },
        { label: 'Disc', accelerator: 'CmdOrCtrl+4', click: cmd('page:disc') },
        { label: 'Konvertieren', accelerator: 'CmdOrCtrl+5', click: cmd('page:convert') },
        { label: 'Radio', accelerator: 'CmdOrCtrl+6', click: cmd('page:radio') },
        { label: 'Fernsehen', accelerator: 'CmdOrCtrl+7', click: cmd('page:tv') },
        { label: 'Mediatheken & Portale', accelerator: 'CmdOrCtrl+8', click: cmd('page:online') },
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
      webviewTag: true,          // embedded video portals and broadcaster libraries
    },
  });
  mainWindow.once('ready-to-show', () => mainWindow.show());   // avoid a white flash
  // Links that would open a new window go to the system browser instead
  mainWindow.webContents.setWindowOpenHandler(({ url }) => {
    if (/^https?:\/\//.test(url)) shell.openExternal(url);
    return { action: 'deny' };
  });
  // The app itself never navigates away (e.g. when a file is dropped outside a drop zone)
  mainWindow.webContents.on('will-navigate', (e) => e.preventDefault());
  mainWindow.loadFile(path.join(ROOT, 'renderer', 'index.html'));
  mainWindow.on('closed', () => { mainWindow = null; });
}

// ----------------------------------------------------------------- embedded web pages (portals)

app.on('web-contents-created', (_e, contents) => {
  // Lock down every <webview> before it is attached: no Node access, no preload scripts,
  // only http(s) pages
  contents.on('will-attach-webview', (event, webPreferences, params) => {
    delete webPreferences.preload;
    webPreferences.nodeIntegration = false;
    webPreferences.contextIsolation = true;
    webPreferences.sandbox = true;
    if (!/^https?:\/\//.test(params.src || 'about:blank') && params.src !== 'about:blank') event.preventDefault();
  });
  if (contents.getType() === 'webview') {
    // Open links with target=_blank and pop-ups in the same view
    contents.setWindowOpenHandler(({ url }) => {
      if (/^https?:\/\//.test(url)) contents.loadURL(url);
      return { action: 'deny' };
    });
    contents.on('will-navigate', (ev, url) => { if (!/^https?:\/\//.test(url)) ev.preventDefault(); });
  }
});

// ----------------------------------------------------------------- IPC

// Remembers the folder of a path chosen in a dialog (see lastDialogDir).
function rememberDialogDir(p, isDirectory = false) {
  if (p) lastDialogDir = isDirectory ? p : path.dirname(p);
}

ipcMain.handle('backend:info', () => backend);
ipcMain.handle('app:pending-paths', () => { const p = pendingPaths; pendingPaths = []; return p; });
ipcMain.handle('app:info', () => ({ version: app.getVersion(), platform: process.platform,
  electron: process.versions.electron, chrome: process.versions.chrome }));

ipcMain.handle('dialog:open', async (_e, opts = {}) => {
  const props = [];
  if (opts.directory) props.push('openDirectory'); else props.push('openFile');
  if (opts.multiple) props.push('multiSelections');
  const result = await dialog.showOpenDialog(mainWindow, {
    title: opts.title, defaultPath: opts.defaultPath || lastDialogDir || undefined, properties: props,
    filters: opts.filters,
  });
  if (result.canceled) return [];
  rememberDialogDir(result.filePaths[0], !!opts.directory);
  return result.filePaths;
});

ipcMain.handle('dialog:save', async (_e, opts = {}) => {
  // A bare file name as defaultPath is placed into the last used folder
  let defaultPath = opts.defaultPath;
  if (lastDialogDir && (!defaultPath || !path.isAbsolute(defaultPath))) {
    defaultPath = defaultPath ? path.join(lastDialogDir, defaultPath) : lastDialogDir;
  }
  const result = await dialog.showSaveDialog(mainWindow, {
    title: opts.title, defaultPath, filters: opts.filters,
  });
  if (result.canceled) return null;
  rememberDialogDir(result.filePath);
  return result.filePath;
});

// Only existing paths and http(s) URLs are passed to the shell

ipcMain.handle('shell:show-item', (_e, p) => { if (p && fs.existsSync(p)) shell.showItemInFolder(p); });
ipcMain.handle('shell:open-external', (_e, url) => { if (/^https?:\/\//.test(url)) shell.openExternal(url); });
ipcMain.handle('window:set-fullscreen', (_e, on) => { if (mainWindow) mainWindow.setFullScreen(!!on); });
ipcMain.handle('window:is-fullscreen', () => !!(mainWindow && mainWindow.isFullScreen()));
ipcMain.handle('theme:set', (_e, mode) => { nativeTheme.themeSource = ['dark', 'light'].includes(mode) ? mode : 'system'; });

// ----------------------------------------------------------------- life cycle

// A second start of the app: open its files here and bring the window to the front
app.on('second-instance', (_e, argv, cwd) => {
  const paths = pathsFromArgv(argv, cwd);
  if (paths.length) send('open-paths', paths);
  if (mainWindow) { if (mainWindow.isMinimized()) mainWindow.restore(); mainWindow.focus(); }
});

app.on('open-file', (e, p) => {   // macOS: files dropped onto the Dock icon
  e.preventDefault();
  if (mainWindow) send('open-paths', [p]); else pendingPaths.push(p);
});

app.whenReady().then(async () => {
  if (!hasSingleInstanceLock) return;   // this is a second instance that is quitting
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
  // Hardware media keys (work even when the app is in the background)
  for (const [key, name] of [['MediaPlayPause', 'play-pause'], ['MediaNextTrack', 'next'],
    ['MediaPreviousTrack', 'previous'], ['MediaStop', 'stop']]) {
    try { globalShortcut.register(key, () => send('menu', name)); } catch (_) { /* not available */ }
  }
  app.on('activate', () => { if (BrowserWindow.getAllWindows().length === 0) createWindow(); });
});

app.on('before-quit', () => { app.isQuitting = true; });
app.on('will-quit', () => { globalShortcut.unregisterAll(); stopBackend(); });
app.on('window-all-closed', () => { app.quit(); });
