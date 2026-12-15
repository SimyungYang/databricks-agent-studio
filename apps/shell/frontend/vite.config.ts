import { defineConfig } from 'vite'
import react from '@vitejs/plugin-react'

// Built assets are served by the FastAPI shell (dist_app/static). Dev: proxy /api to a local backend.
export default defineConfig({
  plugins: [react()],
  build: { outDir: 'dist', chunkSizeWarningLimit: 900 },
  server: { proxy: { '/api': 'http://localhost:8000' } },
  test: { environment: 'node' },
} as any)
