import { useState } from 'react';
import PageHeader, { Notice } from '../components/PageHeader.jsx';
import { SelectField } from '../components/Fields.jsx';
import { AssumedBadge } from '../components/Badges.jsx';
import { LoadingState, ErrorState, EmptyState } from '../components/States.jsx';
import Icon from '../components/Icon.jsx';
import * as api from '../api/endpoints.js';
import { useFilters } from '../context/FiltersContext.jsx';
import { useAppData } from '../context/AppDataContext.jsx';
import { useScenarios, MAX_SAVED_SCENARIOS } from '../context/ScenarioContext.jsx';
import { validateWhatIf, WHAT_IF_LIMITS } from '../utils/validation.js';
import { fieldErrors } from '../api/client.js';
import { HORIZON_DAYS } from '../utils/constants.js';
import { formatMoney, formatScore, formatUnits, formatNumber, formatPct } from '../utils/format.js';
import { SLOW_REQUEST_MS } from '../config.js';

const DEFAULTS = { price_change_pct: 0, demand_change_pct: 0, supplier_delay_days: 0 };

// better: 'up' = higher is better, 'down' = lower is better, null = neutral.
const METRICS = [
  { key: 'total_forecast_units', label: 'Forecast units', fmt: 'units', better: null },
  { key: 'expected_revenue', label: 'Expected revenue', fmt: 'money', better: 'up' },
  { key: 'expected_profit', label: 'Expected profit', fmt: 'money', better: 'up' },
  { key: 'stockout_risk', label: 'Stockout risk', fmt: 'score', better: 'down' },
  { key: 'overstock_risk', label: 'Overstock risk', fmt: 'score', better: 'down' },
  { key: 'days_of_cover', label: 'Days of cover', fmt: 'units', better: null },
  { key: 'reorder_qty', label: 'Reorder quantity', fmt: 'units', better: null },
];

const SLIDERS = [
  { key: 'price_change_pct', label: 'Price change', unit: '%', help: 'Raise or lower your price.' },
  { key: 'demand_change_pct', label: 'Demand change', unit: '%', help: 'Expect more or fewer shoppers, for example during an event.' },
  { key: 'supplier_delay_days', label: 'Supplier delay', unit: ' days', help: 'Extra days the next delivery may take.' },
];

