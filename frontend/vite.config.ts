import { defineConfig, loadEnv } from 'vite'
import react from '@vitejs/plugin-react'

// The dev server proxies /api to the backend, exactly as nginx does in Docker,
// so the browser only ever talks to one origin and there is no CORS to set up.
// Point it elsewhere with VITE_PROXY_TARGET (shell variable or frontend/.env).
export default defineConfig(({ mode }) => {
  const target = loadEnv(mode, '.', 'VITE_').VITE_PROXY_TARGET ?? 'http://127.0.0.1:8000'
  return {
    plugins: [react()],
    server: {
      proxy: {
        '/api': { target, changeOrigin: true },
        '/health': { target, changeOrigin: true },
      },
    },
  }
})
