import { renderToString } from '@vue/server-renderer';
import { createPinia } from 'pinia';
import { createSSRApp, h, type Component, type Slots } from 'vue';
import { createMemoryHistory, createRouter } from 'vue-router';
import { expect, it, vi } from 'vitest';
import AllocationReview from '@/components/AllocationReview.vue';
import RecommendationOutcome from '@/components/RecommendationOutcome.vue';
import TradeGroup from '@/components/TradeGroup.vue';
import RecommendationsPage from '@/pages/RecommendationsPage.vue';
import { api, type ApiClient } from '@/services/api';
import { recommendationReviewFixture } from '@/test-utils/recommendation-review-fixture';
import { createWorkspaceStore } from '@/stores/workspace-store';
import { estimatePreview } from '@/test-utils/transition-fixture';
import type {
  OptimizerRecommendationsResponse,
  RecommendationGroupResponse,
  RecommendationLegResponse,
  WashHistoryReviewResponse,
} from '@/types/api';

// Include the expanded lot text in SSR; connected tests exercise the disclosure interaction.
vi.mock('@/components/ui/collapsible/CollapsibleContent.vue', async () => {
  const { h, inject } = await import('vue');
  return {
    default: {
      setup(_: unknown, { slots }: { slots: Slots }) {
        const show = inject('showOrderDetails', false);
        return () => (show ? h('div', slots.default?.()) : null);
      },
    },
  };
});

const checkAcquisitions =
  'Verify acquisitions of substantially identical securities on the uncovered dates.';
const checkLossSales =
  'Verify executed loss sales of substantially identical securities on the uncovered dates.';
const sellReview: WashHistoryReviewResponse = {
  leg_id: 'sell-a',
  ticker: 'TESTA',
  side: 'SELL',
  broker_lot_ids: ['loss-lot-1'],
  reason: 'incomplete_acquisition_history',
  proposed_trade_date: '2025-01-31',
  verified_interval: ['2025-01-03', '2025-01-30'],
  missing_intervals: [
    ['2025-01-01', '2025-01-02'],
    ['2025-01-31', '2025-01-31'],
  ],
  verification_instruction: checkAcquisitions,
};
const buyReview: WashHistoryReviewResponse = {
  ...sellReview,
  leg_id: 'buy-ab',
  ticker: 'TESTF',
  side: 'BUY',
  broker_lot_ids: [],
  reason: 'incomplete_executed_loss_history',
  verification_instruction: checkLossSales,
};

function group(rank: number, leg_ids: string[]): RecommendationGroupResponse {
  return {
    group_id: `group-${rank}`,
    rank,
    group_type: 'optimizer_trade',
    sleeve_key: null,
    rationale: `Test rationale ${rank}`,
    estimated_benefit_usd: null,
    impact: null,
    dependencies: [],
    selected: true,
    leg_ids,
    warnings: [],
  };
}

function leg(
  leg_id: string,
  ticker: string,
  sequence: number,
  group_ids: string[],
  lotIds: string[],
): RecommendationLegResponse {
  return {
    leg_id,
    ticker,
    sequence,
    group_ids,
    side: lotIds.length ? 'SELL' : 'BUY',
    shares: `${lotIds.length || 1}`,
    estimated_unit_price_usd: '10',
    estimated_notional_usd: `${10 * (lotIds.length || 1)}`,
    net_st_realized_usd: '0',
    net_lt_realized_usd: '0',
    selected: true,
    dependencies: [],
    details: {},
    selected_lots: lotIds.map((broker_lot_id) => ({
      broker_lot_id,
      shares: '1',
      acquired_date: '2023-01-01',
      adjusted_basis_usd: broker_lot_id.startsWith('loss-') ? '11' : '9',
      realized_pl_usd: broker_lot_id.startsWith('loss-') ? '-1' : '1',
      st_lt: 'LT',
      selected: true,
    })),
  };
}

function fixture(): OptimizerRecommendationsResponse {
  return {
    run_id: 'test-run',
    basket_revision: 1,
    status: 'complete',
    policy_revision_id: 'test-policy',
    source_generation: 1,
    as_of: '2025-01-30T12:00:00Z',
    proposed_trade_date: '2025-01-31',
    solver_version: 'test',
    actionable: false,
    input_fingerprint: null,
    source_checksum: null,
    mode: 'orders_20',
    batch_settings: { mode: 'orders_20', order_limit: 20 },
    estimated_realized_st_usd: '0',
    estimated_realized_lt_usd: '0',
    estimated_tax_benefit_usd: null,
    estimated_tax_benefit_status: 'not available',
    lots_sold_count: 4,
    positions_exited_count: 0,
    orders_count: 4,
    cash_before_usd: null,
    cash_after_usd: null,
    portfolio_effects: null,
    constraints_satisfied: true,
    no_trade_reason: null,
    warnings: ['Synthetic run-wide warning'],
    tax_profile_configured: false,
    frozen_display_context: {
      available: true,
      source: 'frozen_input_bundle',
      policy_revision_id: 'test-policy',
      revision_number: 1,
      created_at: null,
      activated_at: null,
      sleeves: [],
      settings: {},
      allowed_securities: [],
      unavailable_reason: null,
    },
    groups: [
      {
        ...group(1, ['sell-a', 'buy-ab']),
        wash_history_reviews: [
          sellReview,
          {
            ...sellReview,
            broker_lot_ids: ['loss-lot-1', 'loss-lot-2'],
            missing_intervals: [...sellReview.missing_intervals].reverse(),
          },
          buyReview,
          buyReview,
        ],
      },
      { ...group(2, ['sell-b', 'buy-ab']), wash_history_reviews: [buyReview] },
      { ...group(3, ['sell-c']), wash_history_reviews: [] },
    ],
    consolidated_legs: [
      leg('sell-a', 'TESTA', 1, ['group-1'], ['loss-lot-1', 'loss-lot-2']),
      leg('sell-b', 'TESTB', 2, ['group-2'], ['lot-b']),
      leg('sell-c', 'TESTC', 3, ['group-3'], ['lot-c']),
      {
        ...leg('buy-ab', 'TESTF', 4, ['group-1', 'group-2'], []),
        dependencies: ['sell-a', 'sell-b'],
      },
    ],
  };
}

