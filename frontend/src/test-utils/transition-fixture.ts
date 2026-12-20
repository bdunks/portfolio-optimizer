import type {
  ManagedTransitionResponse,
  TransitionEstimatePreviewInput,
  TransitionEstimatePreviewResponse,
} from '@/types/api';

export const transitionIdentity = {
  run_id: 'synthetic-run',
  basket_revision: 1,
  transition_id: 'synthetic-transition',
  expected_transition_revision: 4,
} satisfies TransitionEstimatePreviewInput;

export const openingPreview = {
  run_id: transitionIdentity.run_id,
  basket_revision: transitionIdentity.basket_revision,
  transition_id: transitionIdentity.transition_id,
  transition_revision: transitionIdentity.expected_transition_revision,
  policy_save_token: 'policy-1',
  proposed_trade_date: '2026-01-02',
  frozen_source_generation: 1,
  later_full_sync_generation: null,
  order_count: 3,
  sell_lots: [],
  proposed: { gross_gain_usd: '5/6', realized_st_usd: '-7/12', realized_lt_usd: '5/6' },
  incremental_tax_cost_usd: null,
  before: {
    budget: {
      transition_id: transitionIdentity.transition_id,
      tax_year: 2026,
      opening: {
        tax: {
          short_term_tax_rate: null,
          long_term_tax_rate: null,
          st_loss_carryforward_usd: '0',
          lt_loss_carryforward_usd: '0',
          ytd_realized_st_usd: '15',
          ytd_realized_lt_usd: '0',
          target_retained_net_loss_usd: '0',
          ordinary_deduction_usd: '3000',
          retained_loss_discount: '0.5',
        },
        gain_budget_usd: '1.50',
        max_incremental_tax_cost_usd: '0',
        source_generation: 1,
        direct_stock_value_usd: '100',
      },
      counted: { gross_gain_usd: '0', realized_st_usd: '0', realized_lt_usd: '0' },
    },
    effective_gain_cap_usd: '1.50',
    remaining_gain_budget_usd: '3/2',
    effective_cumulative_tax_cap_usd: '0',
    counted_cumulative_tax_usd: null,
    remaining_cumulative_tax_usd: null,
  },
  current_per_basket_gain_cap_usd: null,
  current_per_basket_tax_cap_usd: '0',
  fits_current_limits: false,
} satisfies Omit<TransitionEstimatePreviewResponse, 'projected_after'>;

export const estimatePreview: TransitionEstimatePreviewResponse = {
  ...openingPreview,
  projected_after: {
    ...openingPreview.before,
    budget: { ...openingPreview.before.budget, counted: openingPreview.proposed },
    remaining_gain_budget_usd: '2/3',
  },
};

export const activeTransition: ManagedTransitionResponse = {
  revision: transitionIdentity.expected_transition_revision,
  status: 'active',
  started_at: '2026-01-02T13:00:00Z',
  updated_at: '2026-01-02T13:00:00Z',
  tax_facts_locked: true,
  planning_block_reason: null,
  provisional: estimatePreview.before,
};
