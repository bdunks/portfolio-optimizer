import { exactUsdRatio } from './exact-usd';

export type ExactDisplayValue = string | null | undefined;

function hundredths(value: string) {
  const ratio = exactUsdRatio(value.trim());
  if (!ratio) return null;
  const { numerator, denominator } = ratio;
  const negative = numerator < 0n;
  const scaled = (negative ? -numerator : numerator) * 100n;
  const rounded = (scaled * 2n + denominator) / (2n * denominator);
  const whole = (rounded / 100n).toLocaleString('en-US');
  const fraction = String(rounded % 100n).padStart(2, '0');
  return {
    digits: `${whole}.${fraction}`,
    negative,
    zero: numerator === 0n,
    subDisplay: scaled > 0n && scaled < denominator,
    exact: scaled % denominator === 0n,
  };
}

function formatValue(
  value: ExactDisplayValue,
  unit: 'USD' | '%' | 'pp',
  unavailable: string,
  signed = false,
  detail = false,
): string {
  if (value == null) return unavailable;
  if (value.trim() === '') return 'Not provided';
  const rounded = hundredths(value);
  if (!rounded) return 'Unavailable';
  const { digits, negative, zero, subDisplay, exact } = rounded;
  const sign = negative ? '−' : signed && !zero ? '+' : '';
  const withUnit = (text: string) =>
    unit === 'USD' ? `$${text}` : `${text}${unit === 'pp' ? ' pp' : '%'}`;
  const amount = subDisplay ? `<${withUnit('0.01')}` : withUnit(digits);
  const approximate = !subDisplay && !exact && value.includes('/') ? '≈ ' : '';
  const source = !exact && detail ? ` (source: ${value} ${unit})` : '';
  return `${approximate}${sign}${subDisplay && sign ? `(${amount})` : amount}${source}`;
}

export function formatUsd(value: ExactDisplayValue, unavailable = 'Unavailable'): string {
  return formatValue(value, 'USD', unavailable);
}

export function formatSignedUsd(value: ExactDisplayValue, unavailable = 'Unavailable'): string {
  return formatValue(value, 'USD', unavailable, true);
}

export function formatUsdDetail(
  value: ExactDisplayValue,
  unavailable = 'Unavailable',
  signed = false,
): string {
  return formatValue(value, 'USD', unavailable, signed);
}

/** The source is already in percent (0–100 for weights), not a rate fraction. */
export function formatPercent(value: ExactDisplayValue, unavailable = 'Unavailable'): string {
  return formatValue(value, '%', unavailable);
}

export function formatPercentDetail(value: ExactDisplayValue): string {
  return formatValue(value, '%', 'Unavailable', false, true);
}

export function formatPercentagePoints(value: ExactDisplayValue, signed = false): string {
  return formatValue(value, 'pp', 'Unavailable', signed, true);
}

export function formatSignedPercentagePoints(value: ExactDisplayValue): string {
  return formatValue(value, 'pp', 'Unavailable', true);
}

export function formatBuyShares(value: string): string {
  const rounded = hundredths(value);
  // Do not hide off-grid source quantities by presenting a different order size.
  return rounded?.exact ? `${rounded.negative ? '−' : ''}${rounded.digits}` : value;
}
