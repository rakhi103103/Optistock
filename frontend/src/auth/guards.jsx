import { Navigate, useLocation } from 'react-router-dom';
import { useAuth } from './AuthContext.jsx';
import { roleAllowed } from '../utils/roles.js';
import { ForbiddenState } from '../components/States.jsx';

/** Not logged in -> login page, remembering where the user wanted to go. */
export function RequireAuth({ children }) {
  const { user } = useAuth();
  const location = useLocation();
  if (!user) return <Navigate to="/login" replace state={{ from: `${location.pathname}${location.search}` }} />;
  return children;
}

/** Logged in but wrong role -> a clear "no access" screen, never an empty page. */
export function RequireRole({ roles, children }) {
  const { user } = useAuth();
  if (!roleAllowed(user, roles)) return <ForbiddenState />;
  return children;
}

/** Login and register are only for users who are not logged in. */
export function PublicOnly({ children }) {
  const { user } = useAuth();
  if (user) return <Navigate to="/" replace />;
  return children;
}
