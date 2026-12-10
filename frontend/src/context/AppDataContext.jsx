
import { createContext, useCallback, useContext, useMemo, useState } from 'react';
import * as api from '../api/endpoints.js';
import { useApi } from '../hooks/useApi.js';
import { LoadingState, ErrorState } from '../components/States.jsx';
import { addDays } from '../utils/dates.js';

const AppDataContext = createContext(null);

// Temporary defaults for the current Ecuador sample dataset.
const DEFAULT_ASSUMPTIONS = {
  currency_code: 'USD',
  currency_symbol: '$',
};

export function AppDataProvider({ children }) {
  const {
    data,
    loading,
    slow,
    error,
    reload,
    setData,
  } = useApi(
    async () => {
      // Load filters from the actual FastAPI backend.
     const [filters, marketsResponse] = await Promise.all([
  api.getFilters(),
  api.getMarkets(),
]);

return {
  markets: Array.isArray(marketsResponse?.markets)
    ? marketsResponse.markets
    : [],
  filters,
  assumptions: DEFAULT_ASSUMPTIONS,
};
    },
    []
  );

  const [selectedCity, setSelectedCity] = useState(null);

  const setAssumptions = useCallback(
    (assumptions) => {
      setData((current) => ({
        ...current,
        assumptions,
      }));
    },
    [setData]
  );

  const value = useMemo(() => {
    if (!data) return null;

    const filters = data.filters || {};
    const assumptions =
      data.assumptions || DEFAULT_ASSUMPTIONS;

    return {
      markets: data.markets || [],
      market: null,

      selectedCity,
      setSelectedCity,

      stores: Array.isArray(filters.stores)
        ? filters.stores
        : [],

      families: Array.isArray(filters.families)
        ? filters.families
        : [],

      date_min: filters.date_min || null,
      date_max: filters.date_max || null,

      forecast_start: filters.date_max
        ? addDays(filters.date_max, 1)
        : null,

      assumptions,

      currency_symbol:
        assumptions.currency_symbol || '$',

      currency_code:
        assumptions.currency_code || 'USD',

      setAssumptions,
      reloadAppData: reload,
    };
  }, [
    data,
    selectedCity,
    setAssumptions,
    reload,
  ]);

  if (!value) {
    return (
      <div className="boot-screen">
        {loading || !error ? (
          <LoadingState
            slow={slow}
            label="Loading your workspace..."
          />
        ) : (
          <ErrorState
            error={error}
            onRetry={reload}
          />
        )}
      </div>
    );
  }

  return (
    <AppDataContext.Provider value={value}>
      {children}
    </AppDataContext.Provider>
  );
}

export function useAppData() {
  return useContext(AppDataContext);
}
