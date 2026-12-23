import { defineConfig, loadEnv } from 'vite';
import react from '@vitejs/plugin-react';

export default defineConfig(({ mode }) => ({
  plugins: [react()],
  server: {
    host: '127.0.0.1',
    port: 15173,
    strictPort: true,
    proxy: {
      '/api': {
        target: loadEnv(mode, '.', 'VITE_PROXY_TARGET').VITE_PROXY_TARGET || 'http://127.0.0.1:18082',
        changeOrigin: true,
      },
    },
  },
}));
