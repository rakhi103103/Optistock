import { useCallback, useEffect, useRef, useState } from 'react';
import { SLOW_REQUEST_MS } from '../config.js';

/**
 * Runs an async loader and tracks loading, error and data.
 * `slow` turns true after a few seconds so screens can say "Still working...".
 * Old responses are ignored if the inputs changed meanwhile.
 */
export function useApi(loader, deps, { enabled = true } = {}) {
  const [state, setState] = useState({ data: null, loading: enabled, error: null });
  const [slow, setSlow] = useState(false);
  const [nonce, setNonce] = useState(0);
  const loaderRef = useRef(loader);
  loaderRef.current = loader;

  useEffect(() => {
    if (!enabled) {
      setState((s) => ({ ...s, loading: false }));
      return undefined;
    }
    let active = true;
    setState((s) => ({ ...s, loading: true, error: null }));
    setSlow(false);
    const timer = setTimeout(() => active && setSlow(true), SLOW_REQUEST_MS);
    loaderRef
      .current()
      .then((data) => active && setState({ data, loading: false, error: null }))
      .catch((error) => active && setState((s) => ({ data: s.data, loading: false, error })))
      .finally(() => clearTimeout(timer));
    return () => {
      active = false;
      clearTimeout(timer);
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [...deps, nonce, enabled]);

  const reload = useCallback(() => setNonce((n) => n + 1), []);
  const setData = useCallback((update) => setState((s) => ({ ...s, data: typeof update === 'function' ? update(s.data) : update })), []);

  return { ...state, slow: state.loading && slow, reload, setData };
}
