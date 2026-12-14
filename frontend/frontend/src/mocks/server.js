// Mock backend used when USE_MOCK is true. It behaves like the contract describes:
// same paths, same field names, list paging/sorting, role checks, and the error format.
import * as D from './data.js';
import { REQUIRED_UPLOAD_FIELDS, OPTIONAL_UPLOAD_FIELDS, HORIZON_DAYS, DECISIONS } from '../utils/constants.js';
import { validateRegister, validateEmail, validateWhatIf, validateAssumptions, splitCsvLine } from '../utils/validation.js';

// ---------- in-memory state (reset on page reload, like the real session) ----------
const state = {
  users: D.INITIAL_USERS.map((u) => ({ ...u })),
  passwords: Object.fromEntries(D.INITIAL_USERS.map((u) => [u.email, D.DEMO_PASSWORD])),
  tokens: new Map(),
  assumptions: { ...D.DEFAULT_ASSUMPTIONS },
  uploads: new Map(),
};
state.inventory = D.buildInventory(state.assumptions);
state.reorder = D.buildReorder(state.inventory, state.assumptions);
state.pricing = D.buildPricing(state.inventory, state.assumptions);
state.deadStock = D.buildDeadStock();
state.suppliers = D.buildSuppliers();
state.alerts = D.buildAlerts(state.inventory, state.deadStock, state.pricing);
const performanceCache = new Map();

// Developer controls for trying error states in mock mode (browser console):
//   __optistockMock.failNext(500)   next request fails with that status
//   __optistockMock.expireSession() next request answers 401
//   __optistockMock.setDelay(5000)  slow responses, to see "Still working..."
const controls = { failStatus: null, delay: null };
if (typeof window !== 'undefined' && import.meta.env.DEV) {
  window.__optistockMock = {
    failNext: (status = 500) => {
      controls.failStatus = status;
      return `Next request will fail with ${status}`;
    },
    expireSession: () => {
      state.tokens.clear();
      return 'All sessions expired';
    },
    setDelay: (ms) => {
      controls.delay = ms;
      return `Delay set to ${ms} ms`;
    },
  };
}

const ok = (data, status = 200) => ({ status, data });
const fail = (status, error_code, message, errors) => ({ status, data: { error_code, message, ...(errors ? { errors } : {}) } });
const validation = (errors, message = 'Some information needs fixing.') =>
  fail(422, 'VALIDATION_ERROR', message, Object.entries(errors).map(([field, msg]) => ({ field, message: msg })));
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
const num = (v) => (v === undefined || v === null || v === '' ? null : Number(v));

function userFromToken(token) {
  if (!token) return null;
  const user_id = state.tokens.get(token);
  return state.users.find((u) => u.user_id === user_id && u.is_active) || null;
}

function publicUser(u) {
  const { user_id, full_name, email, role, retailer_id, retailer_name, country_code } = u;
  return { user_id, full_name, email, role, retailer_id, retailer_name, country_code };
}

function issueToken(user) {
  const rnd = Math.random().toString(36).slice(2) + Date.now().toString(36);
  const token = `mock.${rnd}`;
  state.tokens.set(token, user.user_id);
  user.last_login_at = new Date().toISOString();
  return { access_token: token, token_type: 'bearer', expires_in_seconds: 3600, user: publicUser(user) };
}

/** Generic list behaviour shared by every list endpoint. */
function paginate(items, query, filterKeys = []) {
  let rows = items;
  for (const key of filterKeys) {
    const v = query[key];
    if (v === undefined || v === null || v === '') continue;
    rows = rows.filter((r) => String(r[key]) === String(v));
  }
  const search = String(query.search || '').trim().toLowerCase().slice(0, 100);
  if (search) {
    rows = rows.filter((r) => Object.values(r).some((v) => v !== null && typeof v !== 'object' && String(v).toLowerCase().includes(search)));
  }
  if (query.sort_by && rows.length && query.sort_by in rows[0]) {
    const dir = query.sort_dir === 'asc' ? 1 : -1;
    const k = query.sort_by;
    rows = [...rows].sort((a, b) => {
      const x = a[k];
      const y = b[k];
      if (x === y) return 0;
      if (x === null || x === undefined) return 1;
      if (y === null || y === undefined) return -1;
      return (typeof x === 'number' && typeof y === 'number' ? x - y : String(x).localeCompare(String(y))) * dir;
    });
  }
  const page_size = Math.min(100, Math.max(1, num(query.page_size) || 25));
  const page = Math.max(1, num(query.page) || 1);
  const start = (page - 1) * page_size;
  return { items: rows.slice(start, start + page_size), total_items: rows.length, page, page_size };
}

