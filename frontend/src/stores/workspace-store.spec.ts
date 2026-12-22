import { createPinia } from 'pinia';
import { renderToString } from '@vue/server-renderer';
import { createSSRApp, effectScope, ref, type Component } from 'vue';
import { createMemoryHistory, createRouter } from 'vue-router';
import { useSavedPlans } from '@/composables/useSavedPlans';
import OptimizerOperationNotice from '@/components/OptimizerOperationNotice.vue';
import IndexPage from '@/pages/IndexPage.vue';
import RecommendationsPage from '@/pages/RecommendationsPage.vue';
import TransitionEstimateReview from '@/components/TransitionEstimateReview.vue';
import PolicyPage from '@/pages/PolicyPage.vue';
import { easternTaxYear } from '@/utils/transition-display';
import { recommendationReviewFixture } from '@/test-utils/recommendation-review-fixture';
import {
  activeTransition,
  estimatePreview,
  transitionIdentity,
} from '@/test-utils/transition-fixture';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import { ApiError, createApiClient, type ApiClient, type LotQuery } from '../services/api';
import type {
  EtradeAuthStartResponse,
  EtradeAuthStatusResponse,
  HealthResponse,
  LotPageResponse,
  OptimizerOperationResponse,
  OptimizerRecommendationsResponse,
  PolicyDocument,
  PolicyUpdateInput,
  PortfolioReadyResponse,
  ActivityPageResponse,
  WashSalesResponse,
} from '../types/api';
import { createWorkspaceStore } from './workspace-store';

const health = {
  status: 'ok',
  schema_ready: true,
  broker_mode: 'unavailable',
  live_broker_enabled: false,
  order_submission_enabled: false,
} satisfies HealthResponse;
const defaults = {
  sleeves: [],
  settings: {
    short_term_tax_rate: null,
    long_term_tax_rate: null,
    st_loss_carryforward_usd: '0',
    lt_loss_carryforward_usd: '0',
    ytd_realized_st_usd: '0',
    ytd_realized_lt_usd: '0',
    target_retained_net_loss_usd: '0',
    min_tlh_loss_pct: '0',
    min_tlh_loss_usd: '0',
    gain_budget_usd: null,
    max_incremental_tax_cost_usd: null,
  },
} satisfies PolicyDocument;
const portfolio = {
  status: 'ready',
  source: 'ETRADE',
  account: { display_name: 'Test', account_type: 'taxable', tax_treatment: null },
  as_of: '2026-01-01T00:00:00Z',
  cash_usd: '0',
  settled_buying_power_usd: '0',
  portfolio_total_usd: '0',
  positions_market_value_usd: '0',
  position_count: 0,
  positions: [],
  unassigned_tickers: [],
  coverage: {},
  sync: {
    complete: true,
    generation: 1,
    started_at: null,
    completed_at: null,
    last_error_code: null,
    last_error_summary: null,
  },
  allocation: { current: null, proposed: null, target: null },
  us_transition: null,
} satisfies PortfolioReadyResponse;

function workspace(overrides: Partial<ApiClient>, pinia = createPinia()) {
  const fetch = vi
    .fn<typeof globalThis.fetch>()
    .mockRejectedValue(new Error('Unexpected API request'));
  const store = createWorkspaceStore({ ...createApiClient(fetch), ...overrides })(pinia);
  return { store, fetch, pinia };
}
function lotPage(total: number, source_generation: number): LotPageResponse {
  return { items: [], limit: 1, offset: 0, total, source_generation };
}

function optimizerRun(run_id: string): OptimizerRecommendationsResponse {
  return {
    run_id,
    basket_revision: 1,
    mode: 'orders_20',
    status: 'complete',
    policy_revision_id: 'policy-1',
    source_generation: 1,
    proposed_trade_date: '2026-01-01',
    constraints_satisfied: true,
    groups: [],
    consolidated_legs: [],
  } as unknown as OptimizerRecommendationsResponse;
}

const activeLookup = () => Promise.resolve({ starts_available: true, operation: null });

function operation(
  id: string,
  status: OptimizerOperationResponse['status'],
  run?: OptimizerRecommendationsResponse,
  kind: OptimizerOperationResponse['kind'] = 'fresh',
): OptimizerOperationResponse {
  return {
    operation_id: id,
    status_url: `/api/v1/optimizer/operations/${id}`,
    kind,
    status,
    stage: status === 'active' ? 'validating' : null,
    mode: run?.mode ?? 'orders_20',
    proposed_trade_date: '2026-01-01',
    source_run_id: kind === 'selection' ? 'run-1' : null,
    result_run_id: run?.run_id ?? null,
    basket_revision: run?.basket_revision ?? null,
    reason: status === 'cancelled' ? 'user_cancelled' : null,
    outcome: run ? 'validated' : null,
    message: null,
    details: null,
  };
}

function optimizerClient(...runs: OptimizerRecommendationsResponse[]): Partial<ApiClient> {
  const accepted = new Map<string, OptimizerRecommendationsResponse>();
  return {
    getActiveOptimizerOperation: activeLookup,
    createRun: ({ request_id }) => {
      const result = runs.shift();
      if (!result) throw new Error('Unexpected optimizer start');
      accepted.set(request_id, result);
      return Promise.resolve(operation(request_id, 'active'));
    },
    getOptimizerOperation: (id) => Promise.resolve(operation(id, 'completed', accepted.get(id))),
    getRecommendations: (id) => {
      const result = [...accepted.values()].find((run) => run.run_id === id);
      if (!result) throw new Error('Unexpected basket read');
      return Promise.resolve(result);
    },
  };
}

async function confirmFresh(store: ReturnType<ReturnType<typeof createWorkspaceStore>>) {
  await store.runOptimizer();
  await store.observeOptimizer();
}

beforeEach(() => {
  const storage = new Map<string, string>();
  vi.stubGlobal('localStorage', {
    getItem: (key: string) => storage.get(key) ?? null,
    setItem: (key: string, value: string) => storage.set(key, value),
    removeItem: (key: string) => storage.delete(key),
  });
});
afterEach(() => {
  vi.useRealTimers();
  vi.unstubAllGlobals();
});

async function renderPlanEntry(page: Component, pinia: ReturnType<typeof createPinia>) {
  const entry: { chooseFull?: () => void; start?: () => Promise<void> } = {};
  const app = createSSRApp(page);
  app.use(pinia).use(
    createRouter({
      history: createMemoryHistory(),
      routes: [{ path: '/policy', component: { render: () => null } }],
    }),
  );
  // Exercise the rendered bindings without a browser or starting a backend.
  app.mixin({
    created() {
      if (this.$attrs['aria-label'] === 'New plan scope' && this.$props.type === 'single') {
        entry.chooseFull = () => this.$emit('update:modelValue', 'full_portfolio');
      }
      const start = this.$attrs.onClick;
      if (this.$attrs.name === 'start-optimizer' && typeof start === 'function') {
        entry.start = () => start();
      }
    },
  });
  const html = await renderToString(app);
  return { html, ...entry };
}

it.each([
  { name: 'Overview', page: IndexPage, other: RecommendationsPage },
  { name: 'Recommendations', page: RecommendationsPage, other: IndexPage },
])(
  '$name submits the visible fresh scope without syncing or refreshing',
  async ({ page, other }) => {
    const createRun = vi.fn<ApiClient['createRun']>(({ request_id }) =>
      Promise.resolve(operation(request_id, 'active')),
    );
    const { store, pinia, fetch } = workspace({
      createRun,
      getActiveOptimizerOperation: activeLookup,
      getOptimizerOperation: (id) => Promise.resolve(operation(id, 'completed')),
      getHealth: () => Promise.resolve(health),
      getPortfolio: () => Promise.resolve(portfolio),
      getPolicy: () =>
        Promise.resolve({ policy: defaults, defaults, policy_revision_id: 'policy-1' }),
      getTransition: () =>
        Promise.resolve({
          revision: 0,
          status: 'not_started',
          started_at: null,
          updated_at: null,
          planning_block_reason: null,
          tax_facts_locked: false,
          provisional: null,
        }),
    });
    try {
      await store.ensureInitialWorkspace();
      await store.transition.load();
      await store.observeOptimizer();
      const initial = await renderPlanEntry(page, pinia);
      expect(initial.html).toMatch(
        /value="orders_20"[^>]*data-state="on"|data-state="on"[^>]*value="orders_20"/,
      );
      expect(initial.html).toContain('At most 20 consolidated BUY and SELL orders total');
      expect(initial.html).toContain('Full portfolio');
      expect(createRun).not.toHaveBeenCalled();
      expect(initial.start).toBeTypeOf('function');
      await initial.start!();
      expect(createRun).toHaveBeenNthCalledWith(1, {
        mode: 'orders_20',
        request_id: expect.any(String),
      });
      await store.observeOptimizer();

      const alternate = await renderPlanEntry(other, pinia);
      expect(alternate.chooseFull).toBeTypeOf('function');
      alternate.chooseFull!();
      const full = await renderPlanEntry(page, pinia);
      expect(full.html).toContain(
        'No order or lot count limit. Stock-sale permissions and financial limits still apply.',
      );
      expect(createRun).toHaveBeenCalledTimes(1);
      await full.start!();
      expect(createRun).toHaveBeenNthCalledWith(2, {
        mode: 'full_portfolio',
        request_id: expect.any(String),
      });
      expect(fetch).not.toHaveBeenCalled();
    } finally {
      store.$dispose();
    }
  },
);

it('recovers sync progress after reload and refreshes the published generation without reposting', async () => {
  vi.useFakeTimers();
  const { client } = transitionWorkspace();
  const start = vi.spyOn(client, 'syncPortfolio');
  const status = vi.spyOn(client, 'getSyncOperation');
  const reading = (operation_id: string) =>
    Promise.resolve({
      operation_id,
      status_url: '/sync',
      status: 'active' as const,
      stage: 'Reading tax lots for holding 3',
    });
  status.mockImplementationOnce(reading).mockImplementationOnce(reading);
  const first = workspace(client).store;
  const pending = first.syncPortfolio();
  await vi.advanceTimersByTimeAsync(0);
  expect(first.syncStage).toBe('Reading tax lots for holding 3');
  first.$dispose();
  await pending;

  const reloaded = workspace(client).store;
  const observed = reloaded.observeSync();
  await vi.advanceTimersByTimeAsync(0);
  expect(reloaded.actionState.syncPortfolio.pending).toBe(true);
  expect(reloaded.syncStage).toBe('Reading tax lots for holding 3');
  await vi.runAllTimersAsync();
  await observed;
  expect(start).toHaveBeenCalledTimes(1);
  expect(status.mock.calls.every(([id]) => id === start.mock.calls[0]![0])).toBe(true);
  expect(reloaded.portfolio?.sync.generation).toBe(2);
  expect(reloaded.actionState.syncPortfolio.pending).toBe(false);
  reloaded.$dispose();
});

it('checks a lost start response by ID and keeps the previous portfolio on broker failure', async () => {
  const start = vi
    .fn<ApiClient['syncPortfolio']>()
    .mockRejectedValue(new ApiError('network_error', 'Lost response'));
  const { client } = transitionWorkspace({
    syncPortfolio: start,
    getSyncOperation: (operation_id) =>
      Promise.resolve({
        operation_id,
        status_url: '/sync',
        status: 'failed',
        error: {
          code: 'broker_sync_failed',
          message: 'Snapshot unavailable',
          details: {},
          correlation_id: 'sync-event',
        },
      }),
  });
  const { store } = workspace(client);
  await store.ensureInitialWorkspace();
  await expect(store.syncPortfolio()).rejects.toMatchObject({ code: 'broker_sync_failed' });
  expect(store.actionState.syncPortfolio.error?.correlationId).toBe('sync-event');
  expect(store.portfolio?.sync.generation).toBe(1);
  expect(store.syncUnconfirmed).toBe(false);
  expect(start).toHaveBeenCalledTimes(1);
  store.$dispose();
});

