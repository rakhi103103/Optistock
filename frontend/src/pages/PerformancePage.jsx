import { useState } from 'react';
import { ResponsiveContainer, LineChart, Line, BarChart, Bar, XAxis, YAxis, CartesianGrid, Tooltip, Legend } from 'recharts';
import PageHeader from '../components/PageHeader.jsx';
import KpiCard from '../components/KpiCard.jsx';
import ChartAlternative from '../components/ChartAlternative.jsx';
import { AsyncContent } from '../components/States.jsx';
import Icon from '../components/Icon.jsx';
import * as api from '../api/endpoints.js';
import { useApi } from '../hooks/useApi.js';
import { useAppData } from '../context/AppDataContext.jsx';
import { formatDate, formatShortDate, formatNumber, formatPct, formatUnits, isNil } from '../utils/format.js';
import { token } from '../utils/tokens.js';

const FEATURE_NAMES = {
  lag_21: 'Sales 3 weeks earlier', lag_28: 'Sales 4 weeks earlier', roll_mean_28: '28-day average (16+ days ago)',
  roll_mean_7: '7-day average (16+ days ago)', dow_mean_4w: 'Same-weekday average', lag_364: 'Same day last year',
  weekday: 'Day of week', month: 'Month', day_of_month: 'Day of month', store_code: 'Store', family_code: 'Product',
  onpromotion: 'Promotion', current_price: 'Selling price', price_ratio: 'Price vs usual price', unit_cost: 'Unit cost',
  pack_size: 'Pack size', product_category_code: 'Category', is_national_holiday: 'Holiday',
};

export default function PerformancePage() {
  const { families } = useAppData();
  const [family, setFamily] = useState('');
  const result = useApi(() => api.getPerformance({ family: family || undefined }), [family]);

  return (
    <>
      <PageHeader title="Model performance" description="How good the forecasts really are, measured on a period the model never saw." />
      <div className="filter-bar">
        <div className="filter">
          <label htmlFor="perf-family">Product family</label>
          <select id="perf-family" className="input" value={family} onChange={(e) => setFamily(e.target.value)}>
            <option value="">All families</option>
            {families.map((f) => (
              <option key={f} value={f}>
                {f}
              </option>
            ))}
          </select>
        </div>
      </div>
      <AsyncContent result={result} loadingLabel="Loading performance...">
        {(data) => <PerformanceBody data={data} />}
      </AsyncContent>
    </>
  );
}

