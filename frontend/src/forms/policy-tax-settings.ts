import { z } from 'zod';
import {
  isValidDecimalSyntax,
  parseSafeWholeInteger,
  type EditablePolicySettings,
} from '@/pages/policy-form';

// Minimal syntactic/wire-format guards only (decimal syntax, non-blank required strings, and safe
// integers so invalid numbers never turn into NaN). Range, sign, and cross-field rules remain
// authoritative on the backend POST /api/v1/policy/validate endpoint.
function requiredDecimal(label: string) {
  return z.string().superRefine((value, context) => {
    if (!value.trim()) {
      context.addIssue({
        code: 'custom',
        message: `${label} is required; blank values are not changed to zero.`,
      });
    } else if (!isValidDecimalSyntax(value)) {
      context.addIssue({
        code: 'custom',
        message: `${label} must be an exact decimal string.`,
      });
    }
  });
}

function nullableDecimal(label: string) {
  return z
    .string()
    .nullable()
    .superRefine((value, context) => {
      if (value !== null && value.trim() && !isValidDecimalSyntax(value)) {
        context.addIssue({
          code: 'custom',
          message: `${label} must be an exact decimal string or blank (null).`,
        });
      }
    });
}

function requiredBatchInteger(label: string) {
  return z.string().superRefine((value, context) => {
    if (parseSafeWholeInteger(value) === null) {
      context.addIssue({
        code: 'custom',
        message: `${label} must be a safe whole number.`,
      });
    }
  });
}

export const policyTaxSettingsSchema = z.object({
  short_term_tax_rate: nullableDecimal('ST tax rate'),
  long_term_tax_rate: nullableDecimal('LT tax rate'),
  st_loss_carryforward_usd: requiredDecimal('ST loss carryforward'),
  lt_loss_carryforward_usd: requiredDecimal('LT loss carryforward'),
  ytd_realized_st_usd: requiredDecimal('YTD realized ST'),
  ytd_realized_lt_usd: requiredDecimal('YTD realized LT'),
  target_retained_net_loss_usd: requiredDecimal('retained net loss target'),
  ordinary_income_deduction_limit_usd: requiredDecimal('ordinary-income deduction limit'),
  carryforward_loss_discount_factor: requiredDecimal('carryforward discount factor'),
  min_tlh_loss_pct: requiredDecimal('minimum TLH loss percent'),
  min_tlh_loss_usd: requiredDecimal('minimum TLH loss USD'),
  gain_budget_usd: nullableDecimal('gain budget'),
  max_incremental_tax_cost_usd: nullableDecimal('maximum tax cost'),
  st_gain_limit_usd: nullableDecimal('ST gain limit'),
  lt_gain_limit_usd: nullableDecimal('LT gain limit'),
  max_sell_tickers_per_batch: requiredBatchInteger('max sell tickers per batch'),
  max_sell_lots_per_batch: requiredBatchInteger('max sell lots per batch'),
  max_total_orders_per_batch: requiredBatchInteger('max total orders per batch'),
  max_batch_turnover_pct: requiredDecimal('maximum batch turnover'),
  max_sector_drift_pp: nullableDecimal('maximum sector drift'),
  objective_band_weight: requiredDecimal('band objective weight'),
  objective_allocation_weight: requiredDecimal('allocation objective weight'),
  objective_tax_weight: requiredDecimal('tax objective weight'),
  objective_cleanup_weight: requiredDecimal('cleanup objective weight'),
}) satisfies z.ZodType<EditablePolicySettings>;
