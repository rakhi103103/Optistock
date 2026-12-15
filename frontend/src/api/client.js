
// The one place where requests are made.

import {
  API_BASE_URL,
  USE_MOCK,
  MAX_UPLOAD_MB
} from '../config.js';

const TOKEN_STORAGE_KEY = 'optistock_access_token';

function readStoredToken() {
  try {
    return localStorage.getItem(TOKEN_STORAGE_KEY);
  } catch {
    return null;
  }
}

// Restore the token immediately when this module loads.
let accessToken = readStoredToken();

let unauthorizedHandler = null;

export function setAccessToken(token) {
  accessToken = token || null;

  try {
    if (accessToken) {
      localStorage.setItem(TOKEN_STORAGE_KEY, accessToken);
    } else {
      localStorage.removeItem(TOKEN_STORAGE_KEY);
    }
  } catch {
    // Keep the token in memory if browser storage is unavailable.
  }
}

export function setUnauthorizedHandler(fn) {
  unauthorizedHandler = fn;
}

const PUBLIC_PATHS = new Set([
  '/auth/login',
  '/auth/register',
  '/auth/accept-invite',
  '/health',
  '/markets',
]);

function isPublicPath(path) {
  return PUBLIC_PATHS.has(path) || /^\/auth\/invitation\/[^/]+$/.test(path);
}

export class ApiError extends Error {
  constructor({ status, error_code, message, errors }) {
    super(message || 'Request failed');

    this.name = 'ApiError';
    this.status = status;
    this.error_code = error_code;
    this.errors = Array.isArray(errors) ? errors : [];
  }
}

const CODE_BY_STATUS = {
  400: 'VALIDATION_ERROR',
  401: 'UNAUTHENTICATED',
  403: 'FORBIDDEN',
  404: 'NOT_FOUND',
  409: 'CONFLICT',
  413: 'FILE_TOO_LARGE',
  415: 'UNSUPPORTED_FILE_TYPE',
  422: 'VALIDATION_ERROR',
  429: 'RATE_LIMITED',
};

function toApiError(status, data) {
  const body = data && typeof data === 'object' ? data : {};

  let message = '';

  if (typeof body.message === 'string') {
    message = body.message;
  } else if (body.detail && typeof body.detail === 'object' && typeof body.detail.message === 'string') {
    message = body.detail.message;
  } else if (typeof body.detail === 'string') {
    message = body.detail;
  } else if (Array.isArray(body.detail)) {
    message = body.detail
      .map(item => item.msg || 'Invalid input')
      .join('. ');
  }

  return new ApiError({
    status,
    error_code: body.error_code || CODE_BY_STATUS[status] || 'SERVER_ERROR',
    message,
    errors: body.errors,
  });
}

function buildUrl(path, query) {
  const params = new URLSearchParams();

  if (query) {
    for (const [key, value] of Object.entries(query)) {
      if (value === undefined || value === null || value === '') continue;

      params.append(key, String(value));
    }
  }

  const queryString = params.toString();

  return `${API_BASE_URL}${path}${queryString ? `?${queryString}` : ''}`;
}

function parseJson(text) {
  if (!text) return null;

  try {
    return JSON.parse(text);
  } catch {
    return null;
  }
}

function authHeader(path) {
  return accessToken && !isPublicPath(path)
    ? { Authorization: `Bearer ${accessToken}` }
    : {};
}


async function fetchRequest({ method, path, query, body, timeoutMs = 30000 }) {
  const headers = {
    Accept: 'application/json',
    ...authHeader(path),
  };

  if (body !== undefined) {
    headers['Content-Type'] = 'application/json';
  }

  const controller = new AbortController();
  const timeoutId = timeoutMs > 0 ? setTimeout(() => controller.abort(), timeoutMs) : null;

  try {
    const response = await fetch(buildUrl(path, query), {
      method,
      headers,
      body: body !== undefined ? JSON.stringify(body) : undefined,
      signal: controller.signal,
    });

    const text = await response.text().catch(() => '');
    const data = parseJson(text);
    const contentType = response.headers.get('content-type') || '';

    // The OptiStock API always answers with JSON (or nothing for 204). A web
    // page or an empty 404/5xx means the request reached something that is not
    // the backend: a misconfigured address, or a proxy whose backend is down.
    if (
      contentType.includes('text/html') ||
      (data === null && text.trim() !== '' ) ||
      (data === null && (response.status === 404 || response.status >= 500))
    ) {
      return { status: 0, data: { message: connectionMessage(response.status) } };
    }

    return {
      status: response.status,
      data,
    };
  } catch (error) {
    console.error(
      `API request failed: ${method} ${path}`,
      error
    );

    return {
      status: 0,
      data: {
        message: error.name === 'AbortError'
          ? `The ${method} ${path} request exceeded its ${Math.round(timeoutMs / 1000)}-second time limit. The server may still be processing it; check the backend terminal before retrying.`
          : connectionMessage(),
      },
    };
  } finally {
    if (timeoutId) clearTimeout(timeoutId);
  }
}