function transitionWorkspace(overrides: Partial<ApiClient> = {}) {
  let generation = 1;
  let value = activeTransition;
  const client: Partial<ApiClient> = {
    getTransition: () => Promise.resolve(value),
    getHealth: () => Promise.resolve(health),
    getPolicy: () =>
      Promise.resolve({ policy: defaults, defaults, policy_revision_id: 'policy-1' }),
    getPortfolio: () =>
      Promise.resolve({
        ...portfolio,
        sync: { ...portfolio.sync, generation },
      }),
    getLots: () => Promise.resolve(lotPage(0, generation)),
    getActivity: () => Promise.resolve({ items: [], limit: 1, offset: 0, total: 0 }),
    getWashSales: () =>
      Promise.resolve({
        source: 'synthetic',
        history: [],
        acquisitions: [],
        current_restrictions: [],
        proposed_restrictions: [],
        warnings: [],
      }),
    getActiveOptimizerOperation: activeLookup,
    syncPortfolio: (operation_id) => Promise.resolve({ operation_id, status_url: '/sync' }),
    getSyncOperation: (operation_id) =>
      Promise.resolve({
        operation_id,
        status_url: '/sync',
        status: 'completed',
        result: {
          generation: ++generation,
          status: 'complete',
          as_of: portfolio.as_of,
          account: 'synthetic',
          coverage: {
            positions: true,
            lots: true,
            transactions: true,
            balances: true,
            quotes: true,
          },
        },
      }),
    previewTransitionEstimate: () => Promise.resolve(estimatePreview),
    confirmTransitionEstimate: () => {
      value = { ...value, revision: 5, provisional: estimatePreview.projected_after };
      return Promise.resolve({
        transition_revision: value.revision,
        provisional: estimatePreview.projected_after,
        counted_basket_fits_current_limits: false,
      });
    },
    ...overrides,
  };
  return {
    client,
    updateTransition: (next: typeof value) => {
      value = next;
    },
  };
}

it('counts a reviewed basket without syncing and can plan the next batch in both modes', async () => {
  const createRun = vi.fn<ApiClient['createRun']>(({ request_id }) =>
    Promise.resolve(operation(request_id, 'active')),
  );
  const { client } = transitionWorkspace({
    createRun,
    getPortfolio: () =>
      Promise.resolve({ ...portfolio, sync: { ...portfolio.sync, omitted_tickers: ['TESTOMIT'] } }),
    refreshPrices: () => Promise.resolve({ prices_updated_at: '2026-01-02T01:00:00Z' }),
    getOptimizerOperation: (id) => Promise.resolve(operation(id, 'completed')),
  });
  const preview = vi.spyOn(client, 'previewTransitionEstimate');
  const sync = vi.spyOn(client, 'syncPortfolio');
  const count = vi.spyOn(client, 'confirmTransitionEstimate');
  const { store: active, pinia: activePinia, fetch } = workspace(client);
  try {
    await active.ensureInitialWorkspace();
    await active.transition.load();
    const frozen = {
      ...optimizerRun(transitionIdentity.run_id),
      as_of: '2025-12-30T17:00:00Z',
      prices_updated_at: '2025-12-30T17:05:00Z',
      warnings: [],
      frozen_display_context: {
        available: true,
        source: 'frozen_input_bundle',
        policy_revision_id: 'policy-1',
        revision_number: null,
        created_at: null,
        activated_at: null,
        sleeves: [],
        settings: {},
        allowed_securities: [],
        unavailable_reason: null,
        provisional_transition: estimatePreview.before,
        transition_revision: 4,
      },
    } satisfies OptimizerRecommendationsResponse;
    active.currentRun = frozen;
    active.currentRunView = 'current';
    expect(active.transition.canConfirm(transitionIdentity)).toBe(false);
    await active.transition.preview(transitionIdentity);
    expect(active.transition.canConfirm(transitionIdentity)).toBe(true);
    expect(preview.mock.calls).toEqual([[transitionIdentity]]);
    expect(count).not.toHaveBeenCalled();
    const app = createSSRApp(TransitionEstimateReview, { identity: transitionIdentity }).use(
      activePinia,
    );
    const html = await renderToString(app);
    for (const copy of [
      'Frozen portfolio snapshot: Dec 30, 2025, 12:00 PM ET',
      'Frozen prices updated: Dec 30, 2025, 12:05 PM ET',
      'Local synced snapshot: Dec 31, 2025, 7:00 PM ET',
      'Local prices updated: Unavailable',
      'Sync omitted holdings with missing lot detail: TESTOMIT',
      'Saved actual YTD ST / LT (separate from provisional estimates):',
      'Proposed trade date: 2026-01-02',
      'Counted to date',
      'Proposed basket',
      'Combined if counted',
      '≈ $0.67',
      '≈ −$0.58',
      'Unavailable',
      'Uncapped',
      '$0.00 incremental tax',
      'does not fit current limits',
      'Skipped losses',
      'Continue to confirmation',
    ]) {
      expect(html).toContain(copy);
    }
    expect(html).not.toContain('Confirm counting the whole estimate');
    await active.transition.count(transitionIdentity);
    expect(count.mock.calls).toEqual([
      [
        {
          ...transitionIdentity,
          reviewed_policy_save_token: 'policy-1',
        },
      ],
    ]);
    expect(active.transition.state.value?.provisional?.remaining_gain_budget_usd).toBe('2/3');
    expect(createRun).not.toHaveBeenCalled();
    expect(sync).not.toHaveBeenCalled();
    expect(active.policy?.policy?.settings.ytd_realized_st_usd).toBe(
      defaults.settings.ytd_realized_st_usd,
    );
    expect(active.currentRun).toBe(frozen);
    expect(
      (
        await renderToString(
          createSSRApp(TransitionEstimateReview, { identity: transitionIdentity }).use(activePinia),
        )
      ).toString(),
    ).toContain('Whole estimate counted');

    await active.observeOptimizer();
    const first = await renderPlanEntry(RecommendationsPage, activePinia);
    expect(first.html).toContain('Plan Next Batch');
    expect(first.html).toContain('Sync is recommended, not required.');
    await first.start!();
    await active.observeOptimizer();
    (await renderPlanEntry(IndexPage, activePinia)).chooseFull!();
    await (
      await renderPlanEntry(IndexPage, activePinia)
    ).start!();
    expect(createRun.mock.calls.map(([input]) => input.mode)).toEqual([
      'orders_20',
      'full_portfolio',
    ]);
    expect(sync).not.toHaveBeenCalled();
    expect(fetch).not.toHaveBeenCalled();
  } finally {
    active.$dispose();
  }
});

async function renderTransitionActions(
  page: Component,
  pinia: ReturnType<typeof createPinia>,
  props = {},
) {
  const handlers: Record<string, () => unknown> = {};
  const app = createSSRApp(page, props).use(pinia);
  app.mixin({
    created() {
      const name = this.$attrs.name;
      const handler = this.$attrs.onClick;
      if (typeof name === 'string' && typeof handler === 'function')
        handlers[name] = () => handler();
    },
  });
  const html = (await renderToString(app)).replaceAll(/<!--[^>]*-->/g, '');
  const disabled = (name: string) =>
    html.match(new RegExp(`<button[^>]*name="${name}"[^>]*>`))?.[0]?.match(/\sdisabled(?=[\s=>])/);
  return { html, handlers, disabled };
}

it('keeps receipts historical while headroom follows same-revision ceilings, finish and a new start', async () => {
  let policy: PolicyDocument = defaults;
  let policy_revision_id = 'policy-1';
  const { client, updateTransition } = transitionWorkspace({
    getPolicy: () => Promise.resolve({ policy, defaults, policy_revision_id }),
  });
  const read = vi.spyOn(client, 'getTransition');
  const { store, pinia } = workspace(client);
  const render = () =>
    renderTransitionActions(TransitionEstimateReview, pinia, { identity: transitionIdentity });
  try {
    await store.ensureInitialWorkspace();
    await store.transition.load();
    await store.syncPortfolio();
    await store.transition.preview(transitionIdentity);
    await store.transition.count(transitionIdentity);
    await store.observeOptimizer();
    expect((await render()).html).toContain('use Plan Next Batch');

    const capped = {
      ...estimatePreview.projected_after,
      effective_gain_cap_usd: '0',
      remaining_gain_budget_usd: '0',
    };
    policy = { ...policy, settings: { ...policy.settings, gain_budget_usd: '0' } };
    policy_revision_id = 'policy-2';
    const counted = { ...activeTransition, revision: 5, provisional: capped };
    updateTransition(counted);
    await store.refreshWorkspace();
    const changed = (await render()).html;
    expect(changed).toContain('This acknowledgment is historical');
    expect(changed).toContain('Effective shared ceilings: $0.00 gross gains');
    expect(changed).not.toContain('$0.67');
    expect(changed).toContain('use Plan Next Batch');

    read.mockRejectedValueOnce(new Error('Status unavailable'));
    await store.transition.load();
    const unavailable = (await render()).html;
    expect(unavailable).toContain('Current headroom for this transition is unavailable');
    expect(unavailable).not.toContain('Effective shared ceilings');
    expect(unavailable).not.toContain('use Plan Next Batch');

    updateTransition({ ...counted, revision: 6, status: 'finished', tax_facts_locked: false });
    await store.transition.load();
    const finished = (await render()).html;
    expect(finished).toContain('This transition has ended');
    expect(finished).not.toContain('use Plan Next Batch');

    updateTransition({
      ...activeTransition,
      revision: 7,
      provisional: {
        ...estimatePreview.before,
        budget: { ...estimatePreview.before.budget, transition_id: 'second-transition' },
      },
    });
    await store.transition.load();
    const reopened = (await render()).html;
    expect(reopened).toContain('Whole estimate counted at transition revision 5');
    expect(reopened).toContain('A different transition is now open');
    expect(reopened).not.toContain('Effective shared ceilings');
    expect(reopened).not.toContain('use Plan Next Batch');
    expect((await renderPlanEntry(IndexPage, pinia)).html).toContain('Replan Locally');
  } finally {
    store.$dispose();
  }
});

it('distinguishes an exact sub-cent gross overage from exhaustion after restart', async () => {
  const { client, updateTransition } = transitionWorkspace();
  const budget = {
    ...estimatePreview.before,
    effective_gain_cap_usd: '1.00',
    remaining_gain_budget_usd: '0',
  };
  const stored = (gross_gain_usd: string) => ({
    ...activeTransition,
    provisional: {
      ...budget,
      budget: { ...budget.budget, counted: { ...budget.budget.counted, gross_gain_usd } },
    },
  });
  updateTransition(stored('10001/10000'));
  const { store, pinia } = workspace(client);
  try {
    await store.loadTransition();
    const first = await renderTransitionActions(PolicyPage, pinia);
    expect(first.html).toContain('≈ $1.00');
    expect(first.html).toContain('Gross gain ceiling exceeded by &lt;$0.01');
    expect(first.html).not.toContain('1/10000 USD');
    expect(first.html).not.toContain('Gross gain ceiling exhausted');
    updateTransition(stored('1'));
    await store.transition.load();
    const second = await renderTransitionActions(PolicyPage, pinia);
    expect(second.html).toContain('Gross gain ceiling exhausted');
    expect(second.html).not.toContain('Gross gain ceiling exceeded');
  } finally {
    store.$dispose();
  }
});

it('recovers local evidence after an uncertain count and a failed input reload without reposting', async () => {
  let failRead = false;
  const preview = vi
    .fn<ApiClient['previewTransitionEstimate']>()
    .mockResolvedValue(estimatePreview);
  const count = vi.fn<ApiClient['confirmTransitionEstimate']>(() => {
    failRead = true;
    return Promise.reject(new ApiError('network_error', 'Connection lost'));
  });
  const { client } = transitionWorkspace({
    previewTransitionEstimate: preview,
    confirmTransitionEstimate: count,
    getPolicy: () =>
      failRead
        ? Promise.reject(new Error('Policy read failed'))
        : Promise.resolve({ policy: defaults, defaults, policy_revision_id: 'policy-1' }),
  });
  const sync = vi.spyOn(client, 'syncPortfolio');
  const prices = vi.fn<ApiClient['refreshPrices']>();
  const { store, pinia } = workspace({ ...client, refreshPrices: prices });
  const render = () =>
    renderTransitionActions(TransitionEstimateReview, pinia, { identity: transitionIdentity });
  try {
    await store.loadTransition();
    await store.syncPortfolio();
    await store.transition.preview(transitionIdentity);
    await store.transition.count(transitionIdentity);
    expect(store.transition.state.ready).toBe(true);
    const blocked = await render();
    expect(blocked.html).toContain('Saved policy or portfolio evidence is unverified');
    expect(blocked.disabled('review-transition-estimate')).toBeTruthy();
    expect(blocked.disabled('refresh-transition-evidence')).toBeFalsy();
    failRead = false;
    await blocked.handlers['refresh-transition-evidence']!();
    expect(store.transition.canConfirm(transitionIdentity)).toBe(false);
    expect(preview).toHaveBeenCalledTimes(1);
    const recovered = await render();
    expect(recovered.disabled('review-transition-estimate')).toBeFalsy();
    await recovered.handlers['review-transition-estimate']!();
    expect(store.transition.canConfirm(transitionIdentity)).toBe(true);
    expect(preview.mock.calls).toEqual([[transitionIdentity], [transitionIdentity]]);
    expect(count).toHaveBeenCalledTimes(1);
    expect(sync).toHaveBeenCalledTimes(1);
    expect(prices).not.toHaveBeenCalled();
  } finally {
    store.$dispose();
  }
});

