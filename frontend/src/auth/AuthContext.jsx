
import {
  createContext,
  useCallback,
  useContext,
  useEffect,
  useMemo,
  useRef,
  useState
} from 'react';

import { useLocation, useNavigate } from 'react-router-dom';

import {
  setAccessToken,
  setUnauthorizedHandler,
  SESSION_ENDED_MESSAGE
} from '../api/client.js';

import * as api from '../api/endpoints.js';

const AuthContext = createContext(null);

const MAX_TIMEOUT_MS = 2 ** 31 - 1;

const USER_STORAGE_KEY = 'optistock_user';
const EXPIRY_STORAGE_KEY = 'optistock_expires_at';

function readStoredUser() {
  try {
    const stored = localStorage.getItem(USER_STORAGE_KEY);
    return stored ? JSON.parse(stored) : null;
  } catch {
    return null;
  }
}

function readExpiry() {
  try {
    return Number(localStorage.getItem(EXPIRY_STORAGE_KEY)) || null;
  } catch {
    return null;
  }
}

function saveUser(user) {
  try {
    localStorage.setItem(USER_STORAGE_KEY, JSON.stringify(user));
  } catch {
    // The session can still work in memory if storage is unavailable.
  }
}

function saveExpiry(expiry) {
  try {
    localStorage.setItem(EXPIRY_STORAGE_KEY, String(expiry));
  } catch {
    // The session can still work in memory.
  }
}

function clearStoredSession() {
  try {
    localStorage.removeItem(USER_STORAGE_KEY);
    localStorage.removeItem(EXPIRY_STORAGE_KEY);
  } catch {
    // Ignore storage errors during logout.
  }
}

function getStoredToken() {
  try {
    return localStorage.getItem('optistock_access_token');
  } catch {
    return null;
  }
}

function createInitialSession() {
  const token = getStoredToken();
  const user = readStoredUser();
  const expiry = readExpiry();

  if (!token || !user) {
    return null;
  }

  if (expiry && expiry <= Date.now()) {
    return null;
  }

  return {
    user,
    session_key: Date.now()
  };
}

export function AuthProvider({ children }) {
  const [session, setSession] = useState(createInitialSession);
  const [isRestoring, setIsRestoring] = useState(
    () => Boolean(getStoredToken())
  );

  const navigate = useNavigate();
  const location = useLocation();

  const locationRef = useRef(location);
  locationRef.current = location;

  const expiryTimer = useRef(null);
  const sessionRef = useRef(session);

  sessionRef.current = session;

  const clearSession = useCallback(() => {
    setAccessToken(null);
    clearStoredSession();

    clearTimeout(expiryTimer.current);
    setSession(null);
  }, []);

  // Handle invalid tokens and expired sessions.
  const endSession = useCallback(() => {
    if (!sessionRef.current && !getStoredToken()) return;

    const { pathname, search } = locationRef.current;

    clearSession();

    navigate('/login', {
      replace: true,
      state: {
        from: pathname === '/login' ? '/' : `${pathname}${search}`,
        message: SESSION_ENDED_MESSAGE
      }
    });
  }, [clearSession, navigate]);

  // Register the global handler for unauthorized API responses.
  useEffect(() => {
    setUnauthorizedHandler(endSession);

    return () => {
      setUnauthorizedHandler(null);
    };
  }, [endSession]);

  // Start a session and persist it across browser refreshes.
  const startSession = useCallback((data) => {
    setAccessToken(data.access_token);

    clearTimeout(expiryTimer.current);

    const duration = Number(data.expires_in_seconds) * 1000;

    const expiresAt = duration > 0
      ? Date.now() + duration
      : null;

    if (expiresAt) {
      saveExpiry(expiresAt);

      expiryTimer.current = setTimeout(
        endSession,
        Math.min(duration, MAX_TIMEOUT_MS)
      );
    }

    saveUser(data.user);

    const newSession = {
      user: data.user,
      session_key: Date.now()
    };

    sessionRef.current = newSession;
    setSession(newSession);
    setIsRestoring(false);

    return data.user;
  }, [endSession]);

  // Restore the session after a page refresh.
 
  // Restore the session after a page refresh.
  useEffect(() => {
    let active = true;
    let timeoutId = null;

    async function restoreSession() {
      const token = getStoredToken();
      const expiry = readExpiry();

      if (!token) {
        if (active) setIsRestoring(false);
        return;
      }

      setAccessToken(token);

      if (expiry && expiry <= Date.now()) {
        if (active) {
          endSession();
          setIsRestoring(false);
        }
        return;
      }

      if (expiry) {
        const remaining = expiry - Date.now();

        expiryTimer.current = setTimeout(
          endSession,
          Math.min(remaining, MAX_TIMEOUT_MS)
        );
      }

      try {
        const response = await Promise.race([
          api.getMe(),
          new Promise((_, reject) => {
            timeoutId = setTimeout(() => {
              reject(new Error('Session restoration timed out.'));
            }, 12000);
          })
        ]);

        if (!active) return;

        if (response?.user) {
          saveUser(response.user);

          setSession(previous => ({
            user: response.user,
            session_key: previous?.session_key || Date.now()
          }));
        } else {
          endSession();
        }
      } catch (error) {
        // An expired or old session (401) is normal after an update or a day
        // away; the unauthorized handler sends the user to the login page.
        if (error?.status !== 401) {
          console.warn('Session restoration failed:', error);
        }

        // Keep the cached session during temporary server/network errors.
        // A 401 response is handled by the unauthorized handler.
      } finally {
        clearTimeout(timeoutId);

        if (active) {
          setIsRestoring(false);
        }
      }
    }

    restoreSession();

    return () => {
      active = false;
      clearTimeout(timeoutId);
    };
  }, [endSession]);

const login = useCallback(
  async (values) => {
    const data = await api.login(values);

    if (data && data.access_token) {
      return startSession(data);
    }

    return null;
  },
  [startSession]
);

  const register = useCallback(
    async (values) => {
      const data = await api.register(values);

      if (data && data.access_token) {
        return startSession(data);
      }

      return null;
    },
    [startSession]
  );

  const acceptInvite = useCallback(
    async (values) => {
      const data = await api.acceptInvite(values);
      return data && data.access_token ? startSession(data) : null;
    },
    [startSession]
  );

  const logout = useCallback(async () => {
    try {
      await api.logout();
    } catch {
      // Local logout must work even if the server is unavailable.
    }

    clearSession();

    navigate('/login', { replace: true });
  }, [clearSession, navigate]);

  useEffect(() => {
    return () => clearTimeout(expiryTimer.current);
  }, []);

  const value = useMemo(
    () => ({
      user: session?.user || null,
      sessionKey: session?.session_key || null,
      isRestoring,
      login,
      register,
      acceptInvite,
      logout
    }),
    [session, isRestoring, login, register, acceptInvite, logout]
  );

  return (
    <AuthContext.Provider value={value}>
      {children}
    </AuthContext.Provider>
  );
}

export function useAuth() {
  const ctx = useContext(AuthContext);

  if (!ctx) {
    throw new Error('useAuth must be used inside AuthProvider');
  }

  return ctx;
}
