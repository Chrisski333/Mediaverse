// Secure bridge between the user interface and the main process (contextIsolation).
// The renderer only sees `window.native` with these few functions; it has no access
// to Node.js or Electron itself. Note: the preload runs sandboxed, so it may only use
// the Electron modules exposed to sandboxed preloads (no Node built-ins).
'use strict';

const { contextBridge, ipcRenderer, webUtils } = require('electron');

contextBridge.exposeInMainWorld('native', {
  backendInfo: () => ipcRenderer.invoke('backend:info'),
  appInfo: () => ipcRenderer.invoke('app:info'),
  pendingPaths: () => ipcRenderer.invoke('app:pending-paths'),
  openDialog: (opts) => ipcRenderer.invoke('dialog:open', opts),
  saveDialog: (opts) => ipcRenderer.invoke('dialog:save', opts),
  showItemInFolder: (p) => ipcRenderer.invoke('shell:show-item', p),
  openExternal: (url) => ipcRenderer.invoke('shell:open-external', url),
  setFullscreen: (on) => ipcRenderer.invoke('window:set-fullscreen', on),
  isFullscreen: () => ipcRenderer.invoke('window:is-fullscreen'),
  setTheme: (mode) => ipcRenderer.invoke('theme:set', mode),
  // Path of a file dropped onto the window (File.path no longer exists in Electron)
  pathForFile: (file) => {
    try { return webUtils.getPathForFile(file); } catch (_) { return ''; }
  },
  // Subscribes to messages from the main process; returns a function to unsubscribe.
  // Only the listed channels are allowed.
  on: (channel, callback) => {
    const allowed = ['menu', 'open-paths', 'backend:died', 'window:fullscreen'];
    if (!allowed.includes(channel)) return () => {};
    const handler = (_event, ...args) => callback(...args);
    ipcRenderer.on(channel, handler);
    return () => ipcRenderer.removeListener(channel, handler);
  },
});
