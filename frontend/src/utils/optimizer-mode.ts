import type { OptimizerRunInput } from '@/types/api';

export const optimizerModeLabel = {
  orders_20: '20 orders',
  full_portfolio: 'Full portfolio',
} satisfies Record<NonNullable<OptimizerRunInput['mode']>, string>;

export const confirmedPlanScopeLabel = { ...optimizerModeLabel, orders_20: '20-order maximum' };
