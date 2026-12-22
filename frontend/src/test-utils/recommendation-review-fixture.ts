import type {
  OptimizerRecommendationsResponse,
  PolicyDocument,
  PortfolioReadyResponse,
  RecommendationGroupResponse,
  RecommendationLegResponse,
  WashHistoryReviewResponse,
} from '@/types/api';

const cases = {
  'orders-20': { sells: 17, lots: 92, exits: 7, buys: 2 },
  'full-portfolio': { sells: 44, lots: 155, exits: 15, buys: 2 },
  'shared-buy': { sells: 2, lots: 3, exits: 1, buys: 1 },
} as const;

export function reviewCase(value: string | null): keyof typeof cases {
  if (value === 'full-portfolio' || value === 'shared-buy' || value === 'orders-20') return value;
  if (value === null) return 'orders-20';
  throw new Error(`Unknown review case: ${value}`);
}

const purpose = 'Reduce individual stock exposure; proceeds join available cash';
const sleeveLabel = 'US equities';
const policyId = 'synthetic-review-policy';
const fundTickers = ['QXFU', 'QXFI'];
const sum = (values: number[]) => values.reduce((total, value) => total + value, 0);
const sellShares = (eighths: number) => (eighths / 8).toFixed(3);
const buyShares = (costUsd: number) =>
  `${Math.floor(costUsd / 50)}.${String((costUsd % 50) * 2).padStart(2, '0')}`;
const tickerFor = (index: number) =>
  `QX${String.fromCharCode(65 + Math.floor(index / 26), 65 + (index % 26))}`;

