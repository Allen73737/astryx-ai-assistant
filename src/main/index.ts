import { app, shell, BrowserWindow, ipcMain, Tray, Menu, Notification, screen, globalShortcut, nativeImage, session, desktopCapturer } from 'electron'
import { join } from 'path'
import { electronApp, optimizer, is } from '@electron-toolkit/utils'
import { spawn, ChildProcess } from 'child_process'
import { existsSync, unlinkSync, writeFileSync } from 'fs'

/** Active window references */
let mainWindow: BrowserWindow | null = null
let projectorWindow: BrowserWindow | null = null
let tray: Tray | null = null
let backendProcess: ChildProcess | null = null

/** Backend WebSocket connection state */
const BACKEND_URL = 'http://127.0.0.1:8002'
const BACKEND_WS = 'ws://127.0.0.1:8002/ws'

let leftHUD: BrowserWindow | null = null
let rightHUD: BrowserWindow | null = null
let centerHUD: BrowserWindow | null = null

/* ═══════════════════ BACKEND PROCESS MANAGEMENT ═══════════════════ */

let backendRetries = 0
const MAX_BACKEND_RETRIES = 5

async function checkBackendRunning(): Promise<boolean> {
  try {
    const res = await fetch(`${BACKEND_URL}/health`)
    return res.ok
  } catch {
    return false
  }
}

async function startBackend(): Promise<void> {
  if (backendProcess) return

  const isRunning = await checkBackendRunning()
  if (isRunning) {
    console.log('[Backend] Found existing backend instance. Skipping spawn.')
    console.log('[Backend] WARNING: If you updated backend code, you MUST kill the orphaned python process manually!')
    return
  }

  const backendDir = join(__dirname, '../../backend')
  const mainPy = join(backendDir, 'main.py')

  if (!existsSync(mainPy)) {
    console.error('[Backend] main.py not found at', mainPy)
    return
  }

  const venvPythonWin = join(backendDir, '.venv', 'Scripts', 'python.exe')
  const venvPythonUnix = join(backendDir, '.venv', 'bin', 'python')
  const pythonPath = existsSync(venvPythonWin)
    ? venvPythonWin
    : existsSync(venvPythonUnix)
      ? venvPythonUnix
      : 'python'

  console.log(`[Backend] Starting Python backend using: ${pythonPath}`)

  backendProcess = spawn(pythonPath, [mainPy], {
    cwd: backendDir,
    stdio: ['ignore', 'pipe', 'pipe'],
    windowsHide: true,
  })

  backendProcess.stdout?.on('data', (data: Buffer) => {
    const msg = data.toString().trim()
    if (msg) console.log('[Backend]', msg)
  })

  backendProcess.stderr?.on('data', (data: Buffer) => {
    const msg = data.toString().trim()
    if (msg) console.error('[Backend ERR]', msg)
  })

  backendProcess.on('exit', (code, signal) => {
    backendProcess = null
    if ((app as any).isQuitting) return

    backendRetries++
    if (backendRetries > MAX_BACKEND_RETRIES) {
      console.error(`[Backend] Process exited too many times. Giving up.`)
      return
    }

    console.warn(`[Backend] Process exited (code=${code}, signal=${signal}). Restarting in 3s (Attempt ${backendRetries}/${MAX_BACKEND_RETRIES})...`)
    // Auto-restart after 3 seconds
    setTimeout(() => {
      if (!(app as any).isQuitting) {
        startBackend()
      }
    }, 3000)
  })

  backendProcess.on('error', (err) => {
    console.error('[Backend] Failed to start:', err.message)
    backendProcess = null
  })
}

function stopBackend(): void {
  if (backendProcess) {
    console.log('[Backend] Stopping...')
    const pid = backendProcess.pid
    if (process.platform === 'win32' && pid) {
      // The venv python.exe is a launcher that spawns the real interpreter as a child;
      // killing only the launcher orphans the backend (it keeps port 8002 and stale code).
      spawn('taskkill', ['/pid', String(pid), '/T', '/F'], { windowsHide: true })
    } else {
      backendProcess.kill('SIGTERM')
    }
    backendProcess = null
  }
}

/* ═══════════════════ WINDOW CREATION ═══════════════════ */

function showAndFocusMainWindow(): void {
  if (!mainWindow || mainWindow.isDestroyed()) {
    mainWindow = createGhostWindow()
  } else {
    if (mainWindow.isMinimized()) {
      mainWindow.restore()
    }
    mainWindow.setAlwaysOnTop(true)
    mainWindow.show()
    mainWindow.focus()
    mainWindow.setAlwaysOnTop(false)
  }
}

