import { createSSRApp } from 'vue';
import { renderToString } from '@vue/server-renderer';
import { createMemoryHistory, createRouter } from 'vue-router';
import { expect, it, vi } from 'vitest';
import { recommendationReviewFixture } from '@/test-utils/recommendation-review-fixture';
import IndexPage from './IndexPage.vue';

const storeRef = vi.hoisted(() => ({ current: null as Record<string, unknown> | null }));

vi.mock('@/stores/workspace-store', () => ({
  useWorkspaceStore: () => storeRef.current,
}));
vi.mock('@/components/EtradeOAuthPanel.vue', () => ({ default: { render: () => null } }));
vi.mock('./OverviewStatusAlert.vue', () => ({ default: { render: () => null } }));
vi.mock('./OverviewSyncStatus.vue', () => ({ default: { render: () => null } }));

it.each(['current', 'saved', 'pending', 'unverified'] as const)(
  'keeps actual allocation separate and only offers edits on a current plan (%s)',
  async (view) => {
    const pending = view === 'pending';
    const { run, portfolio, policy } = recommendationReviewFixture('shared-buy');
    const current = { total_portfolio_usd: '100', sleeve_weights_pct: { us: '72.34' } };
    portfolio.allocation = { current, proposed: null, target: null };
    run.portfolio_effects = {
      allocation: {
        current,
        proposed: { ...current, sleeve_weights_pct: { us: '91.23' } },
        target: null,
      },
      us_transition: null,
    };
    run.estimated_realized_st_usd = '987654.32';
    run.estimated_realized_lt_usd = '0';
    run.estimated_tax_benefit_usd = '-21/2';
    storeRef.current = {
      transition: {
        state: { value: null },
        hasCurrentAdvance: () => false,
        evidenceBlockReason: () => null,
      },
      health: { status: 'ok', schema_ready: true },
      portfolio,
      activePolicy: { ...policy, id: run.policy_revision_id },
      currentRunView: view === 'saved' ? 'saved' : 'current',
      optimizerOperationTracked: pending,
      optimizerOperationPending: pending,
      optimizerOperation: pending
        ? { stage: 'validating', status: 'active', kind: 'fresh', mode: 'orders_20' }
        : null,
      optimizerStartsAvailable: true,
      canChangeOptimizerSelection: true,
      proposedRunIsStale: false,
      currentRun: run,
      resourceFreshness: {
        health: { status: 'fresh' },
        portfolio: { status: view === 'unverified' ? 'stale' : 'fresh' },
        policy: { status: 'fresh' },
      },
      workspaceResourceLoadPending: false,
      reviewMutationPending: false,
      overviewLotCountGeneration: portfolio.sync.generation,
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

    expect(html).toContain('72.34');
    expect(html).not.toContain('91.23');
    const verified = view === 'current' || view === 'saved';
    expect(html.includes('+$987,654.32')).toBe(verified);
    expect(html.includes('−$10.50')).toBe(verified);
    expect(html.includes('#adjust-plan')).toBe(view === 'current');
  },
);
