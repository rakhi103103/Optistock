import { useState } from 'react';
import PageHeader, { Notice } from '../components/PageHeader.jsx';
import { TextField, SelectField, FormError } from '../components/Fields.jsx';
import * as api from '../api/endpoints.js';
import { useAppData } from '../context/AppDataContext.jsx';
import { useAuth } from '../auth/AuthContext.jsx';
import { useToast } from '../context/ToastContext.jsx';
import { can } from '../utils/roles.js';
import { validateAssumptions, ASSUMPTION_LIMITS } from '../utils/validation.js';
import { errorMessage, fieldErrors } from '../api/client.js';

const FIELDS = [
  { key: 'default_lead_time_days', label: 'Default lead time (days)', affects: 'Used for reorder timing when your data has no lead time for a product.', step: 1 },
  { key: 'safety_stock_days', label: 'Safety stock (days)', affects: 'Extra days of stock kept to absorb surprises. Raises reorder quantities.', step: 1 },
  { key: 'min_margin_pct', label: 'Minimum margin (%)', affects: 'The lowest margin a recommended price may leave. Sets the floor of the price range.', step: 0.5 },
  { key: 'max_price_change_pct', label: 'Maximum price change (%)', affects: 'The largest price move allowed in one recommendation.', step: 0.5 },
];

export default function SettingsPage() {
  const { user } = useAuth();
  const { assumptions, setAssumptions, markets } = useAppData();
  const toast = useToast();
  const canEdit = can(user, 'edit_assumptions');
  const [values, setValues] = useState(() => ({ ...assumptions }));
  const [errors, setErrors] = useState({});
  const [formError, setFormError] = useState(null);
  const [busy, setBusy] = useState(false);

  // Currencies come from the markets endpoint, never from code.
  const currencies = [...new Map(markets.map((m) => [m.currency_code, m])).values()];

  const change = (key) => (e) => setValues((v) => ({ ...v, [key]: e.target.value }));
  const changeCurrency = (e) => {
    const m = currencies.find((c) => c.currency_code === e.target.value);
    setValues((v) => ({ ...v, currency_code: e.target.value, currency_symbol: m?.currency_symbol ?? '' }));
  };

  const submit = async (e) => {
    e.preventDefault();
    if (busy || !canEdit) return;
    const errs = validateAssumptions(values);
    setErrors(errs);
    setFormError(null);
    if (Object.keys(errs).length) return;
    setBusy(true);
    try {
      const body = {
        default_lead_time_days: Number(values.default_lead_time_days),
        safety_stock_days: Number(values.safety_stock_days),
        min_margin_pct: Number(values.min_margin_pct),
        max_price_change_pct: Number(values.max_price_change_pct),
        currency_code: values.currency_code,
        currency_symbol: values.currency_symbol,
      };
      const saved = await api.updateAssumptions(body);
      setAssumptions(saved || body);
      setValues({ ...(saved || body) });
      toast.success('Settings saved. New recommendations will use these values.');
    } catch (err) {
      setErrors(fieldErrors(err));
      setFormError(errorMessage(err)); // 403 keeps the form values as they were
    } finally {
      setBusy(false);
    }
  };

  return (
    <>
      <PageHeader title="Settings and assumptions" description="Default values the system uses when your data does not include them." />
      {!canEdit && <Notice tone="info">Your role can view these settings but not change them.</Notice>}
      <form className="card settings-form" onSubmit={submit} noValidate>
        <FormError message={formError} />
        <fieldset disabled={!canEdit || busy}>
          <legend className="sr-only">Assumptions</legend>
          <div className="settings-grid">
            {FIELDS.map((f) => {
              const lim = ASSUMPTION_LIMITS[f.key];
              return (
                <TextField
                  key={f.key}
                  label={f.label}
                  type="number"
                  inputMode="decimal"
                  min={lim.min}
                  max={lim.max}
                  step={f.step}
                  value={values[f.key] ?? ''}
                  onChange={change(f.key)}
                  error={errors[f.key]}
                  help={`${f.affects} Allowed: ${lim.min} to ${lim.max}.`}
                  required
                />
              );
            })}
            <SelectField
              label="Currency"
              value={values.currency_code ?? ''}
              onChange={changeCurrency}
              error={errors.currency_code}
              placeholder="Choose a currency"
              options={currencies.map((c) => ({ value: c.currency_code, label: `${c.currency_code} (${c.currency_symbol})` }))}
              help="Shown on every price and money value across the app."
              required
            />
          </div>
        </fieldset>
        {canEdit && (
          <div className="row gap-8">
            <button type="submit" className="btn btn-primary" disabled={busy}>
              {busy ? 'Saving...' : 'Save'}
            </button>
            <button type="button" className="btn btn-ghost" disabled={busy} onClick={() => { setValues({ ...assumptions }); setErrors({}); setFormError(null); }}>
              Discard changes
            </button>
          </div>
        )}
      </form>
    </>
  );
}