function PerformanceBody({ data }) {
  const s = data.summary || {};
  const series = Array.isArray(data.series) ? data.series : [];
  const byFamily = (Array.isArray(data.by_family) ? data.by_family : []).filter((f) => !isNil(f.wape)).sort((a, b) => b.wape - a.wape);
  const better = !isNil(s.improvement_pct) && s.improvement_pct > 0;
  const importance = Array.isArray(data.feature_importance) ? data.feature_importance : [];
  const q = data.data_quality || {};
  const c = { actual: token('--color-primary'), forecast: token('--color-forecast'), baseline: token('--color-baseline'), grid: token('--color-border'), high: token('--color-high'), medium: token('--color-medium') };

  return (
    <div className="stack-24">
      <section className="kpi-grid" aria-label="Accuracy summary">
        <KpiCard label="Model MAE" value={formatNumber(s.mae, 2)} sub="per product, store and day" />
        <KpiCard label="Model WAPE" value={formatPct(s.wape)} sub="error as % of sales" />
        <KpiCard label="Baseline MAE" value={formatNumber(s.baseline_mae, 2)} sub="28-day average rule" />
        <KpiCard label="Baseline WAPE" value={formatPct(s.baseline_wape)} sub="simple rule" />
        <KpiCard
          label="Improvement"
          value={formatPct(s.improvement_pct, { signed: true })}
          change={better ? 'better than the simple rule' : 'not better than the simple rule'}
          changeTone={better ? 'good' : 'bad'}
        />
        <KpiCard label="Test period" value={<span className="kpi-value-small">{formatDate(s.test_start)} – {formatDate(s.test_end)}</span>} sub={`${series.length} days`} />
      </section>

      <section className="card help-card">
        <h2 className="section-title">
          <Icon name="help" /> What these numbers mean
        </h2>
        <p>
          <strong>MAE (mean absolute error)</strong> is how many units the forecast missed by, on an average day. If MAE is 40, a typical day's forecast was about 40
          units too high or too low.
        </p>
        <p>
          <strong>WAPE (weighted absolute percentage error)</strong> is the total miss as a share of total sales. A WAPE of 12% means the forecast was off by 12 units for
          every 100 sold. Lower is better.
        </p>
        <p>
          The <strong>baseline</strong> is a simple rule anyone could use without a model. If the model does not beat it, we say so.
        </p>
      </section>

      <section className="card">
        <h2 className="section-title">Actual vs forecast over the test period</h2>
        <figure className="chart">
          <div style={{ width: '100%', height: 300 }} aria-hidden="true">
            <ResponsiveContainer>
              <LineChart data={series} margin={{ top: 8, right: 12, bottom: 0, left: 0 }}>
                <CartesianGrid stroke={c.grid} strokeDasharray="2 4" vertical={false} />
                <XAxis dataKey="date" tickFormatter={formatShortDate} tick={{ fontSize: 12 }} minTickGap={24} />
                <YAxis tickFormatter={formatUnits} tick={{ fontSize: 12 }} width={64} />
                <Tooltip labelFormatter={formatDate} formatter={(v, n) => [formatUnits(v), n]} />
                <Legend wrapperStyle={{ fontSize: 12 }} />
                <Line dataKey="actual_sales" name="Actual" stroke={c.actual} strokeWidth={2} dot={false} isAnimationActive={false} />
                <Line dataKey="forecast_sales" name="Forecast" stroke={c.forecast} strokeWidth={2} dot={false} isAnimationActive={false} />
                <Line dataKey="baseline_sales" name="Baseline" stroke={c.baseline} strokeWidth={2} strokeDasharray="6 4" dot={false} isAnimationActive={false} />
              </LineChart>
            </ResponsiveContainer>
          </div>
          <figcaption>
            <ChartAlternative
              summary={`Over ${series.length} test days the forecast's typical error was ${formatPct(s.wape)}, compared with ${formatPct(s.baseline_wape)} for the simple rule.`}
              rows={series}
              columns={[
                { key: 'date', label: 'Date', render: (r) => formatDate(r.date) },
                { key: 'actual_sales', label: 'Actual', numeric: true, render: (r) => formatUnits(r.actual_sales) },
                { key: 'forecast_sales', label: 'Forecast', numeric: true, render: (r) => formatUnits(r.forecast_sales) },
                { key: 'baseline_sales', label: 'Baseline', numeric: true, render: (r) => formatUnits(r.baseline_sales) },
              ]}
            />
          </figcaption>
        </figure>
      </section>

      <div className="grid-2-1">
        <section className="card">
          <h2 className="section-title">Which inputs matter most (held-out test)</h2>
          {importance.length === 0 ? (
            <p className="muted">Feature importance is not available for this run.</p>
          ) : (
            <div className="table-wrap">
              <table className="table">
                <caption className="sr-only">Permutation importance of model inputs</caption>
                <thead>
                  <tr><th scope="col">Input</th><th scope="col" className="num">Error increase when shuffled</th></tr>
                </thead>
                <tbody>
                  {importance.slice(0, 10).map((f) => (
                    <tr key={f.feature}>
                      <td>{FEATURE_NAMES[f.feature] || f.feature}</td>
                      <td className="num">{formatNumber(f.importance, 3)}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
          <p className="small muted">Permutation importance: how much the test MAE grows when one input is randomly shuffled. Inputs used: {(data.features_used || []).length}.</p>
        </section>
        <section className="card">
          <h2 className="section-title">Data used for this model</h2>
          <ul className="stack-4 small">
            <li>History: {formatDate(q.history_start)} – {formatDate(q.history_end)} ({formatNumber(q.calendar_days)} days)</li>
            <li>{formatNumber(q.stores)} store(s) · {formatNumber(q.products)} product(s) · {formatNumber(q.series)} series</li>
            <li>Training rows: {formatNumber(s.training_rows)} · test rows: {formatNumber(s.evaluation_rows)}</li>
            <li>Zero-sales days filled: {formatNumber(q.zero_filled_days)}</li>
            {!isNil(s.band_coverage_pct) && <li>Forecast band captured {formatPct(s.band_coverage_pct)} of test-day actuals</li>}
            <li>Measure: {data.sales_measure === 'revenue' ? 'revenue' : 'units sold'}</li>
          </ul>
          {(data.warnings || []).length > 0 && <p className="small muted">{data.warnings.join(' ')}</p>}
        </section>
      </div>

      {byFamily.length > 0 && (
        <section className="card">
          <h2 className="section-title">Error (WAPE) by product family, worst first</h2>
          <figure className="chart">
            <div style={{ width: '100%', height: Math.max(160, byFamily.length * 30) }} aria-hidden="true">
              <ResponsiveContainer>
                <BarChart data={byFamily} layout="vertical" margin={{ top: 4, right: 24, left: 8, bottom: 4 }}>
                  <CartesianGrid stroke={c.grid} strokeDasharray="2 4" horizontal={false} />
                  <XAxis type="number" tickFormatter={(v) => `${v}%`} tick={{ fontSize: 12 }} />
                  <YAxis type="category" dataKey="family" width={140} tick={{ fontSize: 11 }} />
                  <Tooltip formatter={(v) => [formatPct(v), 'WAPE']} />
                  <Bar dataKey="wape" fill={c.forecast} radius={[0, 4, 4, 0]} isAnimationActive={false} />
                </BarChart>
              </ResponsiveContainer>
            </div>
            <figcaption>
              <ChartAlternative
                summary={`Hardest to forecast: ${byFamily[0].family} (${formatPct(byFamily[0].wape)}). Easiest: ${byFamily[byFamily.length - 1].family} (${formatPct(byFamily[byFamily.length - 1].wape)}).`}
                rows={byFamily}
                columns={[
                  { key: 'family', label: 'Product family' },
                  { key: 'wape', label: 'WAPE', numeric: true, render: (r) => formatPct(r.wape) },
                ]}
              />
            </figcaption>
          </figure>
        </section>
      )}
    </div>
  );
}
