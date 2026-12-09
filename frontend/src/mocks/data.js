// Mock data with realistic invented values. Field names follow the contract exactly.
// Market details (country, currency, stores, holidays) live ONLY here, never in app code.
import { addDays, weekdayIndex, daysBetween } from '../utils/dates.js';

// ---------- deterministic randomness so mock values are stable between reloads ----------
function hashStr(s) {
  let h = 2166136261;
  for (let i = 0; i < s.length; i += 1) {
    h ^= s.charCodeAt(i);
    h = Math.imul(h, 16777619);
  }
  return h >>> 0;
}
export function rand(key) {
  let t = (hashStr(key) + 0x6d2b79f5) >>> 0;
  t = Math.imul(t ^ (t >>> 15), t | 1);
  t ^= t + Math.imul(t ^ (t >>> 7), t | 61);
  return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
}
const r1 = (n) => Math.round(n * 10) / 10;
const r2 = (n) => Math.round(n * 100) / 100;
const clamp = (n, lo, hi) => Math.max(lo, Math.min(hi, n));
const sigmoid = (x) => 1 / (1 + Math.exp(-x));

// ---------- markets, retailer, users ----------
export const MARKETS = [
  { country_code: 'EC', country_name: 'Ecuador', currency_code: 'USD', currency_symbol: '$', cities: ['Quito', 'Guayaquil', 'Cuenca', 'Manta', 'Santo Domingo'] },
  { country_code: 'IN', country_name: 'India', currency_code: 'INR', currency_symbol: '₹', cities: ['Bengaluru', 'Mumbai', 'Delhi', 'Chennai'] },
  { country_code: 'KE', country_name: 'Kenya', currency_code: 'KES', currency_symbol: 'KSh', cities: ['Nairobi', 'Mombasa', 'Kisumu'] },
];

export const DEMO_PASSWORD = 'password1';

export const INITIAL_USERS = [
  { user_id: 'USR-001', full_name: 'Maria Andrade', email: 'owner@demo.com', role: 'owner', retailer_id: 'RET-001', retailer_name: 'Andes Market Co.', country_code: 'EC', is_active: true, last_login_at: '2017-08-15T18:22:10Z' },
  { user_id: 'USR-002', full_name: 'Luis Paredes', email: 'manager@demo.com', role: 'manager', retailer_id: 'RET-001', retailer_name: 'Andes Market Co.', country_code: 'EC', is_active: true, last_login_at: '2017-08-15T09:05:44Z' },
  { user_id: 'USR-003', full_name: 'Sofia Mendez', email: 'viewer@demo.com', role: 'viewer', retailer_id: 'RET-001', retailer_name: 'Andes Market Co.', country_code: 'EC', is_active: true, last_login_at: '2017-08-14T16:40:02Z' },
  { user_id: 'USR-004', full_name: 'Diego Castro', email: 'diego.castro@demo.com', role: 'viewer', retailer_id: 'RET-001', retailer_name: 'Andes Market Co.', country_code: 'EC', is_active: false, last_login_at: '2017-06-02T11:12:00Z' },
];

// ---------- stores, families, dates ----------
export const DATE_MIN = '2013-01-01';
export const DATE_MAX = '2017-08-15';
export const FORECAST_START = addDays(DATE_MAX, 1);

export const STORES = [
  { store_nbr: 1, city: 'Quito', state: 'Pichincha', type: 'D', cluster: 13 },
  { store_nbr: 3, city: 'Quito', state: 'Pichincha', type: 'D', cluster: 8 },
  { store_nbr: 24, city: 'Guayaquil', state: 'Guayas', type: 'D', cluster: 1 },
  { store_nbr: 44, city: 'Quito', state: 'Pichincha', type: 'A', cluster: 5 },
  { store_nbr: 47, city: 'Quito', state: 'Pichincha', type: 'A', cluster: 14 },
  { store_nbr: 51, city: 'Guayaquil', state: 'Guayas', type: 'A', cluster: 17 },
  { store_nbr: 52, city: 'Manta', state: 'Manabi', type: 'A', cluster: 11 },
];
const STORE_MUL = { 1: 1.0, 3: 1.45, 24: 0.9, 44: 1.6, 47: 1.3, 51: 0.85, 52: 0.55 };
export const LATE_STORE = { store_nbr: 52, first_sale_date: '2017-04-20' };

