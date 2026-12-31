import { checkOperation, createOperationTracker, startRejected } from './operation-tracker';
import type { ShallowRef } from 'vue';
import { ApiError, type ApiClient } from '../../services/api';
import type {
  OperationAccepted,
  OptimizerOperationResponse,
  OptimizerRecommendationsResponse,
  OptimizerRunInput,
} from '../../types/api';
import type { WorkspaceAction } from '../../stores/workspace-store';
import { hasValidRunLinkage } from '../../pages/recommendations-state';

type RunView = 'current' | 'saved' | 'stale' | null;
type Perform = <T>(action: WorkspaceAction, operation: () => Promise<T>) => Promise<T>;
type SelectionIntent = { selected_group_ids: string[] };
export function operationIsActive(operation: OptimizerOperationResponse | null): boolean {
  return operation?.status === 'active' || operation?.status === 'stopping';
}

export type WorkspaceReviewState = {
  currentRunView: RunView;
  operation: OptimizerOperationResponse | null;
  operationId: string | null;
  operationUnknown: boolean;
  canStopTrackingOptimizer: boolean;
  optimizerStartsAvailable: boolean | null;
  operationNotice: string | null;
  operationObserving: boolean;
  observedSourceGeneration: number | null;
};

type ControllerOptions = {
  client: ApiClient;
  currentRun: ShallowRef<OptimizerRecommendationsResponse | null>;
  state: WorkspaceReviewState;
  perform: Perform;
  dismissActionError: (action: WorkspaceAction) => void;
};

