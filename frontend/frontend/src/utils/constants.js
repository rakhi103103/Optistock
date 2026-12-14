// Shared allowed values (brief section 2). These are contract values, not market data.

export const RISK_LEVELS = ['low', 'medium', 'high'];
export const CONFIDENCE_LEVELS = ['high', 'medium', 'low'];
export const STATUSES = ['pending', 'approved', 'rejected'];
export const SEVERITIES = ['info', 'warning', 'critical'];
export const ROLES = ['owner', 'manager', 'viewer'];
export const SUGGESTED_ACTIONS = ['keep', 'discount', 'bundle', 'stop_reordering', 'review'];
export const ALERT_TYPES = ['stockout', 'overstock', 'dead_stock', 'reorder', 'demand_change', 'price', 'supplier', 'data_quality'];
export const HORIZON_DAYS = [7, 14, 28];
export const DECISIONS = ['approved', 'rejected'];


export const REQUIRED_UPLOAD_FIELDS = [
  'date',
  'family',
  'sales',
];

export const OPTIONAL_UPLOAD_FIELDS = [
  'store_nbr',
  'onpromotion',
  'current_price',
  'unit_cost',
  'current_stock',
  'lead_time_days',
  'pack_size',
  'supplier_name',
];

export const UPLOAD_FIELD_LABELS = {
  date: 'Date',
  store_nbr: 'Store / branch',
  family: 'Product / product family',
  sales: 'Sales (units or revenue)',
  onpromotion: 'Items on promotion',
  current_price: 'Selling price',
  unit_cost: 'Unit cost',
  current_stock: 'Current stock',
  lead_time_days: 'Lead time (days)',
  pack_size: 'Pack size',
  supplier_name: 'Supplier name',
};

export const WARNING_CODES = ['LATE_OPENING', 'MISSING_DATES', 'DUPLICATE_ROWS', 'NEGATIVE_SALES', 'LOW_HISTORY'];

// Labels for the known explain feature names (brief 4.16). Unknown names show raw.
export const FEATURE_LABELS = {
  weekday: 'Day of the week',
  month: 'Month of the year',
  sales_lag_7: 'Sales 7 days earlier',
  sales_rolling_7: 'Average sales, last 7 days',
  onpromotion: 'Items on promotion',
  is_holiday: 'Holiday',
  days_to_next_holiday: 'Days to next holiday',
};

export const ALLOWED_UPLOAD_TYPES = ['text/csv', 'application/vnd.ms-excel'];
