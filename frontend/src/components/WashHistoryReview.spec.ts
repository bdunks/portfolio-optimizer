import { renderToString } from '@vue/server-renderer';
import { createPinia } from 'pinia';
import { createSSRApp, h, type Component, type Slots } from 'vue';
import { createMemoryHistory, createRouter } from 'vue-router';
import { expect, it, vi } from 'vitest';
import AllocationReview from '@/components/AllocationReview.vue';
import RecommendationOutcome from '@/components/RecommendationOutcome.vue';
import RecommendationsPage from '@/pages/RecommendationsPage.vue';
import { api, type ApiClient } from '@/services/api';
import { recommendationReviewFixture } from '@/test-utils/recommendation-review-fixture';
import { createWorkspaceStore } from '@/stores/workspace-store';
import { estimatePreview } from '@/test-utils/transition-fixture';
import type { OptimizerRecommendationsResponse } from '@/types/api';
import SaleWashNotices from './SaleWashNotices.vue';
import OrderFunding from './OrderFunding.vue';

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

function fixture() {
  return recommendationReviewFixture('shared-buy').run;
}

function setup(client: Partial<ApiClient> = {}) {
  const pinia = createPinia();
  const store = createWorkspaceStore({
    ...api,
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

async function renderSaved(run: OptimizerRecommendationsResponse, showLots = false) {
  const { store, render } = setup({
    getRecommendations: () => Promise.resolve(run),
    getActiveOptimizerOperation: () => Promise.resolve({ starts_available: true, operation: null }),
  });
  try {
    await store.openSavedRun(run.run_id);
    await store.observeOptimizer();
    return await render(RecommendationsPage, {}, showLots);
  } finally {
    store.$dispose();
  }
}

function textContent(html: string) {
  return html.replace(/<[^>]+>/g, ' ').replace(/\s+/g, ' ');
}

it('keeps each wash notice with its group and the shared BUY in both', async () => {
  const run = fixture();
  const reviews = run.groups[0]!.wash_history_reviews!;
  const buyReview = reviews.find((review) => review.side === 'BUY')!;
  buyReview.verified_interval = ['2026-07-05', '2026-07-05'];
  buyReview.missing_intervals = [
    ['2026-07-08', '2026-07-10'],
    ['2026-07-06', '2026-07-06'],
    ['2026-07-06', '2026-07-06'],
  ];
  reviews.push(...reviews);
  const html = textContent(await renderSaved(run));
  expect(html.match(/BUY QXFU\b/g)).toHaveLength(1);
  const [, first, second] = html.split('Manual wash history review');
  expect(first).toContain('REVIEW-QXAA-1, REVIEW-QXAA-2');
  expect(first).toContain('2026-07-06 through 2026-07-10');
  expect(first).toContain(
    'Verified coverage: 2026-07-05 Uncovered dates: 2026-07-06; 2026-07-08 through 2026-07-10',
  );
  expect(first?.match(/QXAA loss SELL/g)).toHaveLength(1);
  expect(second).not.toContain('QXAA loss SELL');
  for (const group of [first, second]) expect(group?.match(/QXFU BUY/g)).toHaveLength(1);
});

it('distinguishes frozen stock retirement, sleeve flows and fund composition in saved review', async () => {
  const saved = fixture();
  saved.optimizer_metrics = {
    allocation_review: {
      stock_exit: 'full',
      decision: 'Reduce individual stock exposure without realizing gains.',
      ivv_as_of_date: '2025-01-30',
      loss_first: { retired_usd: '30' },
      loss_first_source: 'funded_no_gain',
      proposed: {
        retired_usd: '50',
        direct_usd: '150',
        largest_ticker: 'TESTB',
        ticker_gap_pp: '0.93',
        largest_sector: 'Technology',
        sector_gap_pp: '-3.5',
      },
      versus_loss_first: { extra_retired_usd: '20', extra_tax_usd: '0' },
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
  const html = await renderSaved(saved);
  expect(html).toContain('25.00% of opening stock value');
  expect(html).toContain('$20.00 more stock retired');
  expect(html).toContain('$0.00 incremental modeled tax cost');
  expect(html).toContain('−3.50 pp');
  expect(html).toContain('+0.93 pp');
  expect(html).toContain('Remaining: $150.00');
  expect(html).toContain('· TESTA');
  expect(html).toContain('60.00% of US sleeve');
  expect(html).toContain('Completion ETFs: $50.00');
  expect(html).toContain('No net movement into or out of US equities');

  const exit = saved.portfolio_effects.us_transition!.stock_exit!;
  Object.assign(exit, {
    opening_usd: '0',
    remaining_usd: '0',
    retired_usd: '0',
    retired_pct: null,
    already_exited: true,
    exited_tickers: [],
  });
  saved.groups = [];
  saved.consolidated_legs = [];
  saved.orders_count = saved.lots_sold_count = 0;
  const outcome = () => renderToString(createSSRApp(RecommendationOutcome, { run: saved }));
  expect(await outcome()).toContain('already exited');
  delete saved.portfolio_effects.us_transition!.stock_exit;
  const historical = await outcome();
  expect(historical).toContain('Stock exit metrics unavailable');
  expect(historical).not.toContain('Proposed retirement');
});

it('keeps an unavailable tax estimate distinct from zero and preserves the diagnosis', async () => {
  const run = fixture();
  run.estimated_tax_benefit_usd = null;
  run.estimated_tax_benefit_status = 'tax_profile_incomplete';
  const [summary, details] = (await renderSaved(run)).split(/Technical details\s*<\/summary>/);
  expect(textContent(summary!)).toMatch(/Modeled tax benefit Unavailable.*tax profile/i);
  expect(summary).not.toContain('tax_profile_incomplete');
  expect(details).toContain('tax_profile_incomplete');
});

it('distinguishes validated cash and tax outcomes from search limits and deferred sales', async () => {
  const saved = fixture();
  saved.estimated_realized_st_usd = '-3.7654';
  saved.estimated_realized_lt_usd = '0';
  saved.cash_after_usd = '5.1234';
  saved.warnings = [
    'Individual stocks are on hold. Full exit has not been enabled in Policy.',
    'etf_harvest_variants_truncated',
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
  const html = textContent(await renderSaved(saved));
  expect(html).toContain('This plan passed validation');
  expect(html).toContain('etf_harvest_variants_truncated');
  const [visible, technical] = html.split('Technical details');
  expect(visible).not.toContain('incomplete_acquisition_history:TESTA');
  expect(technical).toContain('incomplete_acquisition_history:TESTA');
  expect(html).toContain('Individual stocks are on hold');
  expect(html).toContain('Completion funds are protected.');
  expect(html).toContain('$12.12');
  expect(html).toContain('Est. net gain / loss −$3.77');
  expect(html).toContain('Cash after $5.12');
  expect(html).toContain('−$4.00 outside band');
  expect(html).toContain('TESTA $0.25');
  expect(html).toContain('Net outflow from US equities: $30.00');
  expect(html).toContain('$0.65');
});

it('keeps approximate basis and optional reminders available on a frozen transition plan', async () => {
  const saved = fixture();
  saved.frozen_display_context.provisional_transition = estimatePreview.before;
  saved.frozen_display_context.transition_revision = 4;
  saved.consolidated_legs[0]!.selected_lots[0]!.adjusted_basis_usd = '11.000000000000000001';
  saved.optimizer_metrics = { approximate_unit_basis_lot_ids: ['REVIEW-QXAA-1', 'REVIEW-QXAA-2'] };
  const html = await renderSaved(saved, true);
  expect(html).toContain('Start trade checklist');
  expect(html).not.toContain('role="checkbox"');
  expect(html).toContain('Saved plan · frozen inputs');
  expect(html).toContain('Adjust plan');
  expect(html).toContain('$11.00 · Approximate');
  expect(html).not.toContain('11.000000000000000001');
  expect(html.match(/ · Approximate/g)).toHaveLength(2);
  expect(html).toContain('broker total cost is authoritative');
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
  expect(page).toContain('Frozen portfolio snapshot: Apr 6, 2026, 10:30 AM ET');
  expect(page).not.toContain('TESTOMIT');

  expect(refreshPrices).not.toHaveBeenCalled();
  expect(syncPortfolio).not.toHaveBeenCalled();
  store.$dispose();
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
  const html = await renderSaved(saved);
  expect(html).toContain('inconclusive');
  expect(html).not.toContain('This plan passed validation');
  expect(html).not.toContain('Est. net gain / loss');
  expect(html).not.toContain('Modeled tax benefit');
  expect(html).not.toContain('0 orders · 0 SELL lots');
});

it('separates conflicting transactions and same-ID lots from different tickers', async () => {
  const run = fixture();
  const leg = run.consolidated_legs[0]!;
  const [first, second] = leg.selected_lots.map(({ broker_lot_id }) => ({
    ticker: leg.ticker,
    broker_lot_id,
    no_buy_through: '2026-08-09',
    next_eligible_purchase_date: '2026-08-10',
  }));
  run.optimizer_metrics = {
    sale_wash_assessments: [
      first!,
      { ...first, ticker: 'OTHER', no_buy_through: '2099-12-31' },
      { ...second, planning_eligible: false, conflicting_transaction_keys: ['transaction-ref'] },
    ],
  };
  const render = (kind: string) =>
    renderToString(createSSRApp(SaleWashNotices, { run, leg, kind }));
  const conditional = await render('conditional');
  expect(conditional).toContain('2026-08-09');
  expect(conditional).toContain('2026-08-10');
  expect(conditional).toContain('REVIEW-QXAA-1');
  expect(conditional).not.toMatch(/2099|REVIEW-QXAA-2|transaction-ref/);
  const blocking = await render('blocking');
  expect(blocking).toContain('REVIEW-QXAA-2');
  expect(blocking).toContain('transaction-ref');
  expect(blocking).not.toContain('REVIEW-QXAA-1');
});

it.each(['exact', 'duplicate', 'different dates', 'manual review', 'different source'])(
  'applies a restriction to all lots only with identical, unambiguous evidence (%s)',
  async (scenario) => {
    const run = fixture();
    const leg = run.consolidated_legs[0]!;
    if (scenario !== 'manual review') run.groups[0]!.wash_history_reviews = [];
    const base = {
      ticker: leg.ticker,
      no_buy_through: '2026-08-09',
      next_eligible_purchase_date: '2026-08-10',
    };
    const first = { ...base, broker_lot_id: 'REVIEW-QXAA-1' };
    const second = { ...base, broker_lot_id: 'REVIEW-QXAA-2' };
    if (scenario === 'different dates')
      Object.assign(second, {
        no_buy_through: '2026-08-10',
        next_eligible_purchase_date: '2026-08-11',
      });
    if (scenario === 'different source') Object.assign(second, { trade_group_id: 'other' });
    run.optimizer_metrics = {
      sale_wash_assessments: scenario === 'duplicate' ? [first, first] : [first, second],
    };
    const html = await renderToString(
      createSSRApp(SaleWashNotices, { run, leg, kind: 'conditional' }),
    );
    expect(html.includes('All 2 lots')).toBe(scenario === 'exact');
    if (scenario !== 'exact') expect(html).toContain('Affected SELL lots: REVIEW-QXAA-1');
    if (scenario === 'different dates')
      expect(textContent(html)).toMatch(/2026-08-11.*Affected SELL lots: REVIEW-QXAA-2/);
  },
);

it.each([
  ['missing-sale', '200', 'missing-sale'],
  [null, '179.999', 'Funding unknown'],
  [null, '180', 'Funded by opening settled cash'],
] as const)(
  'checks funding evidence for %s with $%s settled',
  async (dependency, cash, expected) => {
    const run = fixture();
    const leg = run.consolidated_legs.find(({ side }) => side === 'BUY')!;
    leg.dependencies = dependency ? [dependency] : [];
    leg.estimated_notional_usd = '180';
    run.optimizer_metrics = {
      allocation_review: { settled_buying_power_usd: cash, sale_proceeds_usd: '0' },
    };
    const html = await renderToString(
      createSSRApp(OrderFunding, { run, leg, selectedLegs: [leg] }),
    );
    expect(html).toContain(expected);
  },
);

it('withholds plan metrics and trade review when saved basket links cannot be verified', async () => {
  const saved = fixture();
  saved.consolidated_legs.shift();
  const html = await renderSaved(saved);
  expect(html).toContain('Unverified plan');
  expect(html).not.toContain('Est. net gain / loss');
  expect(html).not.toContain('Proposed orders');
  expect(html).not.toMatch(/<button\b[^>]*>\s*Export\s*</);
  expect(html).not.toContain('Review budget impact');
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
  expect(textContent(html)).toContain('Cash only Unavailable');
});

it('keeps projected gross gains distinct from an estimated net loss in the finding', async () => {
  const run = fixture();
  run.estimated_realized_st_usd = '-5.20';
  run.estimated_realized_lt_usd = '4.20';
  run.optimizer_metrics = {
    allocation_review: { sale_proceeds_usd: '40', proposed: { gross_gain_usd: '2' } },
  };
  const html = await renderToString(createSSRApp(RecommendationOutcome, { run }));
  expect(html).toContain('Proposed gross gains: $2.00.');
  expect(html).toContain('−$1.00');
  expect(html).not.toContain('no projected gross gains');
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
    const originalId = saved.run_id;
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
          result_run_id: originalId,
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
      expect(html).toContain('Saved plan · frozen inputs');
      expect(html).not.toContain('Adjust plan');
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