function setup(client: Partial<ApiClient> = {}) {
  const pinia = createPinia();
  const store = createWorkspaceStore({
    ...api,
    getRecommendations: () => Promise.resolve(fixture()),
    ...client,
  })(pinia);
  function render(component: Component, props = {}, showOrderDetails = false) {
    const app = createSSRApp({ render: () => h(component, props) });
    app.use(pinia);
    app.use(createRouter({ history: createMemoryHistory(), routes: [] }));
    app.provide('showOrderDetails', showOrderDetails);
    return renderToString(app).then((html) => html.replaceAll(/<!--[^>]*-->/g, ''));
  }
  return { store, render };
}

it('shows grouped, non-blocking review evidence on Recommendations', async () => {
  const { store, render } = setup();
  await store.openSavedRun('test-run');
  const html = await render(RecommendationsPage);
  expect(html.match(/Manual wash history review/g)).toHaveLength(2);
  expect(html).toMatch(
    /role="region" aria-labelledby="([^"]+)"[^>]*>\s*<div[^>]*id="\1"[^>]*>Group #1 · Manual wash history review/,
  );
  const group1 = html.slice(html.indexOf('Group #1 · Manual'), html.indexOf('Group #2 · Manual'));
  const group2 = html.slice(html.indexOf('Group #2 · Manual'));
  expect(group1).toContain('TESTA loss SELL');
  expect(group1).toContain('Lots: loss-lot-1, loss-lot-2');
  expect(group1).toContain('TESTF BUY');
  expect(group2).toContain('TESTF BUY');
  expect(group2).not.toContain(checkAcquisitions);
  expect(group1.match(/Verify acquisitions/g)).toHaveLength(1);
  expect(group1.match(/Verify executed loss sales/g)).toHaveLength(1);
  expect(group1).toContain('Proposed trade date: 2025-01-31');
  expect(group1).toContain('Verified coverage: 2025-01-03 through 2025-01-30');
  expect(group1).toContain('Uncovered dates: 2025-01-01 through 2025-01-02; 2025-01-31');
  expect(group1).toContain('Informational planning check');
  expect(html.split('Ranked trade groups')[0]).toContain('Synthetic run-wide warning');
  expect(html.split('Ranked trade groups')[0]).not.toContain('Manual wash history review');
});

