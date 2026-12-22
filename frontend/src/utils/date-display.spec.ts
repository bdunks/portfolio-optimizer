import { expect, it } from 'vitest';
import { formatCalendarDate, formatEasternInstant } from './date-display';

it.each([
  ['2026-12-21T12:31:27.123456Z', 'Dec 21, 2026, 7:31 AM ET'],
  ['2026-07-10T14:30:00Z', 'Jul 10, 2026, 10:30 AM ET'],
  ['2026-07-10T08:30:00-06:00', 'Jul 10, 2026, 10:30 AM ET'],
  ['2026-07-10T00:15:00Z', 'Jul 9, 2026, 8:15 PM ET'],
  ['2026-03-08T06:59:00Z', 'Mar 8, 2026, 1:59 AM ET'],
  ['2026-03-08T07:00:00Z', 'Mar 8, 2026, 3:00 AM ET'],
])('displays %s as an Eastern instant', (value, expected) => {
  expect(formatEasternInstant(value)).toBe(expected);
});

it.each([
  null,
  undefined,
  '',
  'tomorrow',
  '2026-07-10',
  '2026-07-10T00:15:00',
  '2026-02-30T12:00:00Z',
  '2026-07-10T14:30:00+24:00',
])('does not guess an instant for %s', (value) => {
  expect(formatEasternInstant(value)).toBe('Unavailable');
});

it('keeps calendar dates unchanged without assigning a time zone', () => {
  expect(formatCalendarDate('2026-07-10')).toBe('2026-07-10');
  expect(formatCalendarDate('2024-02-29')).toBe('2024-02-29');
  expect(formatCalendarDate('2026-02-29')).toBe('Unavailable');
  expect(formatCalendarDate('2026-07-10T00:15:00Z')).toBe('Unavailable');
  expect(formatCalendarDate(null)).toBe('Unavailable');
});