export function createWorkspaceReviewController({
  client,
  currentRun,
  state,
  perform,
  dismissActionError,
}: ControllerOptions) {
  let savedReadSequence = 0;
  let highestObservedSourceGeneration: number | null = null;
  let observedActivePolicyRevision: string | null = null;
  let activePolicyObservationKnown = false;
  let observation = 0;
  let showOperationResult = true;
  let exposureGeneration = 0;
  let pinnedExposureGeneration = 0;
  const tracker = createOperationTracker('portfolio-optimizer-operation-id');
  const { rememberedOperation, remember, forget } = tracker;
  let starting: {
    id: string;
    action: 'runOptimizer' | 'recalculateSelection';
    retire: (result: OperationAccepted | ApiError) => void;
    retired: ApiError | null;
  } | null = null;

  function retireStart(id: string, result: OperationAccepted | ApiError): void {
    if (starting?.id !== id) return;
    const { action, retire } = starting;
    if (result instanceof ApiError) starting.retired = result;
    starting = null;
    dismissActionError(action);
    retire(result);
  }

  function invalidateObservation(): number {
    tracker.stop();
    return ++observation;
  }

  function track(id: string, explicit = false): void {
    if (state.operationId !== id) {
      state.operationId = id;
      state.operationUnknown = false;
      state.canStopTrackingOptimizer = false;
      state.operation = null;
      showOperationResult = explicit || state.currentRunView !== 'saved';
      pinnedExposureGeneration = explicit ? exposureGeneration : 0;
    }
    // A discovered active job can be observed without discarding a missing remembered ID.
    if (rememberedOperation() === null) {
      remember(id);
    }
  }

  function release(id: string): void {
    forget(id);
    const remembered = rememberedOperation();
    state.operationId = remembered === id ? null : remembered;
    state.operationUnknown = state.operationId !== null;
    state.canStopTrackingOptimizer = false;
    if (state.operationUnknown) {
      state.operation = null;
      state.operationNotice =
        'The earlier optimizer request is still unconfirmed. Observe to check again.';
    }
  }

  function stopTrackingOptimizer(): void {
    const id = state.operationId;
    if (!state.canStopTrackingOptimizer || id === null) return;
    invalidateObservation();
    state.operationObserving = false;
    retireStart(id, new ApiError('optimizer_tracking_stopped', 'Stopped tracking locally'));
    release(id);
    state.operation = null;
    state.operationNotice = 'Stopped tracking locally. This did not cancel any server work.';
  }

  function resetCurrentRun(): void {
    currentRun.value = null;
    state.currentRunView = null;
  }

  function clearCurrentRun(): void {
    savedReadSequence += 1;
    invalidateObservation();
    state.operationObserving = false;
    const remembered = rememberedOperation();
    const id = state.operationId ?? remembered;
    if (remembered !== null) forget(remembered);
    if (id !== null) {
      retireStart(
        remembered ?? id,
        new ApiError('optimizer_history_reset', 'Optimizer history was reset'),
      );
      release(id);
    }
    state.operation = null;
    state.operationNotice = null;
    resetCurrentRun();
  }

  function markCurrentRunStale(): void {
    if (!currentRun.value || state.currentRunView !== 'current') return;
    state.currentRunView = 'stale';
  }

  function invalidateExposure(): void {
    exposureGeneration += 1;
    markCurrentRunStale();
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

  let observedTransitionRevision: number | undefined;
  function observeTransitionRevision(revision: number): void {
    observedTransitionRevision = revision;
    if (
      currentRun.value &&
      currentRun.value.frozen_display_context?.transition_revision !== revision
    )
      markCurrentRunStale();
  }

  function replacementMatchesObservedResources(run: OptimizerRecommendationsResponse): boolean {
    return (
      pinnedExposureGeneration === exposureGeneration &&
      (state.observedSourceGeneration === null ||
        run.source_generation === state.observedSourceGeneration) &&
      (observedPricesUpdatedAt === undefined ||
        (run.prices_updated_at ?? null) === observedPricesUpdatedAt) &&
      (observedTransitionRevision === undefined ||
        run.frozen_display_context?.transition_revision === observedTransitionRevision) &&
      (!activePolicyObservationKnown || run.policy_revision_id === observedActivePolicyRevision)
    );
  }

  function operationReadFailed(id: string | null, error: unknown, noActive = false): void {
    if (
      error instanceof ApiError &&
      (error.code === 'optimizer_operation_not_found' || error.status === 409)
    ) {
      if (error.code === 'optimizer_operation_not_found' && id !== null) {
        state.operationUnknown = true;
        state.canStopTrackingOptimizer ||= noActive;
        state.operation = null;
        state.operationNotice =
          'The optimizer request is not visible yet. Its status is unknown; Observe or Cancel to check again.';
        return;
      }
      if (id) release(id);
      if (error.status === 409 && showOperationResult) markCurrentRunStale();
      state.operationNotice = error.message;
    } else {
      state.operationNotice = 'Connection lost; operation state unknown. Observe to reconnect.';
    }
  }

  async function receive(
    id: string,
    version: number,
    response: OptimizerOperationResponse,
  ): Promise<void> {
    if (version !== observation || state.operationId !== id) return;
    checkOperation(id, response);
    state.operation = response;
    state.canStopTrackingOptimizer = false;
    state.operationUnknown = false;
    state.operationNotice = null;
    if (operationIsActive(response)) {
      tracker.schedule(() => void pollOperation(id, version));
      return;
    }
    retireStart(id, { operation_id: id, status_url: response.status_url });
    if (response.status === 'stale' && showOperationResult) markCurrentRunStale();
    const { result_run_id: runId, basket_revision: revision } = response;
    if (
      response.status === 'completed' &&
      runId !== null &&
      revision !== null &&
      showOperationResult
    ) {
      const result = await client.getRecommendations(runId, revision);
      if (version !== observation || state.operationId !== id) return;
      const previous = currentRun.value;
      const fork =
        response.kind === 'selection' &&
        response.source_run_id !== null &&
        runId !== response.source_run_id;
      if (
        response.kind === 'selection' &&
        ((fork ? revision !== 1 : !replacementMatchesObservedResources(result)) ||
          (response.outcome !== 'validated' && response.outcome !== 'no_beneficial_trades') ||
          response.source_run_id === null ||
          result.mode !== response.mode ||
          result.proposed_trade_date !== response.proposed_trade_date ||
          result.constraints_satisfied !== true ||
          !hasValidRunLinkage(result) ||
          (previous?.run_id === response.source_run_id &&
            ((!fork &&
              (state.currentRunView === 'stale' || revision <= previous.basket_revision)) ||
              result.mode !== previous.mode ||
              result.input_fingerprint !== previous.input_fingerprint)))
      ) {
        release(id);
        if (!fork) markCurrentRunStale();
        state.operationNotice = fork
          ? 'The adjusted saved plan could not be verified. The original plan is still open.'
          : 'The selection result could not be confirmed as current. The last confirmed basket was not replaced.';
        return;
      }
      if (result.run_id !== runId || result.basket_revision !== revision) {
        throw new ApiError(
          'optimizer_basket_mismatch',
          'The API returned a different basket revision',
          {},
          null,
          409,
        );
      }
      if (showOperationResult) {
        currentRun.value = result;
        state.currentRunView = fork
          ? 'saved'
          : replacementMatchesObservedResources(result)
            ? 'current'
            : 'stale';
      }
    }
    release(id);
  }

  async function pollOperation(id: string, version: number, noActive = false): Promise<void> {
    try {
      await receive(id, version, await client.getOptimizerOperation(id));
    } catch (error) {
      if (version === observation) operationReadFailed(id, error, noActive);
    }
  }

  async function observeOptimizer(): Promise<void> {
    if (state.operationObserving) return;
    const version = invalidateObservation();
    state.operationObserving = true;
    try {
      const active = await client.getActiveOptimizerOperation();
      if (version !== observation) return;
      state.optimizerStartsAvailable = active.starts_available;
      if (active.operation) state.canStopTrackingOptimizer = false;
      const id =
        (state.operationUnknown ? active.operation?.operation_id : null) ??
        state.operationId ??
        rememberedOperation() ??
        active.operation?.operation_id ??
        null;
      if (id !== null) {
        track(id);
        if (active.operation?.operation_id === id) {
          await receive(id, version, active.operation);
        } else {
          await pollOperation(id, version, active.operation === null);
          if (
            version === observation &&
            (state.operationId === null || state.operationUnknown) &&
            active.operation
          ) {
            const activeId = active.operation.operation_id;
            track(activeId);
            await receive(activeId, version, active.operation);
          }
        }
      } else {
        state.operationNotice = null;
      }
    } catch (error) {
      if (version === observation) operationReadFailed(state.operationId, error);
    } finally {
      if (version === observation) state.operationObserving = false;
    }
  }

  async function cancelOptimizer(): Promise<void> {
    const id = state.operationId;
    if (!id || state.operation?.status === 'stopping') return;
    const version = invalidateObservation();
    state.operationObserving = true;
    try {
      await receive(id, version, await client.cancelOptimizerOperation(id));
    } catch (error) {
      if (version === observation) operationReadFailed(id, error);
    } finally {
      if (version === observation) state.operationObserving = false;
    }
  }

  async function start(
    action: 'runOptimizer' | 'recalculateSelection',
    request: (id: string) => Promise<OperationAccepted>,
  ): Promise<OperationAccepted> {
    return perform(action, async () => {
      if (state.optimizerStartsAvailable === false) {
        throw new ApiError(
          'optimizer_starts_unavailable',
          'Optimizer starts are currently unavailable',
        );
      }
      if (
        state.operationId !== null ||
        rememberedOperation() !== null ||
        state.operationObserving
      ) {
        throw new ApiError(
          'optimizer_operation_busy',
          'Observe or cancel the existing optimizer operation',
        );
      }
      const id = globalThis.crypto.randomUUID();
      const recovery = Promise.withResolvers<OperationAccepted | ApiError>();
      const pending = { id, action, retire: recovery.resolve, retired: null as ApiError | null };
      starting = pending;
      savedReadSequence += 1;
      invalidateObservation();
      track(id, true);
      state.operationNotice = null;
      try {
        const accepted = await Promise.race([request(id), recovery.promise]);
        if (pending.retired) throw pending.retired;
        if (accepted instanceof ApiError) {
          throw accepted;
        }
        if (starting !== pending) return accepted;
        checkOperation(id, accepted);
        if (state.operationId === id) {
          state.operationUnknown = false;
          state.canStopTrackingOptimizer = false;
          if (!state.operationObserving) void pollOperation(id, invalidateObservation());
        }
        return accepted;
      } catch (error) {
        if (starting !== pending) throw pending.retired ?? error;
        if (startRejected(error) && state.operationId === id && !state.operation) {
          release(id);
          if (error.code.startsWith('stale_')) markCurrentRunStale();
          if (error.code === 'optimizer_operation_busy') {
            state.operationNotice = 'Another optimizer operation is running. Observe to reconnect.';
          }
        } else {
          dismissActionError(action);
          if (state.operationId === id && !state.operation) operationReadFailed(id, error);
        }
        throw error;
      } finally {
        if (starting === pending) starting = null;
      }
    });
  }

  function runOptimizer(input: Omit<OptimizerRunInput, 'request_id'> = {}) {
    return start('runOptimizer', (request_id) => client.createRun({ ...input, request_id }));
  }

  function openSavedRun(
    runId: string,
    options: { expectedRevision?: number; isStillRequested?: () => boolean } = {},
  ): Promise<OptimizerRecommendationsResponse | null> {
    const sequence = ++savedReadSequence;
    const previousRun = currentRun.value;
    const stillRequested = () =>
      sequence === savedReadSequence &&
      currentRun.value === previousRun &&
      (options.isStillRequested?.() ?? true);
    return perform('openSavedRun', async () => {
      try {
        const recommendations = await client.getRecommendations(runId, options.expectedRevision);
        if (!stillRequested()) return null;
        if (recommendations.run_id !== runId) {
          throw new ApiError('run_id_mismatch', 'The API returned a different saved run');
        }
        const revision = recommendations.basket_revision;
        if (
          !Number.isSafeInteger(revision) ||
          revision < 1 ||
          (options.expectedRevision !== undefined && revision !== options.expectedRevision)
        ) {
          throw new ApiError('saved_revision_mismatch', 'The saved revision could not be verified');
        }
        showOperationResult = false;
        currentRun.value = recommendations;
        state.currentRunView = 'saved';
        return recommendations;
      } catch (error) {
        if (!stillRequested()) return null;
        throw error;
      }
    });
  }

  function recalculateSelection({ selected_group_ids }: SelectionIntent) {
    const run = currentRun.value;
    const saveAsNew = state.currentRunView === 'saved';
    if (!run || (!saveAsNew && state.currentRunView !== 'current')) {
      return Promise.reject(new ApiError('no_current_run', 'A confirmed basket is required'));
    }
    return start('recalculateSelection', (request_id) =>
      client.recalculateSelection(run.run_id, {
        request_id,
        basket_revision: run.basket_revision,
        selected_group_ids: [...selected_group_ids],
        ...(saveAsNew ? { save_as_new: true } : {}),
      }),
    );
  }

  return {
    observeSourceGeneration,
    observeActivePolicyRevision,
    observeTransitionRevision,
    observePricesUpdatedAt,
    invalidateExposure,
    runOptimizer,
    openSavedRun,
    clearCurrentRun,
    recalculateSelection,
    observeOptimizer,
    cancelOptimizer,
    stopTrackingOptimizer,
    dispose: invalidateObservation,
  };
}
