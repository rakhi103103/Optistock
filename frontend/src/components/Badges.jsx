import Icon from './Icon.jsx';
import Tooltip from './Tooltip.jsx';
import { DASH, humanize } from '../utils/format.js';

const RISK_ICON = { low: 'check', medium: 'alert', high: 'critical' };

/** Risk pill: colour AND the word, never colour alone. */
export function RiskBadge({ level, prefix }) {
  if (!level || !RISK_ICON[level]) return <span className="muted">{DASH}</span>;
  return (
    <span className={`badge badge-risk badge-${level}`}>
      <Icon name={RISK_ICON[level]} size={12} />
      {prefix ? `${prefix} ` : ''}
      {humanize(level)}
    </span>
  );
}

/** high = solid dot, medium = half dot, low = outlined dot plus a warning icon. */
export function ConfidenceBadge({ level, showLabel = true }) {
  if (!level) return <span className="muted">{DASH}</span>;
  const text = `${humanize(level)} confidence`;
  return (
    <span className={`badge badge-confidence conf-${level}`} title={showLabel ? undefined : text}>
      <svg width="12" height="12" viewBox="0 0 12 12" aria-hidden="true" focusable="false">
        <defs>
          <clipPath id="half-dot-clip">
            <rect x="0" y="0" width="6" height="12" />
          </clipPath>
        </defs>
        {level === 'high' && <circle cx="6" cy="6" r="5" fill="currentColor" />}
        {level === 'medium' && (
          <>
            <circle cx="6" cy="6" r="4.5" fill="none" stroke="currentColor" strokeWidth="1.5" />
            <circle cx="6" cy="6" r="5" fill="currentColor" clipPath="url(#half-dot-clip)" />
          </>
        )}
        {level === 'low' && <circle cx="6" cy="6" r="4.5" fill="none" stroke="currentColor" strokeWidth="1.5" />}
      </svg>
      {level === 'low' && <Icon name="alert" size={12} />}
      {showLabel ? text : <span className="sr-only">{text}</span>}
    </span>
  );
}

export const ASSUMED_TOOLTIP =
  'This value was not in your data. It is an estimate or a default you can edit in Settings.';

export function AssumedBadge({ show = true, text = ASSUMED_TOOLTIP }) {
  if (!show) return null;
  return (
    <Tooltip content={text}>
      <span className="badge badge-assumed">Assumed</span>
    </Tooltip>
  );
}

const STATUS_ICON = { pending: 'info', approved: 'check', rejected: 'x' };
export function StatusBadge({ status }) {
  if (!status) return <span className="muted">{DASH}</span>;
  return (
    <span className={`badge badge-status status-${status}`}>
      <Icon name={STATUS_ICON[status] || 'info'} size={12} />
      {humanize(status)}
    </span>
  );
}

const SEVERITY_ICON = { info: 'info', warning: 'alert', critical: 'critical' };
export function SeverityBadge({ severity }) {
  if (!severity) return <span className="muted">{DASH}</span>;
  return (
    <span className={`badge badge-severity sev-${severity}`}>
      <Icon name={SEVERITY_ICON[severity] || 'info'} size={12} />
      {humanize(severity)}
    </span>
  );
}

export function SeverityIcon({ severity }) {
  return (
    <span className={`sev-icon sev-${severity}`}>
      <Icon name={SEVERITY_ICON[severity] || 'info'} size={18} label={humanize(severity)} />
    </span>
  );
}

const ACTION_TONE = { keep: 'low', discount: 'medium', bundle: 'info', stop_reordering: 'high', review: 'neutral' };
export function ActionChip({ action }) {
  if (!action) return <span className="muted">{DASH}</span>;
  return <span className={`badge badge-action tone-${ACTION_TONE[action] || 'neutral'}`}>{humanize(action)}</span>;
}

export function RoleBadge({ role }) {
  return <span className="badge badge-role">{humanize(role)}</span>;
}