// base = average daily units, price/cost per unit, pack size, supplier
const FAMILY_INFO = {
  'GROCERY I': { base: 3400, price: 2.49, cost: 1.79, pack: 24, supplier: 'SUP-01' },
  BEVERAGES: { base: 2450, price: 1.35, cost: 0.92, pack: 12, supplier: 'SUP-02' },
  PRODUCE: { base: 1380, price: 1.1, cost: 0.71, pack: 10, supplier: null },
  CLEANING: { base: 1080, price: 3.2, cost: 2.2, pack: 12, supplier: 'SUP-03' },
  DAIRY: { base: 790, price: 1.85, cost: 1.31, pack: 12, supplier: 'SUP-04' },
  'BREAD/BAKERY': { base: 455, price: 1.6, cost: 0.95, pack: 20, supplier: null },
  POULTRY: { base: 350, price: 4.75, cost: 3.6, pack: 6, supplier: 'SUP-05' },
  MEATS: { base: 320, price: 6.9, cost: 5.1, pack: 6, supplier: 'SUP-05' },
  'PERSONAL CARE': { base: 275, price: 4.1, cost: 2.65, pack: 12, supplier: 'SUP-03' },
  'FROZEN FOODS': { base: 150, price: 5.4, cost: 3.85, pack: 8, supplier: 'SUP-06' },
  'LIQUOR,WINE,BEER': { base: 88, price: 9.5, cost: 6.4, pack: 12, supplier: 'SUP-02' },
  SEAFOOD: { base: 21, price: 8.9, cost: 6.7, pack: 4, supplier: 'SUP-06' },
};
export const FAMILIES = Object.keys(FAMILY_INFO);
export const familyInfo = (family) => FAMILY_INFO[family];

export const SUPPLIERS = [
  { supplier_id: 'SUP-01', supplier_name: 'Sierra Wholesale Foods', avg_lead_time_days: 4.2, lead_time_std_days: 0.8, on_time_rate_pct: 94.5, is_assumed: false },
  { supplier_id: 'SUP-02', supplier_name: 'Pacifico Beverages', avg_lead_time_days: 3.1, lead_time_std_days: 0.6, on_time_rate_pct: 97.2, is_assumed: false },
  { supplier_id: 'SUP-03', supplier_name: 'CleanHome Distribuidora', avg_lead_time_days: 7.8, lead_time_std_days: 2.9, on_time_rate_pct: 71.4, is_assumed: false },
  { supplier_id: 'SUP-04', supplier_name: 'Lacteos del Valle', avg_lead_time_days: 2.0, lead_time_std_days: 0.4, on_time_rate_pct: 89.0, is_assumed: false },
  { supplier_id: 'SUP-05', supplier_name: 'Granja Costa Meats', avg_lead_time_days: 5.5, lead_time_std_days: 2.1, on_time_rate_pct: 78.3, is_assumed: false },
  { supplier_id: 'SUP-06', supplier_name: 'Oceano Frozen Supply', avg_lead_time_days: 9.0, lead_time_std_days: 1.5, on_time_rate_pct: 82.0, is_assumed: true },
];

export const DEFAULT_ASSUMPTIONS = {
  default_lead_time_days: 5,
  safety_stock_days: 3,
  min_margin_pct: 12,
  max_price_change_pct: 15,
  currency_code: 'USD',
  currency_symbol: '$',
};

export const EVENTS = {
  EC: [
    { date: '2017-07-24', name: 'Natalicio de Simon Bolivar', type: 'Holiday', region: 'National', transferred: false },
    { date: '2017-07-25', name: 'Fundacion de Guayaquil', type: 'Holiday', region: 'Guayaquil', transferred: false },
    { date: '2017-08-10', name: 'Primer Grito de Independencia', type: 'Holiday', region: 'National', transferred: true },
    { date: '2017-08-11', name: 'Traslado Primer Grito de Independencia', type: 'Transfer', region: 'National', transferred: false },
    { date: '2017-08-25', name: 'Month-end payday weekend', type: 'Event', region: 'National', transferred: false },
    { date: '2017-09-04', name: 'Back to school (Sierra region)', type: 'Event', region: 'Sierra', transferred: false },
  ],
  IN: [
    { date: '2017-08-15', name: 'Independence Day', type: 'Holiday', region: 'National', transferred: false },
    { date: '2017-08-25', name: 'Ganesh Chaturthi', type: 'Festival', region: 'Maharashtra', transferred: false },
    { date: '2017-09-02', name: 'Bakrid / Eid al-Adha', type: 'Holiday', region: 'National', transferred: false },
  ],
  KE: [{ date: '2017-08-08', name: 'General election day', type: 'Holiday', region: 'National', transferred: false }],
};

