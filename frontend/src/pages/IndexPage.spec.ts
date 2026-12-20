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

it.each(['invalid linkage', 'stale pending', 'saved pending'] as const)(
  'uses only current confirmed provenance for Overview summaries: %s',
  async (scenario) => {
    const pending = scenario !== 'invalid linkage';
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
      run_id: 'invalid-linkage-run',
      status: 'ready',
      policy_revision_id: 'policy-revision',
      source_generation: 7,
      as_of: '2026-01-02T12:00:00Z',
      solver_version: 'synthetic-solver',
      proposed_trade_date: null,
      actionable: false,
      input_fingerprint: null,
      source_checksum: null,
      mode: 'orders_20',
      batch_settings: { mode: 'orders_20', order_limit: 20 },
      estimated_realized_st_usd: '987654.32',
      estimated_realized_lt_usd: '0',
      estimated_tax_benefit_usd: '987654.32',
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
      warnings: [],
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
          group_ids: [pending ? 'group-current' : 'group-not-owner'],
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
      currentRunView:
        scenario === 'stale pending' ? 'stale' : scenario === 'saved pending' ? 'saved' : 'current',
      optimizerOperationPending: pending,
      proposedRunIsStale: false,
      currentRun: run,
      resourceFreshness: {
        health: { status: 'fresh' },
        portfolio: { status: 'fresh' },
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
        exportRun: { pending: false, error: null },
      },
    };

    const router = createRouter({
      history: createMemoryHistory(),
      routes: [{ path: '/policy', component: { render: () => null } }],
    });
    const app = createSSRApp(IndexPage);
    app.use(router);
    const html = await renderToString(app);

    if (pending) {
      expect(html).toContain('An update is pending; the last confirmed basket remains read-only.');
      expect(html).toContain('RUN_ONLY_GROUP_SENTINEL');
    } else {
      expect(html).toContain('No confirmed recommendations are available.');
      expect(html).not.toContain('RUN_ONLY_GROUP_SENTINEL');
      expect(html).not.toContain('RUN_ONLY_LOT');
      expect(html).not.toContain('Selected order summary');
    }
    expect(html).toContain('No selected current recommendation basket');
    expect(html).toContain('72.34');
    expect(html).toContain('Already exited');
    expect(html).toContain('Completion ETFs: 65.106 USD');
    expect(html).not.toContain('Proposed retirement');
    expect(html).not.toContain('91.23');
    const summaryStart = html.indexOf('aria-label="Current optimization outcomes"');
    expect(summaryStart).toBeGreaterThan(-1);
    const currentSummary = html.slice(summaryStart, html.indexOf('</section>', summaryStart));
    expect(currentSummary).not.toContain('987,654.32');

    const reviewText = html.indexOf('Review Trades');
    expect(reviewText).toBeGreaterThan(-1);
    const reviewButtonStart = html.lastIndexOf('<button', reviewText);
    const reviewButtonEnd = html.indexOf('>', reviewButtonStart);
    const reviewButton = html.slice(reviewButtonStart, reviewButtonEnd);
    if (pending) expect(reviewButton).not.toMatch(/\sdisabled(?=\s|=|$)/);
    else expect(reviewButton).toMatch(/\sdisabled(?=\s|=|$)/);
  },
);
