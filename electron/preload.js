// Sichere Brücke zwischen Oberfläche und Hauptprozess (contextIsolation).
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
  pathForFile: (file) => {
    try { return webUtils.getPathForFile(file); } catch (_) { return ''; }
  },
  on: (channel, callback) => {
    const allowed = ['menu', 'open-paths', 'backend:died', 'window:fullscreen'];
    if (!allowed.includes(channel)) return () => {};
    const handler = (_event, ...args) => callback(...args);
    ipcRenderer.on(channel, handler);
    return () => ipcRenderer.removeListener(channel, handler);
  },
});
