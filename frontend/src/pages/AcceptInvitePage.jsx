import { useEffect, useState } from 'react';
import { Link, useNavigate, useSearchParams } from 'react-router-dom';
import AuthLayout from './AuthLayout.jsx';
import { TextField, FormError } from '../components/Fields.jsx';
import { LoadingState } from '../components/States.jsx';
import { useAuth } from '../auth/AuthContext.jsx';
import { errorMessage, fieldErrors } from '../api/client.js';
import * as api from '../api/endpoints.js';

/** Join an existing business from an owner's invitation link. */
export default function AcceptInvitePage() {
  const [params] = useSearchParams();
  const token = params.get('token') || params.get('invite') || '';
  const { acceptInvite } = useAuth();
  const navigate = useNavigate();
  const [invitation, setInvitation] = useState(null);
  const [loadError, setLoadError] = useState(null);
  const [values, setValues] = useState({ full_name: '', password: '', confirm_password: '' });
  const [errors, setErrors] = useState({});
  const [formError, setFormError] = useState(null);
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    let active = true;
    if (!token) {
      setLoadError('This invitation link is incomplete. Ask the business owner for a new link.');
      return undefined;
    }
    api.getInvitation(token)
      .then((data) => active && setInvitation(data))
      .catch((error) => active && setLoadError(errorMessage(error)));
    return () => { active = false; };
  }, [token]);

  const change = (e) => setValues((v) => ({ ...v, [e.target.name]: e.target.value }));

  const submit = async (e) => {
    e.preventDefault();
    if (busy) return;
    const errs = {};
    if (values.full_name.trim().length < 2) errs.full_name = 'Enter your full name.';
    if (values.password.length < 8) errs.password = 'Use at least 8 characters.';
    if (values.password !== values.confirm_password) errs.confirm_password = 'Passwords do not match.';
    setErrors(errs);
    setFormError(null);
    if (Object.keys(errs).length) return;
    setBusy(true);
    try {
      await acceptInvite({ token, full_name: values.full_name.trim(), password: values.password });
      navigate('/', { replace: true });
    } catch (error) {
      setErrors(fieldErrors(error));
      setFormError(errorMessage(error));
      setBusy(false);
    }
  };

  return (
    <AuthLayout
      title="Join your team on OptiStock"
      subtitle={invitation ? `${invitation.retailer_name || 'A business'} invited ${invitation.email} as ${invitation.role}.` : 'Checking your invitation...'}
      footer={<>Already have an account? <Link to="/login">Log in</Link></>}
    >
      {!invitation && !loadError && <LoadingState label="Checking your invitation..." />}
      {loadError && <FormError message={loadError} />}
      {invitation && (
        <form onSubmit={submit} noValidate className="form">
          <FormError message={formError} />
          <TextField label="Email" name="email" value={invitation.email} disabled readOnly />
          <TextField label="Your name" name="full_name" autoComplete="name" value={values.full_name} onChange={change} error={errors.full_name} maxLength={80} required />
          <TextField label="Password" name="password" type="password" autoComplete="new-password" value={values.password} onChange={change} error={errors.password} maxLength={128} required />
          <TextField label="Confirm password" name="confirm_password" type="password" autoComplete="new-password" value={values.confirm_password} onChange={change} error={errors.confirm_password} maxLength={128} required />
          <button type="submit" className="btn btn-primary btn-block" disabled={busy}>
            {busy ? 'Joining...' : 'Join business'}
          </button>
        </form>
      )}
    </AuthLayout>
  );
}
