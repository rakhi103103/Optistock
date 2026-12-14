import { defineConfig } from 'vite';
import react from '@vitejs/plugin-react';

// The frontend calls the backend directly (see src/config.js), so this file
// needs no proxy. The backend allows any localhost / 127.0.0.1 port in
// development; in production set OPTISTOCK_CORS_ORIGINS to the frontend URL.
export default defineConfig({
  plugins: [react()],
  server: { port: 5173, strictPort: false },
  preview: { port: 4173 },
});
