'use strict';

const { contextBridge, ipcRenderer } = require('electron');

// Minimal whitelist only: no Node APIs and no raw ipcRenderer exposure.
contextBridge.exposeInMainWorld('storyforgeDesktop', {
  getVersion: () => ipcRenderer.invoke('app:version'),
  openExternal: (url) => ipcRenderer.invoke('app:openExternal', url),
});
