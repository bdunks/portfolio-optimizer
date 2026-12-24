const maxExactUsdTextLength = 4096;
const strictDecimalPattern = /^([+-]?)(\d+)(?:\.(\d+))?$/;
const permissiveDecimalPattern = /^([+-]?)(?:(\d+)(?:\.(\d*))?|\.(\d+))$/;
const scientificDecimalPattern = /^([+-]?)(?:(\d+)(?:\.(\d*))?|\.(\d+))[eE]([+-]?\d+)$/;
const ratePattern = /^([+-]?)(?:(\d+)(?:\.(\d*))?|\.(\d+))(?:[eE]([+-]?\d+))?$/;

type ParsedDecimal = { coefficient: bigint; scale: number };

function parseDecimal(value: string, pattern: RegExp, trim = false): ParsedDecimal | null {
  const raw = trim ? value.trim() : value;
  if (!raw) return null;
  const match = pattern.exec(raw);
  if (!match) return null;
  const fraction = match[3] ?? match[4] ?? '';
  const integer = match[2] ?? '';
  const digits = `${integer}${fraction}`;
  if (!digits) return null;
  const magnitude = BigInt(digits);
  return { coefficient: match[1] === '-' ? -magnitude : magnitude, scale: fraction.length };
}

/** Expand bounded scientific decimal notation; oversized or invalid inputs stay unchanged. */
export function normalizeServerDecimalNotation(value: string): string {
  if (value.length > maxExactUsdTextLength) return value;
  const match = scientificDecimalPattern.exec(value);
  if (!match) return value;
  const sign = match[1] ?? '';
  const integer = match[2] ?? '';
  const fraction = match[3] ?? match[4] ?? '';
  const digits = `${integer}${fraction}`;
  if (/^0+$/.test(digits)) return '0';
  const exponentText = match[5]!;
  if (exponentText.length > 6) return value;
  const exponent = BigInt(exponentText);
  if (exponent > 4096n || exponent < -4096n) return value;
  const point = integer.length + Number(exponent);
  const normalized =
    point <= 0
      ? `0.${'0'.repeat(-point)}${digits}`
      : point >= digits.length
        ? `${digits}${'0'.repeat(point - digits.length)}`
        : `${digits.slice(0, point)}.${digits.slice(point)}`;
  const result = `${sign}${normalized}`;
  return result.length <= maxExactUsdTextLength ? result : value;
}

function shiftRate(value: string, places: number): string {
  const raw = value.trim();
  const match = ratePattern.exec(raw);
  if (!match) return raw;
  const integerPart = match[2] ?? '';
  const fractionalPart = match[3] ?? match[4] ?? '';
  const exponentText = match[5] ?? '0';
  const digits = `${integerPart}${fractionalPart}`;
  if (/^0+$/.test(digits)) return '0';

  const exponent = BigInt(exponentText);
  const exactPoint = BigInt(integerPart.length) + exponent + BigInt(places);
  const bound = BigInt(maxExactUsdTextLength);
  if (match[5] !== undefined && (exactPoint > bound || BigInt(digits.length) - exactPoint > bound))
    return `${match[1]}${integerPart || '0'}${fractionalPart ? `.${fractionalPart}` : ''}E${exponent + BigInt(places)}`;
  const decimalPoint = Number(exactPoint);
  const whole =
    decimalPoint <= 0
      ? '0'
      : decimalPoint >= digits.length
        ? `${digits}${'0'.repeat(decimalPoint - digits.length)}`
        : digits.slice(0, decimalPoint);
  const fraction =
    decimalPoint <= 0
      ? `${'0'.repeat(-decimalPoint)}${digits}`
      : decimalPoint >= digits.length
        ? ''
        : digits.slice(decimalPoint);
  const normalizedWhole = whole.replace(/^0+(?=\d)/, '') || '0';
  const normalizedFraction = fraction.replace(/0+$/, '');
  return `${match[1] === '-' ? '-' : ''}${normalizedWhole}${normalizedFraction ? `.${normalizedFraction}` : ''}`;
}

export function fractionToPercentString(value: string | null | undefined): string {
  return value == null || !value.trim() ? '' : shiftRate(value, 2);
}

export function percentToFractionString(value: string | null | undefined): string | null {
  return value == null || !value.trim() ? null : shiftRate(value, -2);
}
function scaleCoefficient(value: ParsedDecimal, scale: number): bigint {
  return value.coefficient * 10n ** BigInt(scale - value.scale);
}

function scaledTotal(values: readonly ParsedDecimal[]): ParsedDecimal | null {
  if (!values.length) return null;
  let scale = 0;
  for (const value of values) scale = Math.max(scale, value.scale);
  let coefficient = 0n;
  for (const value of values) coefficient += scaleCoefficient(value, scale);
  return { coefficient, scale };
}

function formatDecimal({ coefficient, scale }: ParsedDecimal): string {
  const sign = coefficient < 0n ? '-' : '';
  const absolute = coefficient < 0n ? -coefficient : coefficient;
  const whole = scale ? absolute / 10n ** BigInt(scale) : absolute;
  const fraction = scale
    ? `.${(absolute % 10n ** BigInt(scale)).toString().padStart(scale, '0')}`
    : '';
  const result = `${sign}${whole}${fraction}`;
  return result;
}

