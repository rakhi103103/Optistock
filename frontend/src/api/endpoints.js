
import { request } from './client.js';
import { MODEL_REQUEST_TIMEOUT_MS } from '../config.js';

const MODEL = { timeoutMs: MODEL_REQUEST_TIMEOUT_MS };

const id = (v) => encodeURIComponent(String(v));

// Authentication
export const register = (body) => request('POST', '/auth/register', { body });
export const login = (body) => request('POST', '/auth/login', { body });
export const logout = () => request('POST', '/auth/logout');
export const getMe = () => request('GET', '/auth/me');
export const getHealth = () => request('GET', '/health');
export const getInvitation = (token) => request('GET', `/auth/invitation/${encodeURIComponent(String(token))}`);
export const acceptInvite = (body) => request('POST', '/auth/accept-invite', { body });

// Markets, filters, calendar
export const getMarkets = () => request('GET', '/markets');
export const getFilters = () => request('GET', '/business/filters');
export const getBusinessFilters = getFilters;
export const getCalendar = (query) => request('GET', '/calendar', { query });

// Upload
export function uploadFile({ file, country_code, city }, onUploadProgress) {
  const formData = new FormData();
  formData.append('file', file);
  formData.append('country_code', country_code);
  formData.append('city', city || '');
  return request('POST', '/upload', { formData, onUploadProgress });
}

export function uploadFolder({ files, country_code, city }) {
  const formData = new FormData();
  files.forEach((file) => formData.append('files', file));
  formData.append('country_code', country_code);
  formData.append('city', city || '');
  return request('POST', '/upload/folder', { formData });
}

// Run the backend discovery route after all files in the dataset are uploaded.
// Backend route: POST /upload/dataset/{dataset_id}/discover
export const discoverDataset = (datasetId) =>
  request('POST', `/upload/dataset/${id(datasetId)}/discover`, { timeoutMs: 180000 });

export const reviewDataset = (datasetId) =>
  request('GET', `/upload/dataset/${id(datasetId)}`, { timeoutMs: 120000 });



// Backend route: /map
export const mapDatasetFiles = (datasetId) =>
  request('POST', `/upload/dataset/${id(datasetId)}/map`, { timeoutMs: 120000 });

export const processDataset = (datasetId, mode = 'replace') =>
  request('POST', `/upload/dataset/${id(datasetId)}/process`, { timeoutMs: 600000, query: { mode } });

export const confirmMapping = (body) => request('POST', '/upload/mapping', { body });
export const confirmDatasetMapping = (datasetId, body) =>
  request(
    'POST',
    `/upload/dataset/${id(datasetId)}/confirm`,
    {
      body,
      timeoutMs: 180000,
    }
  );
export const combineUploads = (upload_ids) => request('POST', '/upload/combine', { body: { upload_ids } });

