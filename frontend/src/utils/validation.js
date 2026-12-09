// Frontend validation (brief sections 7 and 8). The backend checks everything again.
import { ALLOWED_UPLOAD_TYPES, REQUIRED_UPLOAD_FIELDS, DECISIONS } from './constants.js';
import { NOTE_MAX_LENGTH, SEARCH_MAX_LENGTH } from '../config.js';

const EMAIL_RE = /^[^\s@]+@[^\s@]+\.[^\s@]+$/;

export function validateEmail(value) {
  const v = String(value || '').trim();
  if (!v) return 'Please enter your email address.';
  if (v.length > 254) return 'Email must be 254 characters or fewer.';
  if (!EMAIL_RE.test(v)) return 'Please enter a valid email address, like name@example.com.';
  return null;
}

export function validateLogin({ email, password }) {
  const errors = {};
  const e = validateEmail(email);
  if (e) errors.email = e;
  if (!password) errors.password = 'Please enter your password.';
  else if (password.length < 8 || password.length > 128) errors.password = 'Password must be 8 to 128 characters.';
  return errors;
}

export function passwordChecks(pw = '') {
  return [
    { id: 'length', label: '8 to 128 characters', ok: pw.length >= 8 && pw.length <= 128 },
    { id: 'letter', label: 'At least one letter', ok: /[A-Za-z]/.test(pw) },
    { id: 'number', label: 'At least one number', ok: /\d/.test(pw) },
  ];
}

export function validateRegister(values, markets) {
  const errors = {};
  const name = String(values.full_name || '').trim();
  if (!name) errors.full_name = 'Please enter your name.';
  else if (name.length < 2 || name.length > 80) errors.full_name = 'Name must be 2 to 80 characters.';

  const e = validateEmail(values.email);
  if (e) errors.email = e;

  if (!values.password) errors.password = 'Please choose a password.';
  else if (passwordChecks(values.password).some((c) => !c.ok))
    errors.password = 'Password must be 8 to 128 characters with at least one letter and one number.';

  if (!values.confirm_password) errors.confirm_password = 'Please type your password again.';
  else if (values.confirm_password !== values.password) errors.confirm_password = 'The two passwords do not match.';

  const retailer = String(values.retailer_name || '').trim();
  if (!retailer) errors.retailer_name = 'Please enter your business name.';
  else if (retailer.length < 2 || retailer.length > 100) errors.retailer_name = 'Business name must be 2 to 100 characters.';

  if (!values.country_code) errors.country_code = 'Please choose your country.';
  else if (Array.isArray(markets) && markets.length && !markets.some((m) => m.country_code === values.country_code))
    errors.country_code = 'Please choose a country from the list.';
  return errors;
}

export function validateNote(note) {
  if (note && note.length > NOTE_MAX_LENGTH) return `Note must be ${NOTE_MAX_LENGTH} characters or fewer.`;
  return null;
}

export function validateDecision(decision, note) {
  const errors = {};
  if (!DECISIONS.includes(decision)) errors.decision = 'Choose Approve or Reject.';
  const n = validateNote(note);
  if (n) errors.note = n;
  return errors;
}

export function validateSearch(text) {
  if (text && text.length > SEARCH_MAX_LENGTH) return `Search must be ${SEARCH_MAX_LENGTH} characters or fewer.`;
  return null;
}

function numberRule(value, { min, max, integer, label }) {
  if (value === '' || value === null || value === undefined) return `Please enter ${label}.`;
  const n = Number(value);
  if (!Number.isFinite(n)) return `${capital(label)} must be a number.`;
  if (integer && !Number.isInteger(n)) return `${capital(label)} must be a whole number.`;
  if (n < min || n > max) return `${capital(label)} must be between ${min} and ${max}.`;
  return null;
}
const capital = (s) => s.charAt(0).toUpperCase() + s.slice(1);

export const WHAT_IF_LIMITS = {
  price_change_pct: { min: -30, max: 30, step: 1, integer: false, label: 'a price change' },
  demand_change_pct: { min: -50, max: 50, step: 1, integer: false, label: 'a demand change' },
  supplier_delay_days: { min: 0, max: 14, step: 1, integer: true, label: 'a supplier delay' },
};