it.each([
  { basket_revision: estimatePreview.basket_revision + 1 },
  { policy_save_token: 'expired-token' },
])('refuses a mismatched preview without submitting a count: %j', async (mismatch) => {
  const count = vi.fn<ApiClient['confirmTransitionEstimate']>();
  const { client } = transitionWorkspace({
    previewTransitionEstimate: () => Promise.resolve({ ...estimatePreview, ...mismatch }),
    confirmTransitionEstimate: count,
  });
  const { store } = workspace(client);
  try {
    await store.loadTransition();
    await store.transition.preview(transitionIdentity);
    expect(store.transition.state.previewError?.code).toBe('stale_transition_preview');
    expect(store.transition.canConfirm(transitionIdentity)).toBe(false);
    await store.transition.count(transitionIdentity);
    expect(count).not.toHaveBeenCalled();
    expect(store.transition.state.receipt).toBeNull();
  } finally {
    store.$dispose();
  }
});

it('re-reads status rather than presenting a receipt for a mismatched confirmation response', async () => {
  const count = vi.fn<ApiClient['confirmTransitionEstimate']>().mockResolvedValue({
    transition_revision: transitionIdentity.expected_transition_revision + 2,
    provisional: estimatePreview.projected_after,
    counted_basket_fits_current_limits: true,
  });
  const read = vi.fn<ApiClient['getTransition']>().mockResolvedValue(activeTransition);
  const { client } = transitionWorkspace({ getTransition: read, confirmTransitionEstimate: count });
  const { store, pinia } = workspace(client);
  try {
    await store.loadTransition();
    await store.transition.preview(transitionIdentity);
    const readsBefore = read.mock.calls.length;
    await store.transition.count(transitionIdentity);
    expect(read.mock.calls.length).toBeGreaterThan(readsBefore);
    expect(store.transition.state.receipt).toBeNull();
    expect(store.transition.state.failedCount?.error.code).toBe('transition_confirmation_mismatch');
    const html = await renderToString(
      createSSRApp(TransitionEstimateReview, { identity: transitionIdentity }).use(pinia),
    );
    expect(html).toContain('Confirmation not established');
    expect(html).not.toContain('Whole estimate counted');
    await store.transition.count(transitionIdentity);
    expect(count).toHaveBeenCalledTimes(1);
  } finally {
    store.$dispose();
  }
});

it('withholds stale evidence across reset and refreshes state after an uncertain confirmation without retrying it', async () => {
  const late = Promise.withResolvers<typeof estimatePreview>();
  const preview = vi
    .fn<ApiClient['previewTransitionEstimate']>()
    .mockReturnValueOnce(late.promise)
    .mockResolvedValue(estimatePreview);
  const count = vi.fn<ApiClient['confirmTransitionEstimate']>();
  const { client, updateTransition } = transitionWorkspace({
    previewTransitionEstimate: preview,
    confirmTransitionEstimate: count,
    deleteActivity: () => Promise.resolve(),
  });
  count.mockImplementation(() => {
    updateTransition({
      ...activeTransition,
      revision: 5,
      provisional: estimatePreview.projected_after,
    });
    return Promise.reject(new ApiError('network_error', 'Connection lost'));
  });
  const { store, pinia } = workspace(client);
  try {
    await store.ensureInitialWorkspace();
    await store.transition.load();
    const pending = store.transition.preview(transitionIdentity);
    await store.syncPortfolio();
    await store.transition.preview(transitionIdentity);
    late.resolve(estimatePreview);
    await pending;
    expect(store.transition.canConfirm(transitionIdentity)).toBe(true);
    await store.transition.count(transitionIdentity);
    expect(store.transition.state.receipt).toBeNull();
    expect(store.transition.state.failedCount?.error).toMatchObject({ code: 'network_error' });
    expect(store.transition.state.value?.revision).toBe(5);
    const failureView = await renderToString(
      createSSRApp(TransitionEstimateReview, { identity: transitionIdentity }).use(pinia),
    );
    expect(failureView).toContain(
      'This response does not establish whether this basket was counted',
    );
    expect(failureView).not.toContain('Whole estimate counted');
    await store.transition.count(transitionIdentity);
    expect(count).toHaveBeenCalledTimes(1);
    await store.deleteActivity();
    expect(store.transition.state.failedCount).toBeNull();
    expect(store.transition.state.value?.revision).toBe(5);

    const restarted = workspace(client).store;
    await restarted.ensureInitialWorkspace();
    await restarted.transition.load();
    expect(restarted.transition.state.value?.provisional?.remaining_gain_budget_usd).toBe('2/3');
    expect(restarted.transition.state.receipt).toBeNull();
    expect(restarted.transition.canConfirm(transitionIdentity)).toBe(false);
    restarted.$dispose();
  } finally {
    store.$dispose();
  }
});

it.each([
  { ytd: '-15.000', changed: false },
  { ytd: '-15.01', changed: true },
])(
  'handles signed YTD draft $ytd staged before a failed status read and lock',
  async ({ ytd, changed }) => {
    let policy: PolicyDocument = {
      settings: { ...defaults.settings, ytd_realized_st_usd: '-15' },
      sleeves: [
        {
          sleeve_key: 'equities',
          display_name: 'Equities',
          sort_order: 1,
          target_pct: '100',
          drift_band_pp: '1',
          is_direct_index_container: true,
          is_cash_sleeve: false,
          etfs: ['TEST'],
        },
      ],
    };
    const save = vi.fn<ApiClient['savePolicy']>((payload) => {
      policy = {
        ...policy,
        settings: { ...policy.settings, gain_budget_usd: payload.settings.gain_budget_usd ?? null },
      };
      return Promise.resolve({ policy, policy_revision_id: 'policy-1' });
    });
    const { client, updateTransition } = transitionWorkspace({
      getPolicy: () => Promise.resolve({ policy, defaults, policy_revision_id: 'policy-1' }),
      savePolicy: save,
    });
    const read = vi.spyOn(client, 'getTransition');
    updateTransition({
      ...activeTransition,
      revision: 0,
      status: 'not_started',
      tax_facts_locked: false,
      provisional: null,
    });
    const { store, pinia } = workspace(client);
    const render = () => renderTransitionActions(PolicyPage, pinia);
    try {
      await store.loadTransition();
      await render();
      const draft = store.policyEditor.state.form.settings;
      draft.ytd_realized_st_usd = ytd;
      draft.gain_budget_usd = '300';
      store.policyEditor.markDirty();
      expect((await render()).disabled('save-policy')).toBeFalsy();

      read.mockRejectedValueOnce(new Error('Unable to verify transition status'));
      await store.transition.load();
      const unavailable = await render();
      if (changed) {
        expect(unavailable.disabled('save-policy')).toBeTruthy();
        expect(unavailable.html).toContain('Your edits are preserved');
        await unavailable.handlers['save-policy']!();
        expect(save).not.toHaveBeenCalled();
        expect(draft.ytd_realized_st_usd).toBe(ytd);
        expect(draft.gain_budget_usd).toBe('300');
      }

      const provisional = estimatePreview.before;
      updateTransition({
        ...activeTransition,
        provisional: {
          ...provisional,
          budget: {
            ...provisional.budget,
            opening: {
              ...provisional.budget.opening,
              tax: { ...provisional.budget.opening.tax, ytd_realized_st_usd: '-15' },
            },
          },
        },
      });
      await store.transition.load();
      const locked = await render();
      if (changed) {
        expect(locked.disabled('save-policy')).toBeTruthy();
        expect(locked.html).toContain('Finish the transition before saving tax changes');
        await locked.handlers['save-policy']!();
        expect(save).not.toHaveBeenCalled();
        expect(store.policyEditor.state.form.settings.ytd_realized_st_usd).toBe(ytd);
        expect(store.policyEditor.state.form.settings.gain_budget_usd).toBe('300');
        expect(store.policyEditor.state.dirty).toBe(true);
      } else {
        expect(locked.disabled('save-policy')).toBeFalsy();
        expect(locked.html).not.toContain('Finish the transition before saving tax changes');
        await locked.handlers['save-policy']!();
        expect(save).toHaveBeenCalledExactlyOnceWith(
          expect.objectContaining({
            settings: expect.objectContaining({ ytd_realized_st_usd: ytd, gain_budget_usd: '300' }),
          }),
        );
        expect(store.policyEditor.state.dirty).toBe(false);
      }
    } finally {
      store.$dispose();
    }
  },
);

it('requires a reviewed policy start and keeps saved tax facts locked while paused and at rollover', async () => {
  const start = vi.fn<ApiClient['startTransition']>();
  const change = vi.fn<ApiClient['changeTransition']>();
  let generation = 1;
  const { client, updateTransition } = transitionWorkspace({
    startTransition: start,
    changeTransition: change,
    getPortfolio: () => Promise.resolve({ ...portfolio, sync: { ...portfolio.sync, generation } }),
    getLots: () => Promise.resolve(lotPage(0, 2)),
  });
  const notStarted = {
    ...activeTransition,
    revision: 0,
    status: 'not_started',
    tax_facts_locked: false,
    provisional: null,
  } as const;
  updateTransition(notStarted);
  start.mockImplementation(() => {
    updateTransition(activeTransition);
    return Promise.resolve(activeTransition);
  });
  const paused = {
    ...activeTransition,
    revision: 5,
    status: 'paused',
    planning_block_reason: 'paused',
  } as const;
  const finished = {
    ...paused,
    revision: 6,
    status: 'finished',
    tax_facts_locked: false,
    planning_block_reason: null,
  } as const;
  change.mockImplementation((action) => {
    const next = action === 'pause' ? paused : finished;
    updateTransition(next);
    return Promise.resolve(next);
  });
  const { store, pinia } = workspace(client);
  const renderPolicy = () =>
    renderToString(createSSRApp(PolicyPage).use(pinia)).then((html) =>
      html.replaceAll(/<!--[^>]*-->/g, ''),
    );
  try {
    await store.ensureInitialWorkspace();
    await store.transition.load();
    expect(await renderPolicy()).toMatch(/disabled[^>]*>Start managed transition/);
    const review = {
      expected_revision: 0,
      reviewed_tax_year: easternTaxYear(),
      reviewed_policy_save_token: 'policy-1',
    };
    await store.transition.start({ ...review, reviewed_policy_save_token: 'stale-token' });
    expect(start).not.toHaveBeenCalled();
    await store.loadLots();
    const mismatched = await renderTransitionActions(PolicyPage, pinia);
    expect(mismatched.html).toContain(
      'The local portfolio does not match the latest observed sync generation',
    );
    const reviewCheckbox = (html: string) => {
      const label = html.match(/<label[^>]*for="([^"]+)"[^>]*>\s*I reviewed saved actual YTD/);
      return html
        .match(/<button[^>]*role="checkbox"[^>]*>/g)
        ?.find((tag) => tag.includes(`id="${label?.[1]}"`));
    };
    expect(reviewCheckbox(mismatched.html)).toMatch(/\sdisabled(?=[\s=>])/);
    expect(mismatched.disabled('refresh-transition-evidence')).toBeFalsy();
    await store.transition.start(review);
    expect(start).not.toHaveBeenCalled();
    generation = 2;
    await mismatched.handlers['refresh-transition-evidence']!();
    const recovered = await renderTransitionActions(PolicyPage, pinia);
    expect(reviewCheckbox(recovered.html)).toBeDefined();
    expect(reviewCheckbox(recovered.html)).not.toMatch(/\sdisabled(?=[\s=>])/);
    await store.transition.start(review);
    expect(start).toHaveBeenCalledWith(review);
    await store.transition.change('pause', 4);
    expect(store.transitionPlanningAvailable).toBe(false);
    const html = await renderPolicy();
    const input = (suffix: string) =>
      html.match(new RegExp(`<input[^>]*id="[^"]*-${suffix}"[^>]*>`))?.[0];
    expect(input('ytd-realized-st')).toMatch(/\sdisabled(?=[\s=>])/);
    expect(input('short-term-tax-rate')).toMatch(/\sdisabled(?=[\s=>])/);
    expect(input('lt-loss-carryforward')).toMatch(/\sdisabled(?=[\s=>])/);
    expect(input('target-retained-net-loss')).toMatch(/\sdisabled(?=[\s=>])/);
    expect(input('gain-budget')).toBeDefined();
    expect(input('gain-budget')).not.toMatch(/\sdisabled(?=[\s=>])/);

    updateTransition({ ...paused, planning_block_reason: 'tax_year_changed' });
    await store.transition.load();
    const rollover = await renderPolicy();
    expect(rollover).toContain('The Eastern tax year changed');
    expect(rollover).toMatch(/disabled[^>]*>Resume transition/);
    const blockedReview = await renderToString(
      createSSRApp(TransitionEstimateReview, { identity: transitionIdentity }).use(pinia),
    );
    expect(blockedReview).toContain('The tax year changed. Finish the transition');
    expect(blockedReview).not.toContain('Continue to confirmation');
    await store.transition.change('resume', 5);
    expect(change).toHaveBeenCalledTimes(1);
    await store.transition.change('finish', 5);
    expect(await renderPolicy()).toContain('Review and update actual YTD before a new start');
    expect(store.transition.state.value?.tax_facts_locked).toBe(false);
  } finally {
    store.$dispose();
  }
});

