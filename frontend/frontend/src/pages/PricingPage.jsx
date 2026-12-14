import { useState } from 'react';
import PageHeader, { Notice } from '../components/PageHeader.jsx';
import FilterBar from '../components/FilterBar.jsx';
import DataTable from '../components/DataTable.jsx';
import Tabs from '../components/Tabs.jsx';
import RangeBar from '../components/RangeBar.jsx';
import DecisionControl from '../components/DecisionControl.jsx';
import { ConfidenceBadge, AssumedBadge } from '../components/Badges.jsx';
import * as api from '../api/endpoints.js';
import { useList } from '../hooks/useList.js';
import { useDecision } from '../hooks/useDecision.js';
import { useFilters } from '../context/FiltersContext.jsx';
import { useAppData } from '../context/AppDataContext.jsx';
import { useAuth } from '../auth/AuthContext.jsx';
import { can } from '../utils/roles.js';
import { formatMoney, formatPct } from '../utils/format.js';
import { STATUS_TABS } from './ReorderPage.jsx';

export default function PricingPage() {
  const { user } = useAuth();
  const { filters } = useFilters();
  const { currency_symbol, storeLabel } = useAppData();
  const [status, setStatus] = useState('pending');
  const canDecide = can(user, 'decide_pricing');

  const list = useList(api.getPricingRecommendations, { store_nbr: filters.store_nbr, family: filters.family, status }, { sort_by: 'current_margin_pct', sort_dir: 'asc' });
  const decide = useDecision(api.decidePricing, list);
  const money = (v) => formatMoney(v, currency_symbol);

  const columns = [
    { key: 'store_nbr', label: 'Store', render: (r) => storeLabel(r.store_nbr) },
    { key: 'family', label: 'Product family' },
    { key: 'current_price', label: 'Current', numeric: true, render: (r) => money(r.current_price) },
    {
      key: 'recommended_price',
      label: 'Recommended',
      numeric: true,
      render: (r) => {
        const up = r.recommended_price > r.current_price;
        return <strong className={up ? 'text-low' : 'text-forecast'}>{money(r.recommended_price)}</strong>;
      },
    },
    { key: 'unit_cost', label: 'Unit cost', numeric: true, render: (r) => money(r.unit_cost) },
    {
      key: 'range',
      label: 'Allowed range',
      sortable: false,
      className: 'cell-range',
      render: (r) => <RangeBar min={r.min_allowed_price} max={r.max_allowed_price} current={r.current_price} recommended={r.recommended_price} symbol={currency_symbol} />,
    },
    {
      key: 'new_margin_pct',
      label: 'Margin',
      numeric: true,
      render: (r) => (
        <span className="nowrap">
          {formatPct(r.current_margin_pct)} → <strong>{formatPct(r.new_margin_pct)}</strong>
        </span>
      ),
    },
    {
      key: 'expected_demand_change_pct',
      label: 'Demand change',
      numeric: true,
      render: (r) => (
        <span className="cell-with-badge">
          <AssumedBadge show={r.is_assumed === true} text="Based on an assumed price sensitivity, not measured from your data." />
          {formatPct(r.expected_demand_change_pct, { signed: true })}
        </span>
      ),
    },
    { key: 'confidence_level', label: 'Confidence', render: (r) => <ConfidenceBadge level={r.confidence_level} /> },
    { key: 'reason', label: 'Why', sortable: false, className: 'cell-reason', render: (r) => r.reason || '—' },
    { key: 'status', label: 'Decision', sortable: false, render: (r) => <DecisionControl item={r} canDecide={canDecide} onDecide={(d, n) => decide(r, d, n)} /> },
  ];

  return (
    <>
      <PageHeader
        title="Pricing recommendations"
        description={canDecide ? 'Suggested prices inside your cost and margin limits. A recommended price is never below cost.' : 'Suggested prices inside your cost and margin limits. Only the account owner can approve prices.'}
      />
      <Notice tone="info">
        Prices are calculated from your <strong>actual unit cost</strong>, target margin and maximum price change (Settings). Demand elasticity is not estimated from your data, so no demand change is claimed.
      </Notice>
      <FilterBar fields={['store_nbr', 'family']} />
      <Tabs label="Status" value={status} onChange={setStatus} options={STATUS_TABS} />
      <div className="legend-inline small muted" aria-hidden="true">
        <span>
          <span className="range-key key-allowed" /> allowed range
        </span>
        <span>
          <span className="range-key key-current" /> current
        </span>
        <span>
          <span className="range-key key-recommended" /> recommended
        </span>
      </div>
      <DataTable list={list} columns={columns} rowKey={(r) => r.recommendation_id} caption="Pricing recommendations" searchPlaceholder="Search prices" />
    </>
  );
}