let toldAboutTray = false

function hideToTray(): void {
  mainWindow?.hide()
  if (toldAboutTray) return
  toldAboutTray = true
  new Notification({
    title: 'Astryx is still listening',
    body: 'Say “Hey Astryx” or clap twice to bring it back. To close it fully, right-click its tray icon.',
    silent: true
  }).show()
}

function createGhostWindow(): BrowserWindow {
  const primaryDisplay = screen.getPrimaryDisplay()
  const { width, height } = primaryDisplay.workAreaSize

  const window = new BrowserWindow({
    x: 0,
    y: 0,
    width: width,
    height: height,
    fullscreen: true,
    // --hidden: started with Windows — run in the tray (mic, wake word, clap) without a window
    show: !process.argv.includes('--hidden'),
    frame: false,
    backgroundColor: '#00050d', // Solid deep JARVIS blue-black, no acrylic grey fog
    webPreferences: {
      preload: join(__dirname, '../preload/index.js'),
      sandbox: false,
      contextIsolation: true,
      nodeIntegration: false,
      // Keep mic processing (wake word, double clap) running while hidden or minimized
      backgroundThrottling: false
    },
    icon: join(__dirname, '../../resources/icon.png'),
    alwaysOnTop: true,
    skipTaskbar: false
  })

  // Start completely hidden. React will call showWindow() when Voice Engine wakes.

  // Source links in answers open in the user's own browser, never in an Astryx window
  window.webContents.setWindowOpenHandler(({ url }) => {
    if (/^https?:\/\//i.test(url)) shell.openExternal(url)
    return { action: 'deny' }
  })

  if (is.dev && process.env['ELECTRON_RENDERER_URL']) {
    window.loadURL(process.env['ELECTRON_RENDERER_URL'])
  } else {
    window.loadFile(join(__dirname, '../renderer/index.html'))
  }

  // Closing the window (✕, Alt+F4) only hides it, so Astryx can still be called. The tray menu quits.
  window.on('close', (event) => {
    if ((app as any).isQuitting) return
    event.preventDefault()
    hideToTray()
  })
  window.on('query-session-end', () => { (app as any).isQuitting = true })   // never hold up a Windows shutdown

  window.on('closed', () => {
    if (mainWindow === window) {
      mainWindow = null
    }
  })

  return window
}

function createProjectorWindow(displayId: number): BrowserWindow | null {
  const displays = screen.getAllDisplays()
  const targetDisplay = displays.find((d) => d.id === displayId)
  if (!targetDisplay) return null

  const window = new BrowserWindow({
    x: targetDisplay.bounds.x,
    y: targetDisplay.bounds.y,
    width: targetDisplay.bounds.width,
    height: targetDisplay.bounds.height,
    fullscreen: true,
    frame: false,
    backgroundColor: '#000a19',
    webPreferences: {
      preload: join(__dirname, '../preload/index.js'),
      sandbox: false,
      contextIsolation: true
    }
  })

  if (is.dev && process.env['ELECTRON_RENDERER_URL']) {
    window.loadURL(`${process.env['ELECTRON_RENDERER_URL']}#/projector`)
  } else {
    window.loadFile(join(__dirname, '../renderer/index.html'), { hash: '/projector' })
  }

  window.on('closed', () => {
    if (projectorWindow === window) {
      projectorWindow = null
    }
  })

  return window
}

function createTray(): void {
  const icon = nativeImage.createFromPath(join(__dirname, '../../resources/icon.png'))
  const trayIcon = icon.resize({ width: 16, height: 16 })
  tray = new Tray(trayIcon)

  const contextMenu = Menu.buildFromTemplate([
    {
      label: 'Always listen (starts with Windows)',
      type: 'checkbox',
      checked: existsSync(STARTUP_LNK),
      click: (item): void => {
        setAlwaysListen(item.checked)
      }
    },
    { type: 'separator' },
    {
      label: `Summon Astryx (${SUMMON_HOTKEY.replace('CommandOrControl', 'Ctrl')})`,
      click: (): void => summonAstryx()
    },
    {
      label: 'Show JARVIS-X',
      click: (): void => {
        showAndFocusMainWindow()
      }
    },
    {
      label: 'Toggle Projector',
      click: (): void => {
        if (projectorWindow) {
          projectorWindow.close()
          projectorWindow = null
        } else {
          const displays = screen.getAllDisplays()
          if (displays.length > 1) {
            projectorWindow = createProjectorWindow(displays[1].id)
          }
        }
      }
    },
    { type: 'separator' },
    {
      label: 'Quit',
      click: (): void => {
        (app as any).isQuitting = true
        stopBackend()
        app.quit()
      }
    }
  ])

  tray.setToolTip('JARVIS-X')
  tray.setContextMenu(contextMenu)
  tray.on('click', () => {
    showAndFocusMainWindow()
  })
}

function registerIpcHandlers(): void {
  /* System information */
  ipcMain.handle('system:getDisplays', () => {
    return screen.getAllDisplays().map((d) => ({
      id: d.id,
      label: d.label,
      bounds: d.bounds,
      isPrimary: d.id === screen.getPrimaryDisplay().id
    }))
  })

  ipcMain.handle('system:getInfo', () => {
    return {
      platform: process.platform,
      arch: process.arch,
      versions: {
        electron: process.versions.electron,
        chrome: process.versions.chrome,
        node: process.versions.node
      }
    }
  })

  /* Window controls */
  ipcMain.on('window:minimize', () => mainWindow?.minimize())
  ipcMain.on('window:maximize', () => {
    if (mainWindow?.isMaximized()) {
      mainWindow.unmaximize()
    } else {
      mainWindow?.maximize()
    }
  })
  ipcMain.on('window:close', hideToTray)
  ipcMain.on('window:show', () => {
    if (mainWindow?.isMinimized()) {
      mainWindow.restore()
    }
    mainWindow?.setAlwaysOnTop(true)
    mainWindow?.show()
    mainWindow?.focus()
    mainWindow?.setAlwaysOnTop(false)
  })
  ipcMain.on('window:setContentProtection', (_, protect: boolean) => {
    mainWindow?.setContentProtection(protect)
  })

  /* Projector control */
  ipcMain.handle('projector:open', (_, displayId: number) => {
    if (projectorWindow) {
      projectorWindow.close()
    }
    projectorWindow = createProjectorWindow(displayId)
    return projectorWindow !== null
  })

  ipcMain.on('projector:close', () => {
    projectorWindow?.close()
    projectorWindow = null
  })

  /* Screen capture for screen-aware help (hides Astryx first so it sees the user's work) */
  ipcMain.handle('screen:capture', () => captureScreenToFile())

  /* Backend config */
  ipcMain.handle('backend:getConfig', () => ({
    httpUrl: BACKEND_URL,
    wsUrl: BACKEND_WS
  }))
}

/* Dedicated "summon Astryx" key — override with ASTRYX_HOTKEY (Electron accelerator syntax) */
const SUMMON_HOTKEY = process.env['ASTRYX_HOTKEY'] || 'CommandOrControl+Alt+A'
/* Dictation into any app: press to start, press again to type what you said (Malayalam or English) */
const DICTATE_HOTKEY = process.env['ASTRYX_DICTATE_HOTKEY'] || 'CommandOrControl+Alt+D'
/* Screen-aware help: capture what's on screen and ask Astryx about it */
const SCREEN_HOTKEY = process.env['ASTRYX_SCREEN_HOTKEY'] || 'CommandOrControl+Alt+S'

/** This shortcut starts backend/ears.py with Windows; ears.py stops by itself when the shortcut is gone. */
const STARTUP_LNK = join(app.getPath('appData'), 'Microsoft', 'Windows', 'Start Menu', 'Programs', 'Startup', 'Jarvis_Background.lnk')

function startEars(): void {
  const python = join(__dirname, '../../backend/.venv/Scripts/pythonw.exe')
  if (!existsSync(python)) return
  // A second copy ends at once, so this is safe to call on every start
  spawn(python, [join(__dirname, '../../backend/ears.py'), '--no-app'], { detached: true, stdio: 'ignore', windowsHide: true })
    .on('error', (err) => console.error('[Ears] failed to start:', err.message))
    .unref()
}

function setAlwaysListen(on: boolean): void {
  if (on) {
    shell.writeShortcutLink(STARTUP_LNK, {
      target: join(process.env['SystemRoot'] || 'C:\\Windows', 'System32', 'wscript.exe'),
      args: `"${join(app.getAppPath(), 'Start_Jarvis_Background.vbs')}"`,
      cwd: app.getAppPath(),
      description: 'Astryx: always listening'
    })
    startEars()
  } else if (existsSync(STARTUP_LNK)) {
    unlinkSync(STARTUP_LNK)
  }
}

/**
 * Windows Start-menu shortcut that owns Ctrl+Alt+A at the shell level, so the key works even
 * when Astryx is closed: it launches Astryx, or (single-instance lock) summons the running one.
 */
function ensureLauncherShortcut(): void {
  if (process.platform !== 'win32' || process.env['ASTRYX_HOTKEY']) return
  const lnk = join(app.getPath('appData'), 'Microsoft', 'Windows', 'Start Menu', 'Programs', 'Astryx.lnk')
  if (existsSync(lnk)) return
  const appArg = app.isPackaged ? '--summon' : `"${app.getAppPath()}" --summon`
  const ps = [
    '$s = (New-Object -ComObject WScript.Shell).CreateShortcut($env:ASTRYX_LNK)',
    '$s.TargetPath = $env:ASTRYX_EXE',
    '$s.Arguments = $env:ASTRYX_ARGS',
    '$s.WorkingDirectory = $env:ASTRYX_CWD',
    "$s.Hotkey = 'CTRL+ALT+A'",
    "$s.Description = 'Summon Astryx'",
    '$s.Save()',
  ].join('; ')
  const child = spawn('powershell.exe', ['-NoProfile', '-NonInteractive', '-Command', ps], {
    windowsHide: true,
    env: { ...process.env, ASTRYX_LNK: lnk, ASTRYX_EXE: process.execPath, ASTRYX_ARGS: appArg, ASTRYX_CWD: app.getAppPath() },
  })
  child.on('exit', (code) => console.log(`[Shortcuts] Start-menu launcher (Ctrl+Alt+A) ${code === 0 ? 'installed' : 'failed'}: ${lnk}`))
}

/** Screenshot of the display under the cursor, taken with Astryx hidden. Returns a JPEG path. */
async function captureScreenToFile(): Promise<string> {
  const win = mainWindow && !mainWindow.isDestroyed() ? mainWindow : null
  const wasVisible = !!win && win.isVisible() && !win.isMinimized()
  if (wasVisible) {
    win!.hide()
    await new Promise((r) => setTimeout(r, 350))  // let the compositor repaint without us
  }
  try {
    const display = screen.getDisplayNearestPoint(screen.getCursorScreenPoint())
    const { width, height } = display.size
    const sf = display.scaleFactor
    const sources = await desktopCapturer.getSources({
      types: ['screen'],
      thumbnailSize: { width: Math.round(width * sf), height: Math.round(height * sf) },
    })
    const src = sources.find((s) => s.display_id === String(display.id)) || sources[0]
    if (!src) return ''
    let img = src.thumbnail
    if (img.getSize().width > 1920) img = img.resize({ width: 1920, quality: 'good' })  // keeps the upload small
    const file = join(app.getPath('temp'), `astryx-screen-${Date.now()}.jpg`)
    writeFileSync(file, img.toJPEG(85))
    return file
  } catch (err) {
    console.error('[Screen] capture failed:', err)
    return ''
  } finally {
    if (wasVisible) showAndFocusMainWindow()
  }
}

/** Ctrl+Alt+S — look at the screen, then bring Astryx up to talk about it. */
async function screenHelp(): Promise<void> {
  const path = await captureScreenToFile()
  const isNew = !mainWindow || mainWindow.isDestroyed()
  showAndFocusMainWindow()
  const send = (): void => mainWindow?.webContents.send('shortcut:screenHelp', path)
  if (isNew && mainWindow) mainWindow.webContents.once('did-finish-load', () => setTimeout(send, 500))
  else send()
}

/** Show the window and tell the renderer to start (or end) a conversation. */
function summonAstryx(): void {
  const isNew = !mainWindow || mainWindow.isDestroyed()
  showAndFocusMainWindow()
  if (isNew && mainWindow) {
    mainWindow.webContents.once('did-finish-load', () => {
      setTimeout(() => mainWindow?.webContents.send('shortcut:summon'), 500)
    })
  } else {
    mainWindow?.webContents.send('shortcut:summon')
  }
}

function registerGlobalShortcuts(): void {
  const register = (key: string, callback: () => void): void => {
    const success = globalShortcut.register(key, callback)
    if (success) {
      console.log(`[Shortcuts] Registered successfully: ${key}`)
    } else {
      console.error(`[Shortcuts] FAILED to register: ${key}. It might be in use by another application.`)
    }
  }

  /* Alt+J / Ctrl+J — focus JARVIS-X and trigger voice listening */
  const focusAndWake = () => {
    const isNew = !mainWindow || mainWindow.isDestroyed()
    showAndFocusMainWindow()
    if (isNew && mainWindow) {
      mainWindow.webContents.once('did-finish-load', () => {
        // slight delay to let React mount
        setTimeout(() => mainWindow?.webContents.send('shortcut:voiceToggle'), 500)
      })
    } else {
      mainWindow?.webContents.send('shortcut:voiceToggle')
    }
  }

  register(SUMMON_HOTKEY, summonAstryx)
  register(SCREEN_HOTKEY, () => { void screenHelp() })
  let lastDictate = 0
  register(DICTATE_HOTKEY, () => {
    // Holding the keys down repeats the shortcut; only a fresh press toggles
    const repeat = Date.now() - lastDictate < 400
    lastDictate = Date.now()
    if (!repeat) mainWindow?.webContents.send('shortcut:dictate')
  })
  register('Alt+J', focusAndWake)
  register('CommandOrControl+J', focusAndWake)

  /* Alt+P — toggle projector */
  register('Alt+P', () => {
    if (projectorWindow) {
      projectorWindow.close()
      projectorWindow = null
    } else {
      const displays = screen.getAllDisplays()
      if (displays.length > 1) {
        projectorWindow = createProjectorWindow(displays[1].id)
      }
    }
  })

  /* Alt+A — toggle AR mode (sends to renderer) */
  register('Alt+A', () => {
    mainWindow?.webContents.send('shortcut:toggleAR')
  })

  /* Ctrl+Space — trigger voice listening */
  register('CommandOrControl+Space', () => {
    mainWindow?.webContents.send('shortcut:voiceToggle')
  })

  /* Alt+S — wake the entire setup with the screen and voice (Show, Focus, and trigger Voice Listening) */
  register('Alt+S', () => {
    const isNew = !mainWindow || mainWindow.isDestroyed()
    showAndFocusMainWindow()
    if (isNew && mainWindow) {
      mainWindow.webContents.once('did-finish-load', () => {
        // slight delay to let React mount
        setTimeout(() => mainWindow?.webContents.send('shortcut:voiceToggle'), 500)
      })
    } else {
      mainWindow?.webContents.send('shortcut:voiceToggle')
    }
  })

  /* Alt+V — trigger/toggle voice listening specifically */
  register('Alt+V', () => {
    mainWindow?.webContents.send('shortcut:voiceToggle')
  })
}

/* ═══════════════════ APP LIFECYCLE ═══════════════════ */

/* One Astryx at a time: a second launch (the Ctrl+Alt+A Start-menu shortcut, or a double click)
   summons the running instance instead of starting a copy. */
const gotSingleInstanceLock = app.requestSingleInstanceLock()
if (!gotSingleInstanceLock) {
  app.quit()
} else {
  app.on('second-instance', (_event, argv) => {
    if (argv.includes('--screen-help')) void screenHelp()
    else summonAstryx()
  })
}

app.commandLine.appendSwitch('autoplay-policy', 'no-user-gesture-required')
;(app as any).isQuitting = false

// Opt-in DevTools protocol port for automated UI checks (e.g. ASTRYX_REMOTE_DEBUG_PORT=9333)
if (process.env['ASTRYX_REMOTE_DEBUG_PORT']) {
  app.commandLine.appendSwitch('remote-debugging-port', process.env['ASTRYX_REMOTE_DEBUG_PORT'])
}

app.whenReady().then(() => {
  if (!gotSingleInstanceLock) return
  electronApp.setAppUserModelId('com.jarvis-x')

  // Auto-grant microphone, camera, and media permissions for JARVIS voice & vision
  session.defaultSession.setPermissionRequestHandler((_webContents, permission, callback) => {
    const allowed = ['media', 'microphone', 'camera', 'notifications', 'mediaKeySystem']
    callback(allowed.includes(permission) || true)
  })
  session.defaultSession.setPermissionCheckHandler((_webContents, _permission) => {
    return true
  })

  app.on('browser-window-created', (_, window) => {
    optimizer.watchWindowShortcuts(window)
  })

  // Start the Python backend FIRST
  startBackend()

  registerIpcHandlers()
  mainWindow = createGhostWindow()
  createTray()
  if (existsSync(STARTUP_LNK)) startEars()
  registerGlobalShortcuts()
  ensureLauncherShortcut()
  // Launched by the Ctrl+Alt+A shortcut while closed → greet as soon as the UI is up
  if (process.argv.includes('--summon')) {
    mainWindow.webContents.once('did-finish-load', () => setTimeout(() => mainWindow?.webContents.send('shortcut:summon'), 800))
  }

  app.on('activate', () => {
    if (BrowserWindow.getAllWindows().length === 0) {
      mainWindow = createGhostWindow()
    }
  })
})

app.on('window-all-closed', () => {
  if (process.platform !== 'darwin') {
    /* Keep running in tray on Windows */
  }
})

app.on('will-quit', () => {
  globalShortcut.unregisterAll()
  stopBackend()
})

app.on('before-quit', () => {
  (app as any).isQuitting = true
  stopBackend()
})
