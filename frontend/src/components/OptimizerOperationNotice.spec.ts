import { renderToString } from '@vue/server-renderer';
import { createPinia } from 'pinia';
import { createSSRApp, h } from 'vue';
import { expect, it, vi } from 'vitest';
import { ApiError, api, type ApiClient } from '../services/api';
import { createWorkspaceStore } from '../stores/workspace-store';
import OptimizerOperationNotice from './OptimizerOperationNotice.vue';

async function notice(
  active: Awaited<ReturnType<ApiClient['getActiveOptimizerOperation']>>,
  overrides: Partial<ApiClient> = {},
) {
  const pinia = createPinia();
  const store = createWorkspaceStore({
    ...api,
    ...overrides,
    getActiveOptimizerOperation: () => Promise.resolve(active),
  })(pinia);
  const app = createSSRApp({ render: () => h(OptimizerOperationNotice) });
  app.use(pinia);
  try {
    await store.observeOptimizer();
    return await renderToString(app);
  } finally {
    store.$dispose();
  }
}

it('explains unavailable starts without suggesting saved reads are disabled', async () => {
  const rendered = await notice({ starts_available: false, operation: null });
  expect(rendered).toContain('Optimizer starts and plan adjustments are unavailable');
  expect(rendered).toContain('Saved plans can still be opened and exported');
});

it('announces the active stage and offers explicit cancellation', async () => {
  const rendered = await notice({
    starts_available: true,
    operation: {
      operation_id: 'operation-id',
      status_url: '/api/v1/optimizer/operations/operation-id',
      kind: 'selection',
      status: 'active',
      stage: 'validating',
      mode: 'orders_20',
      proposed_trade_date: '2026-01-01',
      source_run_id: 'run-id',
      result_run_id: null,
      basket_revision: null,
      outcome: null,
      reason: null,
      message: null,
      details: null,
    },
  });
  expect(rendered).toContain('role="status">Independently validating the basket');
  expect(rendered).toContain('Cancel optimizer operation');
  expect(rendered).not.toContain('Stop tracking');
});

it('offers a non-cancelling Stop tracking action for a missing request and idle backend', async () => {
  vi.stubGlobal('localStorage', { getItem: () => 'missing-id' });
  try {
    const rendered = await notice(
      { starts_available: true, operation: null },
      {
        getOptimizerOperation: () =>
          Promise.reject(new ApiError('optimizer_operation_not_found', 'Not found', {}, null, 404)),
      },
    );
    expect(rendered).toMatch(/Stop tracking\s*<!--\]--><\/button>/);
    expect(rendered).toContain('It does not cancel server work');
    expect(rendered).toContain('Observe optimizer operation');
  } finally {
    vi.unstubAllGlobals();
  }
});

it.each([
  {
    status: 'completed',
    outcome: 'inconclusive',
    comparisons: { 'variant:2': 'omitted', 'variant:3': 'rejected' },
    expected: [
      'The search was inconclusive',
      'Basket choices skipped or incomplete: 1',
      'Basket choices not eligible: 1',
    ],
  },
  {
    status: 'completed',
    outcome: 'infeasible',
    comparisons: { no_trade: 'rejected', sale_search: 'omitted' },
    expected: ['No feasible plan met the constraints.', 'Sale search: skipped or incomplete'],
  },
  {
    status: 'completed',
    outcome: 'infeasible',
    comparisons: { screening: 'rejected' },
    expected: ['No feasible plan met the constraints.', 'Eligibility screening: not eligible'],
  },
  {
    status: 'stale',
    outcome: null,
    comparisons: {},
    expected: ['Inputs changed while planning.'],
  },
] as const)(
  'preserves request diagnostics for $status / $comparisons',
  async ({ status, outcome, comparisons, expected }) => {
    const operationId = 'remembered-operation';
    const map = new Map([['portfolio-optimizer-operation-id', operationId]]);
    vi.stubGlobal('localStorage', {
      getItem: (key: string) => map.get(key) ?? null,
      removeItem: (key: string) => map.delete(key),
    });
    try {
      const html = await notice(
        { starts_available: false, operation: null },
        {
          getOptimizerOperation: () =>
            Promise.resolve({
              operation_id: operationId,
              status_url: '/operations/remembered',
              kind: 'selection',
              status,
              stage: null,
              mode: 'orders_20',
              proposed_trade_date: '2026-01-01',
              source_run_id: 'earlier-basket',
              result_run_id: null,
              basket_revision: null,
              outcome,
              reason: null,
              message: null,
              details: { comparisons },
            }),
        },
      );
      for (const text of expected) expect(html).toContain(text);
      expect(html).toContain('Optimizer request: Selection re-solve');
      expect(html.split('<details')[0]).not.toContain('variant:');
    } finally {
      vi.unstubAllGlobals();
    }
  },
);

it.each([
  [
    'completed',
    'inconclusive',
    'The search was inconclusive. It did not validate a plan or rule one out.',
  ],
  ['completed', 'infeasible', 'No feasible plan met the constraints.'],
  ['completed', 'no_beneficial_trades', 'The completed search found no improvement over holding.'],
  ['cancelled', null, 'The optimizer request was cancelled.'],
  ['stale', null, 'Inputs changed while planning.'],
  ['failed', null, 'The optimizer request failed.'],
] as const)(
  'explains %s / %s on Recommendations without inventing a result',
  async (status, outcome, copy) => {
    let remembered: string | null = 'remembered-request';
    vi.stubGlobal('localStorage', {
      getItem: () => remembered,
      removeItem: () => {
        remembered = null;
      },
    });
    try {
      const html = await notice(
        { starts_available: true, operation: null },
        {
          getOptimizerOperation: () =>
            Promise.resolve({
              operation_id: 'remembered-request',
              status_url: '/operations/remembered',
              kind: 'fresh',
              status,
              stage: null,
              mode: 'orders_20',
              proposed_trade_date: '2026-01-01',
              source_run_id: null,
              result_run_id: null,
              basket_revision: null,
              outcome,
              reason: 'synthetic_reason',
              message: null,
              details: { comparisons: { sale_search: 'omitted' } },
            }),
        },
      );
      const [noticeText, diagnostics] = html.split('<details');
      expect(noticeText).toContain(copy);
      expect(noticeText).not.toContain('synthetic_reason');
      expect(noticeText).not.toContain('Confirmed basket ready');
      expect(diagnostics).toContain('synthetic_reason');
    } finally {
      vi.unstubAllGlobals();
    }
  },
);
