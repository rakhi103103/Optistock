import { formatMoney, isNil } from '../utils/format.js';

/**
 * Range bar for a price row: the allowed band (min to max) with markers for the
 * current and recommended prices. A text label carries the same information.
 */
export default function RangeBar({ min, max, current, recommended, symbol }) {
  if ([min, max, current, recommended].some(isNil) || max <= min) {
    return <span className="muted">—</span>;
  }
  const lo = Math.min(min, current, recommended);
  const hi = Math.max(max, current, recommended);
  const span = hi - lo || 1;
  const pos = (v) => `${((v - lo) / span) * 100}%`;
  const label = `Allowed ${formatMoney(min, symbol)} to ${formatMoney(max, symbol)}. Current ${formatMoney(current, symbol)}, recommended ${formatMoney(recommended, symbol)}.`;
  return (
    <div className="range-bar" role="img" aria-label={label} title={label}>
      <div className="range-track">
        <div className="range-allowed" style={{ left: pos(min), width: `calc(${pos(max)} - ${pos(min)})` }} />
        <span className="range-mark mark-current" style={{ left: pos(current) }} />
        <span className="range-mark mark-recommended" style={{ left: pos(recommended) }} />
      </div>
      <div className="range-legend small">
        <span>{formatMoney(min, symbol)}</span>
        <span>{formatMoney(max, symbol)}</span>
      </div>
    </div>
  );
}
