import { describe, expect, it } from 'vitest';
import { renderToString } from '@vue/server-renderer';
import { createPinia } from 'pinia';
import { createSSRApp } from 'vue';
import { api } from '@/services/api';
import { createWorkspaceStore } from '@/stores/workspace-store';
import RecommendationsPage from './RecommendationsPage.vue';
import type {
  FrozenRunDisplayContextResponse,
  OptimizerRecommendationsResponse,
} from '@/types/api';

import {
  canonicalLegs,
  requestGroupSelection,
  requestAllGroupSelection,
  postTradeNetLossUsd,
  selectedSellGainUsd,
  selectedSellGrossLossUsd,
  extractNoTradeReason,
  hasValidRunLinkage,
  optimizerOutcomeMessage,
  unlinkedLegs,
} from './recommendations-state';

const frozenDisplayContext = {
  available: true,
  source: 'frozen_input_bundle',
  policy_revision_id: 'policy-fixture',
  revision_number: 1,
  created_at: '2025-01-01T00:00:00Z',
  activated_at: '2025-01-01T00:00:00Z',
  sleeves: [],
  settings: { target_retained_net_loss_usd: '3000.00' },
  allowed_securities: [],
  unavailable_reason: null,
} satisfies FrozenRunDisplayContextResponse;
const run = {
  run_id: 'run-fixture',
  basket_revision: 1,
  status: 'complete',
  policy_revision_id: 'policy-fixture',
  source_generation: 1,
  as_of: '2025-01-01T00:00:00Z',
  solver_version: 'test-optimizer',
  actionable: false,
  input_fingerprint: null,
  source_checksum: null,
  mode: 'orders_20',
  batch_settings: { mode: 'orders_20', order_limit: 20 },
  estimated_realized_st_usd: '-4.00',
  estimated_realized_lt_usd: '0.00',
  estimated_tax_benefit_usd: null,
  estimated_tax_benefit_status: 'optimizer_unavailable',
  lots_sold_count: 0,
  positions_exited_count: 0,
  orders_count: 0,
  cash_before_usd: null,
  cash_after_usd: null,
  portfolio_effects: null,
  constraints_satisfied: null,
  no_trade_reason: null,
  warnings: [],
  tax_profile_configured: false,
  frozen_display_context: frozenDisplayContext,
  groups: [
    {
      group_id: 'group-a',
      rank: 1,
      group_type: 'optimizer_trade',
      sleeve_key: 'us',
      rationale: 'Fixture rationale',
      estimated_benefit_usd: null,
      impact: {
        wash_status: 'validated',
        selected_sell_lots_count: 0,
        sell_proceeds_usd: '20.00',
        realized_st_usd: '-4.00',
        realized_lt_usd: '0.00',
        replacement_buy_shares: '0',
        replacement_buy_cost_usd: '0.00',
        cash_after_usd: '20.00',
        portfolio_effects: {
          allocation: { current: null, proposed: null, target: null },
          us_transition: null,
        },
      },
      dependencies: [],
      selected: false,

      leg_ids: ['sell-a', 'buy-shared'],
      warnings: [],
    },
    {
      group_id: 'group-b',
      rank: 2,
      group_type: 'optimizer_trade',
      sleeve_key: 'us',
      rationale: 'Second fixture rationale',
      estimated_benefit_usd: null,
      impact: {
        wash_status: 'validated',
        selected_sell_lots_count: 0,
        sell_proceeds_usd: '30.00',
        realized_st_usd: '-2.00',
        realized_lt_usd: '0.00',
        replacement_buy_shares: '0',
        replacement_buy_cost_usd: '0.00',
        cash_after_usd: '30.00',
        portfolio_effects: {
          allocation: { current: null, proposed: null, target: null },
          us_transition: null,
        },
      },
      dependencies: [],
      selected: false,

      leg_ids: ['sell-b', 'buy-shared'],
      warnings: [],
    },
  ],
  consolidated_legs: [
    {
      leg_id: 'sell-a',
      side: 'SELL',
      ticker: 'AAPL',
      shares: '1',
      estimated_unit_price_usd: '20.00',
      estimated_notional_usd: '20.00',
      net_st_realized_usd: '-4.00',
      net_lt_realized_usd: '0.00',
      selected: false,
      group_ids: ['group-a'],
      sequence: 1,
      dependencies: [],
      selected_lots: [
        {
          broker_lot_id: 'broker-lot-a',
          shares: '1',
          acquired_date: '2024-01-01',
          adjusted_basis_usd: '24.00',
          st_lt: 'ST',
          realized_pl_usd: '-4.00',
          selected: false,
        },
      ],
      details: {},
    },
    {
      leg_id: 'sell-b',
      side: 'SELL',
      ticker: 'MSFT',
      shares: '1',
      estimated_unit_price_usd: '30.00',
      estimated_notional_usd: '30.00',
      net_st_realized_usd: '-2.00',
      net_lt_realized_usd: '0.00',
      selected: false,
      group_ids: ['group-b'],
      sequence: 2,
      dependencies: [],
      selected_lots: [
        {
          broker_lot_id: 'broker-lot-b',
          shares: '1',
          acquired_date: '2023-01-01',
          adjusted_basis_usd: '32.00',
          st_lt: 'LT',
          realized_pl_usd: '-2.00',
          selected: false,
        },
      ],
      details: {},
    },
    {
      leg_id: 'buy-shared',
      side: 'BUY',
      ticker: 'VTI',
      shares: '1',
      estimated_unit_price_usd: '50.00',
      estimated_notional_usd: '50.00',
      net_st_realized_usd: '0.00',
      net_lt_realized_usd: '0.00',
      selected: false,
      group_ids: ['group-a', 'group-b'],
      sequence: 3,
      dependencies: ['sell-a', 'sell-b'],
      selected_lots: [],
      details: {},
    },
  ],
} satisfies OptimizerRecommendationsResponse;

