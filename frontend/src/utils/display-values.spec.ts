import { describe, expect, it } from 'vitest';
import {
  formatBuyShares,
  formatPercent,
  formatPercentDetail,
  formatPercentagePoints,
  formatSignedUsd,
  formatUsd,
  formatUsdDetail,
} from './display-values';

describe('financial display values', () => {
  it('groups dollars and rounds exact decimal text without a number conversion', () => {
    expect(formatUsd('12345678901234567890.125')).toBe('$12,345,678,901,234,567,890.13');
    expect(formatUsd('999.995')).toBe('$1,000.00');
    expect(formatUsd('-42.5')).toBe('−$42.50');
    expect(formatUsd('12E+2')).toBe('$1,200.00');
    expect(formatUsd('-0.0000')).toBe('$0.00');
    expect(formatUsdDetail('12.123456789123456789')).toBe('$12.12');
  });

  it('shows signs only when meaningful and distinguishes sub-cent estimates from zero', () => {
    expect(formatUsd('+4.20')).toBe('$4.20');
    expect(formatSignedUsd('+4.20')).toBe('+$4.20');
    expect(formatSignedUsd('-4.20')).toBe('−$4.20');
    expect(formatSignedUsd('0')).toBe('$0.00');
    expect(formatSignedUsd('0.0001')).toBe('+(<$0.01)');
    expect(formatSignedUsd('-0.0001')).toBe('−(<$0.01)');
  });

  it('identifies rounded monetary ratios without an inline source suffix', () => {
    expect(formatUsd('2/3')).toBe('≈ $0.67');
    expect(formatUsdDetail('-7/12')).toBe('≈ −$0.58');
    expect(formatUsdDetail('10001/10000', undefined, true)).toBe('≈ +$1.00');
    expect(formatUsdDetail('1/10000')).toBe('<$0.01');
    expect(formatUsdDetail('1/4')).toBe('$0.25');
  });

  it('does not conflate blanks, missing values, malformed numbers or uncapped settings', () => {
    expect(formatUsd(null)).toBe('Unavailable');
    expect(formatPercent(undefined)).toBe('Unavailable');
    expect(formatUsd('')).toBe('Not provided');
    expect(formatPercent(' ')).toBe('Not provided');
    expect(formatSignedUsd(null, 'Not returned by API')).toBe('Not returned by API');
    expect(formatUsd(null, 'Uncapped')).toBe('Uncapped');
    expect(formatUsd('invalid', 'Uncapped')).toBe('Unavailable');
    expect(formatUsd(null, 'Not applicable')).toBe('Not applicable');
  });

  it('keeps percent, percentage points and share hundredths distinct', () => {
    expect(formatPercent('0')).toBe('0.00%');
    expect(formatPercent('5.309900000000000001')).toBe('5.31%');
    expect(formatPercentDetail('0.001')).toBe('<0.01% (source: 0.001 %)');
    expect(formatPercentagePoints('-3.5', true)).toBe('−3.50 pp');
    expect(formatPercentagePoints('0.93', true)).toBe('+0.93 pp');
    expect(formatBuyShares('4')).toBe('4.00');
    expect(formatBuyShares('4.2500')).toBe('4.25');
    expect(formatBuyShares('4.125')).toBe('4.125');
  });
});
