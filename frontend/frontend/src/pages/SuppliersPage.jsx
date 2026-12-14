import { useState } from 'react';
import { ResponsiveContainer, BarChart, Bar, XAxis, YAxis, CartesianGrid, Tooltip, Cell } from 'recharts';
import PageHeader from '../components/PageHeader.jsx';
import DataTable from '../components/DataTable.jsx';
import ChartAlternative from '../components/ChartAlternative.jsx';
import { RiskBadge, AssumedBadge } from '../components/Badges.jsx';
import * as api from '../api/endpoints.js';
import { useList } from '../hooks/useList.js';
import { formatPct, formatNumber, humanize } from '../utils/format.js';
import { RISK_LEVELS } from '../utils/constants.js';
import { token } from '../utils/tokens.js';

const toneFor = (pct) => (pct >= 90 ? '--color-low' : pct >= 80 ? '--color-medium' : '--color-high');

export default function SuppliersPage() {
  const [riskLevel, setRiskLevel] = useState('');
  const list = useList(api.getSuppliers, { risk_level: riskLevel }, { sort_by: 'on_time_rate_pct', sort_dir: 'asc' });
  const items = Array.isArray(list.data?.items) ? list.data.items : [];

  const columns = [
    {
      key: 'supplier_name',
      label: 'Supplier',
      render: (r) => (
        <span className="cell-with-badge cell-left">
          {r.supplier_name || r.supplier_id}
          <AssumedBadge show={r.is_assumed === true} />
        </span>
      ),
    },
    { key: 'avg_lead_time_days', label: 'Avg. lead time (days)', numeric: true, render: (r) => formatNumber(r.avg_lead_time_days, 1) },
    { key: 'lead_time_std_days', label: 'Variation (± days)', numeric: true, render: (r) => formatNumber(r.lead_time_std_days, 1) },
    { key: 'on_time_rate_pct', label: 'On time', numeric: true, render: (r) => formatPct(r.on_time_rate_pct) },
    { key: 'products_count', label: 'Products', numeric: true, render: (r) => formatNumber(r.products_count) },
    { key: 'delivery_count', label: 'Deliveries', numeric: true, render: (r) => formatNumber(r.delivery_count) },
    { key: 'risk_level', label: 'Risk', render: (r) => <RiskBadge level={r.risk_level} /> },
  ];

  const chartData = [...items].filter((s) => s.on_time_rate_pct != null).sort((a, b) => a.on_time_rate_pct - b.on_time_rate_pct);
  const worst = chartData[0];

  return (
    <>
      <PageHeader title="Supplier risk" description="Which suppliers cause delays." />
      <div className="filter-bar">
        <div className="filter">
          <label htmlFor="supplier-risk">Risk level</label>
          <select id="supplier-risk" className="input" value={riskLevel} onChange={(e) => setRiskLevel(e.target.value)}>
            <option value="">All levels</option>
            {RISK_LEVELS.map((l) => (
              <option key={l} value={l}>
                {humanize(l)}
              </option>
            ))}
          </select>
        </div>
      </div>

      {chartData.length > 0 && (
        <section className="card">
          <h2 className="section-title">On-time delivery rate</h2>
          <figure className="chart">
            <div style={{ width: '100%', height: Math.max(180, chartData.length * 40) }} aria-hidden="true">
              <ResponsiveContainer>
                <BarChart data={chartData} layout="vertical" margin={{ top: 4, right: 24, left: 8, bottom: 4 }}>
                  <CartesianGrid stroke={token('--color-border')} strokeDasharray="2 4" horizontal={false} />
                  <XAxis type="number" domain={[0, 100]} tickFormatter={(v) => `${v}%`} tick={{ fontSize: 12 }} />
                  <YAxis type="category" dataKey="supplier_name" width={150} tick={{ fontSize: 12 }} />
                  <Tooltip formatter={(v) => [formatPct(v), 'On time']} />
                  <Bar dataKey="on_time_rate_pct" radius={[0, 4, 4, 0]} isAnimationActive={false}>
                    {chartData.map((s) => (
                      <Cell key={s.supplier_id} fill={token(toneFor(s.on_time_rate_pct))} />
                    ))}
                  </Bar>
                </BarChart>
              </ResponsiveContainer>
            </div>
            <figcaption>
              <ChartAlternative summary={worst ? `Lowest on-time rate on this page: ${worst.supplier_name} at ${formatPct(worst.on_time_rate_pct)}.` : null} />
            </figcaption>
          </figure>
        </section>
      )}

      <DataTable list={list} columns={columns} rowKey={(r) => r.supplier_id} caption="Supplier delivery performance" searchPlaceholder="Search suppliers" />
    </>
  );
}