describe('recommendations selection state', () => {
  it('sums selected negative lot P/L exactly and excludes signed leg nets and unselected lots', () => {
    const firstSell = run.consolidated_legs[0]!;
    const secondSell = run.consolidated_legs[1]!;
    const selectedFirst = {
      ...firstSell,
      selected: true,
      selected_lots: [
        { ...firstSell.selected_lots[0]!, realized_pl_usd: '-1.25', selected: true },
        {
          ...firstSell.selected_lots[0]!,
          broker_lot_id: 'positive-lot',
          realized_pl_usd: '3.00',
          selected: true,
        },
        {
          ...firstSell.selected_lots[0]!,
          broker_lot_id: 'unselected-loss',
          realized_pl_usd: '-8.00',
          selected: false,
        },
      ],
    };
    const selectedSecond = {
      ...secondSell,
      selected: true,
      selected_lots: [
        { ...secondSell.selected_lots[0]!, realized_pl_usd: '-0.05', selected: true },
      ],
    };
    const selectedBuy = { ...run.consolidated_legs[2]!, selected: true };

    expect(selectedSellGrossLossUsd([selectedFirst, selectedSecond, selectedBuy])).toBe('1.30');
  });

  it('returns exact zero for no selected SELL losses and withholds malformed selected lot values', () => {
    const sell = run.consolidated_legs[0]!;
    expect(selectedSellGrossLossUsd([sell])).toBe('0.00');
    expect(
      selectedSellGrossLossUsd([
        {
          ...sell,
          selected: true,
          selected_lots: [{ ...sell.selected_lots[0]!, selected: false }],
        },
      ]),
    ).toBeNull();
    expect(
      selectedSellGrossLossUsd([
        {
          ...sell,
          selected: true,
          selected_lots: [
            { ...sell.selected_lots[0]!, realized_pl_usd: 'not-a-decimal', selected: true },
          ],
        },
      ]),
    ).toBeNull();
  });
  it('sums only positive selected SELL-lot P/L exactly and withholds incomplete selections', () => {
    const sell = run.consolidated_legs[0]!;
    const selectedSell = {
      ...sell,
      selected: true,
      selected_lots: [
        {
          ...sell.selected_lots[0]!,
          broker_lot_id: 'gain-a',
          realized_pl_usd: '1.25',
          selected: true,
        },
        {
          ...sell.selected_lots[0]!,
          broker_lot_id: 'gain-b',
          realized_pl_usd: '0.005',
          selected: true,
        },
        {
          ...sell.selected_lots[0]!,
          broker_lot_id: 'loss',
          realized_pl_usd: '-9.00',
          selected: true,
        },
        {
          ...sell.selected_lots[0]!,
          broker_lot_id: 'unselected',
          realized_pl_usd: '100',
          selected: false,
        },
      ],
    };
    expect(selectedSellGainUsd([selectedSell])).toBe('1.255');
    expect(selectedSellGainUsd([sell])).toBe('0.00');
    expect(selectedSellGainUsd([{ ...selectedSell, selected_lots: [] }])).toBeNull();
    expect(
      selectedSellGainUsd([
        {
          ...selectedSell,
          selected_lots: [{ ...selectedSell.selected_lots[0]!, realized_pl_usd: 'bad' }],
        },
      ]),
    ).toBeNull();
  });

  it('derives retained post-trade net loss from validated API tax assessment with exact ST/LT netting', () => {
    expect(postTradeNetLossUsd(undefined)).toBeNull();
    expect(
      postTradeNetLossUsd({
        tax_assessment: { post_trade_st_net_usd: '-100.25', post_trade_lt_net_usd: '0.10' },
      }),
    ).toBe('100.15');
    expect(
      postTradeNetLossUsd({
        tax_assessment: { post_trade_st_net_usd: '-0.005', post_trade_lt_net_usd: '-0.005' },
      }),
    ).toBe('0.010');
    expect(
      postTradeNetLossUsd({
        tax_assessment: { post_trade_st_net_usd: '-2.00', post_trade_lt_net_usd: '3.00' },
      }),
    ).toBe('0.00');
    expect(
      postTradeNetLossUsd({
        tax_assessment: { post_trade_st_net_usd: '-2.00', post_trade_lt_net_usd: null },
      }),
    ).toBeNull();
  });

  it('maps detailed optimizer outcomes before top-level statuses without inferring infeasibility', () => {
    expect(
      optimizerOutcomeMessage({
        status: 'complete',
        optimizer_metrics: { optimizer_status: 'no_trade' },
        no_trade_reason: { message: '  No candidates.  ' },
      }),
    ).toBe('No trade was recommended. No candidates.');
    expect(optimizerOutcomeMessage({ status: 'no_trade', no_trade_reason: '  ' })).toBe(
      'No trade was recommended.',
    );
    expect(
      optimizerOutcomeMessage({
        status: 'failed',
        optimizer_metrics: { optimizer_status: 'search_incomplete' },
        no_trade_reason: null,
      }),
    ).toContain('feasibility is not established');
    expect(
      optimizerOutcomeMessage({
        status: 'complete',
        optimizer_metrics: {
          optimizer_status: 'search_incomplete',
          search_evidence: { feasibility_proven: true },
        },
        no_trade_reason: null,
      }),
    ).toBe('The optimizer search was incomplete. The best validated basket found is shown below.');
    expect(
      optimizerOutcomeMessage({
        status: 'infeasible',
        optimizer_metrics: { optimizer_status: 'infeasible' },
        no_trade_reason: null,
      }),
    ).toBe('The confirmed optimizer run is infeasible.');
    expect(
      optimizerOutcomeMessage({
        status: 'complete',
        optimizer_metrics: { optimizer_status: 'ready' },
        no_trade_reason: null,
      }),
    ).toBeNull();
    expect(optimizerOutcomeMessage({ status: 'failed', no_trade_reason: null })).toContain(
      'failed',
    );
    expect(optimizerOutcomeMessage({ status: 'failed', no_trade_reason: null })).toContain(
      'failed',
    );
  });
  it('keeps a canonical shared BUY leg unique and links it from both groups', () => {
    expect(canonicalLegs(run).filter((leg) => leg.leg_id === 'buy-shared')).toHaveLength(1);
  });

  it('rejects missing canonical leg IDs and mismatched bidirectional links', () => {
    expect(hasValidRunLinkage(run)).toBe(true);
    const [firstGroup, ...otherGroups] = run.groups;
    for (const legIds of [
      [...firstGroup!.leg_ids, 'missing'],
      firstGroup!.leg_ids.filter((id) => id !== 'sell-a'),
      [...firstGroup!.leg_ids, 'sell-b'],
    ]) {
      expect(
        hasValidRunLinkage({
          ...run,
          groups: [{ ...firstGroup!, leg_ids: legIds }, ...otherGroups],
        }),
      ).toBe(false);
    }
    expect(hasValidRunLinkage({ ...run, groups: otherGroups })).toBe(false);
    const contradictoryLinks = {
      ...run,
      consolidated_legs: run.consolidated_legs.map((leg) =>
        leg.leg_id === 'sell-a' ? { ...leg, group_ids: ['group-b'] } : leg,
      ),
    };
    expect(unlinkedLegs(contradictoryLinks).map((leg) => leg.leg_id)).toEqual(['sell-a']);
    expect(hasValidRunLinkage(contradictoryLinks)).toBe(false);
    expect(
      hasValidRunLinkage({ ...run, groups: null } as unknown as OptimizerRecommendationsResponse),
    ).toBe(false);
  });

  it('extracts meaningful API reasons without trimming the displayed copy', () => {
    expect(extractNoTradeReason('  reason  ')).toBe('  reason  ');
    expect(extractNoTradeReason({ message: '  reason  ' })).toBe('  reason  ');
    for (const reason of [
      '  ',
      { message: '  ' },
      { message: 42 },
      {},
      ['reason'],
      null,
      undefined,
    ]) {
      expect(extractNoTradeReason(reason)).toBeNull();
    }
  });

  it('restores SELL groups without requesting a cash-funded BUY group', () => {
    const cleared: OptimizerRecommendationsResponse = {
      ...run,
      groups: [
        { ...run.groups[0]!, selected: false, leg_ids: [] },
        { ...run.groups[1]!, selected: true, leg_ids: ['buy-shared'] },
      ],
      consolidated_legs: [
        { ...run.consolidated_legs[2]!, selected: true, group_ids: ['group-b'], dependencies: [] },
      ],
    };

    expect(requestGroupSelection(cleared, 'group-a', true)).toEqual({
      selected_group_ids: ['group-a'],
    });
    expect(requestAllGroupSelection(cleared)).toEqual({ selected_group_ids: ['group-a'] });
  });

  it('recalculates selection for optimizer-produced groups only', () => {
    const selectedRun: OptimizerRecommendationsResponse = {
      ...run,
      groups: run.groups.map((group) => ({ ...group, selected: true })),
    };

    expect(requestGroupSelection(selectedRun, 'group-a', false)).toEqual({
      selected_group_ids: ['group-b'],
    });

    const cleared: OptimizerRecommendationsResponse = {
      ...run,
      groups: run.groups.map((group) => ({ ...group, selected: false, leg_ids: [] })),
      consolidated_legs: [],
    };
    expect(requestGroupSelection(cleared, 'group-a', true)).toEqual({
      selected_group_ids: ['group-a'],
    });
    expect(requestAllGroupSelection(cleared)).toEqual({
      selected_group_ids: cleared.groups.map((group) => group.group_id),
    });
  });
});

