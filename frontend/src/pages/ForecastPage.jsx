import { useState } from 'react';
import { Link } from 'react-router-dom';
import PageHeader, { LowDataBanner } from '../components/PageHeader.jsx';
import FilterBar from '../components/FilterBar.jsx';
import KpiCard from '../components/KpiCard.jsx';
import ForecastChart from '../components/ForecastChart.jsx';
import ExplainDrawer from '../components/ExplainDrawer.jsx';
import { ConfidenceBadge } from '../components/Badges.jsx';
import { AsyncContent, EmptyState } from '../components/States.jsx';
import Icon from '../components/Icon.jsx';
import * as api from '../api/endpoints.js';
import { useApi } from '../hooks/useApi.js';
import { useFilters } from '../context/FiltersContext.jsx';
import { useAppData } from '../context/AppDataContext.jsx';
import { formatDate, formatDateTime, formatDateWithWeekday, formatNumber, formatPct, formatUnits, isNil } from '../utils/format.js';
import { isWithin } from '../utils/dates.js';

const MAX_HORIZON = 28;

function addDaysIso(iso, days) {
  const d = new Date(`${iso}T00:00:00Z`);
  d.setUTCDate(d.getUTCDate() + days);
  return d.toISOString().slice(0, 10);
}

function todayIso() {
  return new Date().toISOString().slice(0, 10);
}

/** "Forecast from" + "Forecast until": the two choices for where the forecast window sits. */
function ForecastWindow({ lastDate, start, onStart, horizon, onHorizon }) {
  if (!lastDate) return null;
  const today = todayIso();
  const stale = today > addDaysIso(lastDate, 1);
  const startDate = start === 'today' && stale ? today : addDaysIso(lastDate, 1);
  return (
    <>
      <div className="filter">
        <label htmlFor="forecast-from">Forecast from</label>
        <select id="forecast-from" className="input" value={start} onChange={(e) => onStart(e.target.value)}>
          <option value="last_record">Day after last sales record ({addDaysIso(lastDate, 1)})</option>
          <option value="today" disabled={!stale}>Today ({today}){stale ? '' : ' – same as above'}</option>
        </select>
      </div>
      <div className="filter">
        <label htmlFor="forecast-until">Forecast until</label>
        <input
          id="forecast-until"
          type="date"
          className="input"
          value={addDaysIso(startDate, horizon - 1)}
          min={startDate}
          max={addDaysIso(startDate, MAX_HORIZON - 1)}
          onChange={(e) => {
            const days = Math.round((new Date(`${e.target.value}T00:00:00Z`) - new Date(`${startDate}T00:00:00Z`)) / 86400000) + 1;
            if (days >= 1 && days <= MAX_HORIZON) onHorizon(days);
          }}
        />
      </div>
    </>
  );
}

export default function ForecastPage() {
  const { effective, setFilter } = useFilters();
  const { date_max } = useAppData();
  const { store_nbr, family, horizon_days } = effective;
  const [start, setStart] = useState('last_record');
  const [explain, setExplain] = useState(null);
  const result = useApi(() => api.getForecast({ store_nbr, family, horizon_days, start }), [store_nbr, family, horizon_days, start], {
    enabled: store_nbr !== '' && family !== '',
  });

  return (
    <>
      <PageHeader title="Forecast" description="Expected sales, how sure we are, and whether the model beats a simple rule." />
      <FilterBar
        fields={['store_nbr', 'family', 'dates']}
        required
        extra={<ForecastWindow lastDate={date_max} start={start} onStart={setStart} horizon={horizon_days} onHorizon={(days) => setFilter('horizon_days', days)} />}
      />
      <p className="small muted">
        Your sales records end on {date_max || '—'}. <strong>Day after last record</strong> is the period whose accuracy is measured.
        {' '}<strong>Today</strong> forecasts the coming days; the days between your last record and today are estimated by the model.
        Up to {MAX_HORIZON} days can be forecast from either start.
      </p>
      <AsyncContent result={result} loadingLabel="Loading the forecast (the first time, the model trains on your data)..." isEmpty={(d) => !Array.isArray(d.points) || d.points.length === 0} empty={<EmptyState title="No forecast for this selection" text="Try another store, product family or horizon." />}>
        {(data) => <ForecastBody data={data} dateFrom={effective.date_from} dateTo={effective.date_to} onExplain={setExplain} onForecastFromToday={() => setStart('today')} />}
      </AsyncContent>
      <ExplainDrawer target={explain} onClose={() => setExplain(null)} />
    </>
  );
}

function comparisonSentence(m) {
  if (isNil(m.wape) || isNil(m.baseline_wape)) return 'There is not enough data yet to compare the model with the simple rule.';
  if (m.wape < m.baseline_wape) {
    const better = ((m.baseline_wape - m.wape) / m.baseline_wape) * 100;
    return `The model's typical error (${formatPct(m.wape)}) is ${formatPct(better)} smaller than the simple rule's (${formatPct(m.baseline_wape)}), so it is the better guide here.`;
  }
  return `The model is not better than the simple rule for this selection (error ${formatPct(m.wape)} versus ${formatPct(m.baseline_wape)}). Treat this forecast with extra caution.`;
}

