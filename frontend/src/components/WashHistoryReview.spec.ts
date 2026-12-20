import { renderToString } from '@vue/server-renderer';
import { createPinia } from 'pinia';
import { createSSRApp, h, type Component, type Slots } from 'vue';
import { createMemoryHistory, createRouter } from 'vue-router';
import { expect, it, vi } from 'vitest';
import ReviewTradesModal from '@/components/ReviewTradesModal.vue';
import OverviewRecommendations from '@/pages/OverviewRecommendations.vue';
import RecommendationsPage from '@/pages/RecommendationsPage.vue';
import { api, type ApiClient } from '@/services/api';
import { createWorkspaceStore } from '@/stores/workspace-store';
import { estimatePreview } from '@/test-utils/transition-fixture';
import type {
  OptimizerRecommendationsResponse,
  RecommendationGroupResponse,
  RecommendationLegResponse,
  WashHistoryReviewResponse,
} from '@/types/api';

// Render the dialog body without the closed browser portal, using the real review content.
vi.mock('@/components/ui/dialog/DialogContent.vue', async () => {
  const { h, inject } = await import('vue');
  return {
    default: {
      setup(_: unknown, { slots }: { slots: Slots }) {
        const show = inject('showDialogContent', false);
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
  function render(component: Component, props = {}, showDialogContent = false) {
    const app = createSSRApp({ render: () => h(component, props) });
    app.use(pinia);
    app.use(createRouter({ history: createMemoryHistory(), routes: [] }));
    app.provide('showDialogContent', showDialogContent);
    return renderToString(app).then((html) => html.replaceAll(/<!--[^>]*-->/g, ''));
  }
  return { store, render };
}

it.each([
  ['Recommendations', RecommendationsPage],
  ['Overview', OverviewRecommendations],
] as const)('shows grouped, non-blocking review evidence on %s', async (_, page) => {
  const { store, render } = setup();
  await store.openSavedRun('test-run');
  const html = await render(
    page,
    page === OverviewRecommendations ? { run: store.currentRun, pending: false } : {},
  );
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
  if (page === RecommendationsPage) {
    expect(html.split('Ranked trade groups')[0]).toContain('Synthetic run-wide warning');
    expect(html.split('Ranked trade groups')[0]).not.toContain('Manual wash history review');
  }
});

it('shows the confirmed Overview basket with disabled SELL controls during another operation', async () => {
  const { store, render } = setup({
    getActiveOptimizerOperation: () =>
      Promise.resolve({ starts_available: false, operation: null }),
  });
  await store.openSavedRun('test-run');
  await store.observeOptimizer();
  const html = await render(OverviewRecommendations, { run: store.currentRun, pending: true });
  const control = html.match(
    /<button[^>]*aria-label="Select SELL group rank 1 for run test-run"[^>]*>/,
  )?.[0];
  expect(control).toMatch(/\bdisabled\b/);
  expect(html).toContain('the last confirmed basket remains read-only');
  expect(html).toContain('TESTA');
  expect(html).toContain('20 orders · 4 orders · 4 SELL lots');
});

it('renders initially unchecked reminders per SELL lot and once per shared BUY', async () => {
  const run = fixture();
  run.frozen_display_context.provisional_transition = estimatePreview.before;
  run.frozen_display_context.transition_revision = 4;
  const { render, store } = setup();
  try {
    const html = await render(ReviewTradesModal, { run, presentationState: 'saved' }, true);
    expect(html).toContain('not optimizer group selections');
    const reminders = [...html.matchAll(/<label for="([^"]+)">Reminder for (SELL|BUY)/g)];
    expect(reminders.map((match) => match[2])).toEqual(['SELL', 'SELL', 'SELL', 'SELL', 'BUY']);
    for (const [, id] of reminders) {
      const checkbox = html
        .match(/<button[^>]*role="checkbox"[^>]*>/g)
        ?.find((tag) => tag.includes(`id="${id}"`));
      expect(checkbox).toContain('aria-checked="false"');
    }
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
  const { store, render } = setup({ getRecommendations: () => Promise.resolve(saved) });
  await store.openSavedRun(saved.run_id);
  const html = await render(RecommendationsPage);
  expect(html).toContain('25% of opening stock value');
  expect(html).toContain('No gain-enabled alternative was selected.');
  expect(html).toContain('Strongest loss-first');
  expect(html).toContain('Direct stocks vs IVV');
  expect(html).toContain('2025-01-30');
  expect(html).toContain('Technology');
  expect(html).toContain('-3.5 pp');
  expect(html).toContain('0.93 pp');
  expect(html).toContain('Remaining: 150 USD');
  expect(html).toContain('Names fully exited: 1');
  expect(html).toContain('60% of US sleeve');
  expect(html).toContain('Completion ETFs: 50 USD');
  expect(html).toContain('Net out of US equities (negative means inflow): 0 USD');
  expect(html).toContain('not executed trades');

  delete saved.portfolio_effects.us_transition!.stock_exit;
  const historical = await render(
    ReviewTradesModal,
    { run: saved, presentationState: 'saved' },
    true,
  );
  expect(historical).toContain('Stock exit metrics unavailable');
  expect(historical).not.toContain('Proposed retirement');
});

it('shows the saved cash comparison separately from search limits, DI deferral and dependencies', async () => {
  const saved = fixture();
  saved.warnings = [
    'Individual stocks are on hold. Full exit has not been enabled in Policy.',
    'etf_harvest_variants_truncated',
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
  expect(html).toContain('best validated basket found');
  expect(html).toContain('skipped at the search limit');
  expect(html).toContain('Individual stocks are on hold');
  expect(html).toContain('Completion funds are protected.');
  expect(html).toContain('12.123456789123456789 USD');
  expect(html).toContain('-4 USD outside band');
  expect(html).toContain('TESTA 0.25 USD');
  expect(html).toContain('0.65 USD');
  expect(html).toContain('Depends on: #1 · SELL TESTA, #2 · SELL TESTB');
  expect(html).not.toMatch(/<button[^>]*>\s*(Approve|Submit|Place|Preview)/i);
});

it('reopens saved group notices verbatim in selected basket review, with export still available', async () => {
  const saved = fixture();
  const { store, render } = setup({ getRecommendations: () => Promise.resolve(saved) });
  await store.openSavedRun(saved.run_id);
  const page = await render(RecommendationsPage);
  expect(page).toContain('No validated allocation review was returned for this basket.');
  expect(page).not.toContain('The planned search finished');
  const html = await render(
    ReviewTradesModal,
    { run: store.currentRun, presentationState: store.currentRunView },
    true,
  );
  expect(html).toContain('Historical saved run');
  expect(html).toContain('20 orders · 4 orders · 4 SELL lots');
  expect(html).toContain('Depends on: #1 · SELL TESTA, #2 · SELL TESTB');
  expect(html).toContain('acquired 2023-01-01 · adjusted basis per share 11 USD');
  expect(html).toContain('Group #1 · Manual wash history review');
  expect(html).toContain('Group #2 · Manual wash history review');
  expect(html).not.toContain('Group #3 · Manual wash history review');
  expect(html).toContain('2025-01-01 through 2025-01-02; 2025-01-31');
  expect(html).toContain(checkAcquisitions);
  expect(html).toContain(checkLossSales);
  const exportButton = html.match(/<button\b[^>]*>\s*Export CSV/);
  expect(exportButton?.[0]).toBeTruthy();
  expect(exportButton?.[0]).not.toMatch(/\sdisabled(?:=|\s|>)/);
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
  expect(html).toContain('1 orders · 0 SELL lots');
  expect(html).toMatch(/Short-term tax rate<\/dt><dd[^>]*>Unavailable/);
  expect(html).toContain('Fund an underweight sleeve · Bonds');
  expect(html).toContain('Attributed BUY cost: 10 USD');
  expect(html).not.toContain('Replacement purchase:');
  const cashRow = /<td[^>]*>Cash only<\/td>/;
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
  const { render } = setup();
  const html = await render(OverviewRecommendations, { run: saved, pending: true });
  const buyRow = (ticker: string) =>
    html.match(new RegExp(`<tr[^>]*>(?:(?!</tr>).)*>${ticker}</td>(?:(?!</tr>).)*</tr>`))?.[0];
  expect(buyRow('ALT')).toContain('>Bonds</td>');
  expect(buyRow('ALT')).toContain('Fund an underweight sleeve');
  expect(buyRow('ALT')).toContain('Depends on: #1 · SELL TESTA');
  expect(buyRow('ITOT')).toContain('>US equities</td>');
  expect(buyRow('ITOT')).toContain('Reinvest pooled proceeds in US equities');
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
      expect(html).toContain('Historical saved run');
      expect(html).toContain('Saved basket explanation');
      expect(html).not.toContain('Confirmed best-found basket ready');
      expect(html).not.toContain('Cash only: skipped or incomplete');
      expect(html).toContain('Optimizer starts and selection changes are unavailable');
    } finally {
      store.$dispose();
      vi.unstubAllGlobals();
    }
  },
);
