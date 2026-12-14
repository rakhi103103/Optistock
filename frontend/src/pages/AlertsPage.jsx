import { useState } from 'react';
import { useNavigate } from 'react-router-dom';
import PageHeader from '../components/PageHeader.jsx';
import Tabs from '../components/Tabs.jsx';
import { SeverityIcon, SeverityBadge } from '../components/Badges.jsx';
import { LoadingState, ErrorState, EmptyState, ErrorBanner } from '../components/States.jsx';
import Icon from '../components/Icon.jsx';
import * as api from '../api/endpoints.js';
import { useList } from '../hooks/useList.js';
import { useFilters } from '../context/FiltersContext.jsx';
import { useAuth } from '../auth/AuthContext.jsx';
import { useToast } from '../context/ToastContext.jsx';
import { errorMessage, ApiError } from '../api/client.js';
import { roleAllowed } from '../utils/roles.js';
import { ROUTE_ROLES } from '../navigation.js';
import { formatDateTime, humanize, formatNumber } from '../utils/format.js';
import { SEVERITIES } from '../utils/constants.js';
import { useAppData } from '../context/AppDataContext.jsx';

// Where each alert type leads.
const TARGET_BY_TYPE = {
  stockout: '/inventory',
  overstock: '/inventory',
  dead_stock: '/dead-stock',
  price: '/pricing',
  reorder: '/reorder',
  demand_change: '/forecast',
  supplier: '/suppliers',
  data_quality: '/upload',
};

export default function AlertsPage() {
  const { user } = useAuth();
  const { storeLabel } = useAppData();
  const { setFilters } = useFilters();
  const toast = useToast();
  const navigate = useNavigate();
  const [severity, setSeverity] = useState('');
  const [readState, setReadState] = useState('false');
  const list = useList(api.getAlerts, { severity, is_read: readState }, { sort_by: 'created_at', sort_dir: 'desc' });
  const items = Array.isArray(list.data?.items) ? list.data.items : [];
  const total = Number(list.data?.total_items) || 0;
  const pages = Math.max(1, Math.ceil(total / list.page_size));

  const open = async (alert) => {
    if (!alert.is_read) {
      try {
        await api.markAlertRead(alert.alert_id);
        list.updateItem((a) => a.alert_id === alert.alert_id, { is_read: true });
      } catch (err) {
        if (!(err instanceof ApiError && err.status === 401)) toast.error(errorMessage(err));
        return;
      }
    }
    let target = TARGET_BY_TYPE[alert.type];
    if (target && !roleAllowed(user, ROUTE_ROLES[target])) target = target === '/upload' ? '/' : null;
    if (target) {
      setFilters({ store_nbr: alert.store_nbr ?? '', family: alert.family ?? '' });
      navigate(target);
    }
  };

  return (
    <>
      <PageHeader title="Alerts" description="Everything that needs attention. Opening an alert marks it as read." />
      <div className="filter-bar">
        <div className="filter">
          <label htmlFor="alert-sev">Severity</label>
          <select id="alert-sev" className="input" value={severity} onChange={(e) => setSeverity(e.target.value)}>
            <option value="">All severities</option>
            {SEVERITIES.map((s) => (
              <option key={s} value={s}>
                {humanize(s)}
              </option>
            ))}
          </select>
        </div>
        <Tabs
          label="Read state"
          value={readState}
          onChange={setReadState}
          options={[
            { value: 'false', label: 'Unread' },
            { value: 'true', label: 'Read' },
            { value: '', label: 'All' },
          ]}
        />
      </div>

      <div className="card">
        {!list.data && list.loading && <LoadingState slow={list.slow} label="Loading alerts..." />}
        {!list.data && !list.loading && list.error && <ErrorState error={list.error} onRetry={list.reload} />}
        {list.data && <ErrorBanner error={list.error} onRetry={list.reload} />}
        {list.data && items.length === 0 && <EmptyState icon="check" title="No alerts here" text={readState === 'false' ? 'You are all caught up.' : 'Try a different filter.'} />}
        {items.length > 0 && (
          <ul className="alert-list">
            {items.map((a) => (
              <li key={a.alert_id} className={`alert-item ${a.is_read ? 'is-read' : ''}`}>
                <button type="button" className="alert-btn" onClick={() => open(a)}>
                  <SeverityIcon severity={a.severity} />
                  <span className="alert-main">
                    <span className="alert-msg">{a.message}</span>
                    <span className="alert-meta small muted">
                      <SeverityBadge severity={a.severity} />
                      <span>{humanize(a.type)}</span>
                      {a.store_nbr != null && <span>{storeLabel(a.store_nbr)}</span>}
                      {a.family && <span>{a.family}</span>}
                      <span>{formatDateTime(a.created_at)}</span>
                    </span>
                  </span>
                  {!a.is_read && <span className="unread-dot" aria-label="Unread" />}
                  <Icon name="right" />
                </button>
              </li>
            ))}
          </ul>
        )}
        {list.data && total > list.page_size && (
          <div className="pager">
            <span className="muted small">{formatNumber(total)} alerts</span>
            <div className="pager-buttons">
              <button type="button" className="btn btn-small btn-secondary" disabled={list.page <= 1} onClick={() => list.setPage(list.page - 1)}>
                Previous
              </button>
              <span className="small">
                Page {list.page} of {pages}
              </span>
              <button type="button" className="btn btn-small btn-secondary" disabled={list.page >= pages} onClick={() => list.setPage(list.page + 1)}>
                Next
              </button>
            </div>
          </div>
        )}
      </div>
    </>
  );
}