function storeFamilyErrors(query, required = true) {
  const errors = {};
  const store = num(query.store_nbr);
  if (required || query.store_nbr) {
    if (!D.STORES.some((s) => s.store_nbr === store)) errors.store_nbr = 'Choose a store from the list.';
  }
  if (required || query.family) {
    if (!D.FAMILIES.includes(query.family)) errors.family = 'Choose a product family from the list.';
  }
  return errors;
}

// ---------- route table ----------
const ANY = ['owner', 'manager', 'viewer'];
const routes = [];
const route = (method, pattern, roles, handler) => {
  const keys = [];
  const re = new RegExp(`^${pattern.replace(/\{(\w+)\}/g, (_, k) => (keys.push(k), '([^/]+)'))}$`);
  routes.push({ method, re, keys, roles, handler });
};

// Authentication
route('POST', '/auth/register', null, ({ body }) => {
  const errors = validateRegister(body || {}, D.MARKETS);
  delete errors.confirm_password; // checked in the frontend only
  if (!errors.email && state.users.some((u) => u.email.toLowerCase() === String(body.email).toLowerCase())) {
    errors.email = 'An account with this email already exists. Try logging in instead.';
  }
  if (Object.keys(errors).length) return validation(errors);
  const user = {
    user_id: `USR-${100 + state.users.length}`,
    full_name: body.full_name.trim(),
    email: body.email.trim(),
    role: 'owner',
    retailer_id: `RET-${100 + state.users.length}`,
    retailer_name: body.retailer_name.trim(),
    country_code: body.country_code,
    is_active: true,
    last_login_at: null,
  };
  state.users.push(user);
  state.passwords[user.email] = body.password;
  return ok(issueToken(user), 201);
});

route('POST', '/auth/login', null, ({ body }) => {
  const email = String(body?.email || '').trim().toLowerCase();
  const user = state.users.find((u) => u.email.toLowerCase() === email);
  if (!user || state.passwords[user.email] !== body?.password) {
    return fail(401, 'UNAUTHENTICATED', 'The email or password is not correct.');
  }
  if (!user.is_active) return fail(403, 'FORBIDDEN', 'This account has been deactivated. Ask your account owner for help.');
  return ok(issueToken(user));
});

route('POST', '/auth/logout', ANY, ({ token }) => {
  state.tokens.delete(token);
  return ok({ status: 'ok' });
});
route('GET', '/auth/me', ANY, ({ user }) => ok(publicUser(user)));
route('GET', '/health', null, () => ok({ status: 'ok' }));

// Markets, filters, calendar
// Public in the mock because Register needs the country list before login (README: contract question).
route('GET', '/markets', null, () => ok({ markets: D.MARKETS }));
route('GET', '/filters', ANY, () => ok({ stores: D.STORES, families: D.FAMILIES, date_min: D.DATE_MIN, date_max: D.DATE_MAX }));
route('GET', '/calendar', ANY, ({ query }) => ok({ events: D.EVENTS[query.country_code] || [] }));

