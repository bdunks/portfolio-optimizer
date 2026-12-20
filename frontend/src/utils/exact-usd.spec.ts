import { describe, expect, it } from 'vitest';
import {
  isNegativeExactUsd,
  isZeroExactUsd,
  decimalWithinBand,
  equalPolicyDecimals,
  normalizeServerDecimalNotation,
  sumExactUsd,
} from './exact-usd';

describe('exact USD arithmetic', () => {
  it('keeps blank policy facts distinct from zero and negative allocation targets invalid', () => {
    expect(equalPolicyDecimals(' ', null)).toBe(true);
    expect(equalPolicyDecimals('', '0')).toBe(false);
    expect(equalPolicyDecimals(null, '0.00')).toBe(false);
    expect(decimalWithinBand('-15.000', '-15', '0')).toBeNull();
    expect(decimalWithinBand('15', '15', '-1')).toBeNull();
  });
  it('sums decimal values without floating-point rounding and preserves the greatest scale', () => {
    expect(sumExactUsd(['0.10', '0.20', '-0.05'])).toBe('0.25');
    expect(sumExactUsd(['-9007199254740993.0001', '9007199254740994.0000'])).toBe('0.9999');
    expect(sumExactUsd(['1', '2.5000'])).toBe('3.5000');
  });

  it('normalizes supported server decimal notation and distinguishes invalid or missing input', () => {
    expect(sumExactUsd(['1e2', '-25.00'])).toBe('75.00');
    expect(isNegativeExactUsd('-0.0001')).toBe(true);
    expect(isNegativeExactUsd('0.0000')).toBe(false);
    expect(isZeroExactUsd('0E-8')).toBe(true);
    expect(isZeroExactUsd('-0E-8')).toBe(true);
    expect(isZeroExactUsd('.0')).toBeNull();
    expect(isZeroExactUsd('1e-8')).toBe(false);
    expect(isZeroExactUsd('-1e-8')).toBe(false);
    expect(isZeroExactUsd(null)).toBeNull();
    expect(isZeroExactUsd('invalid')).toBeNull();
    expect(isZeroExactUsd('')).toBeNull();
    expect(isZeroExactUsd(' 1.00')).toBeNull();
    expect(isNegativeExactUsd(null)).toBeNull();
    expect(sumExactUsd(['1.00', 'invalid'])).toBeNull();
    expect(sumExactUsd([null, '2.00'])).toBeNull();
    expect(sumExactUsd([])).toBeNull();
  });
  it('rejects oversized USD inputs while retaining bounded scientific fallback and full sums', () => {
    expect(isZeroExactUsd('1'.repeat(4097))).toBeNull();
    expect(sumExactUsd(['1'.repeat(4097)])).toBeNull();
    expect(normalizeServerDecimalNotation('1E-10000000')).toBe('1E-10000000');
    expect(sumExactUsd(['9'.repeat(4096), '1'])).toBe(`1${'0'.repeat(4096)}`);
  });
});
