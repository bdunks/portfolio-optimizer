import { computed } from 'vue';
import type { useWorkspaceStore } from '@/stores/workspace-store';
import {
  selectWorkspaceReadiness,
  selectWorkspaceRunPresentation,
} from '@/stores/workspace-selectors';
import { hasValidRunLinkage, recommendationResult } from './recommendations-state';

export function useRecommendationPlan(store: ReturnType<typeof useWorkspaceStore>) {
  const currentRun = computed(() => store.currentRun);
  const runPresentation = computed(() => selectWorkspaceRunPresentation(store, currentRun.value));
  const workspaceReadiness = computed(() =>
    selectWorkspaceReadiness({
      health: store.health,
      portfolio: store.portfolio,
      activePolicy: store.activePolicy,
      resourceFreshness: store.resourceFreshness,
      resourceReadsPending: store.workspaceResourceLoadPending,
      syncPending:
        store.actionState.syncPortfolio.pending || store.actionState.refreshPrices?.pending,
      runPending: store.actionState.runOptimizer.pending,
      openSavedRunPending: store.actionState.openSavedRun.pending,
    }),
  );
  const planBusy = computed(
    () =>
      store.actionState.runOptimizer.pending ||
      store.optimizerOperationTracked ||
      store.actionState.recalculateSelection.pending,
  );
  const linkageValid = computed(() =>
    Boolean(currentRun.value && hasValidRunLinkage(currentRun.value)),
  );
  const canReviewPlan = computed(
    () =>
      linkageValid.value &&
      ['current', 'saved', 'pending', 'stale'].includes(runPresentation.value.state),
  );
  const showConfirmedMetrics = computed(() => canReviewPlan.value && !planBusy.value);
  const canChangeSelection = computed(
    () =>
      store.canChangeOptimizerSelection &&
      runPresentation.value.currentRunMatches &&
      store.currentRunView === 'current' &&
      !workspaceReadiness.value.unclassifiedHoldings &&
      !store.actionState.syncPortfolio.pending &&
      !planBusy.value &&
      !runPresentation.value.reviewMutationPending &&
      linkageValid.value,
  );
  const planTitle = computed(() => {
    if (!canReviewPlan.value) return 'Unverified plan';
    if (runPresentation.value.state === 'saved') return 'Saved plan';
    if (runPresentation.value.state === 'stale' || store.currentRunView === 'stale')
      return 'Stale plan';
    return planBusy.value ? 'Previous confirmed plan' : 'Current plan';
  });
  const planStatus = computed(() => {
    if (!canReviewPlan.value)
      return 'Run provenance or recommendation linkage could not be verified. Totals, order review and adjustments are unavailable. Reopen the plan from Activity or check Technical details.';
    if (planBusy.value)
      return 'The last confirmed revision is read-only while a request is unresolved. Plan totals and analysis are withheld.';
    if (runPresentation.value.state === 'saved')
      return 'Historical saved run · frozen API context · read-only. This is not the current portfolio plan.';
    if (runPresentation.value.state === 'stale')
      return 'This plan is stale and read-only. Returned values are not current portfolio recommendations.';
    return 'Current API-confirmed plan';
  });
  const result = computed(() => {
    const run = currentRun.value;
    if (!run) return null;
    const operation = store.optimizerOperation;
    const matched =
      store.currentRunView === 'current' &&
      operation?.status === 'completed' &&
      operation.result_run_id === run.run_id &&
      operation.basket_revision === run.basket_revision;
    return recommendationResult(run, matched ? operation.outcome : undefined);
  });
  return {
    currentRun,
    runPresentation,
    workspaceReadiness,
    planBusy,
    canReviewPlan,
    showConfirmedMetrics,
    canChangeSelection,
    planTitle,
    planStatus,
    result,
  };
}
