import { useState } from 'react';
import PageHeader from '../components/PageHeader.jsx';
import FilterBar from '../components/FilterBar.jsx';
import DataTable from '../components/DataTable.jsx';
import Tabs from '../components/Tabs.jsx';
import ExplainDrawer from '../components/ExplainDrawer.jsx';
import DecisionControl from '../components/DecisionControl.jsx';
import { ConfidenceBadge, AssumedBadge } from '../components/Badges.jsx';
import * as api from '../api/endpoints.js';
import { useList } from '../hooks/useList.js';
import { useApi } from '../hooks/useApi.js';
import { useDecision } from '../hooks/useDecision.js';
import { useFilters } from '../context/FiltersContext.jsx';
import { useAppData } from '../context/AppDataContext.jsx';
import { useAuth } from '../auth/AuthContext.jsx';
import { can } from '../utils/roles.js';
import { formatDate, formatUnits, formatNumber } from '../utils/format.js';

export const STATUS_TABS = [
  { value: '', label: 'All' },
  { value: 'pending', label: 'Pending' },
  { value: 'approved', label: 'Approved' },
  { value: 'rejected', label: 'Rejected' },
];

export default function ReorderPage() {
  const { user } = useAuth();
  const { filters } = useFilters();
  const { forecast_start, storeLabel } = useAppData();
  const [status, setStatus] = useState('pending');
  const [explain, setExplain] = useState(null);
  const canDecide = can(user, 'decide_reorder');

  const list = useList(api.getReorderRecommendations, { store_nbr: filters.store_nbr, family: filters.family, status }, { sort_by: 'reorder_date', sort_dir: 'asc' });
  // How many are pending (independent of the selected tab).
  const pending = useApi(() => api.getReorderRecommendations({ store_nbr: filters.store_nbr, family: filters.family, status: 'pending', page: 1, page_size: 1 }), [
    filters.store_nbr,
    filters.family,
    list.data,
  ]);
  const decide = useDecision(api.decideReorder, list);

  const columns = [
    { key: 'store_nbr', label: 'Store', render: (r) => storeLabel(r.store_nbr) },
    { key: 'family', label: 'Product family' },
    {
      key: 'reorder_qty',
      label: 'Order quantity',
      numeric: true,
      render: (r) => (
        <span className="stack-2 align-end">
          <strong>{formatUnits(r.reorder_qty)}</strong>
          {r.pack_size ? <span className="small muted">{formatNumber(r.reorder_qty / r.pack_size)} packs of {r.pack_size}</span> : null}
        </span>
      ),
    },
    { key: 'reorder_date', label: 'Order by', render: (r) => formatDate(r.reorder_date) },
    { key: 'expected_stockout_date', label: 'May run out', render: (r) => formatDate(r.expected_stockout_date) },
    { key: 'confidence_level', label: 'Confidence', render: (r) => <ConfidenceBadge level={r.confidence_level} /> },
    {
      key: 'reason',
      label: 'Why',
      sortable: false,
      className: 'cell-reason',
      render: (r) => (
        <span>
          {r.reason || '—'} <AssumedBadge show={r.is_assumed === true} />
        </span>
      ),
    },
    { key: 'status', label: 'Decision', sortable: false, render: (r) => <DecisionControl item={r} canDecide={canDecide} onDecide={(d, n) => decide(r, d, n)} /> },
  ];

  const pendingCount = pending.data?.total_items;

  return (
    <>
      <PageHeader
        title="Reorder recommendations"
        description={canDecide ? 'How much to order and when. Approve or reject each suggestion.' : 'How much to order and when. Your role can view these but not decide.'}
      />
      <FilterBar fields={['store_nbr', 'family']} />
      <div className="row space-between wrap gap-12">
        <Tabs
          label="Status"
          value={status}
          onChange={setStatus}
          options={STATUS_TABS.map((t) => (t.value === 'pending' ? { ...t, count: pendingCount } : t))}
        />
        {pendingCount !== undefined && (
          <p className="muted small" aria-live="polite">
            {formatNumber(pendingCount)} waiting for a decision
          </p>
        )}
      </div>
      <DataTable
        list={list}
        columns={columns}
        rowKey={(r) => r.recommendation_id}
        caption="Reorder recommendations"
        searchPlaceholder="Search recommendations"
        onRowClick={(r) => setExplain({ store_nbr: r.store_nbr, family: r.family, date: forecast_start })}
        rowLabel={(r) => `${storeLabel(r.store_nbr)}, ${r.family}, order ${r.reorder_qty}. Open explanation.`}
        emptyTitle={status === 'pending' ? 'Nothing waiting for a decision' : 'No recommendations'}
      />
      <ExplainDrawer target={explain} onClose={() => setExplain(null)} />
    </>
  );
}
