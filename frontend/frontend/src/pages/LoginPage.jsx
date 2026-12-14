import { useState } from 'react';
import { Link, useLocation, useNavigate } from 'react-router-dom';
import AuthLayout from './AuthLayout.jsx';
import { TextField, FormError } from '../components/Fields.jsx';
import Icon from '../components/Icon.jsx';
import { useAuth } from '../auth/AuthContext.jsx';
import { validateLogin } from '../utils/validation.js';
import { errorMessage, fieldErrors, ApiError } from '../api/client.js';

export default function LoginPage() {
  const { login } = useAuth();
  const navigate = useNavigate();
  const location = useLocation();
  const from = location.state?.from || '/';
  const sessionMessage = location.state?.message;

  const [values, setValues] = useState({ email: '', password: '' });
  const [errors, setErrors] = useState({});
  const [formError, setFormError] = useState(null);
  const [busy, setBusy] = useState(false);

  const change = (e) => setValues((v) => ({ ...v, [e.target.name]: e.target.value }));

  const submit = async (e) => {
    e.preventDefault();
    if (busy) return;
    const errs = validateLogin(values);
    setErrors(errs);
    setFormError(null);
    if (Object.keys(errs).length) return;
    setBusy(true);
    try {
      await login({ email: values.email.trim(), password: values.password });
      navigate(from, { replace: true });
    } catch (err) {
      setErrors(fieldErrors(err));
      setFormError(err instanceof ApiError && err.status === 401 ? 'The email or password is not correct.' : err?.message && err.status === 403 ? err.message : errorMessage(err));
      setBusy(false);
    }
  };

  return (
    <AuthLayout
      title="Log in"
      subtitle="Welcome back. Enter your details to continue."
      footer={
        <>
          New to OptiStock? <Link to="/register">Create an account</Link>
        </>
      }
    >
      {sessionMessage && (
        <div className="banner banner-warning" role="status">
          <Icon name="info" /> <span>{sessionMessage}</span>
        </div>
      )}
      <form onSubmit={submit} noValidate className="form">
        <FormError message={formError} />
        <TextField label="Email" name="email" type="email" autoComplete="email" value={values.email} onChange={change} error={errors.email} maxLength={254} required />
        <TextField
          label="Password"
          name="password"
          type="password"
          autoComplete="current-password"
          value={values.password}
          onChange={change}
          error={errors.password}
          maxLength={128}
          required
        />
        <button type="submit" className="btn btn-primary btn-block" disabled={busy} aria-busy={busy || undefined}>
          {busy ? (
            <>
              <span className="spinner spinner-small" aria-hidden="true" /> Logging in...
            </>
          ) : (
            'Log in'
          )}
        </button>
      </form>
    </AuthLayout>
  );
}
