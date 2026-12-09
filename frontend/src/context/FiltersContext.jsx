import { createContext, useContext, useMemo, useState } from 'react';
import { useAppData } from './AppDataContext.jsx';

const FiltersContext = createContext(null);

/**
 * Filter values shared by all data pages, so they stay the same when moving between pages.
 * '' means "all". Pages that need one store and family use the `effective` values.
 */
export function FiltersProvider({ children }) {
  const { stores, families } = useAppData();
  const [filters, setFilters] = useState({ store_nbr: '', family: '', horizon_days: 14, date_from: '', date_to: '' });

  const value = useMemo(() => {
    const effective = {
      ...filters,
      store_nbr: filters.store_nbr !== '' ? filters.store_nbr : stores[0]?.store_nbr ?? '',
      family: filters.family !== '' ? filters.family : families[0] ?? '',
    };
    return {
      filters,
      effective,
      setFilter: (name, v) => setFilters((f) => ({ ...f, [name]: v })),
      setFilters: (patch) => setFilters((f) => ({ ...f, ...patch })),
    };
  }, [filters, stores, families]);

  return <FiltersContext.Provider value={value}>{children}</FiltersContext.Provider>;
}

export function useFilters() {
  return useContext(FiltersContext);
}
