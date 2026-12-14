// What each role may do (brief section 6). UI convenience only; the backend is the authority.

export const PERMISSIONS = {
  upload: ['owner', 'manager'],
  decide_reorder: ['owner', 'manager'],
  decide_pricing: ['owner'],
  run_what_if: ['owner', 'manager'],
  edit_assumptions: ['owner', 'manager'],
  mark_alerts_read: ['owner', 'manager', 'viewer'],
  manage_users: ['owner'],
};

export function can(user, action) {
  if (!user) return false;
  const allowed = PERMISSIONS[action];
  return Array.isArray(allowed) && allowed.includes(user.role);
}

export function roleAllowed(user, roles) {
  if (!roles) return true;
  return !!user && roles.includes(user.role);
}
