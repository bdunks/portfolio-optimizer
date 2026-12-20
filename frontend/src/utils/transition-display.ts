import { formatUsd } from './display-values';
import { exactUsdRatio } from './exact-usd';
import type { TransitionBudgetResponse } from '@/types/api';

/** Round rational API values without converting either integer to a JS number. */
export function transitionUsd(value: string | null, missing = 'Unavailable'): string {
  const ratio = value?.includes('/') ? exactUsdRatio(value) : null;
  if (!ratio) return formatUsd(value, missing);
  const { numerator, denominator } = ratio;
  const negative = numerator < 0n;
  const scaled = (negative ? -numerator : numerator) * 100n;
  const cents = (scaled * 2n + denominator) / (2n * denominator);
  if (cents === 0n && scaled > 0n)
    return `${negative ? 'Between −0.01 and 0' : 'Less than 0.01'} USD`;
  const rounded = `${negative ? '-' : ''}${cents / 100n}.${String(cents % 100n).padStart(2, '0')}`;
  return `${scaled % denominator === 0n ? '' : '≈ '}${formatUsd(rounded)}`;
}

// Remaining gross headroom is clamped to zero; only an exact comparison distinguishes overage.
export function grossLimitStatus(budget: TransitionBudgetResponse): string | null {
  const cap = budget.effective_gain_cap_usd;
  if (cap === null) return null;
  const limit = exactUsdRatio(cap);
  const counted = exactUsdRatio(budget.budget.counted.gross_gain_usd);
  if (!limit || !counted) return null;
  const difference = counted.numerator * limit.denominator - limit.numerator * counted.denominator;
  if (difference < 0n) return null;
  if (difference === 0n) return 'Gross gain ceiling exhausted';
  const denominator = counted.denominator * limit.denominator;
  let a = difference;
  let b = denominator;
  while (b !== 0n) [a, b] = [b, a % b];
  const amount = denominator === a ? `${difference / a}` : `${difference / a}/${denominator / a}`;
  return `Gross gain ceiling exceeded by ${amount} USD (exact)`;
}

export function easternTaxYear(): number {
  return Number(
    new Intl.DateTimeFormat('en-US', { timeZone: 'America/New_York', year: 'numeric' }).format(
      new Date(),
    ),
  );
}

export const lockedTaxSettings = [
  'short_term_tax_rate',
  'long_term_tax_rate',
  'st_loss_carryforward_usd',
  'lt_loss_carryforward_usd',
  'ytd_realized_st_usd',
  'ytd_realized_lt_usd',
  'target_retained_net_loss_usd',
] as const;
