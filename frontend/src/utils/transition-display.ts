import { formatUsdDetail } from './display-values';
import { easternTimeZone } from './date-display';
import { exactUsdRatio } from './exact-usd';
import type { TransitionBudgetResponse } from '@/types/api';

export { formatUsdDetail as transitionUsd } from './display-values';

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
  return `Gross gain ceiling exceeded by ${formatUsdDetail(amount)}`;
}

export function easternTaxYear(): number {
  return Number(
    new Intl.DateTimeFormat('en-US', { timeZone: easternTimeZone, year: 'numeric' }).format(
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
