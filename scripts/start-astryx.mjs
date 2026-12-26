// Start Astryx from the production build (one bundled file — loads far faster than the
// dev server, which compiles and serves hundreds of modules on demand). Rebuilds only when
// sources are newer than the last build. The Electron app starts and manages the backend.
import { existsSync, readdirSync, statSync } from 'node:fs'
import { join } from 'node:path'
import { fileURLToPath } from 'node:url'
import { spawn, spawnSync } from 'node:child_process'

const root = fileURLToPath(new URL('..', import.meta.url))
const env = { ...process.env }
delete env.ELECTRON_RUN_AS_NODE // set by editors; makes Electron run as plain Node and crash

function newestMtime(path) {
  const st = statSync(path)
  if (!st.isDirectory()) return st.mtimeMs
  let newest = 0
  for (const entry of readdirSync(path)) newest = Math.max(newest, newestMtime(join(path, entry)))
  return newest
}

const builtMarker = join(root, 'out', 'renderer', 'index.html')
const sources = [join(root, 'src'), join(root, 'package.json'), join(root, 'electron.vite.config.ts')]
const stale = !existsSync(builtMarker) ||
  Math.max(...sources.filter(existsSync).map(newestMtime)) > statSync(builtMarker).mtimeMs

if (stale) {
  console.log('[Astryx] Source changed — building the app (only needed after code changes)...')
  const build = spawnSync('npx', ['electron-vite', 'build'], { cwd: root, env, stdio: 'inherit', shell: true })
  if (build.status !== 0) {
    console.error('[Astryx] Build failed — falling back to the dev server.')
    spawn('npx', ['electron-vite', 'dev'], { cwd: root, env, stdio: 'inherit', shell: true })
    process.exitCode = build.status ?? 1
  }
}

if (!process.exitCode) {
  console.log('[Astryx] Launching...')
  // --skipBuild: `preview` would otherwise rebuild everything on every launch
  const app = spawn('npx', ['electron-vite', 'preview', '--skipBuild'], { cwd: root, env, stdio: 'inherit', shell: true })
  app.on('exit', (code) => process.exit(code ?? 0))
}