// Upload
route('POST', '/upload', ['owner', 'manager'], async ({ formData, onUploadProgress }) => {
  const file = formData?.get('file');
  const country_code = formData?.get('country_code');
  const city = formData?.get('city');
  const errors = {};
  const market = D.MARKETS.find((m) => m.country_code === country_code);
  if (!market) errors.country_code = 'Choose a country from the list.';
  else if (!market.cities.includes(city)) errors.city = 'Choose a city in the selected country.';
  if (Object.keys(errors).length) return validation(errors);
  if (!file || !String(file.name).toLowerCase().endsWith('.csv')) return fail(415, 'UNSUPPORTED_FILE_TYPE', 'Only CSV files are accepted.');
  if (file.size > 200 * 1024 * 1024) return fail(413, 'FILE_TOO_LARGE', 'The file is larger than 200 MB.');

  for (let p = 10; p <= 100; p += 15) {
    onUploadProgress?.(Math.min(100, p));
    await sleep(120);
  }
  onUploadProgress?.(100);

  const sample = (await file.slice(0, 64 * 1024).text()).replace(/^﻿/, '');
  const lines = sample.split(/\r?\n/).filter((l) => l.trim());
  const header = splitCsvLine(lines[0] || '');
  const lower = header.map((h) => h.toLowerCase().replace(/[\s-]+/g, '_'));
  const guesses = {
    date: ['date', 'sale_date', 'day', 'fecha'],
    store_nbr: ['store_nbr', 'store', 'store_id', 'store_number', 'tienda'],
    family: ['family', 'category', 'product_family', 'familia'],
    sales: ['sales', 'units', 'qty', 'quantity', 'units_sold', 'ventas'],
    onpromotion: ['onpromotion', 'promo', 'on_promotion'],
    current_price: ['current_price', 'price', 'unit_price'],
    unit_cost: ['unit_cost', 'cost'],
    current_stock: ['current_stock', 'stock', 'on_hand'],
    lead_time_days: ['lead_time_days', 'lead_time'],
    pack_size: ['pack_size', 'case_size'],
    supplier_name: ['supplier_name', 'supplier', 'vendor'],
  };
  const columns_detected = {};
  for (const field of [...REQUIRED_UPLOAD_FIELDS, ...OPTIONAL_UPLOAD_FIELDS]) {
    const idx = lower.findIndex((h) => guesses[field].includes(h));
    columns_detected[field] = idx >= 0 ? header[idx] : null;
  }
  const avgLine = sample.length / Math.max(1, lines.length);
  const rows = Math.max(1, Math.round(file.size / Math.max(1, avgLine)) - 1);
  const upload_id = `UP-${Date.now().toString(36)}`;
  state.uploads.set(upload_id, { columns: header, country_code, city });
  return ok({
    upload_id,
    file_name: file.name,
    rows,
    date_min: D.DATE_MIN,
    date_max: D.DATE_MAX,
    stores_count: D.STORES.length,
    families_count: D.FAMILIES.length,
    missing_values: Math.round(rows * 0.0021),
    columns_detected,
    late_opening_stores: [{ store_nbr: D.LATE_STORE.store_nbr, first_sale_date: D.LATE_STORE.first_sale_date }],
    warnings: [
      { code: 'LATE_OPENING', message: 'Store 52 has no sales before 20 Apr 2017. It probably opened then. Please confirm.', store_nbr: 52 },
      { code: 'MISSING_DATES', message: '3 dates have no rows at all (24 to 26 Dec 2016). They will be treated as zero sales.', store_nbr: null },
      { code: 'NEGATIVE_SALES', message: '12 rows have negative sales (returns). They will be set to zero.', store_nbr: null },
      { code: 'LOW_HISTORY', message: 'Store 52 has less than 6 months of history. Its forecasts will be less certain.', store_nbr: 52 },
    ],
    status: 'uploaded',
  });
});

route('POST', '/upload/mapping', ['owner', 'manager'], ({ body }) => {
  const upload = state.uploads.get(body?.upload_id);
  if (!upload) return fail(404, 'NOT_FOUND', 'We could not find that upload. Please upload the file again.');
  const mapping = body.mapping || {};
  const errors = [];
  const used = {};
  for (const field of REQUIRED_UPLOAD_FIELDS) if (!mapping[field]) errors.push({ field, message: 'This field needs a column.' });
  for (const [field, col] of Object.entries(mapping)) {
    if (!col) continue;
    if (!upload.columns.includes(col)) errors.push({ field, message: `The column "${col}" is not in the file.` });
    if (used[col]) errors.push({ field, message: `The column "${col}" is already used for ${used[col]}.` });
    used[col] = field;
  }
  if (errors.length) return ok({ upload_id: body.upload_id, status: 'needs_fix', errors });
  return ok({ upload_id: body.upload_id, status: 'ready', errors: [] });
});