it('reopens frozen Full scope with consolidated counts and the actual loss-first trade-off', async () => {
  const proposed = {
    cash_after_usd: '9',
    retired_usd: '2000',
    direct_usd: '1000',
    orders: 3,
    lots: 2,
  };
  const lossFirst = {
    cash_after_usd: '9',
    retired_usd: '500',
    direct_usd: '2500',
    orders: 2,
    lots: 1,
  };
  const saved: OptimizerRecommendationsResponse = {
    ...run,
    mode: 'full_portfolio',
    batch_settings: { mode: 'full_portfolio', order_limit: null },
    lots_sold_count: 2,
    orders_count: 3,
    constraints_satisfied: true,
    estimated_realized_st_usd: '0',
    estimated_realized_lt_usd: '0',
    estimated_tax_benefit_usd: '0',
    estimated_tax_benefit_status: 'available',
    tax_profile_configured: true,
    groups: run.groups.map((group) => ({ ...group, selected: true, impact: null })),
    consolidated_legs: run.consolidated_legs.map((leg, index) => {
      if (leg.side === 'BUY') {
        return {
          ...leg,
          selected: true,
          shares: '1',
          estimated_unit_price_usd: '2026',
          estimated_notional_usd: '2026',
        };
      }
      const price = index === 0 ? '500' : '1500';
      const pl = index === 0 ? '-100' : '100';
      return {
        ...leg,
        selected: true,
        net_st_realized_usd: '0',
        net_lt_realized_usd: pl,
        estimated_unit_price_usd: price,
        estimated_notional_usd: price,
        selected_lots: leg.selected_lots.map((lot) => ({
          ...lot,
          selected: true,
          st_lt: 'LT',
          adjusted_basis_usd: index === 0 ? '600' : '1400',
          realized_pl_usd: pl,
        })),
      };
    }),
    frozen_display_context: {
      ...frozenDisplayContext,
      settings: {
        gain_budget_usd: null,
        max_incremental_tax_cost_usd: '0',
        short_term_tax_rate: '0.35',
        long_term_tax_rate: '0.15',
        target_retained_net_loss_usd: '0',
      },
    },
    optimizer_metrics: {
      comparisons: { cash_only: 'omitted', loss_first: 'validated', funded_no_gain: 'validated' },
      allocation_review: {
        decision: 'Including gains retires more individual stocks.',
        stock_exit: 'full',
        settled_buying_power_usd: '35',
        sale_proceeds_usd: '2000',
        buy_cost_usd: '2026',
        proposed,
        loss_first: lossFirst,
        funded_no_gain: lossFirst,
        loss_first_source: 'funded_no_gain',
        versus_loss_first: { extra_retired_usd: '1500', extra_tax_usd: '0' },
        gains_matched_by_basket_losses_usd: '100',
      },
    },
  };
  const pinia = createPinia();
  const store = createWorkspaceStore({ ...api, getRecommendations: () => Promise.resolve(saved) })(
    pinia,
  );
  const app = createSSRApp(RecommendationsPage).use(pinia);
  try {
    await store.openSavedRun(saved.run_id);
    const html = await renderToString(app);
    expect(store.optimizerMode).toBe('orders_20');
    expect(html).toContain('Full portfolio · 3 orders ·');
    expect(html).toContain('2 SELL lots');
    expect(html).toMatch(/Order limit<\/dt><dd[^>]*>Uncapped/);
    expect(html).toMatch(/Gross gains allowed<\/dt><dd[^>]*>Uncapped/);
    expect(html).toMatch(/Maximum added tax<\/dt><dd[^>]*>0/);
    expect(html).toContain('Cash only: skipped or incomplete');
    expect(html).toContain('Opening settled buying power');
    expect(html).toContain('Compared with the strongest validated loss-first alternative:');
    expect(html).toContain('1500 USD more stock retired · 0 USD incremental modeled tax cost.');
    expect(html).toContain('Source: funded no-gain basket');
  } finally {
    store.$dispose();
  }
});
