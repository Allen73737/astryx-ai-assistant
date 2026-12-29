import { ElectronAPI } from '@electron-toolkit/preload'

export interface AstryxDesktopAPI {
  minimize: () => void
  maximize: () => void
  close: () => void
  quit: () => void
  toggleAlwaysOnTop: () => Promise<boolean>
  isAlwaysOnTop: () => Promise<boolean>
  openExternal: (url: string) => void
  openScreenshots: () => void
  openKnowledgeBase: () => void
  restartBackend: () => void
  copyText: (text: string) => void
  onHotkeyAction: (callback: (action: string) => void) => () => void
}

declare global {
  interface Window {
    electron: ElectronAPI
    api: AstryxDesktopAPI
  }
}
