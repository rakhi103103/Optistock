// All settings live here and only here (brief section 11).
// Vite needs the VITE_ prefix; the rest of each name is as written in the brief.
const env = import.meta.env;

// Where the backend API lives.
// - VITE_API_BASE_URL set → used as is (a deployed frontend must set it).
// - Unset in development → the backend on port 8000 of the same host the page
//   was opened from (localhost stays localhost, 127.0.0.1 stays 127.0.0.1),
//   so it works without any .env.local file or proxy.
function defaultApiBase() {
  if (typeof window !== 'undefined' && window.location && window.location.hostname) {
    const protocol = window.location.protocol === 'https:' ? 'https:' : 'http:';
    const host = window.location.hostname.includes(':') ? `[${window.location.hostname}]` : window.location.hostname;
    return `${protocol}//${host}:8000/api`;
  }
  return 'http://localhost:8000/api';
}

export const API_BASE_URL = (env.VITE_API_BASE_URL || defaultApiBase()).replace(/\/+$/, '');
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
