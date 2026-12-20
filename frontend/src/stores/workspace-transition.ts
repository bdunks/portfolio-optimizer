import { onScopeDispose, reactive, watch } from 'vue';
import { ApiError, type ApiClient } from '@/services/api';
import type {
  ManagedTransitionResponse,
  OptimizerRecommendationsResponse,
  TransitionEstimatePreviewInput,
  TransitionEstimatePreviewResponse,
  TransitionStartInput,
} from '@/types/api';

function requestError(error: unknown): ApiError {
  return error instanceof ApiError
    ? error
    : new ApiError(
        'unexpected_error',
        error instanceof Error ? error.message : 'The local request failed.',
      );
}

export function createWorkspaceTransition(
  client: ApiClient,
  context: () => {
    policyToken: string | null;
    syncGeneration: number | null;
    inputBlockReason: string | null;
    policyDraftDirty: boolean;
    busy: boolean;
    run: OptimizerRecommendationsResponse | null;
  },
  observeRevision: (revision: number) => void,
  refreshLocalInputs: () => Promise<void>,
) {
  const state = reactive({
    value: null as ManagedTransitionResponse | null,
    budgetPolicyToken: null as string | null,
    ready: false,
    loading: false,
    writing: false,
    previewing: false,
    readError: null as ApiError | null,
    writeError: null as ApiError | null,
    previewError: null as ApiError | null,
    preview: null as TransitionEstimatePreviewResponse | null,
    receipt: null as {
      identity: TransitionEstimatePreviewInput;
      revision: number;
      fitAtConfirmation: boolean;
    } | null,
    failedCount: null as { identity: TransitionEstimatePreviewInput; error: ApiError } | null,
  });
  let readSequence = 0;
  let previewSequence = 0;
  let historyEpoch = 0;
  let disposed = false;
  onScopeDispose(() => {
    disposed = true;
    readSequence += 1;
    previewSequence += 1;
    historyEpoch += 1;
  });

  function clearPreview() {
    previewSequence += 1;
    state.preview = null;
    state.previewError = null;
    state.previewing = false;
  }

  watch(context, clearPreview, { flush: 'sync' });

  function resetHistory() {
    historyEpoch += 1;
    clearPreview();
    state.receipt = null;
    state.failedCount = null;
  }

  async function load() {
    if (disposed || state.writing) return;
    const sequence = ++readSequence;
    const { policyToken } = context();
    state.loading = true;
    state.readError = null;
    try {
      const value = await client.getTransition();
      if (sequence !== readSequence) return;
      if (
        state.value?.revision !== value.revision ||
        state.value?.planning_block_reason !== value.planning_block_reason
      )
        clearPreview();
      state.value = value;
      state.budgetPolicyToken = policyToken;
      state.ready = true;
      observeRevision(value.revision);
    } catch (error) {
      if (sequence !== readSequence) return;
      clearPreview();
      state.ready = false;
      state.readError = requestError(error);
    } finally {
      if (sequence === readSequence) state.loading = false;
    }
  }

  function isBusy() {
    return disposed || !state.ready || state.loading || state.writing || context().busy;
  }

  function currentBudget() {
    const policyToken = context().policyToken;
    if (
      !state.ready ||
      state.loading ||
      state.writing ||
      !policyToken ||
      policyToken !== state.budgetPolicyToken
    )
      return null;
    return state.value?.provisional ?? null;
  }

  function evidenceBlockReason() {
    if (!state.ready || state.loading) return 'Verify the local transition status.';
    return (
      context().inputBlockReason ??
      (state.value?.provisional && !currentBudget()
        ? 'Refresh the transition budget against the current saved policy.'
        : null)
    );
  }

  function startBlockReason() {
    if (context().policyDraftDirty) return 'Save and review your edits before starting.';
    return (
      evidenceBlockReason() ??
      (isBusy() ? 'Wait for the current workspace action to finish.' : null)
    );
  }

  function hasCurrentAdvance() {
    const { receipt, value } = state;
    return (
      !!receipt &&
      value?.status === 'active' &&
      value.planning_block_reason === null &&
      receipt.revision === value.revision &&
      !evidenceBlockReason() &&
      currentBudget()?.budget.transition_id === receipt.identity.transition_id
    );
  }

  function canReview(identity: TransitionEstimatePreviewInput) {
    return (
      !isBusy() &&
      state.value?.status === 'active' &&
      state.value.planning_block_reason === null &&
      state.value.revision === identity.expected_transition_revision &&
      state.value.provisional?.budget.transition_id === identity.transition_id &&
      !context().inputBlockReason &&
      !!currentBudget()
    );
  }

  function matches(
    identity: TransitionEstimatePreviewInput,
    preview: TransitionEstimatePreviewResponse,
  ) {
    return (
      preview.run_id === identity.run_id &&
      preview.basket_revision === identity.basket_revision &&
      preview.transition_id === identity.transition_id &&
      preview.transition_revision === identity.expected_transition_revision
    );
  }

  async function preview(identity: TransitionEstimatePreviewInput) {
    if (!canReview(identity)) return;
    clearPreview();
    const sequence = previewSequence;
    state.previewing = true;
    try {
      const result = await client.previewTransitionEstimate(identity);
      if (sequence !== previewSequence || !canReview(identity)) return;
      if (
        !matches(identity, result) ||
        result.policy_save_token !== context().policyToken ||
        (result.later_full_sync_generation !== null &&
          result.later_full_sync_generation !== context().syncGeneration)
      ) {
        throw new ApiError(
          'stale_transition_preview',
          'Local evidence changed. Refresh the local workspace and review this basket again.',
        );
      }
      state.preview = result;
    } catch (error) {
      if (sequence === previewSequence) state.previewError = requestError(error);
    } finally {
      if (sequence === previewSequence) state.previewing = false;
    }
  }

  async function write(operation: () => Promise<void>, identity?: TransitionEstimatePreviewInput) {
    if (isBusy()) return;
    ++readSequence;
    const epoch = historyEpoch;
    if (identity) state.failedCount = null;
    clearPreview();
    state.writing = true;
    state.writeError = null;
    state.ready = false;
    try {
      await operation();
    } catch (error) {
      if (identity) {
        if (epoch === historyEpoch) state.failedCount = { identity, error: requestError(error) };
      } else {
        state.writeError = requestError(error);
      }
      if (!disposed) await refreshLocalInputs().catch(() => undefined);
    } finally {
      state.writing = false;
      // A lost response or conflict is not a receipt. Observe local state; never repost.
      await load();
    }
  }

  function start(input: TransitionStartInput) {
    const value = state.value;
    if (
      !value ||
      (value.status !== 'not_started' && value.status !== 'finished') ||
      input.expected_revision !== value.revision ||
      input.reviewed_policy_save_token !== context().policyToken ||
      startBlockReason()
    )
      return;
    return write(async () => {
      await client.startTransition(input);
    });
  }

  function change(action: 'pause' | 'resume' | 'finish', expectedRevision: number) {
    const value = state.value;
    if (
      !value ||
      value.revision !== expectedRevision ||
      (action === 'pause' && value.status !== 'active') ||
      (action === 'resume' &&
        (value.status !== 'paused' || value.planning_block_reason !== 'paused')) ||
      (action === 'finish' && !value.tax_facts_locked)
    )
      return;
    return write(async () => {
      await client.changeTransition(action, expectedRevision);
    });
  }

  function canConfirm(identity: TransitionEstimatePreviewInput) {
    const result = state.preview;
    return (
      !!result &&
      canReview(identity) &&
      matches(identity, result) &&
      result.policy_save_token === context().policyToken &&
      result.later_full_sync_generation !== null &&
      result.later_full_sync_generation === context().syncGeneration
    );
  }

  function count(identity: TransitionEstimatePreviewInput) {
    const reviewed = state.preview;
    const generation = reviewed?.later_full_sync_generation;
    if (!reviewed || generation == null || !canConfirm(identity)) return;
    const epoch = historyEpoch;
    return write(async () => {
      const result = await client.confirmTransitionEstimate({
        run_id: identity.run_id,
        basket_revision: identity.basket_revision,
        transition_id: identity.transition_id,
        expected_transition_revision: identity.expected_transition_revision,
        reviewed_policy_save_token: reviewed.policy_save_token,
        reviewed_full_sync_generation: generation,
      });
      if (
        result.transition_revision !== identity.expected_transition_revision + 1 ||
        result.provisional.budget.transition_id !== identity.transition_id
      ) {
        throw new ApiError(
          'transition_confirmation_mismatch',
          'The response did not identify the reviewed transition advance.',
        );
      }
      if (epoch === historyEpoch) {
        observeRevision(result.transition_revision);
        state.receipt = {
          identity,
          revision: result.transition_revision,
          fitAtConfirmation: result.counted_basket_fits_current_limits,
        };
      }
    }, identity);
  }

  return {
    currentBudget,
    evidenceBlockReason,
    startBlockReason,
    hasCurrentAdvance,
    isBusy,
    state,
    load,
    start,
    change,
    preview,
    canReview,
    canConfirm,
    count,
    clearPreview,
    resetHistory,
  };
}