export function validateWhatIf(values) {
  const errors = {};
  for (const [field, rule] of Object.entries(WHAT_IF_LIMITS)) {
    const msg = numberRule(values[field], rule);
    if (msg) errors[field] = msg;
  }
  return errors;
}

export const ASSUMPTION_LIMITS = {
  default_lead_time_days: { min: 0, max: 90, integer: true, label: 'a default lead time' },
  safety_stock_days: { min: 0, max: 60, integer: true, label: 'safety stock days' },
  min_margin_pct: { min: 0, max: 100, integer: false, label: 'a minimum margin' },
  max_price_change_pct: { min: 0, max: 50, integer: false, label: 'a maximum price change' },
};

export function validateAssumptions(values) {
  const errors = {};
  for (const [field, rule] of Object.entries(ASSUMPTION_LIMITS)) {
    const msg = numberRule(values[field], rule);
    if (msg) errors[field] = msg;
  }
  if (!values.currency_code) errors.currency_code = 'Please choose a currency.';
  return errors;
}

/** Synchronous file checks: presence, type, size. */
export function validateUploadFile(file, maxMb) {
  if (!file) return 'Please choose a CSV file.';
  const name = String(file.name || '').toLowerCase();
  const typeOk = !file.type || ALLOWED_UPLOAD_TYPES.includes(file.type);
  if (!name.endsWith('.csv') || !typeOk) {
    return 'Only CSV files (.csv) are accepted. Excel, ZIP and JSON files cannot be uploaded. In Excel, use "Save as" and choose CSV.';
  }
  if (file.size === 0) return 'This file is empty. It needs a header row and at least one row of data.';
  if (file.size > maxMb * 1024 * 1024) return `This file is larger than the ${maxMb} MB limit. Please choose a smaller file.`;
  return null;
}

/** Splits one CSV line into cells, honouring double quotes. */
export function splitCsvLine(line) {
  const cells = [];
  let cur = '';
  let quoted = false;
  for (let i = 0; i < line.length; i += 1) {
    const ch = line[i];
    if (quoted) {
      if (ch === '"' && line[i + 1] === '"') {
        cur += '"';
        i += 1;
      } else if (ch === '"') quoted = false;
      else cur += ch;
    } else if (ch === '"') quoted = true;
    else if (ch === ',') {
      cells.push(cur);
      cur = '';
    } else cur += ch;
  }
  cells.push(cur);
  return cells.map((c) => c.trim());
}

/**
 * Reads only the start of the file (never the whole 200 MB) to find the header
 * columns and check there is at least one data row. Values stay plain text.
 */
export async function inspectCsv(file) {
  const sample = await file.slice(0, 64 * 1024).text();
  const text = sample.replace(/^﻿/, '');
  const lines = text.split(/\r?\n/).filter((l) => l.trim() !== '');
  if (lines.length === 0) return { error: 'This file is empty. It needs a header row and at least one row of data.' };
  const columns = splitCsvLine(lines[0]).filter((c) => c !== '');
  if (columns.length < 2) return { error: 'We could not find comma-separated columns in the first row. Please check the file is a CSV with commas between values.' };
  if (lines.length < 2) return { error: 'This file has a header row but no data rows. Please add at least one row of data.' };
  return { columns, error: null };
}

export function validateMapping(mapping) {
  const errors = {};
  for (const field of REQUIRED_UPLOAD_FIELDS) {
    if (!mapping[field]) errors[field] = 'Please choose the column that holds this information.';
  }
  const seen = {};
  for (const [field, col] of Object.entries(mapping)) {
    if (!col) continue;
    if (seen[col]) errors[field] = `The column "${col}" is already used for another field.`;
    seen[col] = field;
  }
  return errors;
}

export function validateDateRange(from, to, min, max) {
  if (from && to && from > to) return 'The start date cannot be after the end date.';
  if ((from && min && from < min) || (to && max && to > max)) return 'Dates must be inside the range of your data.';
  return null;
}