export function recommendationReviewFixture(name: keyof typeof cases, comparison = false) {
  const shared = name === 'shared-buy';
  const incomplete = name === 'full-portfolio';
  const mode = incomplete ? 'full_portfolio' : 'orders_20';
  const date = shared ? '2026-07-10' : '2026-04-06';
  const snapshotDate = shared ? '2026-07-05' : date;
  const pricesUpdatedAt = `${snapshotDate}T14:29:12Z`;
  const asOf = `${snapshotDate}T14:30:25Z`;
  const verified: [string, string] = [shared ? '2026-06-05' : '2026-03-07', snapshotDate];
  const groupIds = shared ? ['review-1', 'review-2'] : ['review-1'];
  const groupFor = (index: number) => (shared && index === 1 ? 'review-2' : 'review-1');
  const sleeves = [
    {
      sleeve_key: 'us',
      display_name: sleeveLabel,
      sort_order: 0,
      target_pct: shared ? '100' : '60',
      drift_band_pp: '5',
      is_direct_index_container: true,
      is_cash_sleeve: false,
    },
    ...(!shared
      ? [
          {
            sleeve_key: 'international',
            display_name: 'International equities',
            sort_order: 1,
            target_pct: '40',
            drift_band_pp: '5',
            is_direct_index_container: false,
            is_cash_sleeve: false,
          },
        ]
      : []),
    {
      sleeve_key: 'cash',
      display_name: 'Cash',
      sort_order: 2,
      target_pct: '0',
      drift_band_pp: '0',
      is_direct_index_container: false,
      is_cash_sleeve: true,
    },
  ];
  const policy: PolicyDocument = {
    settings: {
      stock_exit: 'full',
      short_term_tax_rate: '0',
      long_term_tax_rate: '0',
      st_loss_carryforward_usd: '0',
      lt_loss_carryforward_usd: '0',
      ytd_realized_st_usd: '0',
      ytd_realized_lt_usd: '0',
      target_retained_net_loss_usd: '0',
      min_tlh_loss_pct: '0',
      min_tlh_loss_usd: '0',
      gain_budget_usd: '0',
      max_incremental_tax_cost_usd: '0',
    },
    sleeves: sleeves.map((sleeve) => ({
      ...sleeve,
      etfs: sleeve.is_cash_sleeve
        ? []
        : fundTickers.slice(sleeve.sort_order, sleeve.sort_order + 1),
    })),
  };

  function buildSales(plan: keyof typeof cases, tickerOffset = 0) {
    const spec = cases[plan];
    const firstLots = shared ? 2 : 13;
    const otherLots = spec.lots - firstLots;
    return Array.from({ length: spec.sells }, (_, index) => {
      const lotCount =
        index === 0
          ? firstLots
          : Math.floor(otherLots / (spec.sells - 1)) +
            Number(index <= otherLots % (spec.sells - 1));
      const ticker = tickerFor(index + tickerOffset);
      const groupId = groupFor(index);
      // Amounts are whole dollars: one eighth of a share sells for $5, with $1 loss below basis.
      // The second group sells at basis, so only the first group's sale needs acquisition review.
      const lossPerEighth = shared && index === 1 ? 0 : 1;
      const lots = Array.from({ length: lotCount }, (_, lot) => ({
        eighths: index === 0 && lot === 0 ? 33 : 1 + (lot % 3),
        term: lot % 2 === 0 ? ('ST' as const) : ('LT' as const),
      }));
      const sold = sum(lots.map(({ eighths }) => eighths));
      const holding = sold + Number(index >= spec.exits); // One extra eighth remains in the first lot of each trimmed position.
      const st =
        -lossPerEighth *
        sum(lots.filter(({ term }) => term === 'ST').map(({ eighths }) => eighths));
      const lt =
        -lossPerEighth *
        sum(lots.filter(({ term }) => term === 'LT').map(({ eighths }) => eighths));
      const leg: RecommendationLegResponse = {
        leg_id: `sell-${ticker}`,
        ticker,
        side: 'SELL',
        sequence: index + 1,
        group_ids: [groupId],
        selected: true,
        dependencies: [],
        shares: sellShares(sold),
        estimated_unit_price_usd: '40',
        estimated_notional_usd: String(sold * 5),
        net_st_realized_usd: String(st),
        net_lt_realized_usd: String(lt),
        selected_lots: lots.map(({ eighths, term }, lot) => ({
          broker_lot_id: `REVIEW-${ticker}-${lot + 1}`,
          shares: sellShares(eighths),
          st_lt: term,
          acquired_date: term === 'ST' ? '2026-01-05' : '2024-10-07',
          adjusted_basis_usd: String(40 + lossPerEighth * 8),
          realized_pl_usd: String(-eighths * lossPerEighth),
          selected: true,
        })),
        details: { purpose, sleeve_label: sleeveLabel },
      };
      return { leg, holding, sold, st, lt, lotCount, groupId, ticker, lossPerEighth };
    });
  }
  // The comparison proposals sell different groups of stocks from the same opening book.
  const paired = comparison && !shared;
  const fullOffset = cases['orders-20'].sells;
  const sales = buildSales(name, paired && incomplete ? fullOffset : 0);
  const opening = paired
    ? [
        ...(incomplete ? buildSales('orders-20') : sales),
        ...(incomplete ? sales : buildSales('full-portfolio', fullOffset)),
      ]
    : sales;
  const proceeds = sum(sales.map(({ sold }) => sold * 5));
  const openingValue = sum(opening.map(({ holding }) => holding * 5));
  const remainingValue = openingValue - proceeds;
  const costs = shared ? [proceeds] : [(proceeds * 3) / 5, (proceeds * 2) / 5];
  const dependencies = sales.map(({ leg }) => leg.leg_id);
  const buys = costs.map((cost, index): RecommendationLegResponse => ({
    leg_id: `buy-${fundTickers[index]}`,
    ticker: fundTickers[index]!,
    side: 'BUY',
    sequence: sales.length + index + 1,
    group_ids: groupIds,
    selected: true,
    dependencies,
    shares: buyShares(cost),
    estimated_unit_price_usd: '50',
    estimated_notional_usd: String(cost),
    net_st_realized_usd: '0',
    net_lt_realized_usd: '0',
    selected_lots: [],
    details: {
      purpose:
        index === 0 ? 'Reinvest pooled proceeds in US equities' : 'Fund an underweight sleeve',
      sleeve_label: policy.sleeves[index]!.display_name,
    },
  }));
  const legs = [...sales.map(({ leg }) => leg), ...buys];

  const saleWash = sales
    .filter(({ lossPerEighth }) => lossPerEighth > 0)
    .flatMap(({ leg, ticker, groupId }) =>
      leg.selected_lots.map(({ broker_lot_id }) => ({
        ticker,
        broker_lot_id,
        trade_group_id: groupId,
        planning_eligible: true,
        blocking_reasons: [],
        conflicting_transaction_keys: [],
        manual_review_required: shared,
        review_reasons: shared ? ['incomplete_acquisition_history'] : [],
        no_buy_through: shared ? '2026-08-09' : '2026-05-06',
        next_eligible_purchase_date: shared ? '2026-08-10' : '2026-05-07',
      })),
    );
  const groups = groupIds.map((group_id, index): RecommendationGroupResponse => {
    const owned = sales.filter(({ groupId }) => groupId === group_id);
    const wash_history_reviews: WashHistoryReviewResponse[] = shared
      ? [
          ...owned
            .filter(({ lossPerEighth }) => lossPerEighth > 0)
            .map(({ leg, ticker }) => ({
              leg_id: leg.leg_id,
              ticker,
              side: 'SELL' as const,
              reason: 'incomplete_acquisition_history' as const,
              broker_lot_ids: leg.selected_lots.map(({ broker_lot_id }) => broker_lot_id),
              verification_instruction:
                'Check for purchases of this security on the uncovered dates.',
            })),
          ...buys.map((leg) => ({
            leg_id: leg.leg_id,
            ticker: leg.ticker!,
            side: 'BUY' as const,
            reason: 'incomplete_executed_loss_history' as const,
            broker_lot_ids: [],
            verification_instruction:
              'Check for executed loss sales of this security on the uncovered dates.',
          })),
        ].map((notice) => ({
          ...notice,
          proposed_trade_date: date,
          verified_interval: verified,
          missing_intervals: [['2026-07-06', '2026-07-10']],
        }))
      : [];
    return {
      group_id,
      rank: index + 1,
      group_type: 'optimizer_trade',
      sleeve_key: 'us',
      rationale: purpose,
      estimated_benefit_usd: null,
      selected: true,
      dependencies,
      leg_ids: [...owned.map(({ leg }) => leg.leg_id), ...buys.map(({ leg_id }) => leg_id)],
      warnings: shared
        ? ['Shared replacement-buy effects are not attributed to one trade group.']
        : [],
      wash_history_reviews,
      impact: {
        wash_status: shared ? 'manual_review' : 'validated',
        selected_sell_lots_count: sum(owned.map(({ lotCount }) => lotCount)),
        sell_proceeds_usd: String(sum(owned.map(({ sold }) => sold * 5))),
        realized_st_usd: String(sum(owned.map(({ st }) => st))),
        realized_lt_usd: String(sum(owned.map(({ lt }) => lt))),
        replacement_buy_shares: shared ? null : buyShares(proceeds),
        replacement_buy_cost_usd: shared ? null : String(proceeds),
        cash_after_usd: shared ? null : '0',
        portfolio_effects: null,
      },
    };
  });

  const lotsSold = sum(sales.map(({ lotCount }) => lotCount));
  function alignment(internationalValue: number) {
    // The two stock sleeves have equal and opposite drift; cash is at its zero target.
    const driftCents = shared ? 0 : openingValue * 40 - internationalValue * 100;
    const outsideCents = Math.max(0, driftCents - openingValue * 5);
    return {
      band_gap_usd: ((outsideCents * 2) / 100).toFixed(2),
      cash_needed_usd: (outsideCents / 100).toFixed(2),
    };
  }
  const noTrade = {
    ...alignment(0),
    cash_after_usd: '0',
    tax_benefit_usd: '0',
    retired_usd: '0',
    gross_gain_usd: '0',
    direct_usd: String(openingValue),
    orders: 0,
    lots: 0,
  };
  const proposed = {
    ...noTrade,
    ...alignment(costs[1] ?? 0),
    retired_usd: String(proceeds),
    direct_usd: String(remainingValue),
    orders: legs.length,
    lots: lotsSold,
  };
  const comparisons = {
    no_trade: 'validated',
    cash_only: 'validated',
    loss_first: 'validated',
    funded_no_gain: 'validated',
    additional_harvest_variants: incomplete ? 'omitted' : 'validated',
  };
  const run: OptimizerRecommendationsResponse = {
    run_id: `synthetic-${name}`,
    basket_revision: 1,
    mode,
    status: 'complete',
    proposed_trade_date: date,
    policy_revision_id: policyId,
    source_generation: 1,
    as_of: asOf,
    prices_updated_at: pricesUpdatedAt,
    solver_version: 'synthetic-review',
    actionable: false,
    input_fingerprint: null,
    source_checksum: null,
    batch_settings: { ...policy.settings, mode, order_limit: incomplete ? null : 20 },
    estimated_realized_st_usd: String(sum(sales.map(({ st }) => st))),
    estimated_realized_lt_usd: String(sum(sales.map(({ lt }) => lt))),
    estimated_tax_benefit_usd: '0',
    estimated_tax_benefit_status: 'available',
    tax_profile_configured: true,
    lots_sold_count: lotsSold,
    positions_exited_count: sales.filter(({ sold, holding }) => sold === holding).length,
    orders_count: legs.length,
    cash_before_usd: '0',
    cash_after_usd: '0',
    portfolio_effects: null,
    constraints_satisfied: true,
    no_trade_reason: null,
    warnings: incomplete ? ['scheduled_comparisons_incomplete'] : [],
    frozen_display_context: {
      available: true,
      source: 'frozen_input_bundle',
      policy_revision_id: policyId,
      revision_number: 1,
      created_at: '2026-01-05T14:00:00Z',
      activated_at: '2026-01-05T14:00:00Z',
      unavailable_reason: null,
      sleeves,
      settings: { ...policy.settings },
      allowed_securities: policy.sleeves.flatMap(({ sleeve_key, etfs }) =>
        etfs.map((ticker, index) => ({ ticker, sleeve_key, priority: index + 1 })),
      ),
      transition_revision: 0,
      provisional_transition: null,
    },
    optimizer_metrics: {
      optimizer_status: incomplete ? 'search_incomplete' : 'ready',
      comparisons,
      search_evidence: {
        search_state: incomplete ? 'incomplete' : 'completed',
        feasibility_proven: true,
        comparisons,
      },
      allocation_review: {
        decision: 'Reduce individual stock exposure without realizing gains.',
        stock_exit: 'full',
        settled_buying_power_usd: '0',
        sale_proceeds_usd: String(proceeds),
        buy_cost_usd: String(proceeds),
        net_out_of_us_usd: String(costs[1] ?? 0),
        denominator_usd: String(openingValue),
        gains_matched_by_basket_losses_usd: '0',
        no_trade: noTrade,
        cash_only: noTrade,
        loss_first: proposed,
        funded_no_gain: proposed,
        proposed,
        loss_first_source: 'funded_no_gain',
      },
      tax_assessment: {
        baseline_tax_usd: '0',
        post_trade_tax_usd: '0',
        estimated_tax_benefit_usd: '0',
      },
      sale_wash_assessments: saleWash,
    },
    groups,
    consolidated_legs: legs,
  };
  const portfolio: PortfolioReadyResponse = {
    status: 'ready',
    source: 'synthetic',
    account: { display_name: 'Synthetic review', account_type: 'taxable', tax_treatment: null },
    as_of: asOf,
    prices_updated_at: pricesUpdatedAt,
    cash_usd: '0',
    settled_buying_power_usd: '0',
    portfolio_total_usd: String(openingValue),
    positions_market_value_usd: String(openingValue),
    position_count: opening.length,
    unassigned_tickers: [],
    positions: opening.map(({ ticker, holding }) => ({
      ticker,
      asset_type: 'EQUITY',
      shares: sellShares(holding),
      market_value_usd: String(holding * 5),
      last_price_usd: '40',
      quote_as_of: pricesUpdatedAt,
      quote_source: 'synthetic',
      sleeve_key: 'us',
    })),
    coverage: {
      positions: true,
      lots: true,
      balances: true,
      quotes: true,
      transactions: true,
      transaction_history_start_date: verified[0],
      transaction_history_end_date: verified[1],
    },
    sync: {
      complete: true,
      generation: run.source_generation,
      started_at: null,
      completed_at: asOf,
      last_error_code: null,
      last_error_summary: null,
    },
    allocation: { current: null, proposed: null, target: null },
    us_transition: null,
  };
  return { run, portfolio, policy };
}

export function recommendationComparisonFixtures() {
  return (['orders-20', 'full-portfolio'] as const).map((mode) => {
    const fixture = recommendationReviewFixture(mode, true);
    fixture.run.run_id = `comparison-${mode}`;
    fixture.run.source_checksum = 'synthetic-common-source';
    fixture.run.input_fingerprint = `synthetic-${mode}-inputs`;
    return fixture;
  });
}