function parseExactUsd(value: string | null | undefined): ParsedDecimal | null {
  if (value == null || value.length > maxExactUsdTextLength) return null;
  return parseDecimal(normalizeServerDecimalNotation(value), strictDecimalPattern);
}

export function exactUsdRatio(value: string): { numerator: bigint; denominator: bigint } | null {
  if (value.length > maxExactUsdTextLength) return null;
  const ratio = /^(-?\d+)\/([1-9]\d*)$/.exec(value);
  if (ratio) return { numerator: BigInt(ratio[1]!), denominator: BigInt(ratio[2]!) };
  const decimal = parseExactUsd(value);
  return decimal
    ? { numerator: decimal.coefficient, denominator: 10n ** BigInt(decimal.scale) }
    : null;
}

/** Return true/false for a valid exact API USD decimal, or null when unavailable/malformed. */
export function isNegativeExactUsd(value: string | null | undefined): boolean | null {
  const parsed = parseExactUsd(value);
  return parsed === null ? null : parsed.coefficient < 0n;
}

/** Return true only when a valid exact API USD decimal is mathematically zero. */
export function isZeroExactUsd(value: string | null | undefined): boolean | null {
  const parsed = parseExactUsd(value);
  return parsed === null ? null : parsed.coefficient === 0n;
}

/** Add API USD decimal strings exactly; invalid or absent inputs are withheld. */
export function sumExactUsd(values: readonly (string | null | undefined)[]): string | null {
  if (!values.length) return null;
  const parsed = values.map(parseExactUsd);
  if (parsed.some((value) => value === null)) return null;
  const total = scaledTotal(parsed as ParsedDecimal[]);
  return total ? formatDecimal(total) : null;
}

export function isNonnegativePolicyDecimal(value: string): boolean {
  const parsed = policyDecimal(value);
  return parsed !== null && parsed.coefficient >= 0n;
}

/** Exact input and range display: add decimal places, but never discard significant digits. */
export function formatPolicyDecimal(value: string): string {
  const parsed = policyDecimal(value);
  if (!parsed) return value;
  const [whole, fraction = ''] = formatDecimal(parsed).split('.');
  return `${whole}.${fraction.replace(/0+$/, '').padEnd(2, '0')}`;
}

export function exactPolicyRange(target: string, band: string): [string, string] | null {
  const t = policyDecimal(target);
  const b = policyDecimal(band);
  if (!t || !b || t.coefficient < 0n || b.coefficient < 0n) return null;
  const scale = Math.max(t.scale, b.scale);
  const weight = scaleCoefficient(t, scale);
  const width = scaleCoefficient(b, scale);
  return [
    formatDecimal({ coefficient: weight - width, scale }),
    formatDecimal({ coefficient: weight + width, scale }),
  ];
}
function policyDecimal(value: string): ParsedDecimal | null {
  return parseDecimal(value, permissiveDecimalPattern, true);
}

export function equalPolicyDecimals(left: string | null, right: string | null): boolean {
  const a = normalizeServerDecimalNotation(left?.trim() ?? '');
  const b = normalizeServerDecimalNotation(right?.trim() ?? '');
  if (a === b) return true;
  const x = policyDecimal(a);
  const y = policyDecimal(b);
  if (!x || !y) return false;
  const scale = Math.max(x.scale, y.scale);
  return scaleCoefficient(x, scale) === scaleCoefficient(y, scale);
}

export function decimalWithinBand(current: string, target: string, band: string): boolean | null {
  const values = [current, target, band].map(policyDecimal);
  if (values.some((value) => value === null)) return null;
  const [c, t, b] = values as [ParsedDecimal, ParsedDecimal, ParsedDecimal];
  if (t.coefficient < 0n || b.coefficient < 0n) return null;
  const scale = Math.max(c.scale, t.scale, b.scale);
  const scaled = (value: ParsedDecimal) => scaleCoefficient(value, scale);
  const difference = scaled(c) - scaled(t);
  return (difference < 0n ? -difference : difference) <= scaled(b);
}

/** Sum policy decimal strings exactly, preserving the greatest input scale. */
export function sumExactDecimals(values: readonly string[]): string | null {
  const parts = values.map(policyDecimal);
  if (!parts.length || parts.some((part) => part === null)) return null;
  const total = scaledTotal(parts as ParsedDecimal[]);
  return total ? formatDecimal(total) : null;
}

/** Return an exact 100-minus-target decimal string, preserving the input scale. */
export function exactHundredComplement(value: string): string | null {
  const parts = policyDecimal(value);
  if (!parts || parts.coefficient < 0n) return null;
  const scaleFactor = scaleCoefficient({ coefficient: 1n, scale: 0 }, parts.scale);
  const hundred = 100n * scaleFactor;
  return formatDecimal({ coefficient: hundred - parts.coefficient, scale: parts.scale });
}