it('keeps both entry points disabled when the API reports starts unavailable', async () => {
  const createRun = vi.fn<ApiClient['createRun']>();
  const { store, pinia } = workspace({
    createRun,
    getActiveOptimizerOperation: () =>
      Promise.resolve({ starts_available: false, operation: null }),
    getHealth: () => Promise.resolve(health),
    getPortfolio: () => Promise.resolve(portfolio),
    getPolicy: () =>
      Promise.resolve({ policy: defaults, defaults, policy_revision_id: 'policy-1' }),
  });
  try {
    await store.ensureInitialWorkspace();
    await store.observeOptimizer();
    for (const page of [IndexPage, RecommendationsPage]) {
      const entry = await renderPlanEntry(page, pinia);
      expect(entry.html.match(/<button[^>]*name="start-optimizer"[^>]*>/)?.[0]).toMatch(
        /\bdisabled\b/,
      );
      expect(entry.html).toContain('Optimizer starts and plan adjustments are unavailable');
      await entry.start!();
    }
    await expect(store.runOptimizer({ mode: 'full_portfolio' })).rejects.toMatchObject({
      code: 'optimizer_starts_unavailable',
    });
    expect(createRun).not.toHaveBeenCalled();
  } finally {
    store.$dispose();
  }
});
it('makes a current run stale only after a successful exposure refresh', async () => {
  const { store } = workspace({
    ...optimizerClient(optimizerRun('original')),
    refreshExposureCache: vi
      .fn<ApiClient['refreshExposureCache']>()
      .mockRejectedValueOnce(new Error('Refresh failed'))
      .mockResolvedValueOnce([]),
  });
  await confirmFresh(store);
  await expect(store.refreshExposureCache()).rejects.toThrow('Refresh failed');
  expect(store.currentRunView).toBe('current');
  await store.refreshExposureCache();
  expect(store.currentRunView).toBe('stale');
});

it('refreshes prices without syncing and makes an old run stale in the same generation', async () => {
  const prices_updated_at = '2026-01-02T00:00:00Z';
  const refreshed = { ...portfolio, prices_updated_at, portfolio_total_usd: '120' };
  const getPortfolio = vi.fn<ApiClient['getPortfolio']>();
  getPortfolio.mockResolvedValueOnce(portfolio).mockResolvedValueOnce(refreshed);
  const syncPortfolio = vi.fn<ApiClient['syncPortfolio']>();
  const { store } = workspace({
    getHealth: () => Promise.resolve(health),
    getPortfolio,
    getPolicy: () =>
      Promise.resolve({ policy: defaults, defaults, policy_revision_id: 'policy-1' }),
    refreshPrices: () => Promise.resolve({ prices_updated_at }),
    getLots: () => Promise.resolve(lotPage(1, 1)),
    syncPortfolio,
    ...optimizerClient(optimizerRun('original'), { ...optimizerRun('new'), prices_updated_at }),
  });
  await store.ensureInitialWorkspace();
  await confirmFresh(store);
  expect(store.currentRunView).toBe('current');

  await store.loadLots();
  expect(store.resourceFreshness.lots.status).toBe('fresh');
  await store.refreshPrices();
  expect(syncPortfolio).not.toHaveBeenCalled();
  expect(store.portfolio).toEqual(refreshed);
  expect(store.resourceFreshness.lots.status).toBe('stale');
  expect(store.currentRunView).toBe('stale');

  await confirmFresh(store);
  expect(store.currentRun?.run_id).toBe('new');
  expect(store.currentRunView).toBe('current');
});
it('only publishes the latest lots request and keeps the last matching confirmation on error', async () => {
  const older = Promise.withResolvers<LotPageResponse>();
  const newer = Promise.withResolvers<LotPageResponse>();
  const error = new ApiError('lots_unavailable', 'Could not load lots', {}, 'fixture', 503);
  const getLots = vi
    .fn<ApiClient['getLots']>()
    .mockReturnValueOnce(older.promise)
    .mockReturnValueOnce(newer.promise)
    .mockRejectedValue(error);
  const { store } = workspace({ getLots });
  vi.useFakeTimers();
  const first = store.loadLots({ offset: 0, limit: 1 });
  const filters: LotQuery = { limit: 1, offset: 1 };
  const second = store.loadLots(filters);
  filters.offset = 2;
  expect(getLots).toHaveBeenLastCalledWith({ limit: 1, offset: 1 });
  expect(store.lotFilters.offset).toBe(1);
  expect(store.resourceFreshness.lots.status).toBe('not-loaded');

  const confirmedAt = '2026-01-01T00:00:00.000Z';
  vi.setSystemTime(new Date(confirmedAt));
  const accepted = lotPage(5, 1);
  newer.resolve(accepted);
  await second;
  expect(store.actionState.loadLots.pending).toBe(true);
  vi.setSystemTime(new Date('2026-01-02'));
  older.resolve(lotPage(99, 2));
  await first;
  expect(store.lots).toBe(accepted);
  expect(store.observedSourceGeneration).toBe(1);
  expect(store.actionState.loadLots.pending).toBe(false);
  expect(store.resourceFreshness.lots).toEqual({ status: 'fresh', confirmedAt });

  // Same applied filter, with keys supplied in a different order.
  await expect(store.loadLots({ offset: 1, limit: 1 })).rejects.toBe(error);
  expect(store.actionState.loadLots.error).toBe(error);
  expect(store.lots).toBe(accepted);
  expect(store.resourceFreshness.lots).toEqual({ status: 'stale', confirmedAt });

  await expect(store.loadLots({ offset: 0, limit: 1 })).rejects.toBe(error);
  expect(store.lots).toBeNull();
  expect(store.resourceFreshness.lots).toEqual({ status: 'error', confirmedAt: null });
});

it('keeps an acknowledged policy when the following workspace refresh fails', async () => {
  const previous = { policy: defaults, defaults, policy_revision_id: 'policy-1' };
  const changed = {
    ...defaults,
    settings: { ...defaults.settings, target_retained_net_loss_usd: '61' },
  };
  const failure = new ApiError('policy_unavailable', 'Policy read failed', {}, 'fixture', 503);
  const getPolicy = vi
    .fn<ApiClient['getPolicy']>()
    .mockResolvedValueOnce(previous)
    .mockRejectedValueOnce(failure);
  const getPortfolio = vi.fn<ApiClient['getPortfolio']>().mockResolvedValue(portfolio);
  const savePolicy = vi.fn<ApiClient['savePolicy']>().mockResolvedValue({
    policy: changed,
    policy_revision_id: 'policy-2',
  });
  const { store } = workspace({
    getHealth: () => Promise.resolve(health),
    getPortfolio,
    getPolicy,
    savePolicy,
    getLots: () => Promise.resolve(lotPage(0, 1)),
    getWashSales: () =>
      Promise.resolve({
        source: 'fake',
        history: [],
        acquisitions: [],
        current_restrictions: [],
        proposed_restrictions: [],
        warnings: [],
      }),
    getActivity: () => Promise.resolve({ items: [], total: 0, offset: 0, limit: 1 }),
  });
  vi.useFakeTimers();
  vi.setSystemTime(new Date('2026-01-01T00:00:00.000Z'));
  await store.ensureInitialWorkspace();
  expect(store.resourceFreshness.policy.status).toBe('fresh');
  expect(store.resourceFreshness.portfolio.status).toBe('fresh');

  const payload: PolicyUpdateInput = { settings: defaults.settings, sleeves: [] };
  vi.setSystemTime(new Date('2026-01-02T00:00:00.000Z'));
  await store.savePolicy(payload);

  expect(savePolicy).toHaveBeenCalledWith(payload);
  expect(getPolicy).toHaveBeenCalledTimes(2);
  expect(getPortfolio).toHaveBeenCalledTimes(2);
  expect(store.policy?.policy?.settings.target_retained_net_loss_usd).toBe('61');
  expect(store.resourceFreshness.policy.status).toBe('stale');
  expect(store.resourceFreshness.portfolio.status).toBe('fresh');
  expect(store.actionState.loadPortfolio.error).toBe(failure);
});

it('does not let a late post-save policy read reconfirm freshness after a newer sync read fails', async () => {
  type PolicyData = Awaited<ReturnType<ApiClient['getPolicy']>>;
  const previous: PolicyData = { policy: defaults, defaults, policy_revision_id: 'policy-1' };
  const changed = {
    ...defaults,
    settings: { ...defaults.settings, target_retained_net_loss_usd: '61' },
  };
  const failure = new ApiError('policy_unavailable', 'Policy read failed', {}, 'fixture', 503);
  const latePolicyRead = Promise.withResolvers<PolicyData>();
  const saveReadStarted = Promise.withResolvers<void>();
  const newerReadStarted = Promise.withResolvers<void>();
  const getPolicy = vi
    .fn<ApiClient['getPolicy']>()
    .mockResolvedValueOnce(previous)
    .mockImplementationOnce(() => {
      saveReadStarted.resolve();
      return latePolicyRead.promise;
    })
    .mockImplementationOnce(() => {
      newerReadStarted.resolve();
      return Promise.reject(failure);
    });
  const getPortfolio = vi.fn<ApiClient['getPortfolio']>().mockResolvedValue(portfolio);
  const savePolicy = vi.fn<ApiClient['savePolicy']>().mockResolvedValue({
    policy: changed,
    policy_revision_id: 'policy-2',
  });
  const { client } = transitionWorkspace();
  const { store } = workspace({
    ...client,
    getHealth: () => Promise.resolve(health),
    getPortfolio,
    getPolicy,
    savePolicy,
    getLots: () => Promise.resolve(lotPage(0, 1)),
    getWashSales: () =>
      Promise.resolve({
        source: 'fake',
        history: [],
        acquisitions: [],
        current_restrictions: [],
        proposed_restrictions: [],
        warnings: [],
      }),
    getActivity: () => Promise.resolve({ items: [], total: 0, offset: 0, limit: 1 }),
  });
  await store.ensureInitialWorkspace();

  const payload: PolicyUpdateInput = { settings: defaults.settings, sleeves: [] };
  const saving = store.savePolicy(payload);
  await saveReadStarted.promise;
  const syncing = store.syncPortfolio();
  await newerReadStarted.promise;
  expect(store.actionState.savePolicy.pending).toBe(true);
  expect(store.actionState.syncPortfolio.pending).toBe(true);
  await syncing;
  expect(store.policy?.policy?.settings.target_retained_net_loss_usd).toBe('61');
  expect(store.resourceFreshness.policy.status).toBe('stale');
  expect(store.resourceFreshness.portfolio.status).toBe('fresh');

  latePolicyRead.resolve(previous);
  await saving;
  expect(getPolicy).toHaveBeenCalledTimes(3);
  expect(getPortfolio).toHaveBeenCalledTimes(3);
  expect(store.policy?.policy?.settings.target_retained_net_loss_usd).toBe('61');
  expect(store.resourceFreshness.policy.status).toBe('stale');
  expect(store.resourceFreshness.portfolio.status).toBe('fresh');
  expect(store.actionState.loadPortfolio.error).toBe(failure);
});

it('refreshes holdings and keeps the cached policy stale if the policy read fails', async () => {
  const saved = { policy: defaults, defaults, policy_revision_id: 'policy-1' };
  const failure = new ApiError('policy_unavailable', 'Policy read failed', {}, 'fixture', 503);
  const getPolicy = vi
    .fn<ApiClient['getPolicy']>()
    .mockResolvedValueOnce(saved)
    .mockRejectedValueOnce(failure);
  const getPortfolio = vi.fn<ApiClient['getPortfolio']>().mockResolvedValue(portfolio);
  const { store } = workspace({
    getHealth: () => Promise.resolve(health),
    getPortfolio,
    getPolicy,
    getLots: () => Promise.resolve(lotPage(0, 1)),
    getActivity: () => Promise.resolve({ items: [], total: 0, offset: 0, limit: 1 }),
    getWashSales: () =>
      Promise.resolve({
        source: 'fake',
        history: [],
        acquisitions: [],
        current_restrictions: [],
        proposed_restrictions: [],
        warnings: [],
      }),
  });
  vi.useFakeTimers();
  const initiallyConfirmedAt = '2026-01-01T00:00:00.000Z';
  vi.setSystemTime(new Date(initiallyConfirmedAt));
  await store.ensureInitialWorkspace();
  expect(store.resourceFreshness.policy).toEqual({
    status: 'fresh',
    confirmedAt: initiallyConfirmedAt,
  });
  expect(store.resourceFreshness.portfolio).toEqual({
    status: 'fresh',
    confirmedAt: initiallyConfirmedAt,
  });

  const refreshTime = '2026-01-02T00:00:00.000Z';
  vi.setSystemTime(new Date(refreshTime));
  await store.refreshWorkspace();
  expect(getPolicy).toHaveBeenCalledTimes(2);
  expect(getPortfolio).toHaveBeenCalledTimes(2);
  expect(store.policy).toEqual(saved);
  expect(store.portfolio).toEqual(portfolio);
  expect(store.resourceFreshness.policy).toEqual({
    status: 'stale',
    confirmedAt: initiallyConfirmedAt,
  });
  expect(store.resourceFreshness.portfolio).toEqual({ status: 'fresh', confirmedAt: refreshTime });
  expect(store.actionState.loadPortfolio.error).toBe(failure);
});

