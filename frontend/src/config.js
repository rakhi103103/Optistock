// All settings live here and only here (brief section 11).
// Vite needs the VITE_ prefix; the rest of each name is as written in the brief.
const env = import.meta.env;

// Unset in development → '/api' on the dev server, proxied to the backend by
// vite.config.js. A deployed frontend must set VITE_API_BASE_URL.
export const API_BASE_URL = (env.VITE_API_BASE_URL || (env.DEV ? '/api' : 'http://localhost:8000/api')).replace(/\/+$/, '');
// Mock mode is strictly opt-in. A deployment without VITE_USE_MOCK talks to
// the real backend; it never silently shows demo data.
export const USE_MOCK = String(env.VITE_USE_MOCK ?? 'false').toLowerCase() === 'true';
export const MAX_UPLOAD_MB = Number(env.VITE_MAX_UPLOAD_MB) || 200;

export const PAGE_SIZE_DEFAULT = 25;
export const PAGE_SIZE_MAX = 100;
export const SEARCH_MAX_LENGTH = 100;
export const NOTE_MAX_LENGTH = 280;
export const SLOW_REQUEST_MS = 4000;

// Requests that may train the forecasting model the first time a dataset is used.
export const MODEL_REQUEST_TIMEOUT_MS = Number(env.VITE_MODEL_TIMEOUT_MS) || 300000;