// ---------- sales model ----------
const WEEKDAY_MUL = [1.24, 0.9, 0.87, 0.9, 0.95, 1.06, 1.2]; // Sun..Sat
const isOpen = (store_nbr, date) => !(store_nbr === LATE_STORE.store_nbr && date < LATE_STORE.first_sale_date);
const roundUnits = (n) => (n < 10 ? r1(n) : Math.round(n));

export function expectedSales(store_nbr, family, date) {
  if (!isOpen(store_nbr, date)) return 0;
  const info = FAMILY_INFO[family];
  const day = daysBetween(DATE_MIN, date);
  const trend = 1 + 0.06 * Math.sin((day * 2 * Math.PI) / 30) + 0.04 * Math.sin((day * 2 * Math.PI) / 365);
  const storeFamily = 0.8 + 0.4 * rand(`sf|${store_nbr}|${family}`);
  return info.base * STORE_MUL[store_nbr] * storeFamily * WEEKDAY_MUL[weekdayIndex(date)] * trend;
}

const noiseScale = (family) => (family === 'SEAFOOD' ? 0.7 : family === 'LIQUOR,WINE,BEER' ? 0.45 : 0.28);

export function actualSales(store_nbr, family, date) {
  if (!isOpen(store_nbr, date)) return null;
  const e = expectedSales(store_nbr, family, date);
  return roundUnits(Math.max(0, e * (1 + (rand(`a|${store_nbr}|${family}|${date}`) - 0.5) * noiseScale(family))));
}

export function confidenceFor(store_nbr, family) {
  if (store_nbr === LATE_STORE.store_nbr) return 'low';
  if (family === 'SEAFOOD' || family === 'LIQUOR,WINE,BEER') return 'medium';
  return 'high';
}

export function historyFor(store_nbr, family, days = 120) {
  const out = [];
  for (let i = days - 1; i >= 0; i -= 1) {
    const date = addDays(DATE_MAX, -i);
    if (!isOpen(store_nbr, date)) continue;
    out.push({ date, actual_sales: actualSales(store_nbr, family, date) });
  }
  return out;
}

function seasonalBaseline(store_nbr, family, date) {
  // Simple rule: average of the same weekday over the last 4 weeks of history.
  const wd = weekdayIndex(date);
  const vals = [];
  for (let i = 0; i < 28; i += 1) {
    const d = addDays(DATE_MAX, -i);
    if (weekdayIndex(d) === wd) {
      const v = actualSales(store_nbr, family, d);
      if (v !== null) vals.push(v);
    }
  }
  if (!vals.length) return null;
  return roundUnits(vals.reduce((a, b) => a + b, 0) / vals.length);
}

export function forecastPoints(store_nbr, family, horizon_days) {
  const conf = confidenceFor(store_nbr, family);
  const width = { high: 0.1, medium: 0.18, low: 0.3 }[conf];
  const points = [];
  for (let h = 1; h <= horizon_days; h += 1) {
    const date = addDays(DATE_MAX, h);
    const f = expectedSales(store_nbr, family, date) * (1 + (rand(`f|${store_nbr}|${family}|${date}`) - 0.5) * 0.05);
    const w = width + 0.006 * h;
    points.push({
      date,
      forecast_sales: roundUnits(f),
      lower_bound: roundUnits(Math.max(0, f * (1 - w))),
      upper_bound: roundUnits(f * (1 + w)),
      baseline_sales: seasonalBaseline(store_nbr, family, date),
    });
  }
  return points;
}