// Dashboard
route('GET', '/dashboard/summary', ANY, ({ query }) => {
  const store = num(query.store_nbr) ?? D.STORES[0].store_nbr;
  const family = query.family || D.FAMILIES[0];
  const errs = storeFamilyErrors({ store_nbr: store, family });
  if (Object.keys(errs).length) return validation(errs);
  const next14 = D.forecastPoints(store, family, 14);
  const history = D.historyFor(store, family, 28);
  const severityRank = { critical: 0, warning: 1, info: 2 };
  const counts = { low: 0, medium: 0, high: 0 };
  state.inventory.forEach((r) => (counts[r.risk_level] += 1));
  return ok({
    kpis: {
      total_forecast_next_14d: Math.round(next14.reduce((a, p) => a + p.forecast_sales, 0)),
      stockout_risk_items: state.inventory.filter((r) => r.stockout_risk >= 67).length,
      overstock_risk_items: state.inventory.filter((r) => r.overstock_risk >= 67).length,
      dead_stock_items: state.deadStock.length,
      pending_decisions: [...state.reorder, ...state.pricing].filter((r) => r.status === 'pending').length,
      wape_latest: getPerformance(null).summary.wape,
    },
    forecast_series: [
      ...history.map((h) => ({ date: h.date, actual_sales: h.actual_sales, forecast_sales: null })),
      ...next14.map((p) => ({ date: p.date, actual_sales: null, forecast_sales: p.forecast_sales })),
    ],
    top_alerts: [...state.alerts]
      .filter((a) => !a.is_read)
      .sort((a, b) => severityRank[a.severity] - severityRank[b.severity] || b.created_at.localeCompare(a.created_at))
      .slice(0, 5)
      .map(({ alert_id, severity, message }) => ({ alert_id, severity, message })),
    risk_counts: counts,
  });
});

// Forecast
route('GET', '/forecast', ANY, ({ query, user }) => {
  const errs = storeFamilyErrors(query);
  const horizon_days = num(query.horizon_days);
  if (!HORIZON_DAYS.includes(horizon_days)) errs.horizon_days = 'Choose 7, 14 or 28 days.';
  if (Object.keys(errs).length) return validation(errs);
  const store_nbr = num(query.store_nbr);
  const { family } = query;
  const points = D.forecastPoints(store_nbr, family, horizon_days);
  const low = store_nbr === D.LATE_STORE.store_nbr;
  const from = points[0].date;
  const to = points[points.length - 1].date;
  const events = D.EVENTS[user.country_code] || [];
  return ok({
    store_nbr,
    family,
    horizon_days,
    generated_at: '2017-08-16T06:00:00Z',
    model_name: 'LightGBM global model v1.3',
    confidence_level: D.confidenceFor(store_nbr, family),
    low_data_warning: low,
    data_warning_message: low ? 'This store only has sales since 20 Apr 2017 (118 days). Forecasts use less history than usual and are less certain.' : null,
    history: D.historyFor(store_nbr, family, 90),
    points,
    metrics: D.forecastMetrics(store_nbr, family),
    holidays_in_window: events.filter((e) => e.date >= from && e.date <= to).map(({ date, name }) => ({ date, name })),
  });
});

// Inventory
route('GET', '/inventory/risk', ANY, ({ query }) => {
  let items = state.inventory;
  // risk_type is a proposed extra query name (see README "Fields to add to the contract").
  if (query.risk_type === 'stockout') items = items.filter((r) => r.stockout_risk >= 34);
  if (query.risk_type === 'overstock') items = items.filter((r) => r.overstock_risk >= 34);
  return ok(paginate(items, { sort_by: 'stockout_risk', sort_dir: 'desc', ...query }, ['store_nbr', 'family', 'risk_level']));
});

// Reorder and pricing decisions
route('GET', '/reorder/recommendations', ANY, ({ query }) => ok(paginate(state.reorder, query, ['store_nbr', 'family', 'status'])));
route('GET', '/pricing/recommendations', ANY, ({ query }) => ok(paginate(state.pricing, query, ['store_nbr', 'family', 'status'])));

function decide(list, recommendation_id, body) {
  const rec = list.find((r) => r.recommendation_id === recommendation_id);
  if (!rec) return fail(404, 'NOT_FOUND', 'We could not find that recommendation.');
  const errors = {};
  if (!DECISIONS.includes(body?.decision)) errors.decision = 'Choose approved or rejected.';
  if (body?.note && String(body.note).length > 280) errors.note = 'Note must be 280 characters or fewer.';
  if (Object.keys(errors).length) return validation(errors);
  if (rec.status !== 'pending') return fail(409, 'CONFLICT', 'This recommendation was already decided.');
  rec.status = body.decision;
  rec.decision = body.decision;
  rec.note = body.note || null;
  return ok({ recommendation_id, status: rec.status });
}
route('POST', '/reorder/{recommendation_id}/decision', ['owner', 'manager'], ({ params, body }) => decide(state.reorder, params.recommendation_id, body));
route('POST', '/pricing/{recommendation_id}/decision', ['owner'], ({ params, body }) => decide(state.pricing, params.recommendation_id, body));

