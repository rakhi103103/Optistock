import { createContext, useCallback, useContext, useEffect, useMemo, useRef, useState } from 'react';
import { useLocation, useNavigate } from 'react-router-dom';
import { setAccessToken, setUnauthorizedHandler, SESSION_ENDED_MESSAGE } from '../api/client.js';
import * as api from '../api/endpoints.js';

const AuthContext = createContext(null);
const MAX_TIMEOUT_MS = 2 ** 31 - 1;

/**
 * Holds the logged-in user. The token itself lives only in memory inside api/client.js,
 * so reloading the page logs the user out (brief section 6).
 */
export function AuthProvider({ children }) {
  const [session, setSession] = useState(null); // { user, session_key }
  const navigate = useNavigate();
  const location = useLocation();
  const locationRef = useRef(location);
  locationRef.current = location;
  const expiryTimer = useRef(null);

  const clearSession = useCallback(() => {
    setAccessToken(null);
    clearTimeout(expiryTimer.current);
    setSession(null);
  }, []);

  // Used for 401 responses and token expiry: remember the page so the user returns to it.
  const sessionRef = useRef(null);
  sessionRef.current = session;

  const endSession = useCallback(() => {
    if (!sessionRef.current) return; // nobody logged in (for example on Register): nothing to end
    const { pathname, search } = locationRef.current;
    clearSession();
    navigate('/login', {
      replace: true,
      state: { from: pathname === '/login' ? '/' : `${pathname}${search}`, message: SESSION_ENDED_MESSAGE },
    });
  }, [clearSession, navigate]);

  useEffect(() => {
    setUnauthorizedHandler(endSession);
    return () => setUnauthorizedHandler(null);
  }, [endSession]);

  const startSession = useCallback(
    (data) => {
      setAccessToken(data.access_token);
      clearTimeout(expiryTimer.current);
      const ms = Number(data.expires_in_seconds) * 1000;
      if (ms > 0) expiryTimer.current = setTimeout(endSession, Math.min(ms, MAX_TIMEOUT_MS));
      setSession({ user: data.user, session_key: Date.now() });
      return data.user;
    },
    [endSession]
  );

  const login = useCallback(async ({ email, password }) => startSession(await api.login({ email, password })), [startSession]);

  const register = useCallback(
    async (values) => {
      const data = await api.register(values);
      // If the backend logs the new owner in straight away, start the session.
      if (data && data.access_token) return startSession(data);
      return null;
    },
    [startSession]
  );

  const logout = useCallback(async () => {
    try {
      await api.logout();
    } catch {
      // Logging out locally must always work, even if the backend is unreachable.
    }
    clearSession();
    navigate('/login', { replace: true });
  }, [clearSession, navigate]);

  useEffect(() => () => clearTimeout(expiryTimer.current), []);

  const value = useMemo(
    () => ({ user: session?.user || null, sessionKey: session?.session_key || null, login, register, logout }),
    [session, login, register, logout]
  );
  return <AuthContext.Provider value={value}>{children}</AuthContext.Provider>;
}

export function useAuth() {
  const ctx = useContext(AuthContext);
  if (!ctx) throw new Error('useAuth must be used inside AuthProvider');
  return ctx;
}
