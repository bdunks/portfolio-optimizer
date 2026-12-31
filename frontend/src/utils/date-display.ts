export const easternTimeZone = 'America/New_York';

const easternInstantOptions = {
  timeZone: easternTimeZone,
  year: 'numeric',
  month: 'short',
  day: 'numeric',
  hour: 'numeric',
  minute: '2-digit',
  hour12: true,
} satisfies Intl.DateTimeFormatOptions;
const easternInstant = new Intl.DateTimeFormat('en-US', easternInstantOptions);
const easternInstantSeconds = new Intl.DateTimeFormat('en-US', {
  ...easternInstantOptions,
  second: '2-digit',
});
const calendarDatePattern = /^\d{4}-\d{2}-\d{2}$/;
const offsetInstantPattern =
  /^(\d{4}-\d{2}-\d{2})T(?:[01]\d|2[0-3]):[0-5]\d(?::[0-5]\d(?:\.\d+)?)?(?:Z|[+-](?:[01]\d|2[0-3]):?[0-5]\d)$/;

const easternDate = new Intl.DateTimeFormat('sv-SE', {
  timeZone: easternTimeZone,
  year: 'numeric',
  month: '2-digit',
  day: '2-digit',
});

export function easternCalendarDate(instant: number): string {
  return easternDate.format(instant);
}
function isCalendarDate(value: string): boolean {
  if (!calendarDatePattern.test(value)) return false;
  const midnight = new Date(`${value}T00:00:00Z`);
  // Date accepts some impossible days by normalizing into the next month.
  return Number.isFinite(midnight.getTime()) && midnight.toISOString().startsWith(`${value}T`);
}

export function formatCalendarDate(value: string | null | undefined): string {
  return value && isCalendarDate(value) ? value : 'Unavailable';
}

export function formatEasternInstant(
  value: string | null | undefined,
  precision: 'minute' | 'second' = 'minute',
): string {
  if (!value) return 'Unavailable';
  const date = offsetInstantPattern.exec(value)?.[1];
  if (!date || !isCalendarDate(date)) return 'Unavailable';
  const instant = Date.parse(value.replace(/\.\d+/, ''));
  const formatter = precision === 'second' ? easternInstantSeconds : easternInstant;
  return Number.isFinite(instant) ? `${formatter.format(instant)} ET` : 'Unavailable';
}