// Dead stock, suppliers
route('GET', '/dead-stock', ANY, ({ query }) =>
  ok(paginate(state.deadStock, { sort_by: 'days_since_last_sale', sort_dir: 'desc', ...query }, ['store_nbr', 'family', 'suggested_action']))
);
route('GET', '/suppliers', ANY, ({ query }) => ok(paginate(state.suppliers, query, ['risk_level'])));

// What-if
route('POST', '/what-if', ['owner', 'manager'], ({ body }) => {
  const errs = { ...storeFamilyErrors(body || {}), ...validateWhatIf(body || {}) };
  if (!HORIZON_DAYS.includes(Number(body?.horizon_days))) errs.horizon_days = 'Choose 7, 14 or 28 days.';
  if (Object.keys(errs).length) return validation(errs);
  const store_nbr = Number(body.store_nbr);
  const h = Number(body.horizon_days);
  const inv = state.inventory.find((r) => r.store_nbr === store_nbr && r.family === body.family);
  const info = D.familyInfo(body.family);
  const units = D.forecastPoints(store_nbr, body.family, h).reduce((a, p) => a + p.forecast_sales, 0);
  const elasticity = -1.4;
  const calc = (priceChange, demandChange, delay) => {
    const price = info.price * (1 + priceChange / 100);
    const u = units * (1 + demandChange / 100) * (1 + (elasticity * priceChange) / 100);
    const avg = u / h;
    const cover = avg > 0 ? inv.current_stock / avg : 999;
    const lead = inv.lead_time_days + delay;
    const { stockout_risk, overstock_risk } = D.computeRisk({ cover, lead, safetyDays: state.assumptions.safety_stock_days });
    const need = avg * (lead + h + state.assumptions.safety_stock_days) - inv.current_stock;
    return {
      total_forecast_units: Math.round(u),
      expected_revenue: Math.round(u * price * 100) / 100,
      expected_profit: Math.round(u * (price - info.cost) * 100) / 100,
      stockout_risk,
      overstock_risk,
      days_of_cover: Math.round(cover * 10) / 10,
      reorder_qty: Math.max(0, Math.ceil(need / info.pack) * info.pack),
    };
  };
  return ok({
    store_nbr,
    family: body.family,
    horizon_days: h,
    baseline: calc(0, 0, 0),
    scenario: calc(Number(body.price_change_pct), Number(body.demand_change_pct), Number(body.supplier_delay_days)),
    is_assumed: true,
  });
});

// Performance
function getPerformance(family) {
  const key = family || '__all__';
  if (!performanceCache.has(key)) performanceCache.set(key, D.buildPerformance(family));
  return performanceCache.get(key);
}
route('GET', '/performance', ANY, ({ query }) => {
  if (query.family && !D.FAMILIES.includes(query.family)) return validation({ family: 'Choose a product family from the list.' });
  return ok(getPerformance(query.family || null));
});

// Alerts
route('GET', '/alerts', ANY, ({ query }) => {
  const q = { sort_by: 'created_at', sort_dir: 'desc', ...query };
  let items = state.alerts;
  if (query.is_read === 'true' || query.is_read === 'false') items = items.filter((a) => String(a.is_read) === query.is_read);
  const { is_read, ...rest } = q;
  return ok(paginate(items, rest, ['severity']));
});
route('POST', '/alerts/{alert_id}/read', ANY, ({ params }) => {
  const alert = state.alerts.find((a) => a.alert_id === params.alert_id);
  if (!alert) return fail(404, 'NOT_FOUND', 'We could not find that alert.');
  alert.is_read = true;
  return ok({ alert_id: alert.alert_id, is_read: true });
});

// Explain
route('GET', '/explain', ANY, ({ query }) => {
  const errs = storeFamilyErrors(query);
  if (!/^\d{4}-\d{2}-\d{2}$/.test(String(query.date || ''))) errs.date = 'A date in the form YYYY-MM-DD is required.';
  if (Object.keys(errs).length) return validation(errs);
  return ok(D.buildExplain(num(query.store_nbr), query.family, query.date));
});

