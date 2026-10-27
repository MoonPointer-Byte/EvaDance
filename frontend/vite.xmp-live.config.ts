import { defineConfig } from 'vite';
import react from '@vitejs/plugin-react';

// Independent MacBook-only live XMP test: actual shared catalog READS,
// without changing existing EVA (5173/8000) or Mac mini deployments.
export default defineConfig({
  plugins: [react()],
  server: {
    host: '127.0.0.1',
    port: 5178,
    strictPort: true,
    proxy: {
      '/api': {
        target: 'http://127.0.0.1:8001',
        changeOrigin: true,
        timeout: 120000,
        proxyTimeout: 120000,
      },
    },
  },
});
