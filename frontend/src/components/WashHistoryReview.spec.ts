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
    status: 'complete',
    policy_revision_id: 'test-policy',
    source_generation: 1,
    as_of: '2025-01-30T12:00:00Z',
    proposed_trade_date: '2025-01-31',
    solver_version: 'test',
    actionable: false,
    input_fingerprint: null,
    source_checksum: null,
    batch_settings: {},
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
    createRun: () => Promise.resolve(fixture()),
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
  await store.runOptimizer();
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

it('shows the saved cash comparison separately from search limits, DI deferral and dependencies', async () => {
  const saved = fixture();
  saved.warnings = [
    'Direct-stock (DI) sales deferred: whole-US alignment is unknown.',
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
  expect(html).toContain('whole-US alignment is unknown');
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
  expect(page).toContain('Allocation review and cash-only comparison unavailable for this run.');
  expect(page).not.toContain('The planned search finished');
  const html = await render(
    ReviewTradesModal,
    { run: store.currentRun, presentationState: store.currentRunView },
    true,
  );
  expect(html).toContain('Historical saved run');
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
