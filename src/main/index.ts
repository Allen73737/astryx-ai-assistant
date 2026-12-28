import { app, shell, BrowserWindow, ipcMain, globalShortcut, Tray, Menu, clipboard, nativeImage } from 'electron'
import { join } from 'path'
import { homedir } from 'os'
import { existsSync } from 'fs'
import { electronApp, optimizer, is } from '@electron-toolkit/utils'
import icon from '../../resources/icon.png?asset'
import { spawn, ChildProcess, exec } from 'child_process'
import http from 'http'

let backendProcess: ChildProcess | null = null
let mainWindow: BrowserWindow | null = null
let tray: Tray | null = null
let isQuitting = false

const BACKEND_PORT = 8002

function getProjectRoot(): string {
  return app.isPackaged ? process.resourcesPath : join(__dirname, '../../')
}

function isBackendAlive(): Promise<boolean> {
  return new Promise((resolve) => {
    const req = http.get(`http://127.0.0.1:${BACKEND_PORT}/health`, { timeout: 900 }, (res) => {
      res.resume()
      resolve(res.statusCode === 200)
    })
    req.on('error', () => resolve(false))
    req.on('timeout', () => {
      req.destroy()
      resolve(false)
    })
  })
}

function killProcessTree(proc: ChildProcess | null): void {
  if (!proc || !proc.pid) return
  if (process.platform === 'win32') {
    exec(`taskkill /PID ${proc.pid} /T /F`, () => {})
  } else {
    try {
      proc.kill('SIGTERM')
    } catch {
      // ignore
    }
  }
}

async function startBackendIfNeeded(): Promise<void> {
  const alive = await isBackendAlive()
  if (alive) {
    console.log('[Astryx Main] Backend already running on port 8002.')
    return
  }

  const projectRoot = getProjectRoot()
  const backendDir = join(projectRoot, 'backend')
  const venvPython = join(backendDir, '.venv', 'Scripts', 'python.exe')
  const pythonExe = existsSync(venvPython) ? venvPython : 'python'
  const mainPy = join(backendDir, 'main.py')

  console.log('[Astryx Main] Launching Astryx Omega Neural Core:', pythonExe)
  backendProcess = spawn(pythonExe, [mainPy], {
    cwd: backendDir,
    shell: false,
    windowsHide: true
  })

  backendProcess.on('error', (err) => console.error('[Astryx Backend Spawn ERR]:', err))
  backendProcess.stdout?.on('data', (d) => console.log(`[Core]: ${d.toString().trimEnd()}`))
  backendProcess.stderr?.on('data', (d) => console.error(`[Core ERR]: ${d.toString().trimEnd()}`))
}

function showAndFocus(): void {
  if (!mainWindow) {
    createWindow()
    return
  }
  if (mainWindow.isMinimized()) mainWindow.restore()
  mainWindow.show()
  mainWindow.focus()
}

function createWindow(): void {
  mainWindow = new BrowserWindow({
    width: 1320,
    height: 840,
    minWidth: 920,
    minHeight: 620,
    show: false,
    backgroundColor: '#050810',
    autoHideMenuBar: true,
    transparent: false,
    frame: false,
    title: 'ASTRYX OMEGA',
    icon,
    webPreferences: {
      preload: join(__dirname, '../preload/index.js'),
      sandbox: false
    }
  })

  mainWindow.on('ready-to-show', () => {
    mainWindow?.show()
  })

  mainWindow.on('close', (event) => {
    if (!isQuitting && tray) {
      event.preventDefault()
      mainWindow?.hide()
    }
  })

  mainWindow.webContents.setWindowOpenHandler((details) => {
    if (/^https?:\/\//i.test(details.url)) {
      shell.openExternal(details.url)
    }
    return { action: 'deny' }
  })

  if (is.dev && process.env['ELECTRON_RENDERER_URL']) {
    mainWindow.loadURL(process.env['ELECTRON_RENDERER_URL'])
  } else {
    mainWindow.loadFile(join(__dirname, '../renderer/index.html'))
  }
}