export function forecastMetrics(store_nbr, family) {
  const conf = confidenceFor(store_nbr, family);
  const k = rand(`m|${store_nbr}|${family}`);
  const wape = r1({ high: 9 + 5 * k, medium: 16 + 6 * k, low: 28 + 7 * k }[conf]);
  const worseThanBaseline = family === 'SEAFOOD';
  const baseline_wape = r1(worseThanBaseline ? wape * 0.93 : wape * (1.15 + 0.2 * rand(`mb|${store_nbr}|${family}`)));
  const avg = expectedSales(store_nbr, family, FORECAST_START);
  return {
    mae: r2((avg * wape) / 100),
    wape,
    baseline_mae: r2((avg * baseline_wape) / 100),
    baseline_wape,
  };
}

const avgForecast = (store_nbr, family, days = 14) => {
  const pts = forecastPoints(store_nbr, family, days);
  return pts.reduce((a, p) => a + p.forecast_sales, 0) / pts.length;
};

// ---------- inventory risk ----------
export function supplierFor(family) {
  const sid = FAMILY_INFO[family].supplier;
  return SUPPLIERS.find((s) => s.supplier_id === sid) || null;
}

export function computeRisk({ cover, lead, safetyDays }) {
  const need = lead + safetyDays;
  const stockout_risk = Math.round(clamp(100 * sigmoid((need - cover) / 2), 0, 100));
  const overstock_risk = Math.round(clamp(100 * sigmoid((cover - 34) / 4), 0, 100));
  return { stockout_risk, overstock_risk };
}
export function riskLevel(...scores) {
  const m = Math.max(...scores);
  if (m >= 67) return 'high';
  if (m >= 34) return 'medium';
  return 'low';
}

export function buildInventory(assumptions = DEFAULT_ASSUMPTIONS) {
  const rows = [];
  for (const store of STORES) {
    for (const family of FAMILIES) {
      const key = `${store.store_nbr}|${family}`;
      const avg = avgForecast(store.store_nbr, family);
      const supplier = supplierFor(family);
      const stockMissing = store.store_nbr === LATE_STORE.store_nbr && rand(`sm|${key}`) < 0.5;
      const leadAssumed = !supplier;
      const lead = leadAssumed ? assumptions.default_lead_time_days : Math.round(supplier.avg_lead_time_days);
      const cover = 3 + Math.pow(rand(`cov|${key}`), 1.3) * 40;
      const current_stock = Math.round(avg * cover);
      const { stockout_risk, overstock_risk } = computeRisk({ cover, lead, safetyDays: assumptions.safety_stock_days });
      rows.push({
        store_nbr: store.store_nbr,
        family,
        current_stock,
        avg_daily_forecast: r1(avg),
        days_of_cover: r1(cover),
        lead_time_days: lead,
        safety_stock: Math.round(avg * assumptions.safety_stock_days),
        stockout_risk,
        overstock_risk,
        risk_level: riskLevel(stockout_risk, overstock_risk),
        is_assumed: leadAssumed || stockMissing,
      });
    }
  }
  return rows;
}

// ---------- reorder recommendations ----------
export function buildReorder(inventory, assumptions = DEFAULT_ASSUMPTIONS) {
  const candidates = inventory.filter((r) => r.stockout_risk >= 35).sort((a, b) => b.stockout_risk - a.stockout_risk);
  return candidates.map((r, i) => {
    const pack = FAMILY_INFO[r.family].pack;
    const target = r.avg_daily_forecast * (r.lead_time_days + 14 + assumptions.safety_stock_days);
    const packs = Math.max(1, Math.ceil((target - r.current_stock) / pack));
    const qty = packs * pack;
    const spare = Math.floor(r.days_of_cover - r.lead_time_days - assumptions.safety_stock_days);
    const reorder_date = addDays(DATE_MAX, Math.max(1, spare + 1));
    const status = i % 7 === 3 ? 'approved' : i % 9 === 5 ? 'rejected' : 'pending';
    const leadText = r.is_assumed
      ? `your default lead time of ${r.lead_time_days} days (assumed, not in your data)`
      : `the supplier's usual ${r.lead_time_days} days to deliver`;
    return {
      recommendation_id: `RO-${1001 + i}`,
      store_nbr: r.store_nbr,
      family: r.family,
      reorder_qty: qty,
      reorder_date,
      pack_size: pack,
      expected_stockout_date: addDays(DATE_MAX, Math.max(1, Math.floor(r.days_of_cover))),
      confidence_level: confidenceFor(r.store_nbr, r.family),
      reason: `Current stock lasts about ${r1(r.days_of_cover)} days, which is close to ${leadText}. Ordering ${packs} packs of ${pack} keeps ${assumptions.safety_stock_days} days of safety stock for the next two weeks.`,
      status,
      is_assumed: r.is_assumed,
      decision: status === 'pending' ? null : status,
      note: status === 'approved' ? 'Ordered with the weekly delivery.' : status === 'rejected' ? 'Promotion ends Friday, demand will drop.' : null,
    };
  });
}