function ForecastBody({ data, dateFrom, dateTo, onExplain, onForecastFromToday }) {
  const { storeLabel } = useAppData();
  const unit = data.sales_measure === 'revenue' ? 'in revenue' : 'units';
  const m = data.metrics || {};
  const history = (Array.isArray(data.history) ? data.history : []).filter((h) => isWithin(h.date, dateFrom || null, dateTo || null));
  const points = Array.isArray(data.points) ? data.points : [];
  const holidays = Array.isArray(data.holidays_in_window) ? data.holidays_in_window : [];
  const modelWorse = !isNil(m.wape) && !isNil(m.baseline_wape) && m.wape >= m.baseline_wape;
  const total = (k) => points.reduce((a, p) => a + (Number(p[k]) || 0), 0);

  return (
    <div className="stack-24">
      <LowDataBanner show={data.low_data_warning === true} message={data.data_warning_message} />
      {data.freshness?.forecast_from_today_recommended && !data.freshness?.is_stale && data.start !== 'today' && (
        <div className="banner banner-info" role="note">
          <span>
            Your sales data ends {data.freshness.days_since_latest_record} days before today, so this window starts in the past.{' '}
            <button type="button" className="btn btn-secondary btn-small" onClick={onForecastFromToday}>Forecast from today</button>
          </span>
        </div>
      )}
      {data.freshness?.is_stale && data.start !== 'today' && (
        <div className="row gap-12 wrap">
          <button type="button" className="btn btn-secondary btn-small" onClick={onForecastFromToday}>
            Forecast from today instead
          </button>
          <Link className="btn btn-secondary btn-small" to="/upload?mode=append">Upload newer sales (add to history)</Link>
        </div>
      )}

      <section className="card">
        <div className="card-head">
          <div>
            <h2 className="section-title">
              {storeLabel(data.store_nbr)} · {data.family} · {formatDate(points[0]?.date)} – {formatDate(points[points.length - 1]?.date)}
            </h2>
            <p className="small muted">
              {data.model_name || 'Model'} · generated {formatDateTime(data.generated_at)}
            </p>
          </div>
          <div className="row gap-12 wrap">
            <ConfidenceBadge level={data.confidence_level} />
            <button type="button" className="btn btn-secondary btn-small" onClick={() => onExplain({ store_nbr: data.store_nbr, family: data.family, date: points[0]?.date })}>
              <Icon name="help" /> Why this forecast?
            </button>
          </div>
        </div>
        <p className="forecast-range">
          Likely total: <strong>{formatUnits(total('lower_bound'))} – {formatUnits(total('upper_bound'))}</strong> {unit}
          <span className="muted"> (central estimate about {formatUnits(total('forecast_sales'))}; band from the model's own test-period errors)</span>
        </p>
        <ForecastChart
          history={history}
          points={[...(Array.isArray(data.gap_points) ? data.gap_points : []), ...points]}
          forecastStart={data.forecast_start}
          title={data.start === 'today' ? 'Forecast from today' : 'Sales forecast'}
        />
      </section>

      <section aria-labelledby="accuracy-title">
        <h2 id="accuracy-title" className="section-title">
          How accurate has it been?
        </h2>
        <div className="kpi-grid kpi-grid-4">
          <KpiCard label="Model MAE" value={formatNumber(m.mae, 1)} sub="avg. units off per day" tooltip="Mean absolute error: on average, how many units the forecast missed by each day." />
          <KpiCard label="Model WAPE" value={formatPct(m.wape)} sub="error as % of sales" tooltip="Weighted absolute percentage error: total error divided by total sales. Lower is better." />
          <KpiCard label="Baseline MAE" value={formatNumber(m.baseline_mae, 1)} sub="simple rule" />
          <KpiCard label="Baseline WAPE" value={formatPct(m.baseline_wape)} sub="simple rule" />
        </div>
        <p className={`comparison ${modelWorse ? 'comparison-warn' : ''}`}>
          {modelWorse && <Icon name="alert" />}
          {comparisonSentence(m)}
        </p>
      </section>

      <div className="grid-2-1">
        <section className="card">
          <h2 className="section-title">Forecast by day</h2>
          <div className="table-wrap">
            <table className="table">
              <caption className="sr-only">Forecast range for each day</caption>
              <thead>
                <tr>
                  <th scope="col">Date</th>
                  <th scope="col" className="num">
                    Likely range
                  </th>
                  <th scope="col" className="num">
                    Central estimate
                  </th>
                  <th scope="col" className="num">
                    Baseline
                  </th>
                </tr>
              </thead>
              <tbody>
                {points.map((p) => (
                  <tr key={p.date}>
                    <td>{formatDateWithWeekday(p.date)}</td>
                    <td className="num">
                      {formatUnits(p.lower_bound)} – {formatUnits(p.upper_bound)}
                    </td>
                    <td className="num muted">≈ {formatUnits(p.forecast_sales)}</td>
                    <td className="num muted">{formatUnits(p.baseline_sales)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </section>
        <section className="card">
          <h2 className="section-title">Holidays in this window</h2>
          {holidays.length === 0 ? (
            <p className="muted">No holiday calendar is connected for your business, so holidays are not used by the model.</p>
          ) : (
            <ul className="holiday-list">
              {holidays.map((h) => (
                <li key={`${h.date}-${h.name}`}>
                  <Icon name="calendar" />
                  <div>
                    <strong>{h.name}</strong>
                    <span className="muted small">{formatDate(h.date)}</span>
                  </div>
                </li>
              ))}
            </ul>
          )}
        </section>
      </div>
    </div>
  );
}
