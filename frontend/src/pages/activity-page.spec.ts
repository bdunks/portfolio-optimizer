import { createPinia } from 'pinia';
import { createSSRApp } from 'vue';
import { renderToString } from '@vue/server-renderer';
import { createMemoryHistory, createRouter } from 'vue-router';
import { expect, it, vi } from 'vitest';
import ActivityPage from './ActivityPage.vue';

const storeRef = vi.hoisted(() => ({ current: null as Record<string, unknown> | null }));

vi.mock('@/stores/workspace-store', () => ({
  useWorkspaceStore: () => storeRef.current,
}));
vi.mock('@/components/ResourceFreshnessNotice.vue', () => ({ default: { render: () => null } }));
vi.mock('@/components/WorkspacePageHeader.vue', () => ({ default: { render: () => null } }));
vi.mock('@/components/WorkspacePagination.vue', () => ({ default: { render: () => null } }));

it('shows filtered audit history without broker inspection controls', async () => {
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
  const html = await renderToString(app);
  expect(html).not.toContain('broker-orders');
  expect(html).not.toContain('App order submissions');

  expect(html).toContain('2026-01-02T12:00:00Z');
  expect(html).toContain('Recommendation selection');
  expect(html).toContain('API event: production_recommendation_selection');
  expect(html).toContain(
    'Recommendation selection updated (1 groups selected); no trade was authorized or executed.',
  );
  expect(html).not.toContain('Other activity event');
});
