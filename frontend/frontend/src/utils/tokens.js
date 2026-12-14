// Reads colour tokens from CSS so charts use the same fixed values as the rest of the UI.
const FALLBACK = {
  '--color-primary': '#0F766E',
  '--color-text': '#0F172A',
  '--color-text-muted': '#64748B',
  '--color-border': '#CBD5E1',
  '--color-low': '#16A34A',
  '--color-medium': '#F59E0B',
  '--color-high': '#DC2626',
  '--color-forecast': '#2563EB',
  '--color-baseline': '#94A3B8',
  '--color-surface': '#FFFFFF',
};

export function token(name) {
  if (typeof window === 'undefined') return FALLBACK[name];
  const v = getComputedStyle(document.documentElement).getPropertyValue(name).trim();
  return v || FALLBACK[name];
}
