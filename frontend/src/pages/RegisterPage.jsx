import { useEffect, useState } from 'react';
import { Link, useNavigate } from 'react-router-dom';
import AuthLayout from './AuthLayout.jsx';
import { TextField, SelectField, FormError } from '../components/Fields.jsx';
import Icon from '../components/Icon.jsx';
import { useAuth } from '../auth/AuthContext.jsx';
import { validateRegister, passwordChecks } from '../utils/validation.js';
import { errorMessage, fieldErrors } from '../api/client.js';
import * as api from '../api/endpoints.js';

const EMPTY = { full_name: '', email: '', password: '', confirm_password: '', retailer_name: '', country_code: '' };

export default function RegisterPage() {
  const { register } = useAuth();
  const navigate = useNavigate();
  const [values, setValues] = useState(EMPTY);
  const [errors, setErrors] = useState({});
  const [formError, setFormError] = useState(null);
  const [busy, setBusy] = useState(false);
  const [markets, setMarkets] = useState([]);
  const [marketsError, setMarketsError] = useState(null);

  // The brief lists /markets as "any logged in". Before login it may answer 401; then
  // the user types a country code instead (see README, contract question).
  useEffect(() => {
    api
      .getMarkets()
      .then((d) => setMarkets(Array.isArray(d?.markets) ? d.markets : []))
      .catch(() => setMarketsError(true));
  }, []);

  const change = (e) => setValues((v) => ({ ...v, [e.target.name]: e.target.value }));
  const checks = passwordChecks(values.password);

  const submit = async (e) => {
    e.preventDefault();
    if (busy) return;
    const errs = validateRegister(values, markets);
    setErrors(errs);
    setFormError(null);
    if (Object.keys(errs).length) return;
    setBusy(true);
    try {
      const { confirm_password, ...body } = values; // checked in the frontend only
      const user = await register({ ...body, full_name: body.full_name.trim(), email: body.email.trim(), retailer_name: body.retailer_name.trim() });
      if (user) navigate('/upload', { replace: true });
      else navigate('/login', { replace: true, state: { message: 'Your account is ready. Please log in.' } });
    } catch (err) {
      setErrors(fieldErrors(err));
      setFormError(errorMessage(err));
      setBusy(false);
    }
  };

  return (
    <AuthLayout
      title="Create your account"
      subtitle="The first person to register for a business becomes its owner."
      footer={
        <>
          Already have an account? <Link to="/login">Log in</Link>
        </>
      }
    >
      <form onSubmit={submit} noValidate className="form">
        <FormError message={formError} />
        <TextField label="Your name" name="full_name" autoComplete="name" value={values.full_name} onChange={change} error={errors.full_name} maxLength={80} required />
        <TextField label="Email" name="email" type="email" autoComplete="email" value={values.email} onChange={change} error={errors.email} maxLength={254} required />
        <TextField
          label="Password"
          name="password"
          type="password"
          autoComplete="new-password"
          value={values.password}
          onChange={change}
          error={errors.password}
          maxLength={128}
          required
          help={
            <ul className="pw-rules" aria-label="Password rules">
              {checks.map((c) => (
                <li key={c.id} className={c.ok ? 'ok' : ''}>
                  <Icon name={c.ok ? 'check' : 'minus'} size={12} />
                  {c.label}
                  <span className="sr-only">{c.ok ? ' (met)' : ' (not met yet)'}</span>
                </li>
              ))}
            </ul>
          }
        />
        <TextField
          label="Confirm password"
          name="confirm_password"
          type="password"
          autoComplete="new-password"
          value={values.confirm_password}
          onChange={change}
          error={errors.confirm_password}
          maxLength={128}
          required
        />
        <TextField label="Business name" name="retailer_name" autoComplete="organization" value={values.retailer_name} onChange={change} error={errors.retailer_name} maxLength={100} required />
        {markets.length > 0 || !marketsError ? (
          <SelectField
            label="Country"
            name="country_code"
            value={values.country_code}
            onChange={change}
            error={errors.country_code}
            required
            placeholder={markets.length ? 'Choose a country' : 'Loading countries...'}
            options={markets.map((m) => ({ value: m.country_code, label: m.country_name }))}
          />
        ) : (
          <TextField
            label="Country code"
            name="country_code"
            value={values.country_code}
            onChange={(e) => setValues((v) => ({ ...v, country_code: e.target.value.toUpperCase().slice(0, 3) }))}
            error={errors.country_code}
            help="Two-letter country code, for example the one on your business registration."
            required
          />
        )}
        <button type="submit" className="btn btn-primary btn-block" disabled={busy}>
          {busy ? 'Creating account...' : 'Create account'}
        </button>
      </form>
    </AuthLayout>
  );
}
