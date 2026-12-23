import { createPinia } from 'pinia';
import { createMemoryHistory, createRouter } from 'vue-router';
import { ApiError, createApiClient } from '@/services/api';
import { createWorkspaceStore } from '@/stores/workspace-store';
import RecommendationsPage from '@/pages/RecommendationsPage.vue';
import type { ActivityEventResponse, OptimizerOperationResponse } from '@/types/api';
import {
  recommendationComparisonFixtures,
  recommendationPolicyComparisonPlans,
  recommendationReviewFixture,
} from './recommendation-review-fixture';
import { estimatePreview } from './transition-fixture';

export async function prepareRecommendationReview(
  example: Parameters<typeof recommendationReviewFixture>[0],
  view: 'current' | 'saved' = 'current',
  withChecklist = false,
  comparison: 'scope' | 'policy' | null = null,
) {
  const { run, portfolio, policy } = recommendationReviewFixture(example);
  if (withChecklist) {
    run.frozen_display_context.provisional_transition = estimatePreview.before;
    run.frozen_display_context.transition_revision = estimatePreview.transition_revision;
  }
  // Typed display evidence for the comparison study, not a solver result or a live source.
  const comparisons =
    comparison === 'policy'
      ? recommendationPolicyComparisonPlans()
      : comparison === 'scope'
        ? recommendationComparisonFixtures().map(({ run }) => run)
        : [];
  const events = comparisons.map((plan, index): ActivityEventResponse => ({
    id: `compare-event-${index}`,
    created_at:
      comparison === 'policy'
        ? index === 0
          ? '2026-04-06T13:10:00Z'
          : '2026-04-06T13:18:00Z'
        : index === 0
          ? '2026-04-06T14:48:00Z'
          : '2026-04-06T15:03:00Z',
    event_type: 'production_optimizer_run',
    status: 'complete',
    correlation_id: 'synthetic-comparison',
    details: { run_id: plan.run_id, input_fingerprint: plan.input_fingerprint },
  }));
  const pinia = createPinia();
  const router = createRouter({
    history: createMemoryHistory(),
    routes: [{ path: '/recommendations', component: RecommendationsPage }],
  });
  const noNetwork = () =>
    Promise.reject(
      new ApiError('fixture_only', 'Not available in this synthetic review.', null, null, 403),
    );
  const operationUrl = (id: string) => `/api/v1/optimizer/operations/${id}`;
  let operationId: string | undefined;
  const store = createWorkspaceStore({
    ...createApiClient(noNetwork),
    getHealth: () =>
      Promise.resolve({
        status: 'ok',
        schema_ready: true,
        broker_mode: 'synthetic',
        live_broker_enabled: false,
        order_submission_enabled: false,
      }),
    getPortfolio: () => Promise.resolve(portfolio),
    getPolicy: () =>
      Promise.resolve({ policy, defaults: policy, policy_revision_id: run.policy_revision_id }),
    getTransition: () =>
      Promise.resolve({
        revision: 0,
        status: 'not_started',
        started_at: null,
        updated_at: null,
        tax_facts_locked: false,
        planning_block_reason: null,
        provisional: null,
      }),
    getActiveOptimizerOperation: () => Promise.resolve({ starts_available: true, operation: null }),
    createRun: async ({ request_id, mode }) => {
      if (mode !== run.mode) return noNetwork();
      operationId = request_id;
      return { operation_id: request_id, status_url: operationUrl(request_id) };
    },
    getOptimizerOperation: async (id): Promise<OptimizerOperationResponse> => {
      if (id !== operationId) return noNetwork();
      return {
        operation_id: id,
        status_url: operationUrl(id),
        kind: 'fresh',
        status: 'completed',
        stage: null,
        mode: run.mode,
        proposed_trade_date: run.proposed_trade_date!,
        source_run_id: null,
        result_run_id: run.run_id,
        basket_revision: run.basket_revision,
        outcome:
          run.optimizer_metrics?.optimizer_status === 'search_incomplete'
            ? 'validated_with_omissions'
            : 'validated',
        reason: null,
        message: null,
        details: null,
      };
    },
    getActivity: (query) => {
      const items = query?.event_type === 'production_optimizer_run' ? events : [];
      return Promise.resolve({ items, total: items.length, offset: 0, limit: 25 });
    },
    getRecommendations: async (id, revision) => {
      const saved = comparisons.find((plan) => plan.run_id === id);
      if (saved && revision === saved.basket_revision) return saved;
      return id === run.run_id &&
        (view === 'saved' ? revision === undefined : revision === run.basket_revision)
        ? run
        : noNetwork();
    },
  })(pinia);
  await router.push('/recommendations');
  await store.loadTransition();
  if (view === 'saved') {
    await store.openSavedRun(run.run_id);
  } else {
    store.optimizerMode = run.mode;
    await store.runOptimizer({ mode: run.mode });
    await store.observeOptimizer();
  }
  return { pinia, router };
}