it('offers an optional checklist on a frozen transition plan without pre-opening it', async () => {
  const run = fixture();
  run.frozen_display_context.provisional_transition = estimatePreview.before;
  run.frozen_display_context.transition_revision = 4;
  const { render, store } = setup({ getRecommendations: () => Promise.resolve(run) });
  try {
    await store.openSavedRun(run.run_id);
    const html = await render(RecommendationsPage, {}, true);
    expect(html).toContain('Start trade checklist');
    expect(html).not.toContain('Temporary trade checklist');
    expect(html).not.toContain('role="checkbox"');
    expect(html).toMatch(/>#4<\/span>\s*BUY<\/span>\s*<strong[^>]*>TESTF</);
  } finally {
    store.$dispose();
  }
});

it('distinguishes frozen stock retirement, sleeve flows and fund composition in saved review', async () => {
  const saved = fixture();
  saved.optimizer_metrics = {
    allocation_review: {
      stock_exit: 'full',
      decision: 'Reduce individual stock exposure without realizing gains.',
      ivv_as_of_date: '2025-01-30',
      loss_first: { retired_usd: '50' },
      proposed: {
        retired_usd: '50',
        direct_usd: '150',
        largest_ticker: 'TESTB',
        ticker_gap_pp: '0.93',
        largest_sector: 'Technology',
        sector_gap_pp: '-3.5',
      },
      versus_loss_first: null,
      gains_matched_by_basket_losses_usd: '0',
    },
  };
  const current = {
    us_sleeve_value_usd: '500',
    us_sleeve_whole_portfolio_pct: '50',
    etf_value_usd: '250',
    etf_pct: '50',
    completion_etf_value_usd: '50',
    direct_index_value_usd: '250',
    direct_index_pct: '50',
  };
  saved.portfolio_effects = {
    allocation: { current: null, proposed: null, target: null },
    us_transition: {
      sleeve_key: 'us',
      label: 'US',
      current,
      proposed_basket: {
        ...current,
        etf_value_usd: '300',
        etf_pct: '60',
        direct_index_value_usd: '200',
        direct_index_pct: '40',
      },
      target: { us_sleeve_whole_portfolio_pct: '55' },
      completion_etf_tickers: ['VB'],
      direct_equity_count: 2,
      net_out_of_us_usd: '0',
      stock_exit: {
        opening_usd: '200',
        remaining_usd: '150',
        retired_usd: '50',
        retired_pct: '25',
        already_exited: false,
        exited_tickers: ['TESTA'],
      },
    },
  };
  saved.positions_exited_count = 1;
  const { store, render } = setup({ getRecommendations: () => Promise.resolve(saved) });
  await store.openSavedRun(saved.run_id);
  const html = await render(RecommendationsPage);
  expect(html).toContain('25.00% of opening stock value');
  expect(html).toContain('No gain-enabled alternative was selected.');
  expect(html).toContain('Strongest loss-first');
  expect(html).toContain('Direct stocks vs IVV');
  expect(html).toContain('2025-01-30');
  expect(html).toContain('Technology');
  expect(html).toContain('−3.50 pp');
  expect(html).toContain('+0.93 pp');
  expect(html).toContain('Remaining: $150.00');
  expect(html).toContain('Names fully exited: 1');
  expect(html).toContain('1 full exit.');
  expect(html).toContain('· TESTA');
  expect(html).toContain('60.00% of US sleeve');
  expect(html).toContain('Completion ETFs: $50.00');
  expect(html).toContain('No net movement into or out of US equities');
  expect(html).toContain('not executed trades');

  delete saved.portfolio_effects.us_transition!.stock_exit;
  const historical = await render(RecommendationOutcome, { run: saved });
  expect(historical).toContain('Stock exit metrics unavailable');
  expect(historical).not.toContain('Proposed retirement');
});

it.each([false, true])(
  'keeps rejected gains in diagnostics, with a genuine unknown warning present: %s',
  async (withUnknown) => {
    const saved = fixture();
    const rejected = 'gain_candidate_not_selected:insufficient_additional_stock_retirement';
    const unknown = 'synthetic_unrecognized_warning';
    saved.warnings = withUnknown ? [rejected, unknown] : [rejected];
    const { store, render } = setup({ getRecommendations: () => Promise.resolve(saved) });
    await store.openSavedRun(saved.run_id);
    const [visible, technical] = (await render(RecommendationsPage)).split(
      '>Technical details</summary>',
    );
    expect(visible).not.toContain(rejected);
    expect(visible).not.toContain(unknown);
    expect(visible?.includes('The optimizer returned an additional warning.')).toBe(withUnknown);
    expect(technical).toMatch(new RegExp(`<li[^>]*>${rejected}</li>`));
    if (withUnknown) expect(technical).toMatch(new RegExp(`<li[^>]*>${unknown}</li>`));
    store.$dispose();
  },
);

it.each([
  ['tax_profile_incomplete', 'Unavailable (saved tax profile is incomplete)'],
  ['optimizer_unavailable', 'Unavailable (the optimizer did not provide a tax estimate)'],
  ['synthetic_unknown_tax_status', 'Unavailable'],
])(
  'explains a missing tax estimate without exposing status code %s in the summary',
  async (status, copy) => {
    const saved = fixture();
    saved.estimated_tax_benefit_status = status;
    const { store, render } = setup({ getRecommendations: () => Promise.resolve(saved) });
    await store.openSavedRun(saved.run_id);
    const [visible, technical] = (await render(RecommendationsPage)).split(
      '>Technical details</summary>',
    );
    const tax = visible?.split('Modeled tax benefit</dt>')[1]?.split('</dd>')[0];
    expect(tax).toMatch(/<dd\b/);
    expect(tax?.trim().endsWith(`>${copy}`)).toBe(true);
    expect(visible).not.toContain(status);
    expect(technical).toContain(`>${status}</dd>`);
    store.$dispose();
  },
);

it('shows the saved cash comparison separately from search limits, DI deferral and dependencies', async () => {
  const saved = fixture();
  saved.estimated_realized_st_usd = '-3.7654';
  saved.cash_after_usd = '5.1234';
  saved.warnings = [
    'Individual stocks are on hold. Full exit has not been enabled in Policy.',
    'etf_harvest_variants_truncated',
    'synthetic_unrecognized_warning',
    'incomplete_acquisition_history:TESTA',
  ];
  saved.optimizer_metrics = {
    optimizer_status: 'search_incomplete',
    search_evidence: { feasibility_proven: true },
    allocation_review: {
      decision: 'Harvesting improves modeled tax benefit.',
      protection: 'Completion funds are protected.',
      sale_proceeds_usd: '40',
      buy_cost_usd: '10',
      settled_buying_power_usd: '1.10',
      net_out_of_us_usd: '30',
      denominator_usd: '500',
      cash_only: {
        cash_after_usd: '1.10',
        cash_needed_usd: '12.123456789123456789',
        orders: 0,
        lots: 0,
      },
      proposed: { tax_benefit_usd: '0.65', cash_needed_usd: '4', orders: 4, lots: 4 },
      harvest_values_usd: { TESTA: '0.25' },
      sleeves: { equity: { drift_usd: '-8.85', outside_band_usd: '-4' } },
    },
  };
  const { store, render } = setup({ getRecommendations: () => Promise.resolve(saved) });
  await store.openSavedRun(saved.run_id);
  const html = await render(RecommendationsPage);
  expect(html).toContain('This plan passed validation');
  expect(html).toContain('etf_harvest_variants_truncated');
  expect(html).toContain('The optimizer returned an additional warning.');
  const [visible, technical] = html.split('>Technical details</summary>');
  expect(visible).not.toContain('synthetic_unrecognized_warning');
  expect(visible).not.toContain('incomplete_acquisition_history:TESTA');
  expect(technical).toContain('synthetic_unrecognized_warning');
  expect(technical).toContain('incomplete_acquisition_history:TESTA');
  expect(html).toContain('Individual stocks are on hold');
  expect(html).toContain('Completion funds are protected.');
  expect(html).toContain('$12.12');
  expect(html).not.toMatch(/\(source: [^)]* USD\)/);
  expect(html).toMatch(/Est. net gain \/ loss<\/dt><dd[^>]*>−\$3\.77<\/dd>/);
  expect(html).toMatch(/Cash after<\/dt><dd[^>]*>\$5\.12<\/dd>/);
  expect(html).toContain('−$4.00 outside band');
  expect(html).toContain('TESTA $0.25');
  expect(html).toContain('Net outflow from US equities: $30.00');
  expect(html).toContain('$0.65');
  expect(html).toMatch(
    /<summary[^>]*>Depends on 2 sales<\/summary>\s*<ul[^>]*>\s*<li[^>]*>#1 · SELL TESTA<\/li>\s*<li[^>]*>#2 · SELL TESTB<\/li>/,
  );
  expect(html).toContain('Check sale proceeds have settled before buying.');
  expect(html).not.toMatch(/<button[^>]*>\s*(Approve|Submit|Place|Preview)/i);
});

