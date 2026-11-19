import { describe, expect, it } from 'vitest';
import { createEmptyPolicySettings } from '@/pages/policy-form';
import {
  fractionToPercentString,
  percentToFractionString,
  policyTaxSettingsSchema,
} from './policy-tax-settings';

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
    expect(fractionToPercentString('1E-10000000')).toBe('1E-10000000');
  });

  it('preserves invalid text gracefully without corrupting or returning NaN', () => {
    for (const invalid of ['not-a-number', '-', '.', '+.', '25%', '12.3.4']) {
      expect(fractionToPercentString(invalid)).toBe(invalid);
      expect(percentToFractionString(invalid)).toBe(invalid);
    }
  });

  it('validates UI percentage strings cleanly in policyTaxSettingsSchema', () => {
    const base = {
      ...createEmptyPolicySettings(),
      st_loss_carryforward_usd: '0',
      lt_loss_carryforward_usd: '0',
      ytd_realized_st_usd: '0',
      ytd_realized_lt_usd: '0',
      target_retained_net_loss_usd: '3000.00',
      ordinary_income_deduction_limit_usd: '3000.00',
      carryforward_loss_discount_factor: '0.50',
      min_tlh_loss_pct: '3.0',
      min_tlh_loss_usd: '100.00',
      gain_budget_usd: '0',
      max_incremental_tax_cost_usd: null,
      st_gain_limit_usd: null,
      lt_gain_limit_usd: null,
      max_sell_tickers_per_batch: '10',
      max_sell_lots_per_batch: '20',
      max_total_orders_per_batch: '12',
      max_batch_turnover_pct: '5.0',
      max_sector_drift_pp: null,
      objective_band_weight: '1.0',
      objective_allocation_weight: '1.0',
      objective_tax_weight: '1.0',
      objective_cleanup_weight: '1.0',
    };

    expect(
      policyTaxSettingsSchema.safeParse({
        ...base,
        short_term_tax_rate: '37',
        long_term_tax_rate: '23.8',
      }).success,
    ).toBe(true);
    expect(
      policyTaxSettingsSchema.safeParse({
        ...base,
        short_term_tax_rate: '25.',
        long_term_tax_rate: '-5',
      }).success,
    ).toBe(true);
    expect(
      policyTaxSettingsSchema.safeParse({
        ...base,
        short_term_tax_rate: 'abc',
      }).success,
    ).toBe(false);
    expect(
      policyTaxSettingsSchema.safeParse({
        ...base,
        short_term_tax_rate: '1e2',
      }).success,
    ).toBe(false);
  });
});
