
import { useEffect, useState } from 'react';
import { Link, useNavigate } from 'react-router-dom';
import AuthLayout from './AuthLayout.jsx';
import { TextField, SelectField, FormError } from '../components/Fields.jsx';
import Icon from '../components/Icon.jsx';
import { useAuth } from '../auth/AuthContext.jsx';
import { validateRegister, passwordChecks } from '../utils/validation.js';
import { errorMessage, fieldErrors } from '../api/client.js';
import * as api from '../api/endpoints.js';

const EMPTY = {
  full_name: '',
  email: '',
  password: '',
  confirm_password: '',
  retailer_name: '',
  country_code: '',
};

export default function RegisterPage() {
  const { register } = useAuth();
  const navigate = useNavigate();

  const [values, setValues] = useState(EMPTY);
  const [errors, setErrors] = useState({});
  const [formError, setFormError] = useState(null);
  const [busy, setBusy] = useState(false);

  const [markets, setMarkets] = useState([]);
  const [marketsLoaded, setMarketsLoaded] = useState(false);
  const [marketsError, setMarketsError] = useState(false);

  useEffect(() => {
    let active = true;

    api.getMarkets()
      .then((data) => {
        if (!active) return;

        const availableMarkets = Array.isArray(data?.markets)
          ? data.markets
          : [];

        setMarkets(availableMarkets);
        setMarketsError(availableMarkets.length === 0);
      })
      .catch(() => {
        if (!active) return;
        setMarketsError(true);
      })
      .finally(() => {
        if (active) setMarketsLoaded(true);
      });

    return () => {
      active = false;
    };
  }, []);

  const change = (e) => {
    const { name, value } = e.target;

    setValues((previous) => ({
      ...previous,
      [name]: name === 'country_code' ? value.toUpperCase() : value,
    }));
  };

  const checks = passwordChecks(values.password);

  const submit = async (e) => {
    e.preventDefault();

    if (busy) return;

    const validationErrors = validateRegister(values, markets);

    setErrors(validationErrors);
    setFormError(null);

    if (Object.keys(validationErrors).length > 0) return;

    setBusy(true);

    try {
      const { confirm_password, ...body } = values;

      const user = await register({
        ...body,
        full_name: body.full_name.trim(),
        email: body.email.trim(),
        retailer_name: body.retailer_name.trim(),
        country_code: body.country_code.trim().toUpperCase(),
      });

      if (user) {
        navigate('/upload', { replace: true });
      } else {
        navigate('/login', {
          replace: true,
          state: {
            message: 'Your account is ready. Please log in.',
          },
        });
      }
    } catch (error) {
      setErrors(fieldErrors(error));
      setFormError(errorMessage(error));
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

        <TextField
          label="Your name"
          name="full_name"
          autoComplete="name"
          value={values.full_name}
          onChange={change}
          error={errors.full_name}
          maxLength={80}
          required
        />

        <TextField
          label="Email"
          name="email"
          type="email"
          autoComplete="email"
          value={values.email}
          onChange={change}
          error={errors.email}
          maxLength={254}
          required
        />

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
              {checks.map((check) => (
                <li
                  key={check.id}
                  className={check.ok ? 'ok' : ''}
                >
                  <Icon
                    name={check.ok ? 'check' : 'minus'}
                    size={12}
                  />
                  {check.label}
                  <span className="sr-only">
                    {check.ok ? ' (met)' : ' (not met yet)'}
                  </span>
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

        <TextField
          label="Business name"
          name="retailer_name"
          autoComplete="organization"
          value={values.retailer_name}
          onChange={change}
          error={errors.retailer_name}
          maxLength={100}
          required
        />

        {!marketsLoaded ? (
          <SelectField
            label="Country"
            name="country_code"
            value=""
            onChange={change}
            required
            placeholder="Loading countries..."
            options={[]}
          />
        ) : marketsError ? (
          <TextField
            label="Country code"
            name="country_code"
            value={values.country_code}
            onChange={change}
            error={errors.country_code}
            help="Enter your two-letter country code, for example IN for India."
            maxLength={2}
            required
          />
        ) : (
          <SelectField
            label="Country"
            name="country_code"
            value={values.country_code}
            onChange={change}
            error={errors.country_code}
            required
            placeholder="Choose a country"
            options={markets.map((market) => ({
              value: market.country_code,
              label: market.country_name,
            }))}
          />
        )}

        <button
          type="submit"
          className="btn btn-primary btn-block"
          disabled={busy || !marketsLoaded}
        >
          {busy ? 'Creating account...' : 'Create account'}
        </button>
      </form>
    </AuthLayout>
  );
}
