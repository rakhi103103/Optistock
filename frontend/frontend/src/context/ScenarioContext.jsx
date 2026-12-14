import { createContext, useContext, useMemo, useState } from 'react';

const ScenarioContext = createContext(null);
export const MAX_SAVED_SCENARIOS = 3;

/** Saved what-if scenarios. Kept in memory and cleared on log out. */
export function ScenarioProvider({ children }) {
  const [saved, setSaved] = useState([]);
  const value = useMemo(
    () => ({
      saved,
      save: (scenario) => setSaved((list) => [...list, { ...scenario, id: Date.now() }].slice(-MAX_SAVED_SCENARIOS)),
      remove: (id) => setSaved((list) => list.filter((s) => s.id !== id)),
    }),
    [saved]
  );
  return <ScenarioContext.Provider value={value}>{children}</ScenarioContext.Provider>;
}

export function useScenarios() {
  return useContext(ScenarioContext);
}
