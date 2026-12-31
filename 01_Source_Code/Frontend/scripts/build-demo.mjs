// Cross-platform demo build script (Windows cmd/PowerShell, macOS, Linux).
// Runs Vite with VITE_DEMO=1 into dist-demo, then inlines into ../demo.html.
import { spawnSync } from 'node:child_process'
import { fileURLToPath } from 'node:url'
import path from 'node:path'

const frontendDir = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..')
const env = { ...process.env, VITE_DEMO: '1' }

const viteBin = path.join(frontendDir, 'node_modules', 'vite', 'bin', 'vite.js')
const r1 = spawnSync(process.execPath, [viteBin, 'build', '--outDir', 'dist-demo'], {
  cwd: frontendDir,
  env,
  stdio: 'inherit',
})
if (r1.status !== 0) process.exit(r1.status ?? 1)

const r2 = spawnSync(process.execPath, [path.join(frontendDir, 'scripts', 'single-file.mjs')], {
  cwd: frontendDir,
  env,
  stdio: 'inherit',
})
process.exit(r2.status ?? 0)