// Data
// The dashboard chart shows the selected store/product, or the whole business
// when no selection exists. Both use the same trained forecast run.
export async function getDashboardSummary(query = {}) {
  const dashboard = await request('GET', '/business/dashboard');
  let forecast = null;
  let forecastError = null;
  if (dashboard?.sales_available) {
    const fromToday = dashboard?.freshness?.forecast_from_today_recommended === true || dashboard?.freshness?.is_stale === true;
    const ask = (start) => request('GET', '/business/forecast', { ...MODEL, query: {
      horizon: 14,
      start,
      ...(query.store_nbr !== '' && query.store_nbr != null ? { store_nbr: query.store_nbr } : {}),
      ...(query.family ? { family: query.family } : {}),
    }});
    try {
      forecast = await ask(fromToday ? 'today' : 'last_record');
    } catch (error) {
      forecastError = error;
      if (fromToday) {
        // Too old to reach today: fall back to the period after the last record.
        try { forecast = await ask('last_record'); forecastError = null; } catch (again) { forecastError = again; }
      }
    }
  }
  const points = [
    ...(forecast?.history || []).slice(-60).map((p) => ({ date: p.date, actual_sales: p.actual_sales, forecast_sales: null })),
    ...(forecast?.gap_points || []).map((p) => ({ date: p.date, actual_sales: null, forecast_sales: p.forecast_sales, lower_bound: p.lower_bound, upper_bound: p.upper_bound })),
    ...(forecast?.points || []).map((p) => ({ date: p.date, actual_sales: null, forecast_sales: p.forecast_sales, lower_bound: p.lower_bound, upper_bound: p.upper_bound })),
  ];
  return {
    source: dashboard?.source || 'business_upload',
    kpis: {
      total_forecast_next_14d: forecast ? forecast.total_forecast : null,
      wape_latest: forecast?.metrics?.wape ?? null,
      baseline_wape_latest: forecast?.metrics?.baseline_wape ?? null,
      total_sales: dashboard?.total_sales ?? null,
    },
    sales_measure: forecast?.sales_measure || dashboard?.sales_measure || 'units',
    forecast_series: points,
    forecast_start: forecast?.forecast_start || null,
    forecast_from_today: forecast?.start === 'today',
    forecast_error: forecastError,
    business_summary: dashboard,
  };
}
export const getForecast = (query = {}) => request('GET', '/business/forecast', { ...MODEL, query: {
  horizon: query.horizon_days || query.horizon || 14,
  start: query.start || 'last_record',
  ...(query.store_nbr !== '' && query.store_nbr != null ? { store_nbr: query.store_nbr } : {}),
  ...(query.family ? { family: query.family } : {}),
}});
export const getInventoryRisk = (query) => request('GET', '/inventory/risk', { ...MODEL, query });
export const getReorderRecommendations = (query) => request('GET', '/reorder/recommendations', { ...MODEL, query });
export const decideReorder = (recommendation_id, body) => request('POST', `/reorder/${id(recommendation_id)}/decision`, { body });
export const getPricingRecommendations = (query) => request('GET', '/pricing/recommendations', { query });
export const decidePricing = (recommendation_id, body) => request('POST', `/pricing/${id(recommendation_id)}/decision`, { body });
export const getDeadStock = (query) => request('GET', '/dead-stock', { ...MODEL, query });
export const runWhatIf = (body) => request('POST', '/what-if', { ...MODEL, body });
export const getSuppliers = (query) => request('GET', '/suppliers', { query });
export const getPerformance = (query) => request('GET', '/business/performance', { ...MODEL, query });
export const getAlerts = (query) => request('GET', '/alerts', { ...MODEL, query });
export const markAlertRead = (alert_id) => request('POST', `/alerts/${id(alert_id)}/read`);
export const getExplain = (query) => request('GET', '/explain', { ...MODEL, query });
export const getAssumptions = () => request('GET', '/assumptions');
export const updateAssumptions = (body) => request('PUT', '/assumptions', { body });

// Users
export const getUsers = (query) => request('GET', '/users', { query });
export const inviteUser = (body) => request('POST', '/users/invite', { body });
export const updateUser = (user_id, body) => request('PATCH', `/users/${id(user_id)}`, { body });

// Business-specific data
export const getBusinessDashboard = () => request('GET', '/business/dashboard');
export const getBusinessMetrics = () => request('GET', '/business/metrics', MODEL);
export const getBusinessForecast = (horizon = 7, store_nbr, family) =>
  request('GET', '/business/forecast', { ...MODEL, query: { horizon, ...(store_nbr !== '' && store_nbr != null ? { store_nbr } : {}), ...(family ? { family } : {}) } });
export const getUploads = () => request('GET', '/uploads');

// Inventory
export const saveInventory = (body) => request('POST', '/business/inventory', { body });
export const getBusinessInventory = () => request('GET', '/business/inventory');
export const addStockMovement = (body) => request('POST', '/business/stock-movement', { body });
export const getStockMovements = () => request('GET', '/business/stock-movements');
