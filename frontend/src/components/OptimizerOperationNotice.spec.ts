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

it('explains the activation hold without suggesting saved reads are disabled', async () => {
  const rendered = await notice({ starts_available: false, operation: null });
  expect(rendered).toContain('Optimizer starts and selection changes are unavailable');
  expect(rendered).toContain('Saved baskets can still be opened and exported');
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