it('publishes the Overview count only for matching, still-demanded generation without applying filters or observing lots', async () => {
  const abandoned = Promise.withResolvers<LotPageResponse>();
  const getLots = vi
    .fn<ApiClient['getLots']>()
    .mockReturnValueOnce(abandoned.promise)
    .mockResolvedValueOnce(lotPage(4, 2))
    .mockResolvedValueOnce(lotPage(3, 1));
  const { store } = workspace({
    getHealth: () => Promise.resolve(health),
    getPortfolio: () => Promise.resolve(portfolio),
    getPolicy: () =>
      Promise.resolve({ policy: defaults, defaults, policy_revision_id: 'policy-1' }),
    getLots,
  });
  const demand = new AbortController();
  await store.loadOverviewLotCount(1, demand.signal);
  expect(getLots).not.toHaveBeenCalled();
  await store.ensureInitialWorkspace();
  expect(getLots).not.toHaveBeenCalled();
  const first = store.loadOverviewLotCount(1, demand.signal);
  demand.abort();
  abandoned.resolve(lotPage(5, 1));
  await first;
  expect(store.overviewLotCount).toBeNull();
  const current = new AbortController();
  await store.loadOverviewLotCount(1, current.signal);
  expect(store.overviewLotCount).toBeNull();
  await store.loadOverviewLotCount(1, current.signal);
  expect(store.overviewLotCount).toBe(3);
  expect(getLots.mock.calls).toEqual(Array(3).fill([{ limit: 1, offset: 0 }]));
  expect(store.lotFilters).toEqual({});
  expect(store.lots).toBeNull();
  expect(store.observedSourceGeneration).toBe(1);
});

it('routes E*TRADE OAuth through store actions without syncing the portfolio', async () => {
  const unauthenticated: EtradeAuthStatusResponse = {
    status: 'unauthenticated',
    available: true,
    authenticated: false,
    account_id_key: null,
    phase: 3,
    message: 'Authorization required.',
  };
  const authenticated: EtradeAuthStatusResponse = {
    ...unauthenticated,
    status: 'authenticated',
    authenticated: true,
    message: 'Connected.',
  };
  const authorization: EtradeAuthStartResponse = {
    authorize_url: 'https://us.etrade.com/e/t/etws/authorize?oauth_token=temporary',
  };
  const getEtradeAuthStatus = vi
    .fn<ApiClient['getEtradeAuthStatus']>()
    .mockResolvedValue(unauthenticated);
  const startEtradeAuth = vi.fn<ApiClient['startEtradeAuth']>().mockResolvedValue(authorization);
  const verifyEtradeAuth = vi.fn<ApiClient['verifyEtradeAuth']>().mockResolvedValue(authenticated);
  const syncPortfolio = vi.fn<ApiClient['syncPortfolio']>();
  const { store } = workspace({
    getEtradeAuthStatus,
    startEtradeAuth,
    verifyEtradeAuth,
    syncPortfolio,
  });

  expect(store.etradeAuthStatus).toBeNull();
  await store.loadEtradeAuthStatus();
  expect(store.etradeAuthStatus).toEqual(unauthenticated);
  await expect(store.startEtradeAuth()).resolves.toEqual(authorization);
  await expect(store.verifyEtradeAuth('12345')).resolves.toEqual(authenticated);

  expect(getEtradeAuthStatus).toHaveBeenCalledOnce();
  expect(startEtradeAuth).toHaveBeenCalledOnce();
  expect(verifyEtradeAuth).toHaveBeenCalledWith('12345');
  expect(store.etradeAuthStatus).toEqual(authenticated);
  expect(syncPortfolio).not.toHaveBeenCalled();
});

it('keeps the last E*TRADE status and records verifier exchange failures', async () => {
  const unauthenticated: EtradeAuthStatusResponse = {
    status: 'unauthenticated',
    available: true,
    authenticated: false,
    account_id_key: null,
    phase: 3,
    message: 'Authorization required.',
  };
  const failure = new ApiError(
    'oauth_exchange_failed',
    'Verifier exchange failed',
    {},
    'fixture',
    502,
  );
  const verifyEtradeAuth = vi.fn<ApiClient['verifyEtradeAuth']>().mockRejectedValue(failure);
  const { store } = workspace({
    getEtradeAuthStatus: () => Promise.resolve(unauthenticated),
    verifyEtradeAuth,
  });
  await store.loadEtradeAuthStatus();

  await expect(store.verifyEtradeAuth('12345')).rejects.toBe(failure);
  expect(store.etradeAuthStatus).toEqual(unauthenticated);
  expect(store.actionState.verifyEtradeAuth.error).toBe(failure);
});

it('reconnects by the remembered UUID after a lost start response, without a repost', async () => {
  const run = optimizerRun('run-1');
  let acceptedId: string | undefined;
  const createRun = vi.fn<ApiClient['createRun']>(({ request_id }) => {
    acceptedId = request_id;
    return Promise.reject(new ApiError('network_error', 'Lost start response'));
  });
  const getRecommendations = vi.fn<ApiClient['getRecommendations']>().mockResolvedValue(run);
  const { store } = workspace({ createRun });
  await expect(store.runOptimizer()).rejects.toMatchObject({ code: 'network_error' });
  expect(store.optimizerOperationNotice).toContain('state unknown');
  expect(acceptedId).toBeTruthy();
  expect(store.currentRun).toBeNull();
  store.$dispose();

  const getOptimizerOperation = vi.fn<ApiClient['getOptimizerOperation']>((id) =>
    Promise.resolve(operation(id, 'completed', run)),
  );
  // A reopen should recover the remembered completion before observing a different job.
  const { store: reopened } = workspace({
    createRun,
    getActiveOptimizerOperation: () =>
      Promise.resolve({ starts_available: true, operation: operation('another-id', 'active') }),
    getOptimizerOperation,
    getRecommendations,
  });
  await reopened.observeOptimizer();
  expect(getOptimizerOperation).toHaveBeenCalledExactlyOnceWith(acceptedId);
  expect(getRecommendations).toHaveBeenCalledExactlyOnceWith(run.run_id, run.basket_revision);
  expect(reopened.currentRun).toEqual(run);
  expect(reopened.optimizerOperation?.operation_id).toBe('another-id');
  reopened.$dispose();
  expect(createRun).toHaveBeenCalledOnce();
});

it('keeps a confirmed selection while running, never queues another, and ignores a pre-cancel poll', async () => {
  vi.useFakeTimers();
  const { run, portfolio: snapshot, policy } = recommendationReviewFixture('orders-20');
  let selectionId: string | undefined;
  const reply = Promise.withResolvers<OptimizerOperationResponse>();
  const initial = optimizerClient(run);
  const recalculateSelection = vi.fn<ApiClient['recalculateSelection']>((_run, input) => {
    selectionId = input.request_id;
    return Promise.resolve(operation(input.request_id, 'active', undefined, 'selection'));
  });
  const getOptimizerOperation = vi.fn<ApiClient['getOptimizerOperation']>((id) =>
    id === selectionId ? reply.promise : initial.getOptimizerOperation!(id),
  );
  const cancelOptimizerOperation = vi.fn<ApiClient['cancelOptimizerOperation']>((id) =>
    Promise.resolve(operation(id, 'cancelled', undefined, 'selection')),
  );
  const { store, pinia } = workspace({
    ...initial,
    getHealth: () => Promise.resolve(health),
    getPortfolio: () => Promise.resolve(snapshot),
    getPolicy: () =>
      Promise.resolve({ policy, defaults: policy, policy_revision_id: run.policy_revision_id }),
    getActiveOptimizerOperation: () =>
      Promise.resolve({
        starts_available: true,
        operation: selectionId ? operation(selectionId, 'active', undefined, 'selection') : null,
      }),
    recalculateSelection,
    getOptimizerOperation,
    cancelOptimizerOperation,
  });
  await store.ensureInitialWorkspace();
  await confirmFresh(store);
  const selection = { selected_group_ids: [] };
  await store.recalculateSelection(selection);
  expect(recalculateSelection).toHaveBeenCalledExactlyOnceWith(run.run_id, {
    request_id: selectionId,
    basket_revision: run.basket_revision,
    selected_group_ids: [],
  });
  expect(store.currentRun).toBe(run);
  await store.observeOptimizer();
  const pending = (await renderPlanEntry(RecommendationsPage, pinia)).html;
  expect(pending).toContain('Previous confirmed plan');
  expect(pending).toMatch(/Basket revision<\/dt><dd[^>]*>1<\/dd>/);
  expect(pending).toContain('Independently validating the basket');
  expect(pending).toContain('Cancel optimizer operation');
  expect(pending).not.toContain('Proposed orders');
  expect(pending).not.toContain('Adjust plan');
  await expect(store.recalculateSelection(selection)).rejects.toMatchObject({
    code: 'optimizer_operation_busy',
  });
  await store.cancelOptimizer();
  expect(cancelOptimizerOperation).toHaveBeenCalledExactlyOnceWith(selectionId);
  reply.resolve(operation(selectionId!, 'active', undefined, 'selection'));
  await Promise.resolve();
  expect(store.optimizerOperation?.status).toBe('cancelled');
  expect(store.currentRun).toBe(run);
  expect(store.optimizerOperationPending).toBe(false);
  const restored = (await renderPlanEntry(RecommendationsPage, pinia)).html;
  expect(restored).toContain('Current plan');
  expect(restored).toContain('19 orders · 17 SELL · 2 BUY · 92 SELL lots');
  store.$dispose();
});

it.each(['validated empty', 'inconclusive', 'stale source'] as const)(
  'replaces the last basket only with the current validated selection (%s)',
  async (outcome) => {
    const run = { ...optimizerRun('run-1'), mode: 'full_portfolio' as const };
    const updated = { ...run, basket_revision: 2 };
    const initial = optimizerClient(run);
    const selection = Promise.withResolvers<OptimizerOperationResponse>();
    let selectionId: string | undefined;
    const recalculateSelection = vi.fn<ApiClient['recalculateSelection']>((_id, input) => {
      selectionId = input.request_id;
      return Promise.resolve(operation(input.request_id, 'active', undefined, 'selection'));
    });
    const getRecommendations = vi.fn<ApiClient['getRecommendations']>((id, revision) =>
      revision === updated.basket_revision
        ? Promise.resolve(updated)
        : initial.getRecommendations!(id, revision),
    );
    const { store, pinia } = workspace({
      ...initial,
      recalculateSelection,
      getRecommendations,
      getOptimizerOperation: (id) =>
        id === selectionId ? selection.promise : initial.getOptimizerOperation!(id),
      getPortfolio: () =>
        Promise.resolve({ ...portfolio, sync: { ...portfolio.sync, generation: 2 } }),
      getPolicy: () =>
        Promise.resolve({ policy: defaults, defaults, policy_revision_id: 'policy-1' }),
      getHealth: () => Promise.resolve(health),
    });
    try {
      await confirmFresh(store);
      await store.recalculateSelection({ selected_group_ids: [] });
      expect(recalculateSelection).toHaveBeenCalledExactlyOnceWith(run.run_id, {
        request_id: selectionId,
        basket_revision: run.basket_revision,
        selected_group_ids: [],
      });
      expect(store.currentRun).toBe(run);
      if (outcome === 'stale source') await store.ensureInitialWorkspace();

      selection.resolve(
        outcome === 'inconclusive'
          ? {
              ...operation(selectionId!, 'completed', undefined, 'selection'),
              outcome: 'inconclusive',
            }
          : {
              ...operation(selectionId!, 'completed', updated, 'selection'),
              outcome: 'no_beneficial_trades',
              details: { comparisons: { no_trade: 'validated', cash_only: 'validated' } },
            },
      );
      await store.observeOptimizer();

      const notice = await renderToString(createSSRApp(OptimizerOperationNotice).use(pinia));
      if (outcome === 'validated empty') {
        expect(store.currentRun).toBe(updated);
        expect(store.currentRunView).toBe('current');
        expect(notice).toContain('The completed search found no improvement over holding.');
        expect(notice).toContain(
          'Selected-intent checks — No trade: validated · Cash-only check: validated',
        );
      } else {
        expect(store.currentRun).toBe(run);
        expect(store.currentRunView).toBe(outcome === 'stale source' ? 'stale' : 'current');
        if (outcome === 'stale source') {
          expect(notice).toContain('The selection result could not be confirmed as current');
          expect(notice).not.toContain('The completed search found no improvement');
          expect(notice).not.toContain('Cash-only check: validated');
        }
      }
      expect(store.optimizerOperationTracked).toBe(false);
    } finally {
      store.$dispose();
    }
  },
);