it('reopens saved group notices verbatim in selected basket review, with export still available', async () => {
  const saved = fixture();
  saved.consolidated_legs[0]!.selected_lots[0]!.adjusted_basis_usd = '11.000000000000000001';
  saved.optimizer_metrics = { approximate_unit_basis_lot_ids: ['loss-lot-1', 'loss-lot-2'] };
  const { store, render } = setup({ getRecommendations: () => Promise.resolve(saved) });
  await store.openSavedRun(saved.run_id);
  const html = await render(RecommendationsPage, {}, true);
  expect(html).toContain('No validated allocation review was returned for this basket.');
  expect(html).not.toContain('The planned search finished');
  expect(html).toContain('Frozen plan · read-only');
  expect(html).toContain('Confirmed plan scope:</strong> 20-order maximum');
  expect(html).toMatch(
    /<summary[^>]*>Depends on 2 sales<\/summary>\s*<ul[^>]*>\s*<li[^>]*>#1 · SELL TESTA<\/li>\s*<li[^>]*>#2 · SELL TESTB<\/li>/,
  );
  expect(html).toContain('Check sale proceeds have settled before buying.');
  expect(html).toContain('Adjusted basis / share');
  expect(html).toContain('>2023-01-01</td>');
  expect(html).toContain('$11.00 · Approximate');
  expect(html).not.toContain('11.000000000000000001');
  expect(html.match(/ · Approximate/g)).toHaveLength(2);
  expect(
    html.match(/Reported unit basis is approximate; broker total cost is authoritative\./g),
  ).toHaveLength(1);
  expect(html).toMatch(/>#4<\/span>\s*BUY<\/span>\s*<strong[^>]*>TESTF</);
  expect(html).toContain('Group #1 · Manual wash history review');
  expect(html).toContain('Group #2 · Manual wash history review');
  expect(html).not.toContain('Group #3 · Manual wash history review');
  expect(html).toContain('2025-01-01 through 2025-01-02; 2025-01-31');
  expect(html).toContain(checkAcquisitions);
  expect(html).toContain(checkLossSales);
  const exportButton = html.match(/<button\b[^>]*>\s*Export\s*</);
  expect(exportButton?.[0]).toBeTruthy();
  expect(exportButton?.[0]).not.toMatch(/\sdisabled(?:=|\s|>)/);
});

it('shows newer local data separately from the frozen snapshot and quotes of a saved run', async () => {
  const { run } = recommendationReviewFixture('orders-20');
  const { portfolio, policy } = recommendationReviewFixture('shared-buy');
  portfolio.sync.generation += 1;
  portfolio.sync.omitted_tickers = ['TESTOMIT'];
  const refreshPrices = vi.fn<ApiClient['refreshPrices']>();
  const syncPortfolio = vi.fn<ApiClient['syncPortfolio']>();
  const { store, render } = setup({
    getRecommendations: () => Promise.resolve(run),
    getPortfolio: () => Promise.resolve(portfolio),
    getPolicy: () =>
      Promise.resolve({ policy, defaults: policy, policy_revision_id: run.policy_revision_id }),
    getHealth: () =>
      Promise.resolve({
        status: 'ok',
        schema_ready: true,
        broker_mode: 'synthetic',
        live_broker_enabled: false,
        order_submission_enabled: false,
      }),
    refreshPrices,
    syncPortfolio,
  });
  await store.ensureInitialWorkspace();
  await store.openSavedRun(run.run_id);

  const page = await render(RecommendationsPage);
  expect(page).toContain('Local synced snapshot: Jul 5, 2026, 10:30 AM ET');
  expect(page).toContain('Local prices updated: Jul 5, 2026, 10:29 AM ET');
  expect(page).toContain('Frozen portfolio snapshot: Apr 6, 2026, 10:30 AM ET');
  expect(page).toContain('Frozen prices updated: Apr 6, 2026, 10:29 AM ET');
  expect(page).toMatch(/Proposed trade date:<\/span>\s*2026-04-06/);
  expect(page).not.toContain('TESTOMIT');
  expect(page).toMatch(
    /<details[^>]*>\s*<summary[^>]*>\s*Frozen source timestamps\s*<\/summary>[\s\S]*?2026-04-06T14:29:12Z[\s\S]*?<\/details>/,
  );

  expect(refreshPrices).not.toHaveBeenCalled();
  expect(syncPortfolio).not.toHaveBeenCalled();
  store.$dispose();
});

it('shows the plus sign on a positive realized group result', async () => {
  const sale = leg('sell-positive', 'TESTA', 1, ['group-1'], ['loss-lot-1', 'gain-lot-2']);
  sale.selected_lots[0]!.st_lt = 'ST';
  sale.selected_lots[1]!.adjusted_basis_usd = '4.80';
  sale.selected_lots[1]!.realized_pl_usd = '5.20';
  sale.net_st_realized_usd = '-1';
  sale.net_lt_realized_usd = '5.20';
  const { render } = setup();
  const html = await render(TradeGroup, {
    group: {
      ...group(1, [sale.leg_id]),
      impact: {
        wash_status: 'validated',
        selected_sell_lots_count: 2,
        sell_proceeds_usd: sale.estimated_notional_usd,
        realized_st_usd: sale.net_st_realized_usd,
        realized_lt_usd: sale.net_lt_realized_usd,
        replacement_buy_shares: null,
        replacement_buy_cost_usd: null,
        cash_after_usd: null,
        portfolio_effects: null,
      },
    } satisfies RecommendationGroupResponse,
    legs: [sale],
    allLegs: [sale],
    sleeveLabel: 'US equities',
  });
  expect(html).toMatch(/Realized gain \/ loss<\/dt><dd[^>]*>\+\$4\.20<\/dd>/);
});

it('does not present placeholder figures when the saved search never validated a plan', async () => {
  const saved = fixture();
  saved.optimizer_metrics = {
    optimizer_status: 'search_incomplete',
    search_evidence: { feasibility_proven: false },
  };
  saved.constraints_satisfied = false;
  saved.estimated_tax_benefit_usd = null;
  saved.orders_count = 0;
  saved.lots_sold_count = 0;
  saved.consolidated_legs = [];
  saved.groups = [];
  const { store, render } = setup({ getRecommendations: () => Promise.resolve(saved) });
  await store.openSavedRun(saved.run_id);

  const html = await render(RecommendationsPage);
  expect(html).toContain(
    'The search was inconclusive. It did not validate a plan or rule one out.',
  );
  expect(html).not.toContain('This plan passed validation');
  expect(html).not.toContain('Est. net gain / loss');
  expect(html).not.toContain('Modeled tax benefit');
  expect(html).not.toContain('0 orders · 0 SELL lots');
  store.$dispose();
});

it('keeps conditional dates, history windows and blocking evidence tied to their exact sale lots', async () => {
  const saved = fixture();
  const sale = saved.consolidated_legs[0]!;
  const other = saved.consolidated_legs[1]!;
  sale.selected_lots.push(
    ...['loss-dates', 'loss-history', 'loss-source', 'loss-blocked'].map((broker_lot_id) => ({
      ...sale.selected_lots[0]!,
      broker_lot_id,
    })),
  );
  other.selected_lots[0] = { ...sale.selected_lots[0]! };
  saved.groups[0]!.wash_history_reviews!.push({
    ...sellReview,
    broker_lot_ids: ['loss-history'],
    verified_interval: ['2025-01-10', '2025-01-30'],
    missing_intervals: [
      ['2025-01-01', '2025-01-09'],
      ['2025-01-31', '2025-01-31'],
    ],
  });
  const assessment = {
    ticker: 'TESTA',
    planning_eligible: true,
    trade_group_id: 'sale-source-a',
    no_buy_through: '2025-03-02',
    next_eligible_purchase_date: '2025-03-03',
  };
  saved.optimizer_metrics = {
    sale_wash_assessments: [
      { ...assessment, broker_lot_id: 'loss-lot-1' },
      { ...assessment, broker_lot_id: 'loss-lot-2' },
      {
        ...assessment,
        broker_lot_id: 'loss-dates',
        no_buy_through: '2025-03-03',
        next_eligible_purchase_date: '2025-03-04',
      },
      { ...assessment, broker_lot_id: 'loss-history' },
      { ...assessment, broker_lot_id: 'loss-source', trade_group_id: 'sale-source-b' },
      {
        ...assessment,
        broker_lot_id: 'loss-blocked',
        planning_eligible: false,
        blocking_reasons: ['recent_buy'],
        conflicting_transaction_keys: ['transaction-ref'],
      },
      {
        ...assessment,
        broker_lot_id: 'loss-lot-1',
        ticker: 'TESTB',
        no_buy_through: '2025-03-05',
        next_eligible_purchase_date: '2025-03-06',
      },
    ],
  };
  const { store, render } = setup({ getRecommendations: () => Promise.resolve(saved) });
  await store.openSavedRun(saved.run_id);
  const collapsed = await render(RecommendationsPage);
  expect(collapsed).not.toContain('Conditional repurchase restriction');
  expect(collapsed).toContain('Blocking wash-sale evidence reported');
  expect(collapsed).toContain('2025-01-01 through 2025-01-09; 2025-01-31');

  const html = await render(RecommendationsPage, {}, true);
  expect(html).not.toMatch(/<summary[^>]*>Conditional repurchase restriction/);
  expect(html.match(/Conditional repurchase restriction/g)).toHaveLength(5);
  expect(html).toMatch(
    /Conditional repurchase restriction · 2 lots[\s\S]*?avoid buying TESTA through 2025-03-02\.[\s\S]*?2025-03-03\.[\s\S]*?Affected SELL lots: loss-lot-1, loss-lot-2</,
  );
  expect(html).toMatch(
    /avoid buying TESTA through 2025-03-03\.[\s\S]*?2025-03-04\.[\s\S]*?Affected SELL lots: loss-dates</,
  );
  expect(html).toMatch(
    /avoid buying TESTB through 2025-03-05\.[\s\S]*?2025-03-06\.[\s\S]*?Affected SELL lots: loss-lot-1</,
  );
  expect(html).toMatch(
    /Blocking wash-sale evidence reported · 1 lot[\s\S]*?Affected SELL lots: loss-blocked[\s\S]*?Conflicting transaction references: transaction-ref/,
  );
  expect(html).toContain('Order reference: sell-a');
  expect(html).toContain('2025-01-01 through 2025-01-09; 2025-01-31');
  store.$dispose();
});

it.each(['exact', 'wrong ID', 'duplicate', 'blocker', 'manual review'] as const)(
  'uses whole-table wash attribution only for identical and unambiguous evidence (%s)',
  async (evidence) => {
    const run = fixture();
    const [sale] = run.consolidated_legs;
    run.groups[0]!.wash_history_reviews = evidence === 'manual review' ? [sellReview] : [];
    const assessment = {
      ticker: sale!.ticker,
      planning_eligible: true,
      no_buy_through: '2025-03-02',
      next_eligible_purchase_date: '2025-03-03',
    };
    const first = { ...assessment, broker_lot_id: 'loss-lot-1' };
    const second = { ...assessment, broker_lot_id: 'loss-lot-2' };
    run.optimizer_metrics = {
      sale_wash_assessments:
        evidence === 'wrong ID'
          ? [first, { ...second, broker_lot_id: 'unselected-lot' }]
          : evidence === 'duplicate'
            ? [first, first]
            : evidence === 'blocker'
              ? [first, second, { ...second, planning_eligible: false }]
              : [first, second],
    };
    const { store, render } = setup({ getRecommendations: () => Promise.resolve(run) });
    await store.openSavedRun(run.run_id);
    const html = await render(RecommendationsPage, {}, true);
    expect(html).toContain('If sold 2025-01-31, avoid buying TESTA through 2025-03-02.');
    expect(html).toContain('Next eligible date: 2025-03-03.');
    for (const id of ['loss-lot-1', 'loss-lot-2']) {
      expect(html).toMatch(new RegExp(`<th[^>]*scope="row"[^>]*>\\s*<span[^>]*>${id}</span>`));
    }
    if (evidence === 'exact') {
      expect(html).toContain('All 2 lots:');
      expect(html).not.toContain('Affected SELL lots:');
    } else {
      expect(html).not.toContain('All 2 lots:');
      expect(html).toContain('Affected SELL lots: loss-lot-1');
    }
    store.$dispose();
  },
);
it.each([
  [['missing-sale'], 'Unresolved funding SELL ID: missing-sale'],
  [[], 'Funding unknown; settled cash not verified.'],
] as const)(
  'does not turn missing funding evidence into a cash-funded BUY (%j)',
  async (ids, message) => {
    const saved = fixture();
    saved.consolidated_legs.find((leg) => leg.side === 'BUY')!.dependencies = [...ids];
    const { store, render } = setup({ getRecommendations: () => Promise.resolve(saved) });
    await store.openSavedRun(saved.run_id);
    const html = await render(RecommendationsPage);
    expect(html).toContain(message);
    expect(html).not.toContain('Funded by opening settled cash');
    store.$dispose();
  },
);

it('withholds plan metrics and trade review when saved basket links cannot be verified', async () => {
  const saved = fixture();
  saved.consolidated_legs.shift();
  const { store, render } = setup({ getRecommendations: () => Promise.resolve(saved) });
  await store.openSavedRun(saved.run_id);

  const html = await render(RecommendationsPage);
  expect(html).toContain('Unverified plan');
  expect(html).toContain('Totals, order review and adjustments are unavailable');
  expect(html).not.toContain('Confirmed plan scope:');
  expect(html).not.toContain('Realized ST / LT');
  expect(html).not.toContain('Ranked trade groups');
  expect(html).not.toContain('Proposed orders');
  expect(html).not.toMatch(/<button\b[^>]*>\s*Export\s*</);
  expect(html).not.toContain('Review budget impact');
  store.$dispose();
});

it.each([1, 2])('shows a discretionary cash-funded BUY at revision %i', async (revision) => {
  const saved = fixture();
  const buy = {
    ...leg('cash-buy', 'TESTB', 1, ['group-1'], []),
    details: { purpose: 'Fund an underweight sleeve', sleeve_label: 'Bonds' },
  };
  const proposed = { cash_after_usd: '0', orders: 1, lots: 0, retired_usd: '0' };
  saved.basket_revision = revision;
  saved.frozen_display_context.settings = { short_term_tax_rate: null };
  saved.groups = [
    {
      ...group(1, [buy.leg_id]),
      group_type: 'cash_deployment',
      impact: {
        wash_status: 'validated',
        selected_sell_lots_count: 0,
        sell_proceeds_usd: '0',
        realized_st_usd: '0',
        realized_lt_usd: '0',
        replacement_buy_shares: '1',
        replacement_buy_cost_usd: '10',
        cash_after_usd: '0',
        portfolio_effects: null,
      },
    },
  ];
  saved.consolidated_legs = [buy];
  saved.orders_count = 1;
  saved.lots_sold_count = 0;
  saved.optimizer_metrics = {
    comparisons: { no_trade: 'validated', cash_only: 'validated' },
    allocation_review: {
      decision:
        revision === 2
          ? 'No SELL groups selected. Only available cash can fund BUYs.'
          : 'Use available cash to reduce underweights without selling.',
      stock_exit: 'full',
      no_trade: { cash_after_usd: '10', orders: 0, lots: 0 },
      cash_only: revision === 1 ? proposed : null,
      proposed,
      settled_buying_power_usd: '10',
      sale_proceeds_usd: '0',
      buy_cost_usd: '10',
    },
  };
  const { store, render } = setup({ getRecommendations: () => Promise.resolve(saved) });
  await store.openSavedRun(saved.run_id);
  const html = await render(RecommendationsPage);
  expect(html).toContain('0 sells · 0 lots · 1 buy');
  expect(html).toMatch(/Short-term tax rate<\/dt><dd[^>]*>Unavailable/);
  expect(html).toContain('Fund an underweight sleeve · Bonds');
  expect(html).toContain('Funded by opening settled cash; no sales needed.');
  expect(html).toContain(
    'Opening settled buying power: $10.00 · Sale proceeds: $0.00 · Purchases: $10.00',
  );
  expect(html).toMatch(/Modeled tax benefit<\/dt><dd[^>]*>Unavailable<\/dd>/);
  expect(html).toMatch(/Attributed BUY cost<\/dt><dd[^>]*>\$10\.00<\/dd>/);
  expect(html).not.toContain('Replacement purchase:');
  const cashRow = /<th[^>]*scope="row"[^>]*>Cash only<\/th>/;
  if (revision === 2) {
    expect(html).toContain('No SELL groups selected. Only available cash can fund BUYs.');
    expect(html).toContain(
      'Selected-intent checks — No trade: validated · Cash-only check: validated',
    );
    expect(html).not.toMatch(cashRow);
    expect(html).not.toContain('Loss-first comparison unavailable');
  } else {
    expect(html).toMatch(cashRow);
  }
});

it('groups equal economic measures, not values that only look equal to cents', async () => {
  const run = fixture();
  const lossFirst = { cash_after_usd: '10.001', retired_usd: '100', orders: 2, lots: 1 };
  run.optimizer_metrics = {
    comparisons: { cash_only: 'omitted', loss_first: 'validated', funded_no_gain: 'validated' },
    allocation_review: {
      stock_exit: 'full',
      loss_first: lossFirst,
      funded_no_gain: { ...lossFirst, cash_after_usd: '10001/1000', retired_usd: '100.00' },
      proposed: { ...lossFirst, cash_after_usd: '10.002' },
    },
  };
  const { render } = setup();
  const html = await render(AllocationReview, { run, condensed: true });
  expect(html).toContain('Strongest loss-first / Funded no-gain');
  expect(html).not.toContain('Funded no-gain / Confirmed basket');
  const [comparison, exact] = html.split('>Exact reported comparison amounts</summary>');
  expect(comparison).toContain('$10.00');
  expect(comparison).not.toMatch(/10\.001|10\.002|10001\/1000/);
  expect(exact).toContain('Strongest loss-first: 10.001');
  expect(exact).toContain('Funded no-gain: 10001/1000');
  expect(exact).toContain('Confirmed basket: 10.002');
  expect(html).not.toMatch(/\(source: [^)]* USD\)/);
  expect(html).toMatch(/Cash only<\/th><td[^>]*>Unavailable<\/td>/);
  expect(html).toContain('Show all original comparison rows');
  expect(html).toContain('>Funded no-gain</th>');
  expect(html).toContain('This does not mean the trades are identical.');
});

