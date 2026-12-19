import type { ShallowRef } from 'vue';
import { ApiError, type ApiClient } from '../../services/api';
import type {
  OptimizerRecommendationsResponse,
  OptimizerSelectionInput,
  OptimizerRunInput,
} from '../../types/api';
import type { WorkspaceAction } from '../../stores/workspace-store';

type RunView = 'current' | 'saved' | 'stale' | null;
type ReviewMutation = 'recalculateSelection';
type Perform = <T>(action: WorkspaceAction, operation: () => Promise<T>) => Promise<T>;
type RunContext = { runId: string; replacementGeneration: number; reviewGeneration: number };

export type WorkspaceReviewState = {
  currentRunView: RunView;
  reviewMutationCount: number;
  observedSourceGeneration: number | null;
};

type ControllerOptions = {
  client: ApiClient;
  currentRun: ShallowRef<OptimizerRecommendationsResponse | null>;
  state: WorkspaceReviewState;
  perform: Perform;
};

export function createWorkspaceReviewController({
  client,
  currentRun,
  state,
  perform,
}: ControllerOptions) {
  let replacementGeneration = 0;
  let reviewGeneration = 0;
  let highestObservedSourceGeneration: number | null = null;
  let observedActivePolicyRevision: string | null = null;
  let activePolicyObservationKnown = false;
  let reviewQueue: Promise<void> = Promise.resolve();

  function resetCurrentRun(): void {
    currentRun.value = null;
    state.currentRunView = null;
  }

  function clearCurrentRun(): void {
    replacementGeneration += 1;
    reviewGeneration += 1;
    resetCurrentRun();
  }

  function markCurrentRunStale(): void {
    if (!currentRun.value || state.currentRunView !== 'current') return;
    state.currentRunView = 'stale';
    reviewGeneration += 1;
  }

  function observeSourceGeneration(generation: number | null): void {
    if (
      generation !== null &&
      highestObservedSourceGeneration !== null &&
      generation < highestObservedSourceGeneration
    ) {
      return;
    }
    state.observedSourceGeneration = generation;
    if (generation !== null) {
      highestObservedSourceGeneration = Math.max(
        highestObservedSourceGeneration ?? generation,
        generation,
      );
    }
    if (generation === null) {
      markCurrentRunStale();
      return;
    }
    const run = currentRun.value;
    if (run && run.source_generation !== generation) markCurrentRunStale();
  }

  let observedPricesUpdatedAt: string | null | undefined;
  function observePricesUpdatedAt(updatedAt: string | null): void {
    observedPricesUpdatedAt = updatedAt;
    const run = currentRun.value;
    if (run && (run.prices_updated_at ?? null) !== updatedAt) markCurrentRunStale();
  }

  function observeActivePolicyRevision(revisionId: string | null): void {
    activePolicyObservationKnown = true;
    observedActivePolicyRevision = revisionId;
    const run = currentRun.value;
    if (run && run.policy_revision_id !== revisionId) markCurrentRunStale();
  }

  function replacementMatchesObservedResources(run: OptimizerRecommendationsResponse): boolean {
    return (
      (state.observedSourceGeneration === null ||
        run.source_generation === state.observedSourceGeneration) &&
      (observedPricesUpdatedAt === undefined ||
        (run.prices_updated_at ?? null) === observedPricesUpdatedAt) &&
      (!activePolicyObservationKnown || run.policy_revision_id === observedActivePolicyRevision)
    );
  }

  function runOptimizer(input: OptimizerRunInput = {}): Promise<OptimizerRecommendationsResponse> {
    const sequence = ++replacementGeneration;
    reviewGeneration += 1;
    resetCurrentRun();
    return perform('runOptimizer', async () => {
      const result = await client.createRun(input);
      if (sequence === replacementGeneration) {
        currentRun.value = result;
        state.currentRunView = replacementMatchesObservedResources(result) ? 'current' : 'stale';
        if (state.currentRunView === 'stale') reviewGeneration += 1;
      }
      return result;
    });
  }

  function openSavedRun(runId: string): Promise<OptimizerRecommendationsResponse> {
    const sequence = ++replacementGeneration;
    reviewGeneration += 1;
    resetCurrentRun();
    return perform('openSavedRun', async () => {
      const recommendations = await client.getRecommendations(runId);
      if (recommendations.run_id !== runId) {
        throw new ApiError(
          'run_id_mismatch',
          'The API returned recommendations for a different run',
        );
      }
      if (sequence === replacementGeneration) {
        currentRun.value = recommendations;
        state.currentRunView = 'saved';
      }
      return recommendations;
    });
  }

  function assertMutationContext(context: RunContext): void {
    if (
      context.replacementGeneration !== replacementGeneration ||
      context.reviewGeneration !== reviewGeneration ||
      currentRun.value?.run_id !== context.runId ||
      state.currentRunView !== 'current'
    ) {
      throw new ApiError(
        'run_context_changed',
        'The run changed before this review update could be confirmed',
      );
    }
  }

  function mutationContextIsCurrent(context: RunContext): boolean {
    return (
      context.replacementGeneration === replacementGeneration &&
      context.reviewGeneration === reviewGeneration &&
      currentRun.value?.run_id === context.runId &&
      state.currentRunView === 'current'
    );
  }
  function enqueueReviewMutation(
    action: ReviewMutation,
    runId: string,
    request: () => Promise<OptimizerRecommendationsResponse>,
    apply: (result: OptimizerRecommendationsResponse) => void,
  ): Promise<OptimizerRecommendationsResponse> {
    const context: RunContext = { runId, replacementGeneration, reviewGeneration };
    state.reviewMutationCount += 1;
    const queued = reviewQueue.then(() =>
      perform(action, async () => {
        assertMutationContext(context);
        let result: OptimizerRecommendationsResponse;
        try {
          result = await request();
        } catch (error) {
          if (
            error instanceof ApiError &&
            error.status === 409 &&
            (error.code === 'stale_run_source' || error.code === 'stale_optimizer_input') &&
            mutationContextIsCurrent(context)
          ) {
            markCurrentRunStale();
          }
          throw error;
        }
        if (result.run_id !== runId) {
          throw new ApiError('run_id_mismatch', 'The API returned a different review run');
        }
        assertMutationContext(context);
        apply(result);
        return result;
      }),
    );
    reviewQueue = queued.then(
      () => undefined,
      () => undefined,
    );
    return queued.finally(() => {
      state.reviewMutationCount -= 1;
    });
  }

  function recalculateSelection(
    selection: OptimizerSelectionInput,
  ): Promise<OptimizerRecommendationsResponse> {
    const runId = currentRun.value?.run_id;
    if (!runId) {
      return Promise.reject(
        new ApiError('no_current_run', 'Open or create a run before changing its selection'),
      );
    }
    const requestBody: OptimizerSelectionInput = {
      selected_group_ids: [...(selection.selected_group_ids ?? [])],
    };
    return enqueueReviewMutation(
      'recalculateSelection',
      runId,
      () => client.recalculateSelection(runId, requestBody),
      (result) => {
        currentRun.value = result;
      },
    );
  }

  return {
    observeSourceGeneration,
    observeActivePolicyRevision,
    observePricesUpdatedAt,
    markCurrentRunStale,
    runOptimizer,
    openSavedRun,
    clearCurrentRun,
    recalculateSelection,
  };
}