it('marks a rejected stale revision read-only while retaining the last confirmed basket', async () => {
  const run = optimizerRun('run-1');
  const stale = new ApiError('stale_optimizer_basket', 'The revision changed', {}, null, 409);
  const { store, pinia } = workspace({
    ...optimizerClient(run),
    recalculateSelection: () => Promise.reject(stale),
  });
  await confirmFresh(store);
  await expect(store.recalculateSelection({ selected_group_ids: [] })).rejects.toBe(stale);
  expect(store.currentRunView).toBe('stale');
  expect(store.currentRun).toBe(run);
  const html = (await renderPlanEntry(RecommendationsPage, pinia)).html;
  expect(html).toContain('Stale plan');
  expect(html).toContain('The group change was not confirmed');
  expect(html).not.toContain('Adjust plan');
  expect(html).toContain('aria-haspopup="menu"');
});

it('re-observes a lost POST across a true 404 and reload without reposting', async () => {
  const recovered = optimizerRun('late-admission');
  const missing = new ApiError('optimizer_operation_not_found', 'Not found', {}, null, 404);
  const createRun = vi
    .fn<ApiClient['createRun']>()
    .mockRejectedValue(new ApiError('network_error', 'Lost'));
  const getOptimizerOperation = vi
    .fn<ApiClient['getOptimizerOperation']>()
    .mockRejectedValueOnce(missing)
    .mockImplementation((id) => Promise.resolve(operation(id, 'completed', recovered)));
  const overrides = {
    createRun,
    getActiveOptimizerOperation: activeLookup,
    getOptimizerOperation,
    getRecommendations: () => Promise.resolve(recovered),
  };
  const { store } = workspace(overrides);
  await expect(store.runOptimizer()).rejects.toMatchObject({ code: 'network_error' });
  const id = createRun.mock.calls[0]![0].request_id;
  await store.observeOptimizer();
  expect(store.optimizerOperationPending).toBe(false);
  expect(store.optimizerOperationNotice).toContain('status is unknown');

  const reloaded = workspace(overrides).store;
  await reloaded.observeOptimizer();
  expect(getOptimizerOperation.mock.calls).toEqual([[id], [id]]);
  expect(reloaded.currentRun).toBe(recovered);
  expect(reloaded.optimizerOperationTracked).toBe(false);
  expect(createRun).toHaveBeenCalledOnce();
});

it('explicitly stops tracking a never-delivered POST without touching the saved basket or history', async () => {
  const saved = optimizerRun('saved-before-lost-post');
  const missing = new ApiError('optimizer_operation_not_found', 'Not found', {}, null, 404);
  const createRun = vi
    .fn<ApiClient['createRun']>()
    .mockRejectedValueOnce(new ApiError('network_error', 'Never reached the server'))
    .mockImplementation((input) => Promise.resolve(operation(input.request_id, 'cancelled')));
  const getOptimizerOperation = vi
    .fn<ApiClient['getOptimizerOperation']>()
    .mockRejectedValueOnce(missing)
    .mockRejectedValueOnce(missing)
    .mockImplementation((id) => Promise.resolve(operation(id, 'cancelled')));
  const deleteActivity = vi.fn<ApiClient['deleteActivity']>();
  const cancelOptimizerOperation = vi.fn<ApiClient['cancelOptimizerOperation']>();
  const { store } = workspace({
    createRun,
    getActiveOptimizerOperation: activeLookup,
    getOptimizerOperation,
    getRecommendations: () => Promise.resolve(saved),
    getActivity: () => Promise.resolve(activityPage),
    deleteActivity,
    cancelOptimizerOperation,
  });
  await store.openSavedRun(saved.run_id);
  await store.loadActivity();
  await expect(store.runOptimizer()).rejects.toMatchObject({ code: 'network_error' });
  const missingId = createRun.mock.calls[0]![0].request_id;
  expect(store.canStopTrackingOptimizer).toBe(false);
  await store.observeOptimizer();
  await store.observeOptimizer();
  expect(getOptimizerOperation.mock.calls).toEqual([[missingId], [missingId]]);
  expect(store.canStopTrackingOptimizer).toBe(true);
  expect(store.optimizerControlsAvailable).toBe(false);

  store.stopTrackingOptimizer();
  expect(store.currentRun).toBe(saved);
  expect(store.currentRunView).toBe('saved');
  expect(store.activity).toBe(activityPage);
  expect(store.optimizerOperationTracked).toBe(false);
  expect(store.optimizerControlsAvailable).toBe(true);
  expect(store.optimizerOperationNotice).toContain('did not cancel any server work');
  expect(deleteActivity).not.toHaveBeenCalled();
  expect(cancelOptimizerOperation).not.toHaveBeenCalled();
  expect(createRun).toHaveBeenCalledOnce();
  await store.observeOptimizer();
  expect(getOptimizerOperation).toHaveBeenCalledTimes(2);

  await store.runOptimizer();
  expect(createRun.mock.calls[1]![0].request_id).not.toBe(missingId);
});

it('retires a pending acknowledgement and ignores late observation after Stop tracking', async () => {
  const ack = Promise.withResolvers<Awaited<ReturnType<ApiClient['createRun']>>>();
  const reading = Promise.withResolvers<void>();
  const lateStatus = Promise.withResolvers<OptimizerOperationResponse>();
  const createRun = vi.fn<ApiClient['createRun']>().mockReturnValue(ack.promise);
  const getOptimizerOperation = vi
    .fn<ApiClient['getOptimizerOperation']>()
    .mockRejectedValueOnce(
      new ApiError('optimizer_operation_not_found', 'Not found', {}, null, 404),
    )
    .mockImplementation(() => {
      reading.resolve();
      return lateStatus.promise;
    });
  const oldRun = optimizerRun('saved');
  const getRecommendations = vi.fn<ApiClient['getRecommendations']>().mockResolvedValue(oldRun);
  const { store } = workspace({
    createRun,
    getActiveOptimizerOperation: activeLookup,
    getOptimizerOperation,
    getRecommendations,
  });
  const starting = expect(store.runOptimizer()).rejects.toMatchObject({
    code: 'optimizer_tracking_stopped',
  });
  const id = createRun.mock.calls[0]![0].request_id;
  await store.openSavedRun(oldRun.run_id);
  await store.observeOptimizer();
  const observing = store.observeOptimizer();
  await reading.promise;
  store.stopTrackingOptimizer();
  await starting;
  expect(store.actionState.runOptimizer).toMatchObject({ pending: false, error: null });
  expect(store.optimizerOperationObserving).toBe(false);

  ack.resolve(operation(id, 'active'));
  lateStatus.resolve(operation(id, 'completed', optimizerRun('late-run')));
  await observing;
  expect(getOptimizerOperation).toHaveBeenCalledTimes(2);
  expect(getRecommendations).toHaveBeenCalledExactlyOnceWith(oldRun.run_id, undefined);
  expect(store.currentRun).toBe(oldRun);
  expect(store.currentRunView).toBe('saved');
  expect(store.optimizerOperationTracked).toBe(false);
  expect(store.optimizerOperation).toBeNull();
  expect(store.optimizerControlsAvailable).toBe(true);
});

it('exposes discovered active work without automatically forgetting the missing request', async () => {
  const remembered = 'portfolio-optimizer-operation-id';
  globalThis.localStorage.setItem(remembered, 'missing-id');
  const active = operation('real-operation', 'active');
  const getOptimizerOperation = vi
    .fn<ApiClient['getOptimizerOperation']>()
    .mockRejectedValue(new ApiError('optimizer_operation_not_found', 'Not found', {}, null, 404));
  const cancelOptimizerOperation = vi
    .fn<ApiClient['cancelOptimizerOperation']>()
    .mockImplementation((id) => Promise.resolve(operation(id, 'cancelled')));
  const { store } = workspace({
    getActiveOptimizerOperation: vi
      .fn<ApiClient['getActiveOptimizerOperation']>()
      .mockResolvedValueOnce({ starts_available: true, operation: active })
      .mockImplementation(activeLookup),
    getOptimizerOperation,
    cancelOptimizerOperation,
  });
  await store.observeOptimizer();
  expect(store.optimizerOperation).toBe(active);
  expect(store.canStopTrackingOptimizer).toBe(false);
  expect(globalThis.localStorage.getItem(remembered)).toBe('missing-id');
  await store.cancelOptimizer();
  expect(cancelOptimizerOperation).toHaveBeenCalledExactlyOnceWith(active.operation_id);
  await store.observeOptimizer();
  expect(getOptimizerOperation.mock.calls).toEqual([['missing-id'], ['missing-id']]);
  expect(store.canStopTrackingOptimizer).toBe(true);
});

it('forgets an unknown operation when Activity is explicitly reset', async () => {
  const ack = Promise.withResolvers<Awaited<ReturnType<ApiClient['createRun']>>>();
  const getOptimizerOperation = vi
    .fn<ApiClient['getOptimizerOperation']>()
    .mockRejectedValue(new ApiError('optimizer_operation_not_found', 'Not found', {}, null, 404));
  const overrides = {
    createRun: () => ack.promise,
    getActiveOptimizerOperation: activeLookup,
    getOptimizerOperation,
    deleteActivity: () => Promise.resolve(),
  };
  const { store } = workspace(overrides);
  const resetStart = expect(store.runOptimizer()).rejects.toMatchObject({
    code: 'optimizer_history_reset',
  });
  await store.observeOptimizer();
  expect(store.optimizerOperationTracked).toBe(true);
  await store.deleteActivity();
  await resetStart;
  expect(store.actionState.runOptimizer.pending).toBe(false);
  expect(store.actionState.runOptimizer.error).toBeNull();
  await workspace(overrides).store.observeOptimizer();
  expect(getOptimizerOperation).toHaveBeenCalledOnce();
});

it('observes a malformed acceptance in the same tab without a false failure', async () => {
  const run = optimizerRun('recovered');
  const createRun = vi
    .fn<ApiClient['createRun']>()
    .mockRejectedValue(new ApiError('invalid_json', 'Truncated acceptance', {}, null, 202));
  const { store } = workspace({
    createRun,
    getActiveOptimizerOperation: activeLookup,
    getOptimizerOperation: (id) => Promise.resolve(operation(id, 'completed', run)),
    getRecommendations: () => Promise.resolve(run),
  });
  await expect(store.runOptimizer()).rejects.toMatchObject({ code: 'invalid_json' });
  expect(store.optimizerOperationPending).toBe(true);
  expect(store.actionState.runOptimizer.error).toBeNull();
  await store.observeOptimizer();
  expect(store.currentRun).toBe(run);
  expect(store.optimizerOperationNotice).toBeNull();
  expect(createRun).toHaveBeenCalledOnce();
});

it.each(['observeOptimizer', 'cancelOptimizer'] as const)(
  '%s can retire a terminal request even while the original acknowledgement is unresolved',
  async (recover) => {
    const ack = Promise.withResolvers<Awaited<ReturnType<ApiClient['createRun']>>>();
    const missing = new ApiError('optimizer_operation_not_found', 'Not found', {}, null, 404);
    const createRun = vi.fn<ApiClient['createRun']>().mockReturnValue(ack.promise);
    const confirmed = optimizerRun('confirmed-before-ack');
    const getOptimizerOperation = vi
      .fn<ApiClient['getOptimizerOperation']>()
      .mockRejectedValueOnce(missing)
      .mockImplementation((id) => Promise.resolve(operation(id, 'completed', confirmed)));
    const cancelOptimizerOperation = vi.fn((id: string) =>
      Promise.resolve(operation(id, 'cancelled')),
    );
    const { store } = workspace({
      createRun,
      getActiveOptimizerOperation: activeLookup,
      getOptimizerOperation,
      cancelOptimizerOperation,
      getRecommendations: () => Promise.resolve(confirmed),
    });
    const starting = store.runOptimizer();
    const id = createRun.mock.calls[0]![0].request_id;
    await store.observeOptimizer();
    expect(store.optimizerOperationPending).toBe(false);
    expect(store.optimizerOperationTracked).toBe(true);

    await store[recover]();
    await expect(starting).resolves.toMatchObject({ operation_id: id });
    expect(store.actionState.runOptimizer.pending).toBe(false);
    expect(store.optimizerControlsAvailable).toBe(true);
    expect(store.optimizerOperation?.status).toBe(
      recover === 'observeOptimizer' ? 'completed' : 'cancelled',
    );

    ack.reject(new ApiError('network_error', 'Late failure'));
    await Promise.resolve();
    expect(store.actionState.runOptimizer.error).toBeNull();
    expect(store.optimizerOperationNotice).toBeNull();
    expect(createRun).toHaveBeenCalledOnce();
  },
);

