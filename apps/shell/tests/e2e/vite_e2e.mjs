// vite dev for e2e (track L): same frontend source, own ports — /api goes to the e2e local backend, not :8000.
//   node vite_e2e.mjs <frontendDir> <uiPort> <apiPort>
import { createRequire } from 'node:module'
import path from 'node:path'
import { pathToFileURL } from 'node:url'

const [front, uiPort = '5710', apiPort = '8710'] = process.argv.slice(2)
const req = createRequire(path.join(front, 'package.json'))
const viteMod = await import(pathToFileURL(path.join(front, 'node_modules/vite/dist/node/index.js')).href)
const vite = viteMod.createServer ? viteMod : viteMod.default
const reactMod = await import(pathToFileURL(req.resolve('@vitejs/plugin-react')).href)
const react = reactMod.default?.default ?? reactMod.default

const server = await vite.createServer({
  configFile: false,
  root: front,
  plugins: [react()],
  logLevel: 'warn',
  server: { host: '127.0.0.1', port: Number(uiPort), strictPort: true,
            proxy: { '/api': { target: `http://127.0.0.1:${apiPort}`, changeOrigin: false } } },
})
await server.listen()
console.log(`[e2e-vite] http://127.0.0.1:${uiPort} → api :${apiPort}`)
