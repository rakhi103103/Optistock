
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

  // Existing ML forecast and performance data.
  const result = useApi(
    () => api.getDashboardSummary({ store_nbr, family }),
    [store_nbr, family],
    { enabled: store_nbr !== '' && family !== '' }
  );

  // New business-specific inventory intelligence.
  const metrics = useApi(
    () => api.getBusinessMetrics(),
    [],
    { enabled: true }
  );

  // Load alerts after business metrics refresh their current risk signals.
  const alerts = useApi(
    () => api.getAlerts({ page: 1, page_size: 5 }),
    [metrics.data?.upload_id],
    { enabled: !metrics.loading && !metrics.error }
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
            metrics={metrics.data}
            metricsLoading={metrics.loading}
            metricsError={metrics.error}
            alerts={alerts.data?.items || []}
            alertsLoading={alerts.loading}
            store_nbr={store_nbr}
            family={family}
          />
        )}
      </AsyncContent>
    </>
  );
}

function DashboardBody({
  data,
  metrics,
  metricsLoading,
  metricsError,
  alerts,
  alertsLoading,
  store_nbr,
  family
}) {
  const k = data.kpis || {};
  const businessKpis = metrics?.kpis || {};
  const availability = metrics?.availability || {};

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

  const businessValue = (value, isAvailable) => {
    if (metricsLoading) return 'Loading...';
    if (metricsError) return 'Unavailable';
    if (!isAvailable || value === null || value === undefined) {
      return 'Not connected';
    }
    return formatNumber(value);
  };

  const riskCounts = metrics?.kpis || {};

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
          value={businessValue(
            businessKpis.stockout_risk_items,
            availability.stockout_calculation_available
          )}
          sub="Business inventory and forecast"
        />

        <KpiCard
          label="Overstock risk"
          value={businessValue(
            businessKpis.overstock_risk_items,
            availability.overstock_calculation_available
          )}
          sub="Stock coverage above threshold"
        />

        <KpiCard
          label="Dead stock"
          value={businessValue(
            businessKpis.dead_stock_items,
            availability.dead_stock_calculation_available
          )}
          sub="Unsold stock based on uploaded sales history"
        />

        <KpiCard
          label="Pending decisions"
          value={metricsLoading
            ? 'Loading...'
            : metricsError
              ? 'Unavailable'
              : formatNumber(businessKpis.pending_decisions ?? 0)}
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
            Historical sales and forecasts use the authenticated business upload. Inventory, risk and pricing metrics are scoped to this business.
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

            {alertsLoading ? (
              <p className="small muted">Refreshing business alerts...</p>
            ) : alerts.length ? (
              <div className="stack-12">
                {alerts.map((alert) => (
                  <div className="stack-4" key={alert.alert_id}>
                    <div className="row space-between wrap gap-8">
                      <strong>{alert.title}</strong>
                      <span className={`badge badge-${alert.severity === 'critical' ? 'high' : alert.severity === 'warning' ? 'medium' : 'low'}`}>{alert.severity || 'info'}</span>
                    </div>
                    <p className="small muted">{alert.message}</p>
                    {alert.family && <span className="small muted">{alert.family}{alert.store_nbr != null ? ` · Store ${alert.store_nbr}` : ''}</span>}
                  </div>
                ))}
              </div>
            ) : (
              <EmptyState icon="check" title="No active alerts" text="No current stock or dead-stock alerts are supported by the latest uploaded data." />
            )}

          </section>

          <section className="card">

            <h2 className="section-title">
              Items by risk level
            </h2>

            {metricsLoading ? (
              <p className="muted small">Loading inventory risk...</p>
            ) : metricsError ? (
              <p className="muted small">
                Could not load business inventory risk.
              </p>
            ) : !availability.stockout_calculation_available ? (
              <p className="muted small">
                Upload valid inventory stock and sales history to calculate risk.
              </p>
            ) : (
              <div className="stack-8">
                <p className="small">
                  High risk: {formatNumber(riskCounts.high_stockout_risk_items ?? 0)}
                </p>
                <p className="small">
                  Medium risk: {formatNumber(riskCounts.medium_stockout_risk_items ?? 0)}
                </p>
                <p className="small">
                  Low risk: {formatNumber(riskCounts.low_stock_risk_items ?? 0)}
                </p>
              </div>
            )}

            <Link to="/inventory" className="link-btn">
              Open inventory risk <Icon name="right" />
            </Link>

          </section>

        </div>
      </div>
    </div>
  );
}