it('shows the confirmed selection when an Activity reopen fails during recalculation', async () => {
  const run = optimizerRun('run-1');
  const updated = { ...run, basket_revision: 2 };
  const initial = optimizerClient(run);
  const selection = Promise.withResolvers<OptimizerOperationResponse>();
  let selectionId: string | undefined;
  const { store } = workspace({
    ...initial,
    recalculateSelection: (_, input) => {
      selectionId = input.request_id;
      return Promise.resolve(operation(selectionId, 'active', undefined, 'selection'));
    },
    getOptimizerOperation: (id) =>
      id === selectionId ? selection.promise : initial.getOptimizerOperation!(id),
    getRecommendations: (id, revision) => {
      if (id === 'saved') return Promise.reject(new Error('Read failed'));
      return Promise.resolve(revision === 2 ? updated : run);
    },
  });
  await confirmFresh(store);
  await store.recalculateSelection({ selected_group_ids: [] });
  await expect(store.openSavedRun('saved')).rejects.toThrow('Read failed');
  selection.resolve(operation(selectionId!, 'completed', updated, 'selection'));
  await store.observeOptimizer();
  expect(store.currentRun).toBe(updated);
  expect(store.currentRunView).toBe('current');
});

it('does not replace an explicitly opened Activity basket on discovery of an older completion', async () => {
  const saved = optimizerRun('saved');
  const old = optimizerRun('old');
  globalThis.localStorage.setItem('portfolio-optimizer-operation-id', 'remembered');
  const getRecommendations = vi.fn<ApiClient['getRecommendations']>().mockResolvedValue(saved);
  const { store } = workspace({
    getRecommendations,
    getActiveOptimizerOperation: activeLookup,
    getOptimizerOperation: (id) => Promise.resolve(operation(id, 'completed', old)),
  });
  await store.openSavedRun(saved.run_id);
  await store.observeOptimizer();
  expect(store.currentRun).toBe(saved);
  expect(store.currentRunView).toBe('saved');
  expect(getRecommendations).toHaveBeenCalledExactlyOnceWith(saved.run_id, undefined);
});

it('keeps a delayed completed basket read-only after exposure is republished', async () => {
  const submitted = optimizerRun('delayed');
  const reading = Promise.withResolvers<void>();
  const result = Promise.withResolvers<OptimizerRecommendationsResponse>();
  const { store } = workspace({
    ...optimizerClient(submitted),
    getRecommendations: () => {
      reading.resolve();
      return result.promise;
    },
    refreshExposureCache: () => Promise.resolve([]),
  });
  await store.runOptimizer();
  const recovery = store.observeOptimizer();
  await reading.promise;
  await store.refreshExposureCache();
  result.resolve(submitted);
  await recovery;
  expect(store.currentRun).toBe(submitted);
  expect(store.currentRunView).toBe('stale');
});

it('keeps policy initialization available when wash-sale data fails', async () => {
  const failure = new ApiError(
    'wash_sales_unavailable',
    'Wash-sale data unavailable',
    {},
    'fixture',
    503,
  );
  const { store } = workspace({
    getHealth: () => Promise.resolve(health),
    getPortfolio: () => Promise.resolve(portfolio),
    getPolicy: () =>
      Promise.resolve({ policy: defaults, defaults, policy_revision_id: 'policy-1' }),
    getWashSales: vi.fn<ApiClient['getWashSales']>().mockRejectedValue(failure),
  });

  await store.ensureInitialWorkspace();
  await expect(store.loadWashSales()).rejects.toBe(failure);

  expect(store.policy?.policy).toEqual(defaults);
  expect(store.resourceFreshness.policy.status).toBe('fresh');
  expect(store.resourceFreshness.washSales.status).toBe('error');
});

const activityPage: ActivityPageResponse = {
  items: [
    {
      id: 'event-1',
      created_at: '2026-01-01T00:00:00Z',
      event_type: 'sync',
      status: 'complete',
      correlation_id: 'correlation-1',
      details: {},
    },
  ],
  total: 1,
  offset: 0,
  limit: 1,
};
function savedPlanEvents(query: Parameters<ApiClient['getActivity']>[0]) {
  const fresh = 'production_optimizer_run';
  const selection = 'production_recommendation_selection';
  const event = (
    id: string,
    created_at: string,
    event_type: string,
    details: ActivityPageResponse['items'][number]['details'],
  ) => ({ id, created_at, event_type, details, status: 'complete', correlation_id: id });
  return {
    offset: 0,
    limit: 25,
    total: 70,
    items:
      query?.event_type === selection
        ? [
            event('adjusted', '2026-01-04T00:00:00.000002Z', selection, {
              run_id: 'adjusted',
              selected_group_ids: [],
              selected_sell_lot_ids: [],
            }),
            event('older-adjustment', '2026-01-03T00:00:00Z', selection, {
              run_id: 'adjusted',
              selected_group_ids: ['group-1'],
              selected_sell_lot_ids: ['synthetic-lot'],
            }),
          ]
        : [
            event('missing-run-id', '2026-01-05T00:00:00Z', fresh, {}),
            event('latest-fresh', '2026-01-04T00:00:00.000001Z', fresh, {
              run_id: 'fresh',
              status: 'ready',
              input_fingerprint: 'orders-identity',
            }),
            event('original-plan', '2026-01-03T21:00:00Z', fresh, {
              run_id: 'adjusted',
              status: 'ready',
              input_fingerprint: 'adjusted-identity',
            }),
          ],
  } satisfies ActivityPageResponse;
}

const readSavedPlanEvents: ApiClient['getActivity'] = (query) =>
  Promise.resolve(savedPlanEvents(query));

function browse(store: ReturnType<ReturnType<typeof createWorkspaceStore>>) {
  const scope = effectScope();
  const location = ref('/recommendations');
  const plans = scope.run(() => useSavedPlans(store, () => location.value))!;
  return { plans, location, close: () => scope.stop() };
}

it('browses bounded distinct saved plans without replacing the review, operation, transition or Activity', async () => {
  const getActivity = vi.fn<ApiClient['getActivity']>(readSavedPlanEvents);
  const displayed = optimizerRun('displayed');
  const active = operation('active-operation', 'active');
  const fresh = { ...optimizerRun('fresh'), input_fingerprint: 'orders-identity' };
  const adjusted = {
    ...optimizerRun('adjusted'),
    mode: 'full_portfolio' as const,
    basket_revision: 4,
    orders_count: 46,
    lots_sold_count: 155,
  };
  const getRecommendations = vi.fn<ApiClient['getRecommendations']>((id) =>
    Promise.resolve(id === 'displayed' ? displayed : id === 'fresh' ? fresh : adjusted),
  );
  const { store, fetch } = workspace({
    getHealth: () => Promise.resolve(health),
    getPolicy: () =>
      Promise.resolve({ policy: defaults, defaults, policy_revision_id: 'policy-1' }),
    getPortfolio: () => Promise.resolve(portfolio),
    getTransition: () => Promise.resolve(activeTransition),
    getActivity,
    getRecommendations,
    getActiveOptimizerOperation: () =>
      Promise.resolve({ starts_available: true, operation: active }),
  });
  const { plans, close } = browse(store);
  try {
    await store.loadTransition();
    await store.openSavedRun('displayed');
    await store.observeOptimizer();
    getRecommendations.mockClear();
    const transition = store.transition.state.value;
    expect(transition).not.toBeNull();
    expect(await plans.loadRecentPlans()).toEqual([
      expect.objectContaining({ runId: 'adjusted', eventId: 'adjusted', eventRevision: null }),
      expect.objectContaining({ runId: 'fresh', eventId: 'latest-fresh', eventRevision: 1 }),
    ]);
    expect(getActivity.mock.calls).toEqual([
      [{ event_type: 'production_optimizer_run', status: 'complete', offset: 0, limit: 25 }],
      [
        {
          event_type: 'production_recommendation_selection',
          status: 'complete',
          offset: 0,
          limit: 25,
        },
      ],
    ]);
    expect(await plans.loadPair('fresh', 'fresh')).toBeNull();
    expect(await plans.loadPair('fresh', 'not-listed')).toBeNull();
    expect(getRecommendations).not.toHaveBeenCalled();

    await plans.loadRecentSummaries();
    expect(plans.recentSummaries.value).toMatchObject([
      {
        candidate: {
          runId: 'adjusted',
          createdAt: '2026-01-03T21:00:00Z',
          recordedAt: '2026-01-04T00:00:00.000002Z',
        },
        status: 'confirmed',
        plan: adjusted,
      },
      {
        candidate: { runId: 'fresh', createdAt: '2026-01-04T00:00:00.000001Z' },
        status: 'confirmed',
        plan: fresh,
      },
    ]);
    expect(getRecommendations.mock.calls).toEqual([
      ['adjusted', undefined],
      ['fresh', 1],
    ]);
    getRecommendations.mockClear();

    expect(await plans.loadPair('fresh', 'adjusted')).toMatchObject([
      { status: 'confirmed', expectedRevision: 1, plan: fresh },
      { status: 'confirmed', expectedRevision: 4, plan: adjusted },
    ]);
    expect(getRecommendations.mock.calls).toEqual([
      ['fresh', 1],
      ['adjusted', 4],
    ]);
    getRecommendations.mockClear();
    getRecommendations.mockRejectedValueOnce(
      new ApiError(
        'stale_optimizer_basket',
        'Selection changed',
        { basket_revision: 5 },
        null,
        409,
      ),
    );
    expect(await plans.loadPair('adjusted', 'fresh')).toMatchObject([
      { status: 'superseded', expectedRevision: 4, storedRevision: 5 },
      { status: 'confirmed', expectedRevision: 1, plan: fresh },
    ]);
    expect(getRecommendations.mock.calls).toEqual([
      ['adjusted', 4],
      ['fresh', 1],
    ]);
    expect(store.currentRun).toBe(displayed);
    expect(store.currentRunView).toBe('saved');
    expect(store.optimizerOperation).toBe(active);
    expect(store.transition.state.value).toBe(transition);
    expect(store.activity).toBeNull();
    expect(fetch).not.toHaveBeenCalled();
  } finally {
    close();
    store.$dispose();
  }
});

it.each([
  ['deleted', new ApiError('run_not_found', 'Not found', {}, null, 404)],
  ['mismatched', { ...optimizerRun('wrong-id'), input_fingerprint: 'orders-identity' }],
  [
    'mismatched',
    { ...optimizerRun('fresh'), basket_revision: 2, input_fingerprint: 'orders-identity' },
  ],
  ['unknown', new ApiError('stale_run_source', 'Missing frozen inputs', {}, null, 409)],
  [
    'superseded',
    new ApiError('stale_optimizer_basket', 'Selection changed', { basket_revision: 2 }, null, 409),
  ],
] as const)('keeps %s evidence separate from a confirmed recent plan', async (status, badRead) => {
  const { store } = workspace({
    getActivity: readSavedPlanEvents,
    getRecommendations: (id) => {
      if (id === 'adjusted') return Promise.resolve({ ...optimizerRun(id), basket_revision: 4 });
      return badRead instanceof ApiError ? Promise.reject(badRead) : Promise.resolve(badRead);
    },
  });
  const { plans, close } = browse(store);
  try {
    await plans.loadRecentSummaries();
    expect(plans.recentSummaries.value).toMatchObject([{ status: 'confirmed' }, { status }]);
    expect(plans.recentSummaries.value?.[1]).not.toHaveProperty('plan');
  } finally {
    close();
    store.$dispose();
  }
});

it.each([
  ['matching', 'frozen-source-a'],
  ['different', 'frozen-source-b'],
  ['unknown', null],
] as const)(
  'preserves %s cross-scope frozen evidence without deriving eligibility',
  async (_, rightChecksum) => {
    const base = recommendationReviewFixture('orders-20').run;
    const left = {
      ...base,
      run_id: 'fresh',
      input_fingerprint: 'orders-identity',
      source_checksum: 'frozen-source-a',
    };
    const right = {
      ...left,
      run_id: 'full',
      mode: 'full_portfolio' as const,
      batch_settings: { mode: 'full_portfolio', order_limit: null },
      input_fingerprint: 'full-identity',
      source_checksum: rightChecksum,
    };
    const { store } = workspace({
      getActivity: (query) => {
        const page = savedPlanEvents(query);
        if (query?.event_type !== 'production_optimizer_run')
          return Promise.resolve({ ...page, items: [] });
        return Promise.resolve({
          ...page,
          items: [left, right].map((run) => ({
            id: `event-${run.run_id}`,
            created_at: run.as_of,
            event_type: 'production_optimizer_run',
            status: 'complete',
            correlation_id: `event-${run.run_id}`,
            details: {
              run_id: run.run_id,
              status: 'ready',
              input_fingerprint: run.input_fingerprint,
            },
          })),
        });
      },
      getRecommendations: (id) => Promise.resolve(id === left.run_id ? left : right),
    });
    const { plans, close } = browse(store);
    try {
      await plans.loadRecentPlans();
      const pair = await plans.loadPair(left.run_id, right.run_id);
      expect(pair).toMatchObject([
        { status: 'confirmed', plan: left },
        { status: 'confirmed', plan: right },
      ]);
    } finally {
      close();
      store.$dispose();
    }
  },
);

