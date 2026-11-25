import { describe, expect, it } from 'vitest';
import {
  createEmptyPolicyForm,
  decimalWithinBand,
  editableSettingsFromDocument,
  exactHundredComplement,
  policyFormToPayload,
  policySettingsToInput,
  policyDocumentToForm,
  type EditablePolicySettings,
} from './policy-form';
import type { PolicyDocument, PolicySettingsResponse } from '@/types/api';

const apiSettings: PolicySettingsResponse = {
  short_term_tax_rate: '0.25',
  us_etf_target_pct: '65.00000000000000000001',
  long_term_tax_rate: null,
  st_loss_carryforward_usd: '0',
  lt_loss_carryforward_usd: '0',
  ytd_realized_st_usd: '0',
  ytd_realized_lt_usd: '0',
  target_retained_net_loss_usd: '3000.00',
  ordinary_income_deduction_limit_usd: '3000.00',
  carryforward_loss_discount_factor: '0.50',
  min_tlh_loss_pct: '3.0',
  min_tlh_loss_usd: '100.00',
  gain_budget_usd: null,
  max_incremental_tax_cost_usd: null,
  st_gain_limit_usd: null,
  lt_gain_limit_usd: null,
  max_sell_tickers_per_batch: 10,
  max_sell_lots_per_batch: 20,
  max_total_orders_per_batch: 12,
  max_batch_turnover_pct: '5.0',
  max_sector_drift_pp: null,
  objective_band_weight: '1.0',
  objective_allocation_weight: '1.0',
  objective_tax_weight: '1.0',
  objective_cleanup_weight: '1.0',
};
function validSettings(): EditablePolicySettings {
  return editableSettingsFromDocument(apiSettings);
}

describe('policy form conversion', () => {
  it('compares inclusive decimal bands exactly across accepted spellings', () => {
    for (const current of ['+0.5', '.5', '1.', ' +0.5 ']) {
      const target = current === '1.' ? '0.5' : '0';
      expect(decimalWithinBand(current, target, '0.5')).toBe(true);
      const outside = current === '1.' ? '1.0001' : '0.5001';
      expect(decimalWithinBand(outside, target, '0.5')).toBe(false);
    }
    for (const invalid of ['', ' ', '.', '+', '1e2']) {
      expect(decimalWithinBand(invalid, '0', '0.5')).toBeNull();
    }
    expect(decimalWithinBand('0.5', '', '0.5')).toBeNull();
    expect(decimalWithinBand(' +0.5 ', ' 0 ', ' 0.5 ')).toBe(true);
    expect(decimalWithinBand(' 0.5001 ', ' 0 ', ' 0.5 ')).toBe(false);
    expect(decimalWithinBand('0.5', '0', 'bad')).toBeNull();
  });

  it('normalizes API decimals and round-trips the exact ETF split setting', () => {
    const settings = validSettings();
    expect(settings.us_etf_target_pct).toBe('65.00000000000000000001');
    expect(exactHundredComplement(settings.us_etf_target_pct)).toBe('34.99999999999999999999');
    expect(policySettingsToInput(settings).value?.us_etf_target_pct).toBe(
      '65.00000000000000000001',
    );
    const document: PolicyDocument = { settings: apiSettings, sleeves: [] };
    expect(policyDocumentToForm(document).settings.us_etf_target_pct).toBe(
      '65.00000000000000000001',
    );
  });

  it('requires an exact in-range ETF percentage and does not coerce blanks or invalid values', () => {
    const settings = validSettings();
    for (const value of ['', '101', '-0.01', '1e2', 'not-number']) {
      settings.us_etf_target_pct = value;
      expect(policySettingsToInput(settings).value).toBeNull();
    }
    settings.us_etf_target_pct = '100.0000';
    expect(policySettingsToInput(settings).value?.us_etf_target_pct).toBe('100.0000');
    expect(exactHundredComplement(settings.us_etf_target_pct)).toBe('0.0000');
  });

  it('serializes ordered ETF tickers inside their sleeve and uppercase-normalizes them', () => {
    const draft = createEmptyPolicyForm(apiSettings);
    draft.sleeves = [
      {
        sleeve_key: 'us-core',
        display_name: 'US equities',
        sort_order: 0,
        target_pct: '70.00000000000000000001',
        drift_band_pp: '0.25',
        is_direct_index_container: true,
        is_cash_sleeve: false,
        etfs: [' vti ', 'itot'],
      },
    ];
    const payload = policyFormToPayload(draft);
    expect(payload.issues).toEqual([]);
    expect(payload.payload?.settings.us_etf_target_pct).toBe(apiSettings.us_etf_target_pct);
    expect(payload.payload?.sleeves).toEqual([
      {
        sleeve_key: 'us-core',
        display_name: 'US equities',
        sort_order: 0,
        target_pct: '70.00000000000000000001',
        drift_band_pp: '0.25',
        is_direct_index_container: true,
        is_cash_sleeve: false,
        etfs: ['VTI', 'ITOT'],
      },
    ]);
  });

  it('serializes sparse sleeves in displayed order with normalized indices', () => {
    const draft = createEmptyPolicyForm(apiSettings);
    draft.sleeves = [
      {
        sleeve_key: 'late',
        display_name: 'Late',
        sort_order: 8,
        target_pct: '0',
        drift_band_pp: '0',
        is_direct_index_container: false,
        is_cash_sleeve: false,
        etfs: [],
      },
      {
        sleeve_key: 'first',
        display_name: 'First',
        sort_order: 2,
        target_pct: '0',
        drift_band_pp: '0',
        is_direct_index_container: false,
        is_cash_sleeve: false,
        etfs: [],
      },
      {
        sleeve_key: 'middle',
        display_name: 'Middle',
        sort_order: 5,
        target_pct: '0',
        drift_band_pp: '0',
        is_direct_index_container: false,
        is_cash_sleeve: false,
        etfs: [],
      },
    ];
    const payload = policyFormToPayload(draft);
    expect(
      payload.payload?.sleeves.map(({ sleeve_key, sort_order }) => [sleeve_key, sort_order]),
    ).toEqual([
      ['first', 0],
      ['middle', 1],
      ['late', 2],
    ]);
  });
});
