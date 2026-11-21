import { defineConfig } from 'vite';
import react from '@vitejs/plugin-react';

export default defineConfig({
  plugins: [react()],
  base: '/portal/',
  build: {
    outDir: '../lan_agent/portal_dist',
    emptyOutDir: true,
  },
  server: {
    strictPort: true,
    proxy: {
      '/api/admin': {
        target: 'http://127.0.0.1:8080',
        changeOrigin: true,
        configure(proxy) {
          proxy.on('proxyReq', (request, incoming) => {
            if (['http://127.0.0.1:5173', 'http://localhost:5173'].includes(incoming.headers.origin ?? '')) {
              request.setHeader('origin', 'http://127.0.0.1:8080');
            }
          });
        },
      },
    },
  },
});
