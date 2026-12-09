// Display formatting (brief section 3). Every function is null-safe.

export const DASH = '—';
const MONTHS = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec'];
const WEEKDAYS = ['Sun', 'Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat'];

export const isNil = (v) => v === null || v === undefined || (typeof v === 'number' && Number.isNaN(v));

const formatters = new Map();
function nf(min, max) {
  const key = `${min}-${max}`;
  if (!formatters.has(key)) {
    formatters.set(key, new Intl.NumberFormat('en-US', { minimumFractionDigits: min, maximumFractionDigits: max }));
  }
  return formatters.get(key);
}

/** '2017-08-15' -> '15 Aug 2017' */
export function formatDate(s) {
  if (!s) return DASH;
  const m = /^(\d{4})-(\d{2})-(\d{2})/.exec(String(s));
  if (!m) return String(s);
  return `${Number(m[3])} ${MONTHS[Number(m[2]) - 1]} ${m[1]}`;
}

/** '2017-08-15' -> '15 Aug' (chart axes) */
export function formatShortDate(s) {
  if (!s) return '';
  const m = /^(\d{4})-(\d{2})-(\d{2})/.exec(String(s));
  if (!m) return String(s);
  return `${Number(m[3])} ${MONTHS[Number(m[2]) - 1]}`;
}

/** '2017-08-15' -> 'Tue 15 Aug 2017' */
export function formatDateWithWeekday(s) {
  const m = /^(\d{4})-(\d{2})-(\d{2})/.exec(String(s || ''));
  if (!m) return formatDate(s);
  const d = new Date(Date.UTC(Number(m[1]), Number(m[2]) - 1, Number(m[3])));
  return `${WEEKDAYS[d.getUTCDay()]} ${formatDate(s)}`;
}

/** ISO 8601 timestamp -> '15 Aug 2017, 14:05' in the viewer's local time */
export function formatDateTime(iso) {
  if (!iso) return DASH;
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return DASH;
  const pad = (n) => String(n).padStart(2, '0');
  return `${d.getDate()} ${MONTHS[d.getMonth()]} ${d.getFullYear()}, ${pad(d.getHours())}:${pad(d.getMinutes())}`;
}

export function formatNumber(v, decimals = 0) {
  if (isNil(v)) return DASH;
  return nf(decimals, decimals).format(Number(v));
}

/** Units: no decimals unless the value is below 10. */
export function formatUnits(v) {
  if (isNil(v)) return DASH;
  const n = Number(v);
  return Math.abs(n) < 10 ? nf(0, 1).format(n) : nf(0, 0).format(n);
}

/** Money: 2 decimals with the currency symbol read from the backend. */
export function formatMoney(v, symbol) {
  if (isNil(v)) return DASH;
  const n = Number(v);
  const sign = n < 0 ? '-' : '';
  return `${sign}${symbol || ''}${nf(2, 2).format(Math.abs(n))}`;
}

/** Percent fields (_pct) hold 12.4 for 12.4 %. One decimal. */
export function formatPct(v, { signed = false } = {}) {
  if (isNil(v)) return DASH;
  const n = Number(v);
  const plus = signed && n > 0 ? '+' : '';
  return `${plus}${nf(1, 1).format(n)}%`;
}

/** Risk score 0 to 100 */
export function formatScore(v) {
  if (isNil(v)) return DASH;
  return nf(0, 0).format(Number(v));
}

export function formatBytes(bytes) {
  if (isNil(bytes)) return DASH;
  if (bytes < 1024) return `${bytes} B`;
  if (bytes < 1024 * 1024) return `${nf(0, 1).format(bytes / 1024)} KB`;
  if (bytes < 1024 * 1024 * 1024) return `${nf(0, 1).format(bytes / (1024 * 1024))} MB`;
  return `${nf(0, 2).format(bytes / (1024 * 1024 * 1024))} GB`;
}

/** 'stop_reordering' -> 'Stop reordering' (display labels only) */
export function humanize(value) {
  if (isNil(value) || value === '') return DASH;
  const s = String(value).replace(/_/g, ' ').toLowerCase();
  return s.charAt(0).toUpperCase() + s.slice(1);
}

export function plural(n, one, many) {
  return `${formatNumber(n)} ${n === 1 ? one : many || `${one}s`}`;
}