it.each(['navigation', 'disposal', 'reset'] as const)(
  'clears browse state and ignores late list and pair responses on %s',
  async (fence) => {
    const list = Promise.withResolvers<ActivityPageResponse>();
    const plan = Promise.withResolvers<OptimizerRecommendationsResponse>();
    const getActivity = vi.fn<ApiClient['getActivity']>(readSavedPlanEvents);
    const { store } = workspace({
      getActivity,
      getRecommendations: (id) =>
        id === 'adjusted'
          ? plan.promise
          : Promise.resolve({ ...optimizerRun(id), input_fingerprint: 'orders-identity' }),
      getWashSales: () => Promise.resolve(savedWashSales),
      deleteActivity: () => Promise.resolve(),
    });
    const { plans, location, close } = browse(store);
    try {
      await plans.loadRecentPlans();
      const comparing = plans.loadPair('fresh', 'adjusted');
      getActivity.mockReturnValueOnce(list.promise);
      const listing = plans.loadRecentPlans();
      if (fence === 'navigation') location.value = '/recommendations?another-view=1';
      else if (fence === 'disposal') close();
      else await store.deleteActivity();
      plan.resolve({ ...optimizerRun('adjusted'), basket_revision: 4 });
      list.resolve(savedPlanEvents({ event_type: 'production_optimizer_run' }));
      await expect(comparing).resolves.toBeNull();
      await expect(listing).resolves.toBeNull();
      expect(plans.recentPlans.value).toBeNull();
      expect(plans.comparedPlans.value).toBeNull();
    } finally {
      close();
      store.$dispose();
    }
  },
);

it('keeps confirmed browse data until the existing Activity reset succeeds', async () => {
  const failure = new ApiError('delete_failed', 'Activity could not be deleted');
  const { store } = workspace({
    getActivity: readSavedPlanEvents,
    getRecommendations: (id) =>
      Promise.resolve({
        ...optimizerRun(id),
        basket_revision: id === 'adjusted' ? 4 : 1,
        input_fingerprint: 'orders-identity',
      }),
    getWashSales: () => Promise.resolve(savedWashSales),
    deleteActivity: vi
      .fn<ApiClient['deleteActivity']>()
      .mockRejectedValueOnce(failure)
      .mockResolvedValueOnce(undefined),
  });
  const { plans, close } = browse(store);
  try {
    await plans.loadRecentSummaries();
    const recent = plans.recentPlans.value;
    const summaries = plans.recentSummaries.value;
    expect(summaries).toHaveLength(2);
    const compared = await plans.loadPair('fresh', 'adjusted');
    expect(compared).toMatchObject([{ status: 'confirmed' }, { status: 'confirmed' }]);
    await expect(store.deleteActivity()).rejects.toBe(failure);
    expect(plans.recentPlans.value).toBe(recent);
    expect(plans.comparedPlans.value).toBe(compared);
    expect(plans.recentSummaries.value).toBe(summaries);
    await store.deleteActivity();
    expect(plans.recentPlans.value).toBeNull();
    expect(plans.comparedPlans.value).toBeNull();
    expect(plans.recentSummaries.value).toBeNull();
  } finally {
    close();
    store.$dispose();
  }
});

it.each(['success', 'failure', 'navigation'] as const)(
  'only publishes a delayed recent summary when still requested after %s',
  async (outcome) => {
    const delayed = Promise.withResolvers<OptimizerRecommendationsResponse>();
    const getRecommendations = vi.fn<ApiClient['getRecommendations']>((id) =>
      id === 'adjusted'
        ? delayed.promise
        : Promise.resolve({
            ...optimizerRun(id),
            input_fingerprint: 'orders-identity',
          }),
    );
    const failure = new ApiError('delete_failed', 'Activity could not be deleted');
    const { store } = workspace({
      getActivity: readSavedPlanEvents,
      getRecommendations,
      getWashSales: () => Promise.resolve(savedWashSales),
      deleteActivity: () => (outcome === 'failure' ? Promise.reject(failure) : Promise.resolve()),
    });
    const { plans, location, close } = browse(store);
    try {
      const loading = plans.loadRecentSummaries();
      await vi.waitFor(() => expect(getRecommendations).toHaveBeenCalledTimes(2));
      if (outcome === 'navigation') location.value = '/activity';
      else if (outcome === 'failure') await expect(store.deleteActivity()).rejects.toBe(failure);
      else await store.deleteActivity();
      delayed.resolve({ ...optimizerRun('adjusted'), basket_revision: 4 });
      await loading;
      if (outcome === 'failure') expect(plans.recentSummaries.value).toHaveLength(2);
      else expect(plans.recentSummaries.value).toBeNull();
    } finally {
      close();
      store.$dispose();
    }
  },
);

it('opens only the requested saved revision and does not publish a withdrawn result', async () => {
  const previous = optimizerRun('displayed');
  const newer = { ...optimizerRun('adjusted'), basket_revision: 5 };
  const delayed = Promise.withResolvers<OptimizerRecommendationsResponse>();
  const getRecommendations = vi
    .fn<ApiClient['getRecommendations']>()
    .mockResolvedValueOnce(previous)
    .mockResolvedValueOnce(newer)
    .mockReturnValueOnce(delayed.promise)
    .mockResolvedValueOnce(newer);
  const { store } = workspace({ getRecommendations });
  await store.openSavedRun(previous.run_id);
  await expect(store.openSavedRun(newer.run_id, { expectedRevision: 4 })).rejects.toMatchObject({
    code: 'saved_revision_mismatch',
  });
  expect(store.currentRun).toBe(previous);

  let requested = true;
  const opening = store.openSavedRun(newer.run_id, {
    expectedRevision: 5,
    isStillRequested: () => requested,
  });
  requested = false;
  delayed.resolve(newer);
  await expect(opening).resolves.toBeNull();
  expect(store.currentRun).toBe(previous);

  await expect(store.openSavedRun(newer.run_id, { expectedRevision: 5 })).resolves.toBe(newer);
  expect(getRecommendations.mock.calls.slice(1)).toEqual([
    [newer.run_id, 4],
    [newer.run_id, 5],
    [newer.run_id, 5],
  ]);
  expect(store.currentRun).toBe(newer);
  expect(store.currentRunView).toBe('saved');
});

it('reads only the visible shortlist and keeps verified rows after a failed list refresh', async () => {
  const failure = new ApiError('activity_unavailable', 'Activity could not be loaded');
  const getActivity = vi.fn<ApiClient['getActivity']>((query) => {
    const page = savedPlanEvents(query);
    return Promise.resolve({
      ...page,
      items:
        query?.event_type === 'production_optimizer_run'
          ? page.items.concat(
              Array.from({ length: 4 }, (_, index) => ({
                ...page.items[1]!,
                id: `older-event-${index}`,
                created_at: '2026-01-01T14:00:00Z',
                details: { run_id: `older-${index}` },
              })),
            )
          : page.items,
    });
  });
  const getRecommendations = vi.fn<ApiClient['getRecommendations']>((id) =>
    Promise.resolve({
      ...optimizerRun(id),
      basket_revision: id === 'adjusted' ? 4 : 1,
      input_fingerprint: 'orders-identity',
    }),
  );
  const { store } = workspace({ getActivity, getRecommendations });
  const { plans, close } = browse(store);
  try {
    await plans.loadRecentSummaries();
    const rows = plans.recentSummaries.value;
    expect(plans.recentPlans.value).toHaveLength(6);
    expect(rows?.map((row) => row.candidate.runId)).toEqual(['adjusted', 'fresh', 'older-0']);
    expect(getRecommendations).toHaveBeenCalledTimes(3);
    getActivity.mockRejectedValueOnce(failure);
    await expect(plans.loadRecentSummaries()).rejects.toBe(failure);
    expect(plans.recentSummaries.value).toBe(rows);
    expect(getRecommendations).toHaveBeenCalledTimes(3);
  } finally {
    close();
    store.$dispose();
  }
});

const savedWashSales: WashSalesResponse = {
  source: 'fake',
  history: [],
  acquisitions: [],
  current_restrictions: [],
  proposed_restrictions: [
    {
      run_id: 'run-1',
      ticker: 'TEST',
      trigger: 'wash_sale',
      loss_sale_date: '2025-12-15',
      source: 'optimizer_run',
      next_eligible_purchase_date: '2026-01-15',
      validation: 'current',
    },
  ],
  warnings: [],
};

it('clears saved activity and optimizer state only after deletion succeeds', async () => {
  const deletion = Promise.withResolvers<void>();
  const getWashSales = vi
    .fn<ApiClient['getWashSales']>()
    .mockResolvedValueOnce(savedWashSales)
    .mockResolvedValueOnce({ ...savedWashSales, proposed_restrictions: [] });
  const deleteActivity = vi.fn<ApiClient['deleteActivity']>().mockReturnValue(deletion.promise);
  const run = optimizerRun('run-1');
  const { store } = workspace({
    getActivity: vi.fn<ApiClient['getActivity']>().mockResolvedValue(activityPage),
    getWashSales,
    deleteActivity,
    ...optimizerClient(run),
  });

  await store.loadActivity({ offset: 0, limit: 1 });
  await store.loadWashSales();
  await confirmFresh(store);
  const pending = store.deleteActivity();

  expect(store.actionState.deleteActivity.pending).toBe(true);
  expect(store.activity).toBe(activityPage);
  expect(store.currentRun).toBe(run);
  deletion.resolve();
  await pending;

  expect(store.actionState.deleteActivity.pending).toBe(false);
  expect(store.activity).toBeNull();
  expect(store.activityFilters).toEqual({});
  expect(store.currentRun).toBeNull();
  await vi.waitFor(() => {
    expect(getWashSales).toHaveBeenCalledTimes(2);
    expect(store.resourceFreshness.washSales.status).toBe('fresh');
  });
  expect(store.washSales?.proposed_restrictions).toEqual([]);
});

it('does not revive a saved run whose read finishes after activity deletion', async () => {
  const opening = Promise.withResolvers<OptimizerRecommendationsResponse>();
  const deletion = Promise.withResolvers<void>();
  const { store } = workspace({
    getRecommendations: vi.fn<ApiClient['getRecommendations']>().mockReturnValue(opening.promise),
    getWashSales: vi.fn<ApiClient['getWashSales']>().mockResolvedValue(savedWashSales),
    deleteActivity: vi.fn<ApiClient['deleteActivity']>().mockReturnValue(deletion.promise),
  });

  const reopening = store.openSavedRun('run-1');
  const deleting = store.deleteActivity();
  deletion.resolve();
  await deleting;
  opening.resolve(optimizerRun('run-1'));
  await expect(reopening).resolves.toBeNull();

  expect(store.currentRun).toBeNull();
  expect(store.currentRunView).toBeNull();
});

it('preserves client state and reports the API error when activity deletion fails', async () => {
  const failure = new ApiError(
    'delete_failed',
    'Activity could not be deleted',
    {},
    'fixture',
    503,
  );
  const getWashSales = vi.fn<ApiClient['getWashSales']>().mockResolvedValue(savedWashSales);
  const { store } = workspace({
    getActivity: vi.fn<ApiClient['getActivity']>().mockResolvedValue(activityPage),
    getWashSales,
    deleteActivity: vi.fn<ApiClient['deleteActivity']>().mockRejectedValue(failure),
    ...optimizerClient(optimizerRun('run-1')),
  });

  await store.loadActivity({ offset: 0, limit: 1 });
  await store.loadWashSales();
  await confirmFresh(store);
  await expect(store.deleteActivity()).rejects.toBe(failure);

  expect(store.actionState.deleteActivity.error).toBe(failure);
  expect(store.activity).toBe(activityPage);
  expect(store.activityFilters).toEqual({ offset: 0, limit: 1 });
  expect(store.currentRun?.run_id).toBe('run-1');
  expect(store.washSales?.proposed_restrictions).toEqual(savedWashSales.proposed_restrictions);
  expect(getWashSales).toHaveBeenCalledOnce();
});