function createTray(): void {
  try {
    const img = nativeImage.createFromPath(icon)
    tray = new Tray(img.isEmpty() ? nativeImage.createEmpty() : img)
    tray.setToolTip('ASTRYX OMEGA — Sovereign AI')
    const menu = Menu.buildFromTemplate([
      { label: 'Summon Astryx (Ctrl+Space)', click: () => showAndFocus() },
      {
        label: 'Voice Capture (Ctrl+Shift+Space)',
        click: () => {
          showAndFocus()
          mainWindow?.webContents.send('hotkey-action', 'voice')
        }
      },
      {
        label: 'Inspect Screen (Ctrl+Shift+S)',
        click: () => {
          showAndFocus()
          mainWindow?.webContents.send('hotkey-action', 'screen')
        }
      },
      { type: 'separator' },
      {
        label: 'Toggle Always on Top',
        click: () => {
          if (mainWindow) mainWindow.setAlwaysOnTop(!mainWindow.isAlwaysOnTop())
        }
      },
      { label: 'Open Screenshots', click: () => shell.openPath(join(homedir(), 'Pictures', 'Astryx_Screenshots')) },
      { label: 'Open Knowledge Base', click: () => shell.openPath(join(getProjectRoot(), 'backend', 'knowledge_base')) },
      {
        label: 'Restart Neural Core',
        click: async () => {
          killProcessTree(backendProcess)
          backendProcess = null
          setTimeout(() => {
            startBackendIfNeeded()
          }, 900)
        }
      },
      { type: 'separator' },
      {
        label: 'Quit Astryx Omega',
        click: () => {
          isQuitting = true
          app.quit()
        }
      }
    ])
    tray.setContextMenu(menu)
    tray.on('double-click', () => showAndFocus())
  } catch (e) {
    console.warn('Tray init skipped:', e)
  }
}

function registerHotkeys(): void {
  globalShortcut.register('CommandOrControl+Space', () => {
    if (!mainWindow) {
      createWindow()
      return
    }
    if (mainWindow.isVisible() && mainWindow.isFocused()) {
      mainWindow.hide()
    } else {
      showAndFocus()
    }
  })

  globalShortcut.register('CommandOrControl+Shift+Space', () => {
    showAndFocus()
    mainWindow?.webContents.send('hotkey-action', 'voice')
  })

  globalShortcut.register('CommandOrControl+Shift+S', () => {
    showAndFocus()
    mainWindow?.webContents.send('hotkey-action', 'screen')
  })
}

app.whenReady().then(async () => {
  electronApp.setAppUserModelId('com.astryx.omega')

  app.on('browser-window-created', (_, window) => {
    optimizer.watchWindowShortcuts(window)
  })

  // IPC Bridges
  ipcMain.on('window-minimize', () => mainWindow?.minimize())
  ipcMain.on('window-maximize', () => {
    if (mainWindow?.isMaximized()) mainWindow.unmaximize()
    else mainWindow?.maximize()
  })
  ipcMain.on('window-close', () => {
    if (tray) mainWindow?.hide()
    else {
      isQuitting = true
      mainWindow?.close()
    }
  })
  ipcMain.on('app-quit', () => {
    isQuitting = true
    app.quit()
  })
  ipcMain.handle('window-toggle-pin', () => {
    if (!mainWindow) return false
    const next = !mainWindow.isAlwaysOnTop()
    mainWindow.setAlwaysOnTop(next)
    return next
  })
  ipcMain.handle('window-is-pinned', () => mainWindow?.isAlwaysOnTop() ?? false)
  ipcMain.on('open-external', (_, url: string) => {
    if (/^https?:\/\//i.test(url)) shell.openExternal(url)
  })
  ipcMain.on('open-screenshots', () => {
    shell.openPath(join(homedir(), 'Pictures', 'Astryx_Screenshots'))
  })
  ipcMain.on('open-knowledge-base', () => {
    shell.openPath(join(getProjectRoot(), 'backend', 'knowledge_base'))
  })
  ipcMain.on('copy-text', (_, text: string) => {
    clipboard.writeText(text)
  })
  ipcMain.on('restart-backend', () => {
    killProcessTree(backendProcess)
    backendProcess = null
    setTimeout(() => {
      startBackendIfNeeded()
    }, 900)
  })

  await startBackendIfNeeded()
  createWindow()
  createTray()
  registerHotkeys()

  app.on('activate', () => {
    if (BrowserWindow.getAllWindows().length === 0) createWindow()
    else showAndFocus()
  })
})

process.on('uncaughtException', (error) => {
  console.error('UNCAUGHT EXCEPTION:', error)
})

app.on('will-quit', () => {
  globalShortcut.unregisterAll()
})

app.on('before-quit', () => {
  isQuitting = true
  console.log('[Astryx Main] Shutting down neural core...')
  killProcessTree(backendProcess)
  backendProcess = null
})
