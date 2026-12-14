import Icon from './Icon.jsx';
import Tooltip from './Tooltip.jsx';

/** Large number, label, optional change indicator, optional tooltip. */
export default function KpiCard({ label, value, sub, change, changeTone, tooltip, badge }) {
  return (
    <div className="card kpi-card">
      <div className="kpi-label">
        <span>{label}</span>
        {tooltip && (
          <Tooltip content={tooltip}>
            <Icon name="help" size={14} label={`About ${label}`} />
          </Tooltip>
        )}
      </div>
      <div className="kpi-value">{value}</div>
      {(change || sub || badge) && (
        <div className="kpi-foot">
          {change && (
            <span className={`kpi-change tone-${changeTone || 'neutral'}`}>
              {changeTone === 'good' && <Icon name="up" size={12} />}
              {changeTone === 'bad' && <Icon name="down" size={12} />}
              {change}
            </span>
          )}
          {sub && <span className="muted small">{sub}</span>}
          {badge}
        </div>
      )}
    </div>
  );
}