it('keeps projected gross gains distinct from an estimated net loss in the finding', async () => {
  const run = fixture();
  run.estimated_realized_lt_usd = '-1';
  run.optimizer_metrics = {
    allocation_review: { sale_proceeds_usd: '40', proposed: { gross_gain_usd: '2' } },
  };
  const { render } = setup();
  const html = await render(RecommendationOutcome, { run });
  expect(html).toContain('$40.00 in proposed sales.</h2>');
  expect(html).toContain('Proposed gross gains: $2.00.');
  expect(html).toContain('>−$1.00</dd>');
  expect(html).not.toContain('no projected gross gains');
});
it('describes an already-exited stock book without suggesting another stock sale', async () => {
  const run = fixture();
  const fundsOnly = {
    us_sleeve_value_usd: '100',
    us_sleeve_whole_portfolio_pct: '100',
    etf_value_usd: '100',
    etf_pct: '100',
    direct_index_value_usd: '0',
    direct_index_pct: '0',
  };
  run.optimizer_metrics = {
    optimizer_status: 'no_trade',
    allocation_review: { decision: 'No validated alternative in this search improved on holding.' },
  };
  run.portfolio_effects = {
    allocation: { current: null, proposed: null, target: null },
    us_transition: {
      sleeve_key: 'us',
      label: 'US equities',
      current: fundsOnly,
      proposed_basket: fundsOnly,
      target: { us_sleeve_whole_portfolio_pct: '100' },
      direct_equity_count: 0,
      completion_etf_tickers: [],
      stock_exit: {
        opening_usd: '0',
        remaining_usd: '0',
        retired_usd: '0',
        retired_pct: null,
        already_exited: true,
        exited_tickers: [],
      },
    },
  };
  run.orders_count = 0;
  run.lots_sold_count = 0;
  run.consolidated_legs = [];
  run.groups = [];
  const { store, render } = setup({ getRecommendations: () => Promise.resolve(run) });
  await store.openSavedRun(run.run_id);
  const html = await render(RecommendationsPage);
  expect(html).toContain(
    'Individual stocks are already exited; there were no opening stock holdings.',
  );
  expect(html).toContain('No validated alternative in this search improved on holding.');
  expect(html).toContain('No proposed orders</h2>');
  expect(html).toContain('No trades were recommended.');
  expect(html).not.toContain('id="orders-title"');
});