export default function WhatIfPage() {
  const { effective } = useFilters();
  const { stores, families: allFamilies, familiesForStore, currency_symbol } = useAppData();
  const { saved, save, remove } = useScenarios();
  const [inputs, setInputs] = useState({ store_nbr: effective.store_nbr, family: effective.family, horizon_days: effective.horizon_days, ...DEFAULTS });
  const [errors, setErrors] = useState({});
  const [result, setResult] = useState(null);
  const [runError, setRunError] = useState(null);
  const [busy, setBusy] = useState(false);
  const [slow, setSlow] = useState(false);

  const families = familiesForStore ? familiesForStore(inputs.store_nbr) : allFamilies;
  const fmt = (kind, v) => (kind === 'money' ? formatMoney(v, currency_symbol) : kind === 'score' ? formatScore(v) : formatUnits(v));
  const set = (k, v) => setInputs((s) => ({ ...s, [k]: v }));

  const run = async (e) => {
    e?.preventDefault();
    if (busy) return;
    const errs = validateWhatIf(inputs);
    setErrors(errs);
    if (Object.keys(errs).length) return;
    setBusy(true);
    setRunError(null);
    setSlow(false);
    const timer = setTimeout(() => setSlow(true), SLOW_REQUEST_MS);
    try {
      const body = {
        store_nbr: Number(inputs.store_nbr),
        family: inputs.family,
        horizon_days: Number(inputs.horizon_days),
        price_change_pct: Number(inputs.price_change_pct),
        demand_change_pct: Number(inputs.demand_change_pct),
        supplier_delay_days: Number(inputs.supplier_delay_days),
      };
      const res = await api.runWhatIf(body);
      setResult({ ...res, inputs: body });
    } catch (err) {
      setErrors(fieldErrors(err));
      setRunError(err);
    } finally {
      clearTimeout(timer);
      setBusy(false);
    }
  };

  const reset = () => {
    setInputs((s) => ({ ...s, ...DEFAULTS }));
    setErrors({});
    setResult(null);
    setRunError(null);
  };

  return (
    <>
      <PageHeader title="What-if lab" description="Change one thing and compare the outcome with today's plan." />
      <div className="whatif-grid">
        <form className="card whatif-controls" onSubmit={run} noValidate>
          <h2 className="section-title">Scenario</h2>
          <SelectField
            label="Store"
            value={inputs.store_nbr}
            onChange={(e) => {
              const store = Number(e.target.value);
              set('store_nbr', store);
              const available = familiesForStore ? familiesForStore(store) : allFamilies;
              if (!available.includes(inputs.family) && available.length) set('family', available[0]);
            }}
            options={stores.map((s) => ({ value: s.store_nbr, label: s.label || `Store ${s.store_nbr}` }))}
            error={errors.store_nbr}
          />
          <SelectField label="Product family" value={inputs.family} onChange={(e) => set('family', e.target.value)} options={families.map((f) => ({ value: f, label: f }))} error={errors.family} />
          <SelectField label="Horizon" value={inputs.horizon_days} onChange={(e) => set('horizon_days', Number(e.target.value))} options={HORIZON_DAYS.map((h) => ({ value: h, label: `${h} days` }))} error={errors.horizon_days} />

          {SLIDERS.map((s) => {
            const lim = WHAT_IF_LIMITS[s.key];
            const v = inputs[s.key];
            return (
              <div key={s.key} className={`field slider-field ${errors[s.key] ? 'has-error' : ''}`}>
                <div className="slider-head">
                  <label htmlFor={`sl-${s.key}`} className="field-label">
                    {s.label}
                  </label>
                  <output htmlFor={`sl-${s.key}`} className="slider-value">
                    {Number(v) > 0 && s.unit === '%' ? '+' : ''}
                    {v}
                    {s.unit}
                  </output>
                </div>
                <input
                  id={`sl-${s.key}`}
                  type="range"
                  min={lim.min}
                  max={lim.max}
                  step={lim.step}
                  value={v}
                  onChange={(e) => set(s.key, Number(e.target.value))}
                  aria-describedby={`sl-${s.key}-help`}
                  aria-valuetext={`${v}${s.unit}`}
                />
                <div id={`sl-${s.key}-help`} className="field-help slider-limits">
                  <span>
                    {lim.min}
                    {s.unit}
                  </span>
                  <span>{s.help}</span>
                  <span>
                    {lim.max > 0 && s.unit === '%' ? '+' : ''}
                    {lim.max}
                    {s.unit}
                  </span>
                </div>
                {errors[s.key] && (
                  <div className="field-error" role="alert">
                    {errors[s.key]}
                  </div>
                )}
              </div>
            );
          })}

          <div className="row gap-8">
            <button type="submit" className="btn btn-primary" disabled={busy}>
              {busy ? 'Running...' : 'Run'}
            </button>
            <button type="button" className="btn btn-secondary" onClick={reset} disabled={busy}>
              Reset
            </button>
          </div>
        </form>

        <section className="card whatif-result" aria-live="polite">
          <div className="card-head">
            <h2 className="section-title">Baseline vs scenario</h2>
            {result && <AssumedBadge show={result.is_assumed === true} text="Some inputs, such as how much demand reacts to price, are assumptions, not measured from your data." />}
            {result?.stock_note && <Notice tone="info">{result.stock_note}</Notice>}
          </div>
          {busy && <LoadingState slow={slow} label="Running the scenario..." />}
          {!busy && runError && <ErrorState error={runError} onRetry={run} compact />}
          {!busy && !runError && !result && <EmptyState icon="sliders" title="No scenario yet" text="Move a slider and select Run to compare." />}
          {!busy && result && (
            <>
              <div className="table-wrap">
                <table className="table compare-table">
                  <caption className="sr-only">Baseline compared with scenario</caption>
                  <thead>
                    <tr>
                      <th scope="col">Measure</th>
                      <th scope="col" className="num">
                        Baseline
                      </th>
                      <th scope="col" className="num">
                        Scenario
                      </th>
                      <th scope="col" className="num">
                        Difference
                      </th>
                    </tr>
                  </thead>
                  <tbody>
                    {METRICS.map((m) => {
                      const b = result.baseline?.[m.key];
                      const s = result.scenario?.[m.key];
                      const diff = b != null && s != null ? s - b : null;
                      let tone = 'neutral';
                      if (diff && m.better) tone = (diff > 0) === (m.better === 'up') ? 'good' : 'bad';
                      return (
                        <tr key={m.key}>
                          <th scope="row">{m.label}</th>
                          <td className="num">{fmt(m.fmt, b)}</td>
                          <td className="num">{fmt(m.fmt, s)}</td>
                          <td className={`num diff tone-${tone}`}>
                            {diff == null ? '—' : diff === 0 ? 'No change' : (
                              <>
                                <Icon name={diff > 0 ? 'up' : 'down'} size={12} />
                                {diff > 0 ? '+' : '-'}
                                {fmt(m.fmt, Math.abs(diff))}
                                {tone !== 'neutral' && <span className="sr-only">{tone === 'good' ? ' (better)' : ' (worse)'}</span>}
                              </>
                            )}
                          </td>
                        </tr>
                      );
                    })}
                  </tbody>
                </table>
              </div>
              <p className="small muted">Green means better, red means worse. Grey changes are neither good nor bad on their own.</p>
              <button
                type="button"
                className="btn btn-secondary btn-small"
                onClick={() => save({ label: `${(stores.find((s) => String(s.store_nbr) === String(result.inputs.store_nbr))?.label) || `Store ${result.inputs.store_nbr}`} · ${result.inputs.family}`, inputs: result.inputs, scenario: result.scenario })}
              >
                Save scenario {saved.length >= MAX_SAVED_SCENARIOS ? '(replaces oldest)' : `(${saved.length}/${MAX_SAVED_SCENARIOS})`}
              </button>
            </>
          )}
        </section>
      </div>

      {saved.length > 0 && (
        <section className="card">
          <h2 className="section-title">Saved scenarios</h2>
          <Notice tone="info">Saved scenarios stay until you log out.</Notice>
          <div className="table-wrap">
            <table className="table">
              <thead>
                <tr>
                  <th scope="col">Measure</th>
                  {saved.map((s, i) => (
                    <th key={s.id} scope="col" className="num">
                      <span className="stack-2 align-end">
                        <span>
                          {i + 1}. {s.label}
                        </span>
                        <span className="small muted">
                          Price {formatPct(s.inputs.price_change_pct, { signed: true })}, demand {formatPct(s.inputs.demand_change_pct, { signed: true })}, delay {formatNumber(s.inputs.supplier_delay_days)} d
                        </span>
                        <button type="button" className="link-btn small" onClick={() => remove(s.id)}>
                          Remove
                        </button>
                      </span>
                    </th>
                  ))}
                </tr>
              </thead>
              <tbody>
                {METRICS.map((m) => (
                  <tr key={m.key}>
                    <th scope="row">{m.label}</th>
                    {saved.map((s) => (
                      <td key={s.id} className="num">
                        {fmt(m.fmt, s.scenario?.[m.key])}
                      </td>
                    ))}
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </section>
      )}
    </>
  );
}
