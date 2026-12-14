import { useId } from 'react';
import { useFilters } from '../context/FiltersContext.jsx';
import { useAppData } from '../context/AppDataContext.jsx';
import { HORIZON_DAYS } from '../utils/constants.js';
import { validateDateRange } from '../utils/validation.js';

/**
 * Filter bar. Offers only values from GET /api/filters and makes invalid combinations
 * impossible: date inputs are bounded by date_min/date_max and by each other.
 * `fields` picks which filters a page uses; `required` hides the "All" choice.
 */
export default function FilterBar({ fields = ['store_nbr', 'family'], required = false, extra }) {
  const { filters, effective, setFilter } = useFilters();
  const { stores, families: allFamilies, familiesForStore, date_min, date_max } = useAppData();
  const id = useId();
  const values = required ? effective : filters;
  const families = familiesForStore ? familiesForStore(values.store_nbr) : allFamilies;
  const dateError = validateDateRange(filters.date_from, filters.date_to, date_min, date_max);

  return (
    <div className="filter-bar" role="group" aria-label="Filters">
      {fields.includes('store_nbr') && (
        <div className="filter">
          <label htmlFor={`${id}-store`}>Store</label>
          <select
            id={`${id}-store`}
            className="input"
            value={values.store_nbr}
            onChange={(e) => {
              const store = e.target.value === '' ? '' : Number(e.target.value);
              setFilter('store_nbr', store);
              // Keep the product only if it is sold at the newly selected store.
              if (values.family && familiesForStore && !familiesForStore(store).includes(values.family)) setFilter('family', '');
            }}
          >
            {!required && <option value="">All stores</option>}
            {stores.map((s) => (
              <option key={s.store_nbr} value={s.store_nbr}>
                {s.label || `Store ${s.store_nbr}`}
                {s.city ? ` · ${s.city}` : ''}
              </option>
            ))}
          </select>
        </div>
      )}
      {fields.includes('family') && (
        <div className="filter">
          <label htmlFor={`${id}-family`}>Product family</label>
          <select id={`${id}-family`} className="input" value={values.family} onChange={(e) => setFilter('family', e.target.value)}>
            {!required && <option value="">All families</option>}
            {families.map((f) => (
              <option key={f} value={f}>
                {f}
              </option>
            ))}
          </select>
        </div>
      )}
      {fields.includes('horizon_days') && (
        <div className="filter">
          <label htmlFor={`${id}-horizon`}>Horizon</label>
          <select id={`${id}-horizon`} className="input" value={filters.horizon_days} onChange={(e) => setFilter('horizon_days', Number(e.target.value))}>
            {(HORIZON_DAYS.includes(filters.horizon_days) ? HORIZON_DAYS : [...HORIZON_DAYS, filters.horizon_days].sort((a, b) => a - b)).map((h) => (
              <option key={h} value={h}>
                {h} days
              </option>
            ))}
          </select>
        </div>
      )}
      {fields.includes('dates') && (
        <>
          <div className="filter">
            <label htmlFor={`${id}-from`}>From</label>
            <input
              id={`${id}-from`}
              type="date"
              className="input"
              value={filters.date_from}
              min={date_min || undefined}
              max={filters.date_to || date_max || undefined}
              onChange={(e) => setFilter('date_from', e.target.value)}
              aria-invalid={dateError ? true : undefined}
            />
          </div>
          <div className="filter">
            <label htmlFor={`${id}-to`}>To</label>
            <input
              id={`${id}-to`}
              type="date"
              className="input"
              value={filters.date_to}
              min={filters.date_from || date_min || undefined}
              max={date_max || undefined}
              onChange={(e) => setFilter('date_to', e.target.value)}
              aria-invalid={dateError ? true : undefined}
            />
          </div>
        </>
      )}
      {extra}
      {dateError && (
        <p className="field-error filter-error" role="alert">
          {dateError}
        </p>
      )}
    </div>
  );
}
