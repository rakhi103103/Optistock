
import { request } from './client.js';

const id = (value) => encodeURIComponent(String(value));

// Authentication
export const register = (body) =>
  request('POST', '/auth/register', { body });

export const login = (body) =>
  request('POST', '/auth/login', { body });

export const logout = () =>
  request('POST', '/auth/logout');

export const getMe = () =>
  request('GET', '/auth/me');

export const getHealth = () =>
  request('GET', '/health');

// Markets, filters and calendar
export const getMarkets = () =>
  request('GET', '/markets');

export const getFilters = () =>
  request('GET', '/filters');

export const getCalendar = (query) =>
  request('GET', '/calendar', { query });

// Upload a single file
export function uploadFile(
  { file, country_code, city },
  onUploadProgress
) {
  const formData = new FormData();

  formData.append('file', file);
  formData.append('country_code', country_code);
  formData.append('city', city || '');

  return request('POST', '/upload', {
    formData,
    onUploadProgress,
  });
}

// Upload multiple files or a folder
export function uploadFolder({
  files,
  country_code,
  city
}) {
  const formData = new FormData();

  files.forEach((file) => {
    formData.append('files', file);
  });

  formData.append('country_code', country_code);
  formData.append('city', city || '');

  return request('POST', '/upload/folder', {
    formData,
  });
}

// Review uploaded dataset
export const reviewDataset = (datasetId) =>
  request(
    'GET',
    `/upload/dataset/${id(datasetId)}`,
    { timeoutMs: 120000 }
  );

// Intelligent data discovery
export const discoverDataset = (datasetId) =>
  request(
    'POST',
    `/upload/dataset/${id(datasetId)}/discover`,
    { timeoutMs: 180000 }
  );

// Confirm user-approved column mappings
export const confirmDatasetMapping = (
  datasetId,
  body
) =>
  request(
    'POST',
    `/upload/dataset/${id(datasetId)}/confirm`,
    {
      body,
      timeoutMs: 180000,
    }
  );

// Dataset mapping and processing
export const mapDatasetFiles = (datasetId) =>
  request(
    'POST',
    `/upload/dataset/${id(datasetId)}/map`,
    { timeoutMs: 120000 }
  );

export const processDataset = (datasetId) =>
  request(
    'POST',
    `/upload/dataset/${id(datasetId)}/process`,
    { timeoutMs: 120000 }
  );

export const confirmMapping = (body) =>
  request('POST', '/upload/mapping', { body });

export const combineUploads = (upload_ids) =>
  request('POST', '/upload/combine', {
    body: { upload_ids },
  });

// Dashboard and business data
export const getDashboardSummary = (query) =>
  request('GET', '/dashboard/summary', { query });

export const getForecast = (query) =>
  request('GET', '/forecast', { query });

export const getInventoryRisk = (query) =>
  request('GET', '/inventory/risk', { query });

export const getReorderRecommendations = (query) =>
  request('GET', '/reorder/recommendations', { query });

export const decideReorder = (
  recommendation_id,
  body
) =>
  request(
    'POST',
    `/reorder/${id(recommendation_id)}/decision`,
    { body }
  );

export const getPricingRecommendations = (query) =>
  request('GET', '/pricing/recommendations', { query });

export const decidePricing = (
  recommendation_id,
  body
) =>
  request(
    'POST',
    `/pricing/${id(recommendation_id)}/decision`,
    { body }
  );

export const getDeadStock = (query) =>
  request('GET', '/dead-stock', { query });

export const runWhatIf = (body) =>
  request('POST', '/what-if', { body });

export const getSuppliers = (query) =>
  request('GET', '/suppliers', { query });

export const getPerformance = (query) =>
  request('GET', '/performance', { query });

export const getAlerts = (query) =>
  request('GET', '/alerts', { query });

export const markAlertRead = (alert_id) =>
  request('POST', `/alerts/${id(alert_id)}/read`);

export const getExplain = (query) =>
  request('GET', '/explain', { query });

export const getAssumptions = () =>
  request('GET', '/assumptions');

export const updateAssumptions = (body) =>
  request('PUT', '/assumptions', { body });

// Users and team
export const getUsers = (query) =>
  request('GET', '/users', { query });

export const inviteUser = (body) =>
  request('POST', '/users/invite', { body });

export const updateUser = (user_id, body) =>
  request('PATCH', `/users/${id(user_id)}`, { body });

// Business-specific data
export const getBusinessDashboard = () =>
  request('GET', '/business/dashboard');

export const getBusinessMetrics = () =>
  request('GET', '/business/metrics');

export const getBusinessForecast = (horizon = 7) =>
  request('GET', '/business/forecast', {
    query: { horizon },
  });

export const getUploads = () =>
  request('GET', '/uploads');

// Inventory
export const saveInventory = (body) =>
  request('POST', '/business/inventory', { body });

export const getBusinessInventory = () =>
  request('GET', '/business/inventory');

export const addStockMovement = (body) =>
  request('POST', '/business/stock-movement', { body });

export const getStockMovements = () =>
  request('GET', '/business/stock-movements');