function connectionMessage(status) {
  const reached = status ? ` (it answered with HTTP ${status}, not from OptiStock)` : '';
  const local = /^https?:\/\/(localhost|127\.0\.0\.1|\[::1\])(:|\/)/.test(API_BASE_URL);
  if (local) {
    return `Cannot reach the OptiStock backend at ${API_BASE_URL}${reached}. Make sure the backend is running (uvicorn api.main:app --reload --port 8000) and check its terminal for a startup error.`;
  }
  return `Cannot reach the OptiStock server at ${API_BASE_URL}${reached}. It may be starting up (free hosting sleeps when idle; try again in a minute), restarting, or not allowing this website. If it keeps failing, open ${API_BASE_URL}/health and check the server logs, and make sure OPTISTOCK_CORS_ORIGINS on the server includes ${typeof window !== 'undefined' ? window.location.origin : 'this website'}.`;
}


function xhrUpload({ method, path, formData, onUploadProgress }) {
  return new Promise((resolve) => {
    const xhr = new XMLHttpRequest();

    xhr.open(method, buildUrl(path));

    const auth = authHeader(path);

    if (auth.Authorization) {
      xhr.setRequestHeader('Authorization', auth.Authorization);
    }

    xhr.setRequestHeader('Accept', 'application/json');

    xhr.upload.onprogress = (event) => {
      if (event.lengthComputable && onUploadProgress) {
        onUploadProgress(
          Math.round((event.loaded / event.total) * 100)
        );
      }
    };

    xhr.onload = () => resolve({
      status: xhr.status,
      data: parseJson(xhr.responseText),
    });

    xhr.onerror = () => resolve({
      status: 0,
      data: { message: connectionMessage() }
    });

    xhr.timeout = 15 * 60 * 1000;
    xhr.ontimeout = () => resolve({
      status: 0,
      data: { message: 'The upload took too long and was stopped. Try fewer or smaller files.' }
    });

    xhr.send(formData);
  });
}

export async function request(method, path, options = {}) {
  const {
    query,
    body,
    formData,
    onUploadProgress,
    timeoutMs
  } = options;

  // When mock mode is off every request goes to the real backend.
  const useRealApi = !USE_MOCK;

  let result;

  if (!useRealApi) {
    const { mockRequest } = await import('../mocks/server.js');

    result = await mockRequest({
      method,
      path,
      query,
      body,
      formData,
      onUploadProgress,
      token: isPublicPath(path) ? null : accessToken,
    });

  } else if (formData) {
    result = await xhrUpload({
      method,
      path,
      formData,
      onUploadProgress,
    });

  } else {
    result = await fetchRequest({
      method,
      path,
      query,
      body,
      timeoutMs
    });
  }

  const { status, data } = result;

  if (status >= 200 && status < 300) {
    return data;
  }

  const error = toApiError(status, data);

  if (
    status === 401 &&
    !isPublicPath(path) &&
    unauthorizedHandler
  ) {
    unauthorizedHandler();
  }

  throw error;
}

export const SESSION_ENDED_MESSAGE =
  'Your session has ended. Please log in again.';

export const FORBIDDEN_MESSAGE =
  'You do not have permission to do this.';

export function errorMessage(error) {
  if (!(error instanceof ApiError)) {
    return 'Something went wrong. Please try again.';
  }

  switch (error.status) {
    case 400:
    case 422:
      return error.message ||
        'Some information needs fixing. Please check the highlighted fields.';

    case 401:
      return SESSION_ENDED_MESSAGE;

    case 403:
      return FORBIDDEN_MESSAGE;

    case 404:
      return error.message ||
        'We could not find what you were looking for.';

    case 409:
      return error.message ||
        'This item already exists. Please check its current status.';

    case 413:
      return `This file is larger than the ${MAX_UPLOAD_MB} MB limit. Please choose a smaller file.`;

    case 415:
      return error.message ||
        'Supported files: CSV, XLSX, XLS and TSV.';

    case 429:
      return 'Too many requests at once. Please wait a moment and try again.';

    case 0:
      return error.message || 'We could not reach the server. Please check your connection and try again.';

    default:
      return error.message ||
        'Something went wrong on our side. Please try again.';
  }
}

export function fieldErrors(error) {
  const output = {};

  if (error instanceof ApiError) {
    for (const item of error.errors) {
      if (item && item.field && !output[item.field]) {
        output[item.field] = item.message;
      }
    }
  }

  return output;
}

export const isRetryable = (error) =>
  error instanceof ApiError &&
  (error.status === 0 || error.status >= 500 || error.status === 429);
