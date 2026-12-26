import { createPinia } from 'pinia';
import { createSSRApp } from 'vue';
import { renderToString } from '@vue/server-renderer';
import { createMemoryHistory, createRouter } from 'vue-router';
import { expect, it, vi } from 'vitest';
import { useOrderInspection } from '@/stores/order-inspection';
import type { OrderSubmission } from '@/types/api';
import ActivityPage from './ActivityPage.vue';

const storeRef = vi.hoisted(() => ({ current: null as Record<string, unknown> | null }));

vi.mock('@/stores/workspace-store', () => ({
  useWorkspaceStore: () => storeRef.current,
}));
vi.mock('@/components/ResourceFreshnessNotice.vue', () => ({ default: { render: () => null } }));
vi.mock('@/components/WorkspacePageHeader.vue', () => ({ default: { render: () => null } }));
vi.mock('@/components/WorkspacePagination.vue', () => ({ default: { render: () => null } }));

it('keeps unresolved submissions above filtered audit events, without contacting the broker', async () => {
  storeRef.current = {
    activity: {
      items: [
        {
          id: 'synthetic-selection-event',
          created_at: '2026-01-02T12:00:00Z',
          event_type: 'production_recommendation_selection',
          status: 'complete',
          correlation_id: 'synthetic-selection',
          details: { selected_group_ids: ['group-1'] },
        },
      ],
      total: 1,
      offset: 0,
      limit: 25,
    },
    activityFilters: {
      since: null,
      until: null,
      eventType: 'production_recommendation_selection',
      status: '',
      correlationId: '',
      limit: 25,
      offset: 0,
    },
    currentRunView: 'current',
    actionState: {
      loadActivity: { pending: false, error: null },
      openSavedRun: { pending: false, error: null },
      deleteActivity: { pending: false, error: null },
    },
  };

  const router = createRouter({ history: createMemoryHistory(), routes: [] });
  const app = createSSRApp(ActivityPage);
  const pinia = createPinia();
  app.use(pinia);
  app.use(router);
  const unknown: OrderSubmission = {
    run_id: 'synthetic-plan',
    basket_revision: 1,
    leg_id: 'synthetic-sale',
    side: 'SELL',
    ticker: 'QXAA',
    shares: '0.125',
    claimed_at: '2026-01-02T12:00:00Z',
    broker_order_id: null,
    receipt_at: null,
    status: 'May have been placed. Do not resubmit.',
    filled: null,
    observed_at: null,
    notices: ['Reservations retained. Verify at E*TRADE.'],
  };
  const fetcher = vi.fn<typeof fetch>().mockResolvedValueOnce(Response.json([unknown]));
  vi.stubGlobal('fetch', fetcher);
  let html: string;
  try {
    await useOrderInspection(pinia).loadSubmissions();
    html = await renderToString(app);
  } finally {
    vi.unstubAllGlobals();
  }
  expect(fetcher).toHaveBeenCalledExactlyOnceWith(
    '/api/v1/orders/submissions',
    expect.objectContaining({ method: 'GET' }),
  );
  expect(html).toContain('May have been placed. Do not resubmit.');
  expect(html).toContain('Reservations retained. Verify at E*TRADE.');
  expect(html).toContain('Jan 2, 2026, 7:00:00 AM ET');
  expect(html.indexOf('May have been placed.')).toBeLessThan(
    html.indexOf('aria-label="Activity filters"'),
  );
  expect(html).toContain('Check status');

  expect(html).toContain('2026-01-02T12:00:00Z');
  expect(html).toContain('Recommendation selection');
  expect(html).toContain('API event: production_recommendation_selection');
  expect(html).toContain(
    'Recommendation selection updated (1 groups selected); no trade was authorized or executed.',
  );
  expect(html).not.toContain('Other activity event');
});