// ---------- pricing recommendations ----------
export function buildPricing(inventory, assumptions = DEFAULT_ASSUMPTIONS) {
  const over = inventory.filter((r) => r.overstock_risk >= 50).slice(0, 10);
  const under = inventory.filter((r) => r.stockout_risk >= 70 && r.avg_daily_forecast > 100).slice(0, 6);
  const picks = [...over.map((r) => ({ r, dir: -1 })), ...under.map((r) => ({ r, dir: 1 }))];
  return picks.map(({ r, dir }, i) => {
    const info = FAMILY_INFO[r.family];
    const unit_cost = r2(info.cost * (0.95 + 0.1 * rand(`uc|${r.store_nbr}|${r.family}`)));
    const current_price = info.price;
    const maxMove = assumptions.max_price_change_pct / 100;
    const min_allowed_price = r2(Math.max(unit_cost / (1 - assumptions.min_margin_pct / 100), current_price * (1 - maxMove)));
    const max_allowed_price = r2(current_price * (1 + maxMove));
    const wanted = dir < 0 ? current_price * (1 - (0.06 + 0.1 * rand(`pd|${i}`))) : current_price * (1 + 0.03 + 0.04 * rand(`pu|${i}`));
    const recommended_price = r2(clamp(wanted, min_allowed_price, max_allowed_price));
    const change = (recommended_price - current_price) / current_price;
    const measured = i % 5 === 2;
    const elasticity = measured ? -0.9 : -1.4;
    const atFloor = recommended_price === min_allowed_price;
    const status = i % 6 === 4 ? 'approved' : 'pending';
    let reason;
    if (dir < 0) {
      reason = `Stock covers ${r1(r.days_of_cover)} days, far more than needed. A lower price should move about ${Math.abs(r1(change * elasticity * 100))}% more units.`;
      if (atFloor) reason += ' The price is held at the lowest level your minimum margin allows.';
    } else {
      reason = `Demand is strong and stock is short (${r1(r.days_of_cover)} days of cover). A small increase protects margin while the next delivery arrives.`;
    }
    return {
      recommendation_id: `PR-${2001 + i}`,
      store_nbr: r.store_nbr,
      family: r.family,
      current_price,
      recommended_price,
      unit_cost,
      min_allowed_price,
      max_allowed_price,
      current_margin_pct: r1(((current_price - unit_cost) / current_price) * 100),
      new_margin_pct: r1(((recommended_price - unit_cost) / recommended_price) * 100),
      expected_demand_change_pct: r1(change * elasticity * 100),
      confidence_level: measured ? 'high' : 'medium',
      reason: measured ? `${reason} Price sensitivity was measured from your promotion history.` : reason,
      status,
      is_assumed: !measured,
      decision: status === 'pending' ? null : status,
      note: status === 'approved' ? 'Agreed, start Monday.' : null,
    };
  });
}