it('shows each pooled BUY destination and purpose instead of inheriting the SELL sleeve', async () => {
  const saved = fixture();
  const sell = leg('sell-a', 'TESTA', 1, ['group-1'], ['loss-lot-1', 'loss-lot-2']);
  const bonds = {
    ...leg('bonds-buy', 'ALT', 2, ['group-1'], []),
    dependencies: [sell.leg_id],
    details: { sleeve_label: 'Bonds', purpose: 'Fund an underweight sleeve' },
  };
  const us = {
    ...leg('us-buy', 'ITOT', 3, ['group-1'], []),
    dependencies: [sell.leg_id],
    details: { sleeve_label: 'US equities', purpose: 'Reinvest pooled proceeds in US equities' },
  };
  saved.groups = [{ ...group(1, [sell.leg_id, bonds.leg_id, us.leg_id]), sleeve_key: 'us' }];
  saved.consolidated_legs = [sell, bonds, us];
  saved.orders_count = 3;
  saved.lots_sold_count = 2;
  const { store, render } = setup({ getRecommendations: () => Promise.resolve(saved) });
  await store.openSavedRun(saved.run_id);
  const html = await render(RecommendationsPage);
  const buyRow = (ticker: string) =>
    html
      .split(/(?=<div class="order-grid order-row)/)
      .find(
        (row) => /BUY<\/span>\s*<strong[^>]*>/.test(row) && row.includes(`>${ticker}</strong>`),
      );
  expect(buyRow('ALT')).toContain('Fund an underweight sleeve · Bonds');
  expect(buyRow('ALT')).toContain('#1 · SELL TESTA');
  expect(buyRow('ITOT')).toContain('Reinvest pooled proceeds in US equities · US equities');
  store.$dispose();
});

it.each(['other run', 'newer revision'] as const)(
  'does not mix reconnected operation evidence with a saved %s',
  async (context) => {
    const saved = fixture();
    const operationId = 'operation-before-reopen';
    const map = new Map([['portfolio-optimizer-operation-id', operationId]]);
    vi.stubGlobal('localStorage', {
      getItem: (key: string) => map.get(key) ?? null,
      removeItem: (key: string) => map.delete(key),
    });
    if (context === 'other run') saved.run_id = 'other-saved-run';
    else saved.basket_revision = 2;
    saved.optimizer_metrics = {
      comparisons: { no_trade: 'validated' },
      allocation_review: {
        decision: 'Saved basket explanation',
        no_trade: { orders: 0, lots: 0 },
        proposed: { orders: 4, lots: 4 },
      },
    };
    const { store, render } = setup({
      getRecommendations: () => Promise.resolve(saved),
      getActiveOptimizerOperation: () =>
        Promise.resolve({ starts_available: false, operation: null }),
      getOptimizerOperation: () =>
        Promise.resolve({
          operation_id: operationId,
          status_url: '/operations/previous',
          kind: 'fresh',
          status: 'completed',
          stage: null,
          mode: 'orders_20',
          proposed_trade_date: '2025-01-31',
          source_run_id: null,
          result_run_id: 'test-run',
          basket_revision: 1,
          outcome: 'validated_with_omissions',
          reason: null,
          message: null,
          details: { comparisons: { cash_only: 'omitted' } },
        }),
    });
    try {
      await store.openSavedRun(saved.run_id);
      await store.observeOptimizer();
      const html = await render(RecommendationsPage);
      expect(html).toContain('Frozen plan · read-only');
      expect(html).toContain('Saved basket explanation');
      expect(html).not.toContain('Confirmed best-found basket ready');
      expect(html).not.toContain('Cash only: skipped or incomplete');
      expect(html).toContain('Optimizer starts and plan adjustments are unavailable');
    } finally {
      store.$dispose();
      vi.unstubAllGlobals();
    }
  },
);
