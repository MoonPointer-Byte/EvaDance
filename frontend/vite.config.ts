import { defineConfig } from 'vite';
import react from '@vitejs/plugin-react';

export default defineConfig({
  plugins: [react()],
  server: {
    host: true,
    port: 5173,
    // 内网穿透（cloudflared / ngrok）会换 Host，需放行
    allowedHosts: true,
    proxy: {
      // The long-running EVA backend on 8000 predates the central catalog API.
      // Route *only* central-catalog reads to the guarded current-code process.
      // All other EVA APIs, login and existing modules remain on 8000.
      '/api/tools/xmp-creative/catalog': {
        target: 'http://127.0.0.1:8001',
        changeOrigin: true,
        timeout: 60_000,
        proxyTimeout: 60_000,
      },
      '/api': {
        target: 'http://127.0.0.1:8000',
        changeOrigin: true,
        timeout: 600_000,
        proxyTimeout: 600_000,
      },
    },
  },
});
