// Date helpers working on 'YYYY-MM-DD' text in UTC, so time zones never shift a day.

export function parseISODate(s) {
  const m = /^(\d{4})-(\d{2})-(\d{2})/.exec(String(s || ''));
  if (!m) return null;
  return new Date(Date.UTC(Number(m[1]), Number(m[2]) - 1, Number(m[3])));
}

export function toISODate(d) {
  return d.toISOString().slice(0, 10);
}

export function addDays(iso, n) {
  const d = parseISODate(iso);
  if (!d) return null;
  d.setUTCDate(d.getUTCDate() + n);
  return toISODate(d);
}

export function daysBetween(fromIso, toIso) {
  const a = parseISODate(fromIso);
  const b = parseISODate(toIso);
  if (!a || !b) return null;
  return Math.round((b - a) / 86400000);
}

export function weekdayIndex(iso) {
  const d = parseISODate(iso);
  return d ? d.getUTCDay() : null;
}

export function isWithin(iso, fromIso, toIso) {
  if (!iso) return false;
  if (fromIso && iso < fromIso) return false;
  if (toIso && iso > toIso) return false;
  return true;
}
