
import { Link } from 'react-router-dom';
import PageHeader from '../components/PageHeader.jsx';
import FilterBar from '../components/FilterBar.jsx';
import KpiCard from '../components/KpiCard.jsx';
import ForecastChart from '../components/ForecastChart.jsx';
import { AsyncContent, EmptyState } from '../components/States.jsx';
import Icon from '../components/Icon.jsx';
import * as api from '../api/endpoints.js';
import { useApi } from '../hooks/useApi.js';
import { useFilters } from '../context/FiltersContext.jsx';
import { formatNumber, formatPct, formatUnits } from '../utils/format.js';

export default function DashboardPage() {
  const { effective } = useFilters();
  const { store_nbr, family } = effective;

  const result = useApi(
    () => api.getDashboardSummary({ store_nbr, family }),
    [store_nbr, family],
    { enabled: store_nbr !== '' && family !== '' }
  );

  return (
    <>
      <PageHeader
        title="Dashboard"
        description="Your sales forecasts and business overview."
      />

      <FilterBar fields={['store_nbr', 'family']} required />

      <AsyncContent
        result={result}
        loadingLabel="Loading your dashboard..."
      >
        {(data) => (
          <DashboardBody
            data={data}
            store_nbr={store_nbr}
            family={family}
          />
        )}
      </AsyncContent>
    </>
  );
}

function DashboardBody({ data, store_nbr, family }) {
  const k = data.kpis || {};

  const series = Array.isArray(data.forecast_series)
    ? data.forecast_series
    : [];

  const history = series
    .filter(
      (point) =>
        point.actual_sales !== null &&
        point.actual_sales !== undefined
    )
    .map(({ date, actual_sales }) => ({
      date,
      actual_sales,
    }));

  const points = series
    .filter(
      (point) =>
        point.forecast_sales !== null &&
        point.forecast_sales !== undefined
    )
    .map(
      ({
        date,
        forecast_sales,
        lower_bound,
        upper_bound,
      }) => ({
        date,
        forecast_sales,
        lower_bound,
        upper_bound,
      })
    );

  const available = (value, formatter) =>
    value === null || value === undefined
      ? 'Not connected'
      : formatter(value);

  return (
    <div className="stack-24">

      <section className="kpi-grid" aria-label="Key figures">

        <KpiCard
          label="Forecast, next 14 days"
          value={available(
            k.total_forecast_next_14d,
            (value) => `≈ ${formatUnits(value)}`
          )}
          sub={`Forecast sales · Store ${store_nbr} · ${family}`}
          tooltip="Estimated sales from the forecasting model."
        />

        <KpiCard
          label="Stockout risk"
          value={available(k.stockout_risk_items, formatNumber)}
          sub="Requires current stock records"
        />

        <KpiCard
          label="Overstock risk"
          value={available(k.overstock_risk_items, formatNumber)}
          sub="Requires current stock records"
        />

        <KpiCard
          label="Dead stock"
          value={available(k.dead_stock_items, formatNumber)}
          sub="Requires inventory records"
        />

        <KpiCard
          label="Pending decisions"
          value={available(k.pending_decisions, formatNumber)}
          sub="Reorder and pricing decisions"
        />

        <KpiCard
          label="Forecast error (WAPE)"
          value={available(k.wape_latest, formatPct)}
          sub="Lower is better"
          tooltip="Forecast error calculated against historical backtest sales."
        />

      </section>

      <div className="grid-2-1">

        <section className="card">

          <div className="card-head">
            <h2 className="section-title">
              Sales and forecast · Store {store_nbr} · {family}
            </h2>

            <Link to="/forecast" className="link-btn">
              Full forecast <Icon name="right" />
            </Link>
          </div>

          {series.length > 0 ? (
            <ForecastChart
              history={history}
              points={points}
              height={280}
              showBaseline={false}
            />
          ) : (
            <EmptyState title="No sales data for this selection" />
          )}

          <p className="small muted">
            Historical sales and forecast values use the Favorita sample
            dataset. They are not live business inventory figures.
          </p>

        </section>

        <div className="stack-24">

          <section className="card">

            <div className="card-head">
              <h2 className="section-title">Top alerts</h2>

              <Link to="/alerts" className="link-btn">
                All alerts <Icon name="right" />
              </Link>
            </div>

            <EmptyState
              icon="info"
              title="Live alerts not connected yet"
              text="Alerts will be available after business inventory data is connected."
            />

          </section>

          <section className="card">

            <h2 className="section-title">
              Items by risk level
            </h2>

            <p className="muted small">
              Inventory risk counts are not available yet.
              Uploading and processing current stock records is
              required before these figures can be calculated.
            </p>

            <Link to="/inventory" className="link-btn">
              Open inventory risk <Icon name="right" />
            </Link>

          </section>

        </div>
      </div>
    </div>
  );
}
