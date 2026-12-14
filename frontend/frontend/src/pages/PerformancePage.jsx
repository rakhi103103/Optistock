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
  horizon: 'Days ahead', rm7_o: 'Last 7 days average', rm28_o: 'Last 28 days average', rm91_o: 'Last 91 days average',
  nz28_o: 'Share of days with a sale', lag_dow_o: 'Same weekday, latest week', dow4_o: 'Same weekday, last 4 weeks',
  product_rm28_o: 'Product level across stores', store_rm28_o: 'Store level', expanding_mean: 'Long-run average',
  roll_mean_56: '56-day average (16+ days ago)', roll_mean_91: '91-day average (16+ days ago)',
  nonzero_rate_28: 'Sale frequency (16+ days ago)', product_level_28: 'Product level (16+ days ago)',
  store_level_28: 'Store level (16+ days ago)', category_level_28: 'Category level (16+ days ago)',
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
  const allFamilies = (Array.isArray(data.by_family) ? data.by_family : []).filter((f) => !isNil(f.wape)).sort((a, b) => b.wape - a.wape);
  const byFamily = allFamilies.slice(0, 15);
  const better = !isNil(s.improvement_pct) && s.improvement_pct > 0;
  const importance = Array.isArray(data.feature_importance) ? data.feature_importance : [];
  const q = data.data_quality || {};
  const sparse = !isNil(s.noise_floor_wape) && !isNil(s.mean_daily_units_per_series) && s.mean_daily_units_per_series < 1.5;
  const c = { actual: token('--color-primary'), forecast: token('--color-forecast'), baseline: token('--color-baseline'), grid: token('--color-border'), high: token('--color-high'), medium: token('--color-medium') };

  return (
    <div className="stack-24">
      <section className="kpi-grid" aria-label="Accuracy summary">
        <KpiCard label="Model MAE" value={formatNumber(s.mae, 2)} sub="per product, store and day" />
        <KpiCard label="Model WAPE" value={formatPct(s.wape)} sub="error as % of sales" />
        <KpiCard label="Baseline MAE" value={formatNumber(s.baseline_mae, 2)} sub="last-28-day average rule" />
        <KpiCard label="Baseline WAPE" value={formatPct(s.baseline_wape)} sub="simple rule" />
        <KpiCard
          label="Improvement"
          value={formatPct(s.improvement_pct, { signed: true })}
          change={better ? 'better than the simple rule' : 'not better than the simple rule'}
          changeTone={better ? 'good' : 'bad'}
        />
        <KpiCard label="Test period" value={<span className="kpi-value-small">{formatDate(s.test_start)} – {formatDate(s.test_end)}</span>} sub={`${series.length} days`} />
        {!isNil(s.period_wape) && (
          <KpiCard
            label="16-day demand error"
            value={formatPct(s.period_wape)}
            sub={`Baseline ${formatPct(s.baseline_period_wape)} · total per product & store`}
            tooltip="Error of each product/store's total demand over the 16 test days. This is what reorder quantities depend on."
          />
        )}
      </section>

      {sparse && (
        <section className="card help-card">
          <h2 className="section-title"><Icon name="info" /> Why daily error is high for your data</h2>
          <p>
            Your products sell about <strong>{formatNumber(s.mean_daily_units_per_series, 2)} units per product, store and day</strong>.
            At that level most days are 0 or 1 sale, so day-by-day error is dominated by chance. Even a perfect forecast of the true
            demand rate would score a daily WAPE of about <strong>{formatPct(s.noise_floor_wape)}</strong>. The model's {formatPct(s.wape)} should be judged against that limit, not against 0%.
          </p>
          <p>
            For stock decisions the total over a period matters more: over 16 days the model's demand error is <strong>{formatPct(s.period_wape)}</strong>
            {' '}versus {formatPct(s.baseline_period_wape)} for the simple rule. More history (a year or more) and forecasting at a higher level
            (for example product category) give the model more signal to learn from.
          </p>
        </section>
      )}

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
            {s.model_configuration && <li>Configuration chosen on validation data: {s.model_configuration.replaceAll('_', ' ')}{s.slow_mover_rule ? ' + slow-mover rule' : ''}</li>}
          </ul>
          {(data.warnings || []).length > 0 && <p className="small muted">{data.warnings.join(' ')}</p>}
        </section>
      </div>

      {byFamily.length > 0 && (
        <section className="card">
          <h2 className="section-title">Error (WAPE) by product family, worst first{allFamilies.length > byFamily.length ? ` (15 of ${allFamilies.length})` : ''}</h2>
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
                summary={`Hardest to forecast: ${allFamilies[0].family} (${formatPct(allFamilies[0].wape)}). Easiest: ${allFamilies[allFamilies.length - 1].family} (${formatPct(allFamilies[allFamilies.length - 1].wape)}).`}
                rows={allFamilies}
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
