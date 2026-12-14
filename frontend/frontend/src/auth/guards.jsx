
import { Navigate, useLocation } from 'react-router-dom';
import { useAuth } from './AuthContext.jsx';
import { roleAllowed } from '../utils/roles.js';
import { ForbiddenState } from '../components/States.jsx';

/** Wait for session restoration before deciding whether to redirect. */
function AuthLoading() {
  return (
    <div className="auth-loading">
      Restoring your session...
    </div>
  );
}

/** Not logged in -> login page, remembering where the user wanted to go. */
export function RequireAuth({ children }) {
  const { user, isRestoring } = useAuth();
  const location = useLocation();

  if (isRestoring) return <AuthLoading />;

  if (!user) {
    return (
      <Navigate
        to="/login"
        replace
        state={{ from: `${location.pathname}${location.search}` }}
      />
    );
  }

  return children;
}

/** Logged in but wrong role -> a clear "no access" screen. */
export function RequireRole({ roles, children }) {
  const { user, isRestoring } = useAuth();

  if (isRestoring) return <AuthLoading />;

  if (!user) return <Navigate to="/login" replace />;

  if (!roleAllowed(user, roles)) return <ForbiddenState />;

  return children;
}

/** Login and register are only for users who are not logged in. */
export function PublicOnly({ children }) {
  const { user, isRestoring } = useAuth();

  if (isRestoring) return <AuthLoading />;

  if (user) return <Navigate to="/" replace />;

  return children;
}
