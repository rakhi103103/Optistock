// All settings live here and only here (brief section 11).
// Vite needs the VITE_ prefix; the rest of each name is as written in the brief.
const env = import.meta.env;

export const API_BASE_URL = env.VITE_API_BASE_URL || 'http://localhost:8000/api';
export const USE_MOCK = String(env.VITE_USE_MOCK ?? 'true').toLowerCase() === 'true';
export const MAX_UPLOAD_MB = Number(env.VITE_MAX_UPLOAD_MB) || 200;

export const PAGE_SIZE_DEFAULT = 25;
export const PAGE_SIZE_MAX = 100;
export const SEARCH_MAX_LENGTH = 100;
export const NOTE_MAX_LENGTH = 280;
export const SLOW_REQUEST_MS = 4000;
