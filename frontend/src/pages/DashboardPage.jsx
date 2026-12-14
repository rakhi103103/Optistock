
import { Link } from 'react-router-dom';
import PageHeader, { Notice } from '../components/PageHeader.jsx';
import FilterBar from '../components/FilterBar.jsx';
import KpiCard from '../components/KpiCard.jsx';
import ForecastChart from '../components/ForecastChart.jsx';
import { AsyncContent, EmptyState } from '../components/States.jsx';
import Icon from '../components/Icon.jsx';
import * as api from '../api/endpoints.js';
import { useApi } from '../hooks/useApi.js';
import { useFilters } from '../context/FiltersContext.jsx';
import { useAppData } from '../context/AppDataContext.jsx';
import { formatNumber, formatPct, formatUnits } from '../utils/format.js';

export default function DashboardPage() {
  // '' means "all": the default dashboard is the whole business.
  const { filters } = useFilters();
  const { store_nbr, family } = filters;

  // ML forecast (shared trained run) + business summary.
  const result = useApi(
    () => api.getDashboardSummary({ store_nbr, family }),
    [store_nbr, family]
  );

  // New business-specific inventory intelligence.
  const metrics = useApi(
    () => api.getBusinessMetrics(),
    [],
    { enabled: true }
  );

  // Load alerts after business metrics refresh their current risk signals.
  const alerts = useApi(
    () => api.getAlerts({ page: 1, page_size: 5, refresh: false }),
    [metrics.data?.upload_id],
    { enabled: !metrics.loading && !metrics.error }
  );

  return (
    <>
      <PageHeader
        title="Dashboard"
        description="Your sales forecasts and business overview."
      />

      <FilterBar fields={['store_nbr', 'family']} />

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
  const { storeLabel } = useAppData();
  const k = data.kpis || {};
  const summary = data.business_summary || {};
  const unit = data.sales_measure === 'revenue' ? 'revenue' : 'units';
  const selection = `${storeLabel(store_nbr)} · ${family || 'All products'}`;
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
      ? (summary.sales_available ? 'Unavailable' : 'Not connected')
      : formatter(value);

  const businessValue = (value, isAvailable) => {
    if (metricsLoading) return 'Analysing...';
    if (metricsError) return 'Unavailable';
    if (!isAvailable || value === null || value === undefined) {
      return 'Not connected';
    }
    return formatNumber(value);
  };

  const riskCounts = metrics?.kpis || {};

  return (
    <div className="stack-24">

      {summary.freshness && !summary.freshness.is_stale && summary.freshness.days_since_latest_record > 1 && (
        <Notice tone="info">
          {`Sales data runs to ${summary.freshness.latest_record_date} (${summary.freshness.days_since_latest_record} days ago). Forecasts and stock risk start today; the ${summary.freshness.days_since_latest_record - 1} day(s) in between are model estimates.`}
        </Notice>
      )}
      {summary.freshness?.is_stale && (
        <Notice tone="warning">
          {data.forecast_from_today
            ? `Your latest sales record is from ${summary.freshness.latest_record_date} (${summary.freshness.days_since_latest_record} days ago). The forecast below starts today; the days in between are model estimates. Upload newer sales (Upload data → add to existing history) for better accuracy.`
            : summary.freshness.message}
        </Notice>
      )}

      <section className="kpi-grid" aria-label="Key figures">

        <KpiCard
          label="Forecast, next 14 days"
          value={available(
            k.total_forecast_next_14d,
            (value) => `≈ ${formatUnits(value)}`
          )}
          sub={`${data.forecast_from_today ? 'From today' : 'After your last sales record'} · ${unit} · ${selection}`}
          tooltip="Sum of the HistGradientBoostingRegressor forecast for the next 14 days."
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
          sub={k.baseline_wape_latest != null ? `Baseline ${formatPct(k.baseline_wape_latest)} · lower is better` : 'Lower is better'}
          tooltip="Weighted absolute percentage error on the last 16 days, which the model did not see during training."
        />

        <KpiCard
          label="Stock on hand"
          value={summary.inventory_items ? formatUnits(summary.inventory_units) : 'Not connected'}
          sub={summary.inventory_items ? `${formatNumber(summary.inventory_items)} store-product items` : 'Upload a stock snapshot'}
        />

      </section>

      <div className="grid-2-1">

        <section className="card">

          <div className="card-head">
            <h2 className="section-title">
              Sales and forecast · {selection}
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
              forecastStart={data.forecast_start}
            />
          ) : (
            <EmptyState
              title={summary.sales_available ? 'Forecast unavailable for this selection' : 'No sales history uploaded yet'}
              text={data.forecast_error?.message || summary.message || 'Choose another store or product.'}
            />
          )}

          <p className="small muted">
            Last 60 days of your uploaded sales and the next 14 days forecast by the trained model. All figures come from your business's own data.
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

            {alertsLoading || metricsLoading ? (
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
                    {alert.family && <span className="small muted">{alert.family}{alert.store_nbr != null ? ` · ${storeLabel(alert.store_nbr)}` : ''}</span>}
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
              <p className="muted small">Analysing stock against the forecast (the first time, the model trains on your data)...</p>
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
