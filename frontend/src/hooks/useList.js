import { useCallback, useEffect, useState } from 'react';
import { useApi } from './useApi.js';
import { PAGE_SIZE_DEFAULT, SEARCH_MAX_LENGTH } from '../config.js';

function useDebounced(value, ms) {
  const [v, setV] = useState(value);
  useEffect(() => {
    const t = setTimeout(() => setV(value), ms);
    return () => clearTimeout(t);
  }, [value, ms]);
  return v;
}

/**
 * State for a server-side list: page, page_size, sort_by, sort_dir, search (brief section 2).
 * Changing filters, search or sort goes back to page 1 without an extra request.
 */
export function useList(fetcher, params = {}, { sort_by = null, sort_dir = 'desc', page_size = PAGE_SIZE_DEFAULT } = {}) {
  const [sort, setSortState] = useState({ sort_by, sort_dir });
  const [search, setSearchRaw] = useState('');
  const debouncedSearch = useDebounced(search.trim(), 300);

  const key = JSON.stringify([params, debouncedSearch, sort]);
  const [pageState, setPageState] = useState({ key, page: 1 });
  const page = pageState.key === key ? pageState.page : 1;

  const query = {
    ...params,
    page,
    page_size,
    sort_by: sort.sort_by || undefined,
    sort_dir: sort.sort_by ? sort.sort_dir : undefined,
    search: debouncedSearch || undefined,
  };
  const result = useApi(() => fetcher(query), [key, page]);

  const setPage = useCallback((p) => setPageState({ key, page: p }), [key]);
  const setSort = useCallback(
    (column, numeric, exactDir) =>
      setSortState((s) => {
        if (exactDir) return { sort_by: column, sort_dir: exactDir };
        return s.sort_by === column ? { sort_by: column, sort_dir: s.sort_dir === 'asc' ? 'desc' : 'asc' } : { sort_by: column, sort_dir: numeric ? 'desc' : 'asc' };
      }),
    []
  );
  const setSearch = useCallback((v) => setSearchRaw(String(v).slice(0, SEARCH_MAX_LENGTH)), []);

  /** Update one row in place (for example after a decision) without reloading. */
  const updateItem = useCallback(
    (match, patch) =>
      result.setData((d) => (d && Array.isArray(d.items) ? { ...d, items: d.items.map((it) => (match(it) ? { ...it, ...patch } : it)) } : d)),
    // eslint-disable-next-line react-hooks/exhaustive-deps
    [result.setData]
  );

  return { ...result, page, page_size, sort, setSort, search, setSearch, setPage, updateItem };
}