// Assumptions
route('GET', '/assumptions', ANY, () => ok({ ...state.assumptions }));
route('PUT', '/assumptions', ['owner', 'manager'], ({ body }) => {
  const errs = validateAssumptions(body || {});
  const market = D.MARKETS.find((m) => m.currency_code === body?.currency_code);
  if (!errs.currency_code && !market) errs.currency_code = 'Choose a currency from the list.';
  if (Object.keys(errs).length) return validation(errs);
  state.assumptions = {
    default_lead_time_days: Number(body.default_lead_time_days),
    safety_stock_days: Number(body.safety_stock_days),
    min_margin_pct: Number(body.min_margin_pct),
    max_price_change_pct: Number(body.max_price_change_pct),
    currency_code: market.currency_code,
    currency_symbol: market.currency_symbol,
  };
  return ok({ ...state.assumptions });
});

// Users (phase 2)
const userRow = ({ user_id, full_name, email, role, is_active, last_login_at }) => ({ user_id, full_name, email, role, is_active, last_login_at });
route('GET', '/users', ['owner'], ({ query, user }) =>
  ok(paginate(state.users.filter((u) => u.retailer_id === user.retailer_id).map(userRow), query, ['role']))
);
route('POST', '/users/invite', ['owner'], ({ body, user }) => {
  const errors = {};
  const e = validateEmail(body?.email);
  if (e) errors.email = e;
  else if (state.users.some((u) => u.email.toLowerCase() === String(body.email).trim().toLowerCase())) errors.email = 'This person already has an account.';
  if (!['manager', 'viewer'].includes(body?.role)) errors.role = 'Role must be manager or viewer.';
  if (Object.keys(errors).length) return validation(errors);
  const email = body.email.trim();
  const created = {
    user_id: `USR-${100 + state.users.length}`,
    full_name: body.full_name?.trim() || email.split('@')[0],
    email,
    role: body.role,
    retailer_id: user.retailer_id,
    retailer_name: user.retailer_name,
    country_code: user.country_code,
    is_active: true,
    last_login_at: null,
  };
  state.users.push(created);
  return ok(userRow(created), 201);
});
route('PATCH', '/users/{user_id}', ['owner'], ({ params, body, user }) => {
  const target = state.users.find((u) => u.user_id === params.user_id && u.retailer_id === user.retailer_id);
  if (!target) return fail(404, 'NOT_FOUND', 'We could not find that user.');
  if (target.user_id === user.user_id) return fail(409, 'CONFLICT', 'You cannot change your own role or deactivate yourself.');
  if (body?.role !== undefined) {
    if (!['manager', 'viewer'].includes(body.role)) return validation({ role: 'Role must be manager or viewer.' });
    target.role = body.role;
  }
  if (body?.is_active !== undefined) target.is_active = Boolean(body.is_active);
  return ok(userRow(target));
});

// ---------- dispatcher ----------
export async function mockRequest({ method, path, query = {}, body, formData, token, onUploadProgress }) {
  await sleep(controls.delay ?? 250 + Math.random() * 350);

  if (controls.failStatus) {
    const status = controls.failStatus;
    controls.failStatus = null;
    return status >= 500 ? fail(status, 'SERVER_ERROR', 'Something went wrong.') : fail(status, undefined, 'Simulated error.');
  }

  const cleanQuery = Object.fromEntries(Object.entries(query || {}).filter(([, v]) => v !== undefined && v !== null && v !== '').map(([k, v]) => [k, String(v)]));
  for (const r of routes) {
    if (r.method !== method) continue;
    const m = r.re.exec(path);
    if (!m) continue;
    const params = Object.fromEntries(r.keys.map((k, i) => [k, decodeURIComponent(m[i + 1])]));
    let user = null;
    if (r.roles) {
      user = userFromToken(token);
      if (!user) return fail(401, 'UNAUTHENTICATED', 'Your session has ended.');
      if (!r.roles.includes(user.role)) return fail(403, 'FORBIDDEN', 'You do not have permission to do this.');
    }
    // Deep-copy so the UI never mutates mock state by accident.
    const res = await r.handler({ params, query: cleanQuery, body, formData, token, user, onUploadProgress });
    return { status: res.status, data: res.data == null ? null : JSON.parse(JSON.stringify(res.data)) };
  }
  return fail(404, 'NOT_FOUND', 'That address does not exist.');
}
