import { useState } from 'react';
import PageHeader from '../components/PageHeader.jsx';
import FilterBar from '../components/FilterBar.jsx';
import DataTable from '../components/DataTable.jsx';
import Tabs from '../components/Tabs.jsx';
import ExplainDrawer from '../components/ExplainDrawer.jsx';
import StockOnHand from '../components/StockOnHand.jsx';
import { RiskBadge, AssumedBadge } from '../components/Badges.jsx';
import * as api from '../api/endpoints.js';
import { useList } from '../hooks/useList.js';
import { useFilters } from '../context/FiltersContext.jsx';
import { useAppData } from '../context/AppDataContext.jsx';
import { formatScore, formatUnits, humanize } from '../utils/format.js';
import { RISK_LEVELS } from '../utils/constants.js';

const TABS = [
  { value: 'stock', label: 'Stock on hand' },
  { value: 'all', label: 'All risks' },
  { value: 'stockout', label: 'Stockout risk' },
  { value: 'overstock', label: 'Overstock risk' },
];

function ScoreCell({ value }) {
  const tone = value >= 67 ? 'high' : value >= 34 ? 'medium' : 'low';
  return (
    <span className="score">
      <span className="score-track" aria-hidden="true">
        <span className={`score-fill fill-${tone}`} style={{ width: `${Math.max(0, Math.min(100, value || 0))}%` }} />
      </span>
      {formatScore(value)}
    </span>
  );
}

export default function InventoryPage() {
  const { filters } = useFilters();
  const { forecast_start, storeLabel } = useAppData();
  const [tab, setTab] = useState('all');
  const [riskLevel, setRiskLevel] = useState('');
  const [explain, setExplain] = useState(null);

  const sortFor = tab === 'overstock' ? 'overstock_risk' : 'stockout_risk';
  const list = useList(
    api.getInventoryRisk,
    // risk_type is a proposed query name, not yet in the contract (see README).
    { store_nbr: filters.store_nbr, family: filters.family, risk_level: riskLevel, risk_type: tab === 'all' || tab === 'stock' ? undefined : tab },
    { sort_by: sortFor, sort_dir: 'desc' }
  );

  const changeTab = (t) => {
    setTab(t);
    list.setSort(t === 'overstock' ? 'overstock_risk' : 'stockout_risk', true, 'desc');
  };

  const columns = [
    { key: 'store_nbr', label: 'Store', render: (r) => storeLabel(r.store_nbr) },
    { key: 'family', label: 'Product family' },
    { key: 'current_stock', label: 'Stock', numeric: true, render: (r) => formatUnits(r.current_stock) },
    { key: 'avg_daily_forecast', label: 'Daily forecast', numeric: true, render: (r) => formatUnits(r.avg_daily_forecast) },
    { key: 'days_of_cover', label: 'Days of cover', numeric: true, render: (r) => formatUnits(r.days_of_cover) },
    {
      key: 'lead_time_days',
      label: 'Lead time (days)',
      numeric: true,
      render: (r) => (
        <span className="cell-with-badge">
          <AssumedBadge show={r.is_assumed === true} />
          {formatUnits(r.lead_time_days)}
        </span>
      ),
    },
    { key: 'safety_stock', label: 'Safety stock', numeric: true, render: (r) => formatUnits(r.safety_stock) },
    { key: 'stockout_risk', label: 'Stockout risk', numeric: true, render: (r) => <ScoreCell value={r.stockout_risk} /> },
    { key: 'overstock_risk', label: 'Overstock risk', numeric: true, render: (r) => <ScoreCell value={r.overstock_risk} /> },
    { key: 'risk_level', label: 'Risk', render: (r) => <RiskBadge level={r.risk_level} /> },
  ];

  return (
    <>
      <PageHeader title="Inventory" description="Stock on hand, and what may run out or pile up. Select a risk row to see why." />
      <FilterBar
        fields={['store_nbr', 'family']}
        extra={
          <div className="filter">
            <label htmlFor="risk-level-filter">Risk level</label>
            <select id="risk-level-filter" className="input" value={riskLevel} onChange={(e) => setRiskLevel(e.target.value)}>
              <option value="">All levels</option>
              {RISK_LEVELS.map((l) => (
                <option key={l} value={l}>
                  {humanize(l)}
                </option>
              ))}
            </select>
          </div>
        }
      />
      <Tabs label="Risk type" options={TABS} value={tab} onChange={changeTab} />
      {tab === 'stock' ? (
        <StockOnHand storeFilter={filters.store_nbr} familyFilter={filters.family} />
      ) : (
      <DataTable
        list={list}
        columns={columns}
        rowKey={(r) => `${r.store_nbr}-${r.family}`}
        caption="Inventory risk by store and product family"
        searchPlaceholder="Search families or stores"
        onRowClick={(r) => setExplain({ store_nbr: r.store_nbr, family: r.family, date: forecast_start })}
        rowLabel={(r) => `${storeLabel(r.store_nbr)}, ${r.family}, ${r.risk_level || 'unknown'} risk. Open explanation.`}
      />
      )}
      <ExplainDrawer target={explain} onClose={() => setExplain(null)} />
    </>
  );
}
