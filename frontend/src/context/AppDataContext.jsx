import { createContext, useCallback, useContext, useEffect, useMemo, useState } from 'react';
import * as api from '../api/endpoints.js';
import { useApi } from '../hooks/useApi.js';
import { LoadingState, ErrorState } from '../components/States.jsx';
import { addDays } from '../utils/dates.js';

const AppDataContext = createContext(null);
const WORKFLOW_KEY = 'optistock.uploadWorkflow.v2';
const DEFAULT_ASSUMPTIONS = {
  currency_code: 'INR', currency_symbol: '₹', default_lead_time_days: 7,
  safety_stock_days: 2, target_margin_pct: 25, maximum_price_change_pct: 10,
  forecast_horizon_days: 7,
};

function readWorkflow() {
  try {
    const saved = JSON.parse(localStorage.getItem(WORKFLOW_KEY) || '{}');
    // Browser File objects cannot be serialized. The server already owns uploaded files;
    // keep dataset id, discovery, mappings, decisions and results across route/reload.
    return { ...saved, selectedFiles: [] };
  } catch { return {}; }
}

export function AppDataProvider({ children }) {
  const { data, loading, slow, error, reload, setData } = useApi(async () => {
    const [filters, marketsResponse, assumptionsResponse] = await Promise.all([
      api.getBusinessFilters(), api.getMarkets(), api.getAssumptions(),
    ]);
    return {
      markets: Array.isArray(marketsResponse?.markets) ? marketsResponse.markets : [],
      filters: filters || {},
      assumptions: { ...DEFAULT_ASSUMPTIONS, ...(assumptionsResponse || {}) },
    };
  }, []);

  const [selectedCity, setSelectedCity] = useState(null);
  const [uploadWorkflow, setUploadWorkflow] = useState(readWorkflow);

  useEffect(() => {
    try {
      const { selectedFiles, ...persistable } = uploadWorkflow || {};
      localStorage.setItem(WORKFLOW_KEY, JSON.stringify(persistable));
    } catch { /* session storage may be disabled; in-memory workflow still works */ }
  }, [uploadWorkflow]);

  const setAssumptions = useCallback((assumptions) => {
    setData((current) => ({ ...current, assumptions }));
  }, [setData]);

  const value = useMemo(() => {
    if (!data) return null;
    const filters = data.filters || {};
    const assumptions = data.assumptions || DEFAULT_ASSUMPTIONS;
    const stores = Array.isArray(filters.stores) ? filters.stores : [];
    const labelByStore = new Map(stores.map((store) => [String(store.store_nbr), store.label || `Store ${store.store_nbr}`]));
    const storeLabel = (storeNbr) => (
      storeNbr === '' || storeNbr === null || storeNbr === undefined
        ? 'All stores'
        : labelByStore.get(String(storeNbr)) || `Store ${storeNbr}`
    );
    return {
      storeLabel,
      default_store_nbr: filters.default_store_nbr ?? null,
      // Products actually sold at a store; '' / unknown store -> all products.
      familiesForStore: (storeNbr) => {
        const all = Array.isArray(filters.families) ? filters.families : [];
        const byStore = filters.families_by_store || {};
        if (storeNbr === '' || storeNbr == null) return all;
        return byStore[String(storeNbr)] || all;
      },
      default_family: filters.default_family ?? null,
      data_source: filters.source || null,
      markets: data.markets || [], market: null, selectedCity, setSelectedCity,
      uploadWorkflow, setUploadWorkflow,
      stores,
      families: Array.isArray(filters.families) ? filters.families : [],
      date_min: filters.date_min || null, date_max: filters.date_max || null,
      forecast_start: filters.date_max ? addDays(filters.date_max, 1) : null,
      assumptions, currency_symbol: assumptions.currency_symbol || '₹',
      currency_code: assumptions.currency_code || 'INR', setAssumptions,
      reloadAppData: reload,
    };
  }, [data, selectedCity, uploadWorkflow, setAssumptions, reload]);

  if (!value) return <div className="boot-screen">{loading || !error ? <LoadingState slow={slow} label="Loading your workspace..." /> : <ErrorState error={error} onRetry={reload} />}</div>;
  return <AppDataContext.Provider value={value}>{children}</AppDataContext.Provider>;
}

export function useAppData() { return useContext(AppDataContext); }
