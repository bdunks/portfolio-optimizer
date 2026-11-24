import { z } from 'zod';
import {
  isValidDecimalSyntax,
  parseSafeWholeInteger,
  type EditablePolicySettings,
} from '@/pages/policy-form';

const DECIMAL_WITH_EXPONENT_PATTERN = /^([+-]?)(?:(\d+)(?:\.(\d*))?|\.(\d+))(?:[eE]([+-]?\d+))?$/;
const MAX_DECIMAL_SHIFT_LENGTH = 4096;

function parseBoundedInt(text: string): number | null {
  let sign = 1;
  let index = 0;
  if (text[0] === '-') {
    sign = -1;
    index = 1;
  } else if (text[0] === '+') {
    index = 1;
  }
  if (index >= text.length) return null;
  let value = 0;
  for (; index < text.length; index += 1) {
    const code = text.charCodeAt(index) - 48;
    if (code < 0 || code > 9) return null;
    value = value * 10 + code;
    if (value > MAX_DECIMAL_SHIFT_LENGTH) return null;
  }
  return sign * value;
}

function shiftDecimalString(raw: string, shiftRightBy: number): string | null {
  const trimmed = raw.trim();
  if (!trimmed || trimmed.length > MAX_DECIMAL_SHIFT_LENGTH) return null;
  const match = DECIMAL_WITH_EXPONENT_PATTERN.exec(trimmed);
  if (!match) return null;

  const sign = match[1] === '-' ? '-' : '';
  const intPart = match[2] ?? '';
  const fracPart = match[3] ?? match[4] ?? '';
  const exponentText = match[5];

  let exponent = 0;
  if (exponentText !== undefined) {
    const parsedExp = parseBoundedInt(exponentText);
    if (parsedExp === null) return null;
    exponent = parsedExp;
  }

  const allDigits = `${intPart}${fracPart}`;
  if (/^0+$/.test(allDigits)) return '0';

  const point = intPart.length + exponent + shiftRightBy;
  if (point > MAX_DECIMAL_SHIFT_LENGTH || allDigits.length - point > MAX_DECIMAL_SHIFT_LENGTH) {
    return null;
  }

  let whole: string;
  let fraction: string;
  if (point <= 0) {
    whole = '0';
    fraction = `${'0'.repeat(-point)}${allDigits}`;
  } else if (point >= allDigits.length) {
    whole = `${allDigits}${'0'.repeat(point - allDigits.length)}`;
    fraction = '';
  } else {
    whole = allDigits.slice(0, point);
    fraction = allDigits.slice(point);
  }

  whole = whole.replace(/^0+(?=\d)/, '') || '0';
  fraction = fraction.replace(/0+$/, '');

  const combined = fraction.length > 0 ? `${whole}.${fraction}` : whole;
  if (combined.length + sign.length > MAX_DECIMAL_SHIFT_LENGTH) return null;
  return `${sign}${combined}`;
}

/** Convert an API decimal-fraction tax rate (e.g. "0.37") to a UI percentage string ("37"). */
export function fractionToPercentString(value: string | null | undefined): string {
  if (value === null || value === undefined || !value.trim()) return '';
  return shiftDecimalString(value, 2) ?? value;
}

/** Convert a UI percentage tax rate (e.g. "37") to an API decimal-fraction string ("0.37"). */
export function percentToFractionString(value: string | null | undefined): string | null {
  if (value === null || value === undefined || !value.trim()) return null;
  return shiftDecimalString(value, -2) ?? value;
}

// Minimal syntactic/wire-format guards only (decimal syntax, non-blank required strings, and safe
// integers so invalid numbers never turn into NaN). Range, sign, and cross-field rules remain
// authoritative on the backend PUT /api/v1/policy endpoint.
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
  us_etf_target_pct: requiredDecimal('US ETF target percent'),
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
