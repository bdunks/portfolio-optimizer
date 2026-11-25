import { describe, expect, it } from 'vitest';
import { fractionToPercentString, percentToFractionString } from '@/pages/policy-form';

describe('tax rate percentage <-> fraction string conversion', () => {
  it('converts exact percentages and decimal fractions without float drift', () => {
    const pairs: Array<[string, string]> = [
      ['0', '0'],
      ['1', '100'],
      ['0.37', '37'],
      ['0.29', '29'],
      ['0.238', '23.8'],
      ['0.2500000000000000001', '25.00000000000000001'],
      ['0.14000000000000001', '14.000000000000001'],
      ['0.0005', '0.05'],
      ['0.00001', '0.001'],
      ['-0.05', '-5'],
      ['1.5', '150'],
      [`0.${'0'.repeat(4096)}1`, `0.${'0'.repeat(4094)}1`],
    ];
    for (const [fraction, percent] of pairs) {
      expect(fractionToPercentString(fraction)).toBe(percent);
      expect(percentToFractionString(percent)).toBe(fraction);
    }
  });

  it('handles blank, null, undefined, trailing dots, leading dots, signed zeros, and exponents', () => {
    expect(fractionToPercentString(null)).toBe('');
    expect(fractionToPercentString(undefined)).toBe('');
    expect(fractionToPercentString('')).toBe('');
    expect(fractionToPercentString('   ')).toBe('');

    expect(percentToFractionString(null)).toBeNull();
    expect(percentToFractionString(undefined)).toBeNull();
    expect(percentToFractionString('')).toBeNull();
    expect(percentToFractionString('   ')).toBeNull();

    expect(fractionToPercentString('0.2500')).toBe('25');
    expect(fractionToPercentString('0.00')).toBe('0');
    expect(fractionToPercentString('-0')).toBe('0');
    expect(percentToFractionString('0.00')).toBe('0');
    expect(percentToFractionString('-0.00')).toBe('0');

    expect(percentToFractionString('25.')).toBe('0.25');
    expect(percentToFractionString('.5')).toBe('0.005');
    expect(percentToFractionString('-.5')).toBe('-0.005');
    expect(percentToFractionString('+25')).toBe('0.25');

    expect(fractionToPercentString('1E-8')).toBe('0.000001');
    expect(fractionToPercentString('2.5e-3')).toBe('0.25');
    expect(percentToFractionString('1E-6')).toBe('0.00000001');
    expect(fractionToPercentString('1E-10000000')).toBe('1E-9999998');
    expect(percentToFractionString('1E-9999998')).toBe('1E-10000000');
  });

  it('preserves invalid text gracefully without corrupting or returning NaN', () => {
    for (const invalid of ['not-a-number', '-', '.', '+.', '25%', '12.3.4']) {
      expect(fractionToPercentString(invalid)).toBe(invalid);
      expect(percentToFractionString(invalid)).toBe(invalid);
    }
  });
});
