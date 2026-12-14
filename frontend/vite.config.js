import { defineConfig, loadEnv } from 'vite';
import react from '@vitejs/plugin-react';

// In development the browser calls /api on the Vite server itself and Vite
// forwards it to the backend, so CORS and localhost/127.0.0.1 mix-ups cannot
// block login. Change the target with OPTISTOCK_API_TARGET if the backend runs
// elsewhere (default http://127.0.0.1:8000).
export default defineConfig(({ mode }) => {
  const env = loadEnv(mode, process.cwd(), '');
  const target = env.OPTISTOCK_API_TARGET || 'http://127.0.0.1:8000';
  const proxy = { '/api': { target, changeOrigin: true } };
  return {
    plugins: [react()],
    server: { port: 5173, strictPort: false, proxy },
    preview: { port: 4173, proxy },
  };
});
