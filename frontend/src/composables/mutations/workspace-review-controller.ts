import type { ShallowRef } from 'vue';
import { ApiError, type ApiClient } from '../../services/api';
import type {
  OptimizerOperationAccepted,
  OptimizerOperationResponse,
  OptimizerRecommendationsResponse,
  OptimizerRunInput,
} from '../../types/api';
import type { WorkspaceAction } from '../../stores/workspace-store';
import { hasValidRunLinkage } from '../../pages/recommendations-state';

type RunView = 'current' | 'saved' | 'stale' | null;
type Perform = <T>(action: WorkspaceAction, operation: () => Promise<T>) => Promise<T>;
type SelectionIntent = { selected_group_ids: string[] };
const rememberedRequest = 'portfolio-optimizer-operation-id';

function loadRemembered(): string | null {
  try {
    return globalThis.localStorage.getItem(rememberedRequest);
  } catch {
    return null;
  }
}

function remember(id: string): void {
  try {
    globalThis.localStorage.setItem(rememberedRequest, id);
  } catch {
    // The active-operation endpoint still supports reconnect without storage.
  }
}

function forget(id: string): void {
  try {
    if (loadRemembered() === id) globalThis.localStorage.removeItem(rememberedRequest);
  } catch {
    // Storage is not required for local operation ownership.
  }
}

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
  let poll: ReturnType<typeof setTimeout> | undefined;
  let rememberedInMemory: string | null = null;
  const rememberedOperation = () => loadRemembered() ?? rememberedInMemory;
  let starting: {
    id: string;
    action: 'runOptimizer' | 'recalculateSelection';
    retire: (result: OptimizerOperationAccepted | ApiError) => void;
    retired: ApiError | null;
  } | null = null;

  function retireStart(id: string, result: OptimizerOperationAccepted | ApiError): void {
    if (starting?.id !== id) return;
    const { action, retire } = starting;
    if (result instanceof ApiError) starting.retired = result;
    starting = null;
    dismissActionError(action);
    retire(result);
  }

  function invalidateObservation(): number {
    clearTimeout(poll);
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
      rememberedInMemory = id;
      remember(id);
    }
  }

  function release(id: string): void {
    forget(id);
    if (rememberedInMemory === id) rememberedInMemory = null;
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
    rememberedInMemory = null;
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
    if (response.operation_id !== id) {
      throw new ApiError(
        'operation_id_mismatch',
        'The API returned a different optimizer operation',
      );
    }
    state.operation = response;
    state.canStopTrackingOptimizer = false;
    state.operationUnknown = false;
    state.operationNotice = null;
    if (operationIsActive(response)) {
      poll = setTimeout(() => void pollOperation(id, version), 650);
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
      if (
        response.kind === 'selection' &&
        (!replacementMatchesObservedResources(result) ||
          (response.outcome !== 'validated' && response.outcome !== 'no_beneficial_trades') ||
          result.run_id !== response.source_run_id ||
          result.mode !== response.mode ||
          result.proposed_trade_date !== response.proposed_trade_date ||
          result.constraints_satisfied !== true ||
          !hasValidRunLinkage(result) ||
          (previous?.run_id === runId &&
            (state.currentRunView === 'stale' ||
              revision <= previous.basket_revision ||
              result.mode !== previous.mode ||
              result.input_fingerprint !== previous.input_fingerprint)))
      ) {
        release(id);
        markCurrentRunStale();
        state.operationNotice =
          'The selection result could not be confirmed as current. The last confirmed basket was not replaced.';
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
        state.currentRunView = replacementMatchesObservedResources(result) ? 'current' : 'stale';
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
    request: (id: string) => Promise<OptimizerOperationAccepted>,
  ): Promise<OptimizerOperationAccepted> {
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
      const recovery = Promise.withResolvers<OptimizerOperationAccepted | ApiError>();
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
        if (accepted.operation_id !== id) {
          throw new ApiError(
            'operation_id_mismatch',
            'The API returned a different optimizer operation',
          );
        }
        if (state.operationId === id) {
          state.operationUnknown = false;
          state.canStopTrackingOptimizer = false;
          if (!state.operationObserving) void pollOperation(id, invalidateObservation());
        }
        return accepted;
      } catch (error) {
        if (starting !== pending) throw pending.retired ?? error;
        const rejected =
          error instanceof ApiError &&
          (([400, 403, 404, 409, 422].includes(error.status ?? 0) &&
            error.code !== 'http_error' &&
            error.code !== 'invalid_json') ||
            error.code === 'optimizer_starts_unavailable');
        if (rejected && state.operationId === id && !state.operation) {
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

  function openSavedRun(runId: string): Promise<OptimizerRecommendationsResponse> {
    const sequence = ++savedReadSequence;
    return perform('openSavedRun', async () => {
      const recommendations = await client.getRecommendations(runId);
      if (recommendations.run_id !== runId) {
        throw new ApiError(
          'run_id_mismatch',
          'The API returned recommendations for a different run',
        );
      }
      if (sequence === savedReadSequence) {
        showOperationResult = false;
        currentRun.value = recommendations;
        state.currentRunView = 'saved';
      }
      return recommendations;
    });
  }

  function recalculateSelection({ selected_group_ids }: SelectionIntent) {
    const run = currentRun.value;
    if (!run || state.currentRunView !== 'current') {
      return Promise.reject(
        new ApiError('no_current_run', 'A current confirmed basket is required'),
      );
    }
    return start('recalculateSelection', (request_id) =>
      client.recalculateSelection(run.run_id, {
        request_id,
        basket_revision: run.basket_revision,
        selected_group_ids: [...selected_group_ids],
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