// ---------- dead stock ----------
export function buildDeadStock() {
  const list = [
    [52, 'SEAFOOD', 142, 0.1, 38],
    [24, 'LIQUOR,WINE,BEER', 96, 0.4, 120],
    [51, 'FROZEN FOODS', 74, 0.9, 210],
    [52, 'PERSONAL CARE', 61, 1.6, 340],
    [3, 'SEAFOOD', 48, 0.3, 22],
    [1, 'LIQUOR,WINE,BEER', 44, 2.1, 160],
    [47, 'FROZEN FOODS', 35, 3.4, 95],
    [24, 'PERSONAL CARE', 31, 4.8, 18],
    [52, 'MEATS', 28, 5.2, 260],
    [44, 'SEAFOOD', 23, 1.9, 64],
  ];
  return list.map(([store_nbr, family, days, avg, stock]) => {
    let suggested_action;
    let reason;
    if (days > 120) {
      suggested_action = 'stop_reordering';
      reason = `No sale in ${days} days. Stop reordering and clear what is left.`;
    } else if (days > 60) {
      suggested_action = 'discount';
      reason = `No sale in ${days} days and ${stock} units on hand. A discount can free shelf space and cash.`;
    } else if (days > 40) {
      suggested_action = 'bundle';
      reason = `Slow seller. Pair it with a fast-moving item from the same aisle.`;
    } else if (stock < 30) {
      suggested_action = 'keep';
      reason = `Sells rarely but stock is small. Keeping it costs little.`;
    } else {
      suggested_action = 'review';
      reason = `Sales slowed recently. Check shelf placement and the expiry dates before deciding.`;
    }
    return { store_nbr, family, days_since_last_sale: days, avg_daily_sales_90d: avg, current_stock: stock, suggested_action, reason };
  });
}

// ---------- suppliers ----------
export function buildSuppliers() {
  return SUPPLIERS.map((s) => {
    const products_count = FAMILIES.filter((f) => FAMILY_INFO[f].supplier === s.supplier_id).length * STORES.length;
    const score = (100 - s.on_time_rate_pct) * 2.2 + s.lead_time_std_days * 12;
    return { ...s, products_count, risk_level: score >= 67 ? 'high' : score >= 34 ? 'medium' : 'low' };
  });
}

// ---------- performance ----------
export const TEST_START = '2017-07-01';
export const TEST_END = DATE_MAX;
export function buildPerformance(family) {
  const families = family ? [family] : FAMILIES;
  const series = [];
  const fam = {};
  // Errors are measured per store and family, then added up (they must not cancel out).
  const tot = { errF: 0, errB: 0, act: 0, n: 0 };
  for (let d = TEST_START; d <= TEST_END; d = addDays(d, 1)) {
    let a = 0;
    let f = 0;
    let b = 0;
    for (const fm of families) {
      for (const s of STORES) {
        const act = actualSales(s.store_nbr, fm, d);
        if (act === null) continue;
        const exp = expectedSales(s.store_nbr, fm, d);
        const fc = exp * (1 + (rand(`pf|${s.store_nbr}|${fm}|${d}`) - 0.5) * noiseScale(fm) * (fm === 'SEAFOOD' ? 1.6 : 0.55));
        const bl = exp * (1 + (rand(`pb|${s.store_nbr}|${fm}|${d}`) - 0.5) * noiseScale(fm) * 1.1);
        a += act;
        f += fc;
        b += bl;
        fam[fm] = fam[fm] || { err: 0, act: 0 };
        fam[fm].err += Math.abs(act - fc);
        fam[fm].act += act;
        tot.errF += Math.abs(act - fc);
        tot.errB += Math.abs(act - bl);
        tot.act += act;
        tot.n += 1;
      }
    }
    series.push({ date: d, actual_sales: Math.round(a), forecast_sales: Math.round(f), baseline_sales: Math.round(b) });
  }
  const wape = r1((tot.errF / (tot.act || 1)) * 100);
  const baseline_wape = r1((tot.errB / (tot.act || 1)) * 100);
  const by_family = Object.entries(fam)
    .map(([f, v]) => ({ family: f, wape: r1((v.err / (v.act || 1)) * 100) }))
    .sort((x, y) => y.wape - x.wape);
  return {
    summary: {
      mae: r2(tot.errF / (tot.n || 1)),
      wape,
      baseline_mae: r2(tot.errB / (tot.n || 1)),
      baseline_wape,
      improvement_pct: r1(((baseline_wape - wape) / baseline_wape) * 100),
      test_start: TEST_START,
      test_end: TEST_END,
    },
    series,
    by_family,
  };
}

