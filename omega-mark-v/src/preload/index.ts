import { contextBridge, ipcRenderer } from 'electron'
import { electronAPI } from '@electron-toolkit/preload'

const api = {
  minimize: () => ipcRenderer.send('window-minimize'),
  maximize: () => ipcRenderer.send('window-maximize'),
  close: () => ipcRenderer.send('window-close'),
  quit: () => ipcRenderer.send('app-quit'),
  toggleAlwaysOnTop: () => ipcRenderer.invoke('window-toggle-pin'),
  isAlwaysOnTop: () => ipcRenderer.invoke('window-is-pinned'),
  openExternal: (url: string) => ipcRenderer.send('open-external', url),
  openScreenshots: () => ipcRenderer.send('open-screenshots'),
  openKnowledgeBase: () => ipcRenderer.send('open-knowledge-base'),
  restartBackend: () => ipcRenderer.send('restart-backend'),
  copyText: (text: string) => ipcRenderer.send('copy-text', text),
  onHotkeyAction: (callback: (action: string) => void) => {
    const handler = (_: Electron.IpcRendererEvent, action: string): void => callback(action)
    ipcRenderer.on('hotkey-action', handler)
    return () => ipcRenderer.removeListener('hotkey-action', handler)
  }
}

if (process.contextIsolated) {
  try {
    contextBridge.exposeInMainWorld('electron', electronAPI)
    contextBridge.exposeInMainWorld('api', api)
  } catch (error) {
    console.error(error)
  }
} else {
  // @ts-ignore (define in dts)
  window.electron = electronAPI
  // @ts-ignore (define in dts)
  window.api = api
}
