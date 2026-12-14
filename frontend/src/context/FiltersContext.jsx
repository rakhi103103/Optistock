import { createContext, useContext, useMemo, useState } from 'react';
import { useAppData } from './AppDataContext.jsx';

const FiltersContext = createContext(null);

/**
 * Filter values shared by all data pages, so they stay the same when moving between pages.
 * '' means "all". Pages that need one store and family use the `effective` values.
 */
export function FiltersProvider({ children }) {
  const { stores, families, default_store_nbr, default_family } = useAppData();
  const [filters, setFilters] = useState({ store_nbr: '', family: '', horizon_days: 14, date_from: '', date_to: '' });

  const value = useMemo(() => {
    // Default to the business's highest-volume store/product series, which is
    // guaranteed to exist in the uploaded data (first store + first product
    // may be a combination that was never sold).
    const effective = {
      ...filters,
      store_nbr: filters.store_nbr !== '' ? filters.store_nbr : default_store_nbr ?? stores[0]?.store_nbr ?? '',
      family: filters.family !== '' ? filters.family : default_family ?? families[0] ?? '',
    };
    return {
      filters,
      effective,
      setFilter: (name, v) => setFilters((f) => ({ ...f, [name]: v })),
      setFilters: (patch) => setFilters((f) => ({ ...f, ...patch })),
    };
  }, [filters, stores, families, default_store_nbr, default_family]);

  return <FiltersContext.Provider value={value}>{children}</FiltersContext.Provider>;
}

export function useFilters() {
  return useContext(FiltersContext);
}