// ---------- alerts ----------
export function buildAlerts(inventory, deadStock, pricing) {
  const alerts = [];
  let t = Date.parse('2017-08-16T07:30:00Z');
  const push = (a) => {
    t -= Math.round((20 + rand(`at|${alerts.length}`) * 160) * 60000);
    alerts.push({ alert_id: `AL-${3001 + alerts.length}`, created_at: new Date(t).toISOString(), is_read: alerts.length > 6 && alerts.length % 3 !== 0, ...a });
  };
  inventory
    .filter((r) => r.stockout_risk >= 80)
    .slice(0, 6)
    .forEach((r) =>
      push({
        severity: 'critical',
        type: 'stockout',
        store_nbr: r.store_nbr,
        family: r.family,
        message: `${r.family} at store ${r.store_nbr} may run out in about ${r1(r.days_of_cover)} days. Delivery takes ${r.lead_time_days} days.`,
      })
    );
  push({ severity: 'warning', type: 'supplier', store_nbr: null, family: 'CLEANING', message: 'CleanHome Distribuidora delivered on time only 71% of the time in the last 90 days.' });
  inventory
    .filter((r) => r.overstock_risk >= 85)
    .slice(0, 4)
    .forEach((r) =>
      push({
        severity: 'warning',
        type: 'overstock',
        store_nbr: r.store_nbr,
        family: r.family,
        message: `${r.family} at store ${r.store_nbr} has ${Math.round(r.days_of_cover)} days of stock, much more than needed.`,
      })
    );
  push({ severity: 'info', type: 'data_quality', store_nbr: 52, family: null, message: 'Store 52 only has sales since 20 Apr 2017. Its forecasts use less history and are less certain.' });
  deadStock.slice(0, 3).forEach((d) =>
    push({ severity: 'warning', type: 'dead_stock', store_nbr: d.store_nbr, family: d.family, message: `${d.family} at store ${d.store_nbr} has not sold in ${d.days_since_last_sale} days.` })
  );
  pricing.slice(0, 2).forEach((p) =>
    push({ severity: 'info', type: 'price', store_nbr: p.store_nbr, family: p.family, message: `A new price is suggested for ${p.family} at store ${p.store_nbr}.` })
  );
  push({ severity: 'info', type: 'data_quality', store_nbr: null, family: null, message: '3 days were missing from the last upload (24 to 26 Dec 2016). They were filled as zero sales.' });
  return alerts;
}

// ---------- explain ----------
export function buildExplain(store_nbr, family, date) {
  const key = `${store_nbr}|${family}|${date}`;
  const wd = weekdayIndex(date);
  const weekend = wd === 0 || wd === 6;
  const factors = [
    { feature: 'sales_rolling_7', label: 'Average sales, last 7 days', importance: 0.32 + 0.1 * rand(`e1|${key}`), direction: rand(`d1|${key}`) > 0.4 ? 'up' : 'down' },
    { feature: 'weekday', label: 'Day of the week', importance: 0.18 + 0.1 * rand(`e2|${key}`), direction: weekend ? 'up' : 'down' },
    { feature: 'sales_lag_7', label: 'Sales 7 days earlier', importance: 0.12 + 0.08 * rand(`e3|${key}`), direction: rand(`d3|${key}`) > 0.5 ? 'up' : 'down' },
    { feature: 'onpromotion', label: 'Items on promotion', importance: 0.05 + 0.12 * rand(`e4|${key}`), direction: 'up' },
    { feature: 'days_to_next_holiday', label: 'Days to next holiday', importance: 0.03 + 0.05 * rand(`e5|${key}`), direction: 'down' },
    { feature: 'store_cluster_trend', label: null, importance: 0.02 + 0.04 * rand(`e6|${key}`), direction: 'up' },
  ]
    .map((f) => ({ ...f, importance: r2(f.importance) }))
    .sort((a, b) => b.importance - a.importance);
  const top = factors[0];
  return {
    store_nbr,
    family,
    date,
    explanation_text: `The forecast for ${family} at store ${store_nbr} is driven mostly by ${top.label ? top.label.toLowerCase() : top.feature}${
      top.direction === 'up' ? ', which pushes it up' : ', which pulls it down'
    }. ${weekend ? 'Weekends usually sell more, so the day of the week raises the forecast.' : 'Weekdays usually sell less than weekends, so the day of the week lowers it a little.'} Promotions planned for this date add a smaller lift.`,
    top_factors: factors,
  };
}
