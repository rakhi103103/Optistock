import { defineConfig } from 'vite';
import react from '@vitejs/plugin-react';

// Dev server address the backend must allow (CORS): http://localhost:5173
export default defineConfig({
  plugins: [react()],
  server: { port: 5173, strictPort: true },
});
