import { useState } from 'react';
import PageHeader from '../components/PageHeader.jsx';
import FilterBar from '../components/FilterBar.jsx';
import DataTable from '../components/DataTable.jsx';
import { ActionChip } from '../components/Badges.jsx';
import * as api from '../api/endpoints.js';
import { useList } from '../hooks/useList.js';
import { useFilters } from '../context/FiltersContext.jsx';
import { useAppData } from '../context/AppDataContext.jsx';
import { formatUnits, humanize } from '../utils/format.js';
import { SUGGESTED_ACTIONS } from '../utils/constants.js';

export default function DeadStockPage() {
  const { filters } = useFilters();
  const { storeLabel } = useAppData();
  const [action, setAction] = useState('');
  const list = useList(api.getDeadStock, { store_nbr: filters.store_nbr, family: filters.family, suggested_action: action }, { sort_by: 'days_since_last_sale', sort_dir: 'desc' });

  const columns = [
    { key: 'store_nbr', label: 'Store', render: (r) => storeLabel(r.store_nbr) },
    { key: 'family', label: 'Product family' },
    { key: 'days_since_last_sale', label: 'Days since last sale', numeric: true, render: (r) => formatUnits(r.days_since_last_sale) },
    { key: 'avg_daily_sales_90d', label: 'Avg. daily sales (90 days)', numeric: true, render: (r) => formatUnits(r.avg_daily_sales_90d) },
    { key: 'current_stock', label: 'Stock', numeric: true, render: (r) => formatUnits(r.current_stock) },
    { key: 'suggested_action', label: 'Suggested action', render: (r) => <ActionChip action={r.suggested_action} /> },
    { key: 'reason', label: 'Why', sortable: false, className: 'cell-reason', render: (r) => r.reason || '—' },
  ];

  return (
    <>
      <PageHeader title="Dead stock" description="Slow-moving products and what to do about them." />
      <FilterBar
        fields={['store_nbr', 'family']}
        extra={
          <div className="filter">
            <label htmlFor="action-filter">Suggested action</label>
            <select id="action-filter" className="input" value={action} onChange={(e) => setAction(e.target.value)}>
              <option value="">All actions</option>
              {SUGGESTED_ACTIONS.map((a) => (
                <option key={a} value={a}>
                  {humanize(a)}
                </option>
              ))}
            </select>
          </div>
        }
      />
      <DataTable list={list} columns={columns} rowKey={(r) => `${r.store_nbr}-${r.family}`} caption="Slow-moving products" searchPlaceholder="Search slow movers" emptyTitle="No slow movers" emptyText="Nothing matches. That is usually good news." />
    </>
  );
}
