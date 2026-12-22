import { createSSRApp } from 'vue';
import { renderToString } from '@vue/server-renderer';
import { createMemoryHistory, createRouter } from 'vue-router';
import { expect, it, vi } from 'vitest';
import type { OptimizerRecommendationsResponse } from '@/types/api';
import IndexPage from './IndexPage.vue';

const storeRef = vi.hoisted(() => ({ current: null as Record<string, unknown> | null }));

vi.mock('@/stores/workspace-store', () => ({
  useWorkspaceStore: () => storeRef.current,
}));
vi.mock('@/components/EtradeOAuthPanel.vue', () => ({ default: { render: () => null } }));
vi.mock('./OverviewStatusAlert.vue', () => ({ default: { render: () => null } }));
vi.mock('./OverviewSyncStatus.vue', () => ({ default: { render: () => null } }));

it.each([
  { view: 'current', title: 'Current plan', visible: true },
  { view: 'current', title: 'Current plan', noImprovement: true },
  { view: 'saved', title: 'Saved plan', visible: true },
  { view: 'stale', title: 'Stale plan', visible: true },
  { view: 'current', title: 'Previous confirmed plan', pending: true },
  { view: 'current', title: 'Unverified plan', invalid: true },
  { view: 'current', title: 'Unverified plan', unverified: true },
  { view: 'none', title: 'Recommendations' },
] as const)('keeps Overview concise and distinguishes $title ($view)', async (scenario) => {
  const pending = 'pending' in scenario;
  const allocation = {
    current: { total_portfolio_usd: '100', sleeve_weights_pct: { equity: '72.34' } },
    proposed: null,
    target: { sleeve_weights_pct: { equity: '60.00' } },
  };
  const portfolio = {
    status: 'ready',
    source: 'synthetic',
    account: {
      display_name: 'Synthetic account',
      account_type: 'INDIVIDUAL',
      tax_treatment: null,
    },
    as_of: '2026-01-02T12:00:00Z',
    cash_usd: '0',
    settled_buying_power_usd: '0',
    positions_market_value_usd: '100',
    portfolio_total_usd: '100',
    position_count: 1,
    positions: [
      {
        ticker: 'AAA',
        asset_type: 'EQUITY',
        shares: '1',
        market_value_usd: '100',
        last_price_usd: '100',
        quote_source: 'synthetic',
        quote_as_of: '2026-01-02T12:00:00Z',
        sleeve_key: 'equity',
      },
    ],
    unassigned_tickers: [],
    coverage: { positions: true, lots: true, transactions: true, balances: true, quotes: true },
    sync: { complete: true, generation: 7 },
    allocation,
    us_transition: {
      sleeve_key: 'equity',
      label: 'US equities',
      current: {
        etf_pct: '10.00',
        direct_index_pct: '90.00',
        completion_etf_value_usd: '65.106',
      },
      stock_exit: { opening_usd: '0', already_exited: true },
      proposed_basket: null,
      target: {
        us_sleeve_whole_portfolio_pct: '100.00',
        etf_pct: '60.00',
        direct_index_pct: '40.00',
      },
      direct_equity_count: 0,
      completion_etf_tickers: ['VB'],
    },
  };
  const run = {
    run_id: 'synthetic-run',
    status: 'noImprovement' in scenario ? 'no_trade' : 'complete',
    policy_revision_id: 'policy-revision',
    source_generation: 7,
    as_of: '2026-01-02T12:00:00Z',
    solver_version: 'synthetic-solver',
    proposed_trade_date: '2026-01-03',
    actionable: false,
    input_fingerprint: null,
    source_checksum: null,
    mode: 'orders_20',
    batch_settings: { mode: 'orders_20', order_limit: 20 },
    estimated_realized_st_usd: '987654.32',
    estimated_realized_lt_usd: '0',
    estimated_tax_benefit_usd: '-21/2',
    estimated_tax_benefit_status: 'estimated',
    lots_sold_count: 1,
    positions_exited_count: 0,
    orders_count: 1,
    cash_before_usd: '0',
    cash_after_usd: '0',
    portfolio_effects: {
      allocation: {
        current: { total_portfolio_usd: '100', sleeve_weights_pct: { equity: '70.00' } },
        proposed: { total_portfolio_usd: '100', sleeve_weights_pct: { equity: '91.23' } },
        target: { sleeve_weights_pct: { equity: '60.00' } },
      },
      us_transition: null,
    },
    constraints_satisfied: true,
    no_trade_reason: null,
    warnings: ['tax_regions_not_enumerated_incomplete_rates'],
    tax_profile_configured: true,
    frozen_display_context: {
      available: true,
      sleeves: [{ sleeve_key: 'equity', display_name: 'Run-only label' }],
    },
    groups: [
      {
        group_id: 'group-current',
        rank: 1,
        group_type: 'harvest',
        sleeve_key: 'equity',
        rationale: 'RUN_ONLY_GROUP_SENTINEL',
        estimated_benefit_usd: '987654.32',
        impact: null,
        dependencies: [],
        selected: true,
        leg_ids: ['sell-1'],
        warnings: [],
      },
    ],
    consolidated_legs: [
      {
        leg_id: 'sell-1',
        side: 'SELL',
        ticker: 'AAA',
        shares: '1',
        estimated_unit_price_usd: '100',
        estimated_notional_usd: '100',
        net_st_realized_usd: '-20',
        selected: true,
        group_ids: ['invalid' in scenario ? 'unlinked-group' : 'group-current'],
        net_lt_realized_usd: '0',
        sequence: 1,
        dependencies: [],
        selected_lots: [
          {
            broker_lot_id: 'RUN_ONLY_LOT',
            shares: '1',
            acquired_date: '2020-01-01',
            adjusted_basis_usd: '120',
            st_lt: 'LT',
            realized_pl_usd: '-20',
            selected: true,
          },
        ],
        details: {},
      },
    ],
  } as unknown as OptimizerRecommendationsResponse;

  if ('noImprovement' in scenario) {
    Object.assign(run, {
      orders_count: 0,
      lots_sold_count: 0,
      estimated_realized_st_usd: '0',
      estimated_tax_benefit_usd: '0',
      groups: [],
      consolidated_legs: [],
    });
  }
  storeRef.current = {
    transition: {
      state: { value: null },
      hasCurrentAdvance: () => false,
      evidenceBlockReason: () => null,
    },
    health: { status: 'ok', schema_ready: true },
    portfolio,
    activePolicy: {
      id: 'policy-revision',
      settings: {
        gain_budget_usd: '0',
      },
      sleeves: [
        {
          sleeve_key: 'equity',
          display_name: 'Equity sleeve',
          sort_order: 1,
          target_pct: '100.00',
          drift_band_pp: '5.00',
          is_direct_index_container: true,
          is_cash_sleeve: false,
          etfs: ['NEWETF'],
        },
      ],
    },
    currentRunView: scenario.view,
    optimizerOperationTracked: pending,
    optimizerOperationPending: pending,
    optimizerOperation: pending
      ? { stage: 'validating', status: 'active', kind: 'fresh', mode: 'orders_20' }
      : null,
    optimizerStartsAvailable: true,
    canChangeOptimizerSelection: true,
    proposedRunIsStale: false,
    currentRun: scenario.view === 'none' ? null : run,
    resourceFreshness: {
      health: { status: 'fresh' },
      portfolio: { status: 'unverified' in scenario ? 'stale' : 'fresh' },
      policy: { status: 'fresh' },
    },
    workspaceResourceLoadPending: false,
    reviewMutationPending: false,
    overviewLotCountGeneration: 7,
    overviewLotCount: 13,
    actionState: {
      syncPortfolio: { pending: false, error: null },
      runOptimizer: { pending: false, error: null },
      recalculateSelection: { pending: false, error: null },
      openSavedRun: { pending: false, error: null },
    },
  };

  const router = createRouter({
    history: createMemoryHistory(),
    routes: ['/policy', '/recommendations'].map((path) => ({
      path,
      component: { render: () => null },
    })),
  });
  const app = createSSRApp(IndexPage);
  app.use(router);
  const html = await renderToString(app);

  expect(html).toMatch(new RegExp('overview-plan-title"[^>]*>\\s*' + scenario.title));
  expect(html).toContain('72.34');
  expect(html).not.toContain('91.23');
  expect(html).not.toContain('RUN_ONLY_GROUP_SENTINEL');
  expect(html).not.toContain('RUN_ONLY_LOT');
  expect(html).not.toContain('Filter recommendations by sleeve');
  if ('unverified' in scenario) expect(html).toContain('Open Recommendations');
  else {
    expect(html).toContain('Already exited');
    expect(html).toContain('Completion ETFs: $65.11');
    expect(html).not.toContain('65.106 USD');
  }
  if ('visible' in scenario) {
    expect(html).toContain('2026-01-03');
    expect(html).toContain('20-order maximum · 1 order · 1 SELL lot');
    expect(html).toContain('Estimated net gain / loss');
    expect(html).toContain('+$987,654.32');
    expect(html).toContain('Estimated tax benefit (modeled)');
    expect(html).toContain('−$10.50');
    expect(html).toContain('Some tax comparisons could not be run with incomplete rates.');
  } else {
    expect(html).not.toContain('+$987,654.32');
    expect(html).not.toContain('1 SELL lot');
  }
  expect(html).not.toContain('Proposed basket (%)');
  if ('noImprovement' in scenario) {
    expect(html).toContain('The completed search found no improvement over holding.');
    expect(html).toContain('20-order maximum · 0 orders · 0 SELL lots');
  }
  if (pending) {
    expect(html).toContain('The last confirmed revision is read-only');
    expect(html).toContain('Independently validating the basket');
    expect(html).toContain('Cancel optimizer operation');
  }
  if (scenario.view === 'none') {
    expect(html).toContain('No plan is open');
    expect(html).not.toContain('#plan-identity-title');
  } else {
    expect(html).toContain('href="/recommendations#plan-identity-title"');
  }
  expect(html.includes('href="/recommendations#adjust-plan"')).toBe(
    'visible' in scenario && scenario.title === 'Current plan',
  );
});
