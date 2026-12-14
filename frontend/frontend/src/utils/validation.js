
// Frontend validation.
// The backend validates all important data again.

import { REQUIRED_UPLOAD_FIELDS, DECISIONS } from './constants.js';
import { NOTE_MAX_LENGTH, SEARCH_MAX_LENGTH } from '../config.js';

const EMAIL_RE = /^[^\s@]+@[^\s@]+\.[^\s@]+$/;

export function validateEmail(value) {
  const v = String(value || '').trim();

  if (!v) return 'Please enter your email address.';
  if (v.length > 254) return 'Email must be 254 characters or fewer.';
  if (!EMAIL_RE.test(v)) {
    return 'Please enter a valid email address, like name@example.com.';
  }

  return null;
}

export function validateLogin({ email, password }) {
  const errors = {};
  const e = validateEmail(email);

  if (e) errors.email = e;

  if (!password) {
    errors.password = 'Please enter your password.';
  } else if (password.length < 8 || password.length > 128) {
    errors.password = 'Password must be 8 to 128 characters.';
  }

  return errors;
}

export function passwordChecks(pw = '') {
  return [
    {
      id: 'length',
      label: '8 to 128 characters',
      ok: pw.length >= 8 && pw.length <= 128,
    },
    {
      id: 'letter',
      label: 'At least one letter',
      ok: /[A-Za-z]/.test(pw),
    },
    {
      id: 'number',
      label: 'At least one number',
      ok: /\d/.test(pw),
    },
  ];
}

export function validateRegister(values, markets) {
  const errors = {};

  const name = String(values.full_name || '').trim();

  if (!name) {
    errors.full_name = 'Please enter your name.';
  } else if (name.length < 2 || name.length > 80) {
    errors.full_name = 'Name must be 2 to 80 characters.';
  }

  const e = validateEmail(values.email);
  if (e) errors.email = e;

  if (!values.password) {
    errors.password = 'Please choose a password.';
  } else if (passwordChecks(values.password).some((c) => !c.ok)) {
    errors.password =
      'Password must be 8 to 128 characters with at least one letter and one number.';
  }

  if (!values.confirm_password) {
    errors.confirm_password = 'Please type your password again.';
  } else if (values.confirm_password !== values.password) {
    errors.confirm_password = 'The two passwords do not match.';
  }

  const retailer = String(values.retailer_name || '').trim();

  if (!retailer) {
    errors.retailer_name = 'Please enter your business name.';
  } else if (retailer.length < 2 || retailer.length > 100) {
    errors.retailer_name = 'Business name must be 2 to 100 characters.';
  }

  if (!values.country_code) {
    errors.country_code = 'Please choose your country.';
  } else if (
    Array.isArray(markets) &&
    markets.length > 0 &&
    !markets.some((m) => m.country_code === values.country_code)
  ) {
    errors.country_code = 'Please choose a country from the list.';
  }

  return errors;
}

export function validateNote(note) {
  if (note && note.length > NOTE_MAX_LENGTH) {
    return `Note must be ${NOTE_MAX_LENGTH} characters or fewer.`;
  }

  return null;
}

export function validateDecision(decision, note) {
  const errors = {};

  if (!DECISIONS.includes(decision)) {
    errors.decision = 'Choose Approve or Reject.';
  }

  const n = validateNote(note);
  if (n) errors.note = n;

  return errors;
}

export function validateSearch(text) {
  if (text && text.length > SEARCH_MAX_LENGTH) {
    return `Search must be ${SEARCH_MAX_LENGTH} characters or fewer.`;
  }

  return null;
}

function numberRule(value, { min, max, integer, label }) {
  if (value === '' || value === null || value === undefined) {
    return `Please enter ${label}.`;
  }

  const n = Number(value);

  if (!Number.isFinite(n)) {
    return `${capital(label)} must be a number.`;
  }

  if (integer && !Number.isInteger(n)) {
    return `${capital(label)} must be a whole number.`;
  }

  if (n < min || n > max) {
    return `${capital(label)} must be between ${min} and ${max}.`;
  }

  return null;
}

const capital = (s) => s.charAt(0).toUpperCase() + s.slice(1);

export const WHAT_IF_LIMITS = {
  price_change_pct: {
    min: -30,
    max: 30,
    step: 1,
    integer: false,
    label: 'a price change',
  },
  demand_change_pct: {
    min: -50,
    max: 50,
    step: 1,
    integer: false,
    label: 'a demand change',
  },
  supplier_delay_days: {
    min: 0,
    max: 14,
    step: 1,
    integer: true,
    label: 'a supplier delay',
  },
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
  default_lead_time_days: {
    min: 0,
    max: 90,
    integer: true,
    label: 'a default lead time',
  },
  safety_stock_days: {
    min: 0,
    max: 60,
    integer: true,
    label: 'safety stock days',
  },
  min_margin_pct: {
    min: 0,
    max: 100,
    integer: false,
    label: 'a minimum margin',
  },
  max_price_change_pct: {
    min: 0,
    max: 50,
    integer: false,
    label: 'a maximum price change',
  },
};

export function validateAssumptions(values) {
  const errors = {};

  for (const [field, rule] of Object.entries(ASSUMPTION_LIMITS)) {
    const msg = numberRule(values[field], rule);
    if (msg) errors[field] = msg;
  }

  if (!values.currency_code) {
    errors.currency_code = 'Please choose a currency.';
  }

  return errors;
}

