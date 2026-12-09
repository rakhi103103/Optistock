import { useState } from 'react';
import PageHeader from '../components/PageHeader.jsx';
import DataTable from '../components/DataTable.jsx';
import { TextField, SelectField, FormError } from '../components/Fields.jsx';
import { RoleBadge } from '../components/Badges.jsx';
import * as api from '../api/endpoints.js';
import { useList } from '../hooks/useList.js';
import { useAuth } from '../auth/AuthContext.jsx';
import { useToast } from '../context/ToastContext.jsx';
import { validateEmail } from '../utils/validation.js';
import { errorMessage, fieldErrors, ApiError } from '../api/client.js';
import { formatDateTime } from '../utils/format.js';

const INVITE_ROLES = ['manager', 'viewer'];

/** Phase 2 (optional): owner invites staff, changes roles, deactivates users. */
export default function UsersPage() {
  const { user } = useAuth();
  const toast = useToast();
  const list = useList(api.getUsers, {}, { sort_by: 'full_name', sort_dir: 'asc' });
  const [invite, setInvite] = useState({ email: '', role: 'viewer' });
  const [errors, setErrors] = useState({});
  const [formError, setFormError] = useState(null);
  const [busy, setBusy] = useState(false);
  const [rowBusy, setRowBusy] = useState(null);

  const submitInvite = async (e) => {
    e.preventDefault();
    if (busy) return;
    const errs = {};
    const em = validateEmail(invite.email);
    if (em) errs.email = em;
    if (!INVITE_ROLES.includes(invite.role)) errs.role = 'Role must be manager or viewer.';
    setErrors(errs);
    setFormError(null);
    if (Object.keys(errs).length) return;
    setBusy(true);
    try {
      await api.inviteUser({ email: invite.email.trim(), role: invite.role });
      toast.success(`Invitation sent to ${invite.email.trim()}.`);
      setInvite({ email: '', role: 'viewer' });
      list.reload();
    } catch (err) {
      setErrors(fieldErrors(err));
      setFormError(errorMessage(err));
    } finally {
      setBusy(false);
    }
  };

  const patch = async (row, body) => {
    setRowBusy(row.user_id);
    try {
      const updated = await api.updateUser(row.user_id, body);
      list.updateItem((u) => u.user_id === row.user_id, updated || body);
      toast.success('User updated.');
    } catch (err) {
      if (!(err instanceof ApiError && err.status === 401)) toast.error(err instanceof ApiError && err.status === 409 && err.message ? err.message : errorMessage(err));
    } finally {
      setRowBusy(null);
    }
  };

  const columns = [
    { key: 'full_name', label: 'Name' },
    { key: 'email', label: 'Email' },
    {
      key: 'role',
      label: 'Role',
      render: (r) =>
        r.user_id === user.user_id || r.role === 'owner' ? (
          <RoleBadge role={r.role} />
        ) : (
          <>
            <label className="sr-only" htmlFor={`role-${r.user_id}`}>
              Role for {r.full_name}
            </label>
            <select id={`role-${r.user_id}`} className="input input-small" value={r.role} disabled={rowBusy === r.user_id} onChange={(e) => patch(r, { role: e.target.value })}>
              {INVITE_ROLES.map((ro) => (
                <option key={ro} value={ro}>
                  {ro.charAt(0).toUpperCase() + ro.slice(1)}
                </option>
              ))}
            </select>
          </>
        ),
    },
    { key: 'is_active', label: 'Status', render: (r) => <span className={`badge ${r.is_active ? 'status-approved' : 'badge-assumed'}`}>{r.is_active ? 'Active' : 'Deactivated'}</span> },
    { key: 'last_login_at', label: 'Last login', render: (r) => (r.last_login_at ? formatDateTime(r.last_login_at) : 'Never') },
    {
      key: 'actions',
      label: 'Actions',
      sortable: false,
      render: (r) =>
        r.user_id === user.user_id || r.role === 'owner' ? (
          <span className="small muted">—</span>
        ) : (
          <button type="button" className="btn btn-small btn-secondary" disabled={rowBusy === r.user_id} onClick={() => patch(r, { is_active: !r.is_active })}>
            {r.is_active ? 'Deactivate' : 'Reactivate'}
          </button>
        ),
    },
  ];

  return (
    <>
      <PageHeader title="Users" description="Invite staff and choose what they can do." />
      <form className="card invite-form" onSubmit={submitInvite} noValidate>
        <h2 className="section-title">Invite someone</h2>
        <FormError message={formError} />
        <div className="invite-grid">
          <TextField label="Email" type="email" value={invite.email} maxLength={254} onChange={(e) => setInvite((v) => ({ ...v, email: e.target.value }))} error={errors.email} required />
          <SelectField
            label="Role"
            value={invite.role}
            onChange={(e) => setInvite((v) => ({ ...v, role: e.target.value }))}
            error={errors.role}
            options={[
              { value: 'manager', label: 'Manager – can upload, reorder, run what-if, edit settings' },
              { value: 'viewer', label: 'Viewer – read only' },
            ]}
          />
          <button type="submit" className="btn btn-primary invite-btn" disabled={busy}>
            {busy ? 'Sending...' : 'Send invite'}
          </button>
        </div>
      </form>
      <DataTable list={list} columns={columns} rowKey={(r) => r.user_id} caption="Users in your business" searchPlaceholder="Search users" />
    </>
  );
}
