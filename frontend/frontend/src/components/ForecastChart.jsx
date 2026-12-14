import { useMemo } from 'react';
import { ResponsiveContainer, ComposedChart, Area, Line, XAxis, YAxis, CartesianGrid, Tooltip, Legend, ReferenceLine } from 'recharts';
import ChartAlternative from './ChartAlternative.jsx';
import { formatShortDate, formatDate, formatUnits, isNil } from '../utils/format.js';
import { token } from '../utils/tokens.js';

/**
 * History (solid line), forecast (forecast colour), the band between lower_bound and
 * upper_bound (light), baseline (dashed grey). Hover shows exact values.
 * Accepts history [{date, actual_sales}] and points [{date, forecast_sales, lower_bound, upper_bound, baseline_sales}].
 */
export default function ForecastChart({ history = [], points = [], height = 320, title = 'Sales forecast', showBaseline = true, forecastStart: startOverride = null }) {
  const colors = {
    actual: token('--color-primary'),
    forecast: token('--color-forecast'),
    baseline: token('--color-baseline'),
    grid: token('--color-border'),
    text: token('--color-text-muted'),
  };

  const { data, hasBand, hasBaseline, forecastStart } = useMemo(() => {
    const byDate = new Map();
    const get = (date) => {
      if (!byDate.has(date)) byDate.set(date, { date });
      return byDate.get(date);
    };
    for (const h of history || []) {
      if (!h || !h.date) continue;
      get(h.date).actual = isNil(h.actual_sales) ? null : h.actual_sales;
    }
    let band = false;
    let base = false;
    for (const p of points || []) {
      if (!p || !p.date) continue;
      const row = get(p.date);
      row.forecast = isNil(p.forecast_sales) ? null : p.forecast_sales;
      if (!isNil(p.lower_bound) && !isNil(p.upper_bound)) {
        row.band = [p.lower_bound, p.upper_bound];
        row.lower = p.lower_bound;
        row.upper = p.upper_bound;
        band = true;
      }
      if (!isNil(p.baseline_sales)) {
        row.baseline = p.baseline_sales;
        base = true;
      }
    }
    const rows = [...byDate.values()].sort((a, b) => a.date.localeCompare(b.date));
    const first = (points || []).find((p) => p && p.date);
    return { data: rows, hasBand: band, hasBaseline: base && showBaseline, forecastStart: startOverride || (first ? first.date : null) };
  }, [history, points, showBaseline, startOverride]);

  const summary = useMemo(() => {
    const fc = (points || []).filter((p) => p && !isNil(p.forecast_sales) && (!forecastStart || p.date >= forecastStart));
    if (!fc.length) return 'No forecast values are available for this selection.';
    const total = (k) => fc.reduce((a, p) => a + (Number(p[k]) || 0), 0);
    const hist = (history || []).filter((h) => h && !isNil(h.actual_sales));
    const histText = hist.length
      ? ` History shows ${hist.length} days, averaging ${formatUnits(hist.reduce((a, h) => a + h.actual_sales, 0) / hist.length)} units a day.`
      : '';
    const range = hasBand ? ` Likely total between ${formatUnits(total('lower_bound'))} and ${formatUnits(total('upper_bound'))} units` : ` Expected total about ${formatUnits(total('forecast_sales'))} units`;
    return `${title}: ${fc.length} days from ${formatDate(fc[0].date)} to ${formatDate(fc[fc.length - 1].date)}.${range}.${histText}`;
  }, [points, history, hasBand, title, forecastStart]);

  if (!data.length) return <p className="muted">No data to chart.</p>;

  return (
    <figure className="chart">
      <div style={{ width: '100%', height }} aria-hidden="true">
        <ResponsiveContainer>
          <ComposedChart data={data} margin={{ top: 8, right: 12, bottom: 0, left: 0 }}>
            <CartesianGrid stroke={colors.grid} strokeDasharray="2 4" vertical={false} />
            <XAxis dataKey="date" tickFormatter={formatShortDate} tick={{ fontSize: 12, fill: colors.text }} minTickGap={24} stroke={colors.grid} />
            <YAxis tickFormatter={(v) => formatUnits(v)} tick={{ fontSize: 12, fill: colors.text }} width={56} stroke={colors.grid} />
            <Tooltip content={<ForecastTooltip />} />
            <Legend wrapperStyle={{ fontSize: 12 }} />
            {hasBand && <Area type="monotone" dataKey="band" name="Likely range" stroke="none" fill={colors.forecast} fillOpacity={0.14} isAnimationActive={false} />}
            <Line type="monotone" dataKey="actual" name="Actual sales" stroke={colors.actual} strokeWidth={2} dot={false} connectNulls={false} isAnimationActive={false} />
            <Line type="monotone" dataKey="forecast" name="Forecast" stroke={colors.forecast} strokeWidth={2} dot={false} isAnimationActive={false} />
            {hasBaseline && (
              <Line type="monotone" dataKey="baseline" name="Baseline (simple rule)" stroke={colors.baseline} strokeWidth={2} strokeDasharray="6 4" dot={false} isAnimationActive={false} />
            )}
            {forecastStart && <ReferenceLine x={forecastStart} stroke={colors.text} strokeDasharray="3 3" label={{ value: 'Forecast starts', fontSize: 11, fill: colors.text, position: 'insideTopLeft' }} />}
          </ComposedChart>
        </ResponsiveContainer>
      </div>
      <figcaption>
        <ChartAlternative
          summary={summary}
          rows={data}
          columns={[
            { key: 'date', label: 'Date', render: (r) => formatDate(r.date) },
            { key: 'actual', label: 'Actual', numeric: true, render: (r) => formatUnits(r.actual) },
            ...(hasBand ? [{ key: 'range', label: 'Forecast range', numeric: true, render: (r) => (r.band ? `${formatUnits(r.lower)} – ${formatUnits(r.upper)}` : '—') }] : []),
            { key: 'forecast', label: 'Forecast', numeric: true, render: (r) => formatUnits(r.forecast) },
            ...(hasBaseline ? [{ key: 'baseline', label: 'Baseline', numeric: true, render: (r) => formatUnits(r.baseline) }] : []),
          ]}
        />
      </figcaption>
    </figure>
  );
}

function ForecastTooltip({ active, payload, label }) {
  if (!active || !payload || !payload.length) return null;
  const row = payload[0].payload;
  return (
    <div className="chart-tooltip">
      <strong>{formatDate(label)}</strong>
      {!isNil(row.actual) && <div>Actual: {formatUnits(row.actual)}</div>}
      {!isNil(row.forecast) && <div>Forecast: {formatUnits(row.forecast)}</div>}
      {row.band && (
        <div>
          Likely range: {formatUnits(row.lower)} – {formatUnits(row.upper)}
        </div>
      )}
      {!isNil(row.baseline) && <div>Baseline: {formatUnits(row.baseline)}</div>}
    </div>
  );
}