// Supported upload formats.
export const SUPPORTED_UPLOAD_EXTENSIONS = [
  '.csv',
  '.xlsx',
  '.xls',
  '.json',
  '.tsv',
];

/** Checks file presence, extension and size. */
export function validateUploadFile(file, maxMb) {
  if (!file) return 'Please choose a data file.';

  const name = String(file.name || '').toLowerCase();

  const supported = SUPPORTED_UPLOAD_EXTENSIONS.some(
    (extension) => name.endsWith(extension)
  );

  if (!supported) {
    return 'Unsupported file. Please upload CSV, XLSX, XLS, JSON or TSV.';
  }

  if (file.size === 0) {
    return 'This file is empty. Please choose a file containing data.';
  }

  if (file.size > maxMb * 1024 * 1024) {
    return `This file is larger than the ${maxMb} MB limit. Please choose a smaller file.`;
  }

  return null;
}

/** Splits a CSV or TSV line into cells, respecting quoted values. */
export function splitCsvLine(line, delimiter = ',') {
  const cells = [];
  let current = '';
  let quoted = false;

  for (let i = 0; i < line.length; i += 1) {
    const char = line[i];

    if (quoted) {
      if (char === '"' && line[i + 1] === '"') {
        current += '"';
        i += 1;
      } else if (char === '"') {
        quoted = false;
      } else {
        current += char;
      }
    } else if (char === '"') {
      quoted = true;
    } else if (char === delimiter) {
      cells.push(current);
      current = '';
    } else {
      current += char;
    }
  }

  cells.push(current);

  return cells.map((cell) => cell.trim());
}

/**
 * Inspects text-based files locally.
 * Excel and JSON files are inspected by the backend.
 */
export async function inspectCsv(file) {
  if (!file) {
    return {
      columns: [],
      error: 'Please choose a file.',
    };
  }

  const name = String(file.name || '').toLowerCase();

  // The backend reads these formats and returns their column names.
  if (
    name.endsWith('.xlsx') ||
    name.endsWith('.xls') ||
    name.endsWith('.json')
  ) {
    return {
      columns: [],
      error: null,
    };
  }

  const delimiter = name.endsWith('.tsv') ? '\t' : ',';

  try {
    const sample = await file.slice(0, 64 * 1024).text();
    const content = sample.replace(/^\uFEFF/, '');

    const lines = content
      .split(/\r?\n/)
      .filter((line) => line.trim() !== '');

    if (lines.length === 0) {
      return {
        columns: [],
        error: 'This file is empty or has no readable rows.',
      };
    }

    const columns = splitCsvLine(lines[0], delimiter)
      .filter((column) => column !== '');

    if (columns.length < 2) {
      return {
        columns: [],
        error: name.endsWith('.tsv')
          ? 'We could not find tab-separated columns in the first row.'
          : 'We could not find comma-separated columns in the first row.',
      };
    }

    if (lines.length < 2 && file.size <= 64 * 1024) {
      return {
        columns: [],
        error: 'This file has a header row but no data rows.',
      };
    }

    return {
      columns,
      error: null,
    };
  } catch {
    return {
      columns: [],
      error: 'We could not read this file. Please check its format.',
    };
  }
}

/**
 * Validates the date filters used by FilterBar.
 *
 * Dates are expected in YYYY-MM-DD format.
 * Empty dates are allowed because filters are optional.
 * Returns an error message or null.
 */
export function validateDateRange(
  dateFrom,
  dateTo,
  dateMin,
  dateMax
) {
  const from = String(dateFrom || '').trim();
  const to = String(dateTo || '').trim();
  const min = String(dateMin || '').trim();
  const max = String(dateMax || '').trim();

  const isValidDate = (value) => {
    if (!value) return true;

    if (!/^\d{4}-\d{2}-\d{2}$/.test(value)) {
      return false;
    }

    const parsed = new Date(`${value}T00:00:00`);

    return (
      !Number.isNaN(parsed.getTime()) &&
      parsed.toISOString().slice(0, 10) === value
    );
  };

  if (!isValidDate(from) || !isValidDate(to)) {
    return 'Please enter valid dates.';
  }

  if (from && to && from > to) {
    return 'The start date cannot be later than the end date.';
  }

  if (from && min && from < min) {
    return `The start date cannot be earlier than ${min}.`;
  }

  if (from && max && from > max) {
    return `The start date cannot be later than ${max}.`;
  }

  if (to && min && to < min) {
    return `The end date cannot be earlier than ${min}.`;
  }

  if (to && max && to > max) {
    return `The end date cannot be later than ${max}.`;
  }

  return null;
}

export function validateMapping(mapping) {
  const errors = {};

  // Only date, product and sales are universally required.
  for (const field of REQUIRED_UPLOAD_FIELDS) {
    if (!mapping[field]) {
      errors[field] =
        'Please choose the column that holds this information.';
    }
  }

  // A source column cannot be assigned to two different fields.
  const seen = {};

  for (const [field, col] of Object.entries(mapping)) {
    if (!col) continue;

    if (seen[col]) {
      errors[field] =
        `The column "${col}" is already used for another field.`;
    }

    seen[col] = field;
  }

  return errors;
}
