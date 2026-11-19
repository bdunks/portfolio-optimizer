import { computed, onScopeDispose, reactive, watch } from 'vue';
import { ApiError } from '../services/api';
import type {
  PolicyDefaultsResponse,
  PolicyDraftInput,
  PolicyResponse,
  PolicyRevisionResponse,
  PolicySettingsResponse,
  PolicyValidateResponse,
  PolicyValidationErrorResponse,
} from '../types/api';
import {
  createEmptyPolicyDraft,
  policyDraftSignature,
  policyDraftToPayload,
  revisionToDraft,
  type EditablePolicyDraft,
} from '../pages/policy-form';

export const POLICY_VALIDATION_DEBOUNCE_MS = 250;

export type PolicyEditorState = {
  draft: EditablePolicyDraft;
  sourceRevisionId: string | null;
  selectedRevisionId: string | null;
  revisionChoice: string;
  savedRevisionId: string | null;
  lastSavedRevision: PolicyRevisionResponse | null;
  baselineSignature: string;
  pendingRevisionId: string | null;
  pendingSave: boolean;
  pendingActivation: boolean;
  initialized: boolean;
  validating: boolean;
  validationValid: boolean;
  validationErrors: PolicyValidationErrorResponse[];
  validationRequestError: ApiError | null;
  validatedSignature: string | null;
};

export type PolicyEditorOperations = {
  saveDraft: (payload: PolicyDraftInput) => Promise<PolicyRevisionResponse>;
  activateRevision: (revisionId: string) => Promise<PolicyRevisionResponse>;
  validateDraft: (
    payload: PolicyDraftInput,
    options?: { signal?: AbortSignal },
  ) => Promise<PolicyValidateResponse>;
  getDefaults: () => Promise<PolicyDefaultsResponse>;
};

function asApiError(error: unknown): ApiError {
  if (error instanceof ApiError) return error;
  const message = error instanceof Error ? error.message : 'Policy validation failed';
  return new ApiError('unexpected_error', message);
}

export function createWorkspacePolicyEditor(operations: PolicyEditorOperations) {
  const state = reactive<PolicyEditorState>({
    draft: createEmptyPolicyDraft(),
    sourceRevisionId: null,
    selectedRevisionId: null,
    revisionChoice: '',
    savedRevisionId: null,
    lastSavedRevision: null,
    baselineSignature: '',
    pendingRevisionId: null,
    pendingSave: false,
    pendingActivation: false,
    initialized: false,
    validating: false,
    validationValid: false,
    validationErrors: [],
    validationRequestError: null,
    validatedSignature: null,
  });
  const signature = computed(() => policyDraftSignature(state.draft));
  const dirty = computed(() => state.initialized && signature.value !== state.baselineSignature);
  const syntaxIssues = computed(
    () => policyDraftToPayload(state.draft, state.sourceRevisionId).issues,
  );
  const validationErrors = computed(() => state.validationErrors);
  const validationCurrent = computed(
    () =>
      state.initialized &&
      state.validatedSignature === signature.value &&
      !state.validating &&
      state.validationRequestError === null,
  );
  const canActivate = computed(
    () =>
      state.initialized &&
      !dirty.value &&
      !!state.savedRevisionId &&
      validationCurrent.value &&
      state.validationValid &&
      syntaxIssues.value.length === 0 &&
      state.validationErrors.length === 0 &&
      (state.lastSavedRevision?.activation_errors?.length ?? 0) === 0 &&
      !state.pendingSave &&
      !state.pendingActivation,
  );

  let sourceEpoch = 0;
  let editGeneration = 0;
  let suppressValidationWatcher = false;
  let validationTimer: ReturnType<typeof setTimeout> | null = null;
  let validationSequence = 0;
  let validationAbortController: AbortController | null = null;
  let cachedDefaults: PolicySettingsResponse | null = null;
  let defaultsInFlight: Promise<PolicySettingsResponse | null> | null = null;
  let disposed = false;

  function withValidationWatcherSuppressed(operation: () => void): void {
    suppressValidationWatcher = true;
    try {
      operation();
    } finally {
      suppressValidationWatcher = false;
    }
  }

  function clearValidationTimer(): void {
    if (validationTimer !== null) {
      clearTimeout(validationTimer);
      validationTimer = null;
    }
  }

  function cancelPendingValidation(): void {
    clearValidationTimer();
    validationSequence += 1;
    if (validationAbortController) {
      validationAbortController.abort();
      validationAbortController = null;
    }
    state.validating = false;
  }

  async function executeValidation(): Promise<void> {
    if (disposed || !state.initialized) return;
    const converted = policyDraftToPayload(state.draft, state.sourceRevisionId);
    if (!converted.payload) {
      state.validating = false;
      state.validationValid = false;
      state.validationErrors = [];
      state.validationRequestError = null;
      state.validatedSignature = null;
      return;
    }

    const requestId = ++validationSequence;
    const targetSourceEpoch = sourceEpoch;
    const targetSignature = signature.value;
    const controller = new AbortController();
    validationAbortController = controller;
    state.validating = true;
    state.validationRequestError = null;

    try {
      const response = await operations.validateDraft(converted.payload, {
        signal: controller.signal,
      });
      if (
        disposed ||
        requestId !== validationSequence ||
        controller.signal.aborted ||
        targetSourceEpoch !== sourceEpoch ||
        targetSignature !== signature.value
      ) {
        return;
      }
      validationAbortController = null;
      state.validating = false;
      state.validationErrors = [...response.errors];
      state.validationValid = response.valid && response.errors.length === 0;
      state.validationRequestError = null;
      state.validatedSignature = targetSignature;
    } catch (error) {
      if (
        disposed ||
        requestId !== validationSequence ||
        controller.signal.aborted ||
        targetSourceEpoch !== sourceEpoch ||
        targetSignature !== signature.value
      ) {
        return;
      }
      validationAbortController = null;
      state.validating = false;
      state.validationErrors = [];
      state.validationValid = false;
      state.validatedSignature = null;
      state.validationRequestError = asApiError(error);
    }
  }

  function scheduleDebouncedValidation(): void {
    cancelPendingValidation();
    state.validatedSignature = null;
    state.validationValid = false;
    state.validationRequestError = null;
    const converted = policyDraftToPayload(state.draft, state.sourceRevisionId);
    if (!converted.payload) {
      state.validationErrors = [];
      return;
    }
    validationTimer = setTimeout(() => {
      validationTimer = null;
      void executeValidation();
    }, POLICY_VALIDATION_DEBOUNCE_MS);
  }

  function runValidationNow(): Promise<void> {
    cancelPendingValidation();
    state.validatedSignature = null;
    state.validationRequestError = null;
    return executeValidation();
  }

  watch(
    () => [state.sourceRevisionId, state.selectedRevisionId],
    () => {
      sourceEpoch += 1;
    },
    { flush: 'sync' },
  );

  function replaceDraft(next: EditablePolicyDraft): void {
    Object.assign(state.draft.settings, next.settings);
    state.draft.sleeves = next.sleeves;
    state.draft.allowedSecurities = next.allowedSecurities;
    state.draft.overrides = next.overrides;
    for (const key of Object.keys(state.draft.reassignments)) delete state.draft.reassignments[key];
    Object.assign(state.draft.reassignments, next.reassignments);
    for (const key of Object.keys(state.draft.reassignmentHoldings))
      delete state.draft.reassignmentHoldings[key];
    Object.assign(state.draft.reassignmentHoldings, next.reassignmentHoldings);
  }

  watch(
    signature,
    () => {
      editGeneration += 1;
    },
    { flush: 'sync' },
  );

  watch(
    [() => state.initialized, signature, () => state.sourceRevisionId],
    ([isInitialized]) => {
      if (!isInitialized || suppressValidationWatcher) return;
      scheduleDebouncedValidation();
    },
    { flush: 'sync' },
  );

  const blankNewDraftSignature = policyDraftSignature(createEmptyPolicyDraft());

  function isCleanBlankNewDraft(): boolean {
    return (
      !disposed &&
      state.initialized &&
      state.sourceRevisionId === null &&
      state.selectedRevisionId === null &&
      !dirty.value &&
      state.baselineSignature === blankNewDraftSignature &&
      !state.pendingSave &&
      !state.pendingActivation
    );
  }

  function applyDefaultsIfCleanBlankDraft(defaults: PolicySettingsResponse): void {
    if (!isCleanBlankNewDraft()) {
      return;
    }
    withValidationWatcherSuppressed(() => {
      replaceDraft(createEmptyPolicyDraft(defaults));
      state.baselineSignature = policyDraftSignature(state.draft);
      state.validationRequestError = null;
    });
    void runValidationNow();
  }

  function fetchAndApplyDefaults(): Promise<PolicySettingsResponse | null> {
    if (cachedDefaults) {
      applyDefaultsIfCleanBlankDraft(cachedDefaults);
      return Promise.resolve(cachedDefaults);
    }
    if (defaultsInFlight) return defaultsInFlight;
    const request = operations
      .getDefaults()
      .then((response) => {
        if (disposed) return null;
        cachedDefaults = response.settings;
        applyDefaultsIfCleanBlankDraft(response.settings);
        return response.settings;
      })
      .catch((error: unknown) => {
        if (isCleanBlankNewDraft()) {
          state.validationRequestError = asApiError(error);
          state.validationValid = false;
        }
        return null;
      })
      .finally(() => {
        if (defaultsInFlight === request) defaultsInFlight = null;
      });
    defaultsInFlight = request;
    return request;
  }

  function syncDefaults(defaults: PolicySettingsResponse | null | undefined): void {
    if (!defaults) return;
    cachedDefaults = defaults;
    if (state.initialized) applyDefaultsIfCleanBlankDraft(defaults);
  }

  function clearDraft(defaultsOverride?: PolicySettingsResponse | null): void {
    const effectiveDefaults = defaultsOverride ?? cachedDefaults;
    withValidationWatcherSuppressed(() => {
      replaceDraft(createEmptyPolicyDraft(effectiveDefaults));
      state.sourceRevisionId = null;
      state.selectedRevisionId = null;
      state.revisionChoice = '';
      state.savedRevisionId = null;
      state.lastSavedRevision = null;
      state.baselineSignature = policyDraftSignature(state.draft);
      state.pendingRevisionId = null;
      state.validationErrors = [];
      state.validationValid = false;
      state.validationRequestError = null;
      state.validatedSignature = null;
      state.initialized = true;
    });
    if (!effectiveDefaults) {
      cancelPendingValidation();
      void fetchAndApplyDefaults();
    } else {
      void runValidationNow();
    }
  }

  function loadRevision(revision: PolicyRevisionResponse): void {
    withValidationWatcherSuppressed(() => {
      replaceDraft(revisionToDraft(revision));
      state.sourceRevisionId = revision.id;
      state.selectedRevisionId = revision.id;
      state.revisionChoice = revision.id;
      state.savedRevisionId = revision.status === 'DRAFT' ? revision.id : null;
      state.lastSavedRevision = revision.status === 'DRAFT' ? revision : null;
      state.baselineSignature = policyDraftSignature(state.draft);
      state.pendingRevisionId = null;
      state.validationErrors =
        revision.status === 'DRAFT' && revision.activation_errors
          ? [...revision.activation_errors]
          : [];
      state.validationValid = false;
      state.validationRequestError = null;
      state.validatedSignature = null;
      state.initialized = true;
    });
    void runValidationNow();
  }

  function latestByRevisionNumber(revisions: readonly PolicyRevisionResponse[]) {
    return [...revisions].sort(
      (left, right) =>
        right.revision_number - left.revision_number ||
        right.created_at.localeCompare(left.created_at) ||
        right.id.localeCompare(left.id),
    )[0];
  }

  function initializeFromWorkspace(policy: PolicyResponse | null): void {
    if (policy?.defaults?.settings) {
      syncDefaults(policy.defaults.settings);
    }
    if (state.initialized || state.pendingSave || state.pendingActivation) return;
    const preferred = latestByRevisionNumber([
      ...(policy?.drafts ?? []),
      ...(policy?.active ? [policy.active] : []),
      ...(policy?.superseded ?? []),
    ]);
    if (preferred) loadRevision(preferred);
    else clearDraft(policy?.defaults?.settings ?? cachedDefaults);
  }

  function switchToRevision(
    revisionId: string,
    revisions: readonly PolicyRevisionResponse[],
  ): boolean {
    if (revisionId === '') {
      clearDraft();
      return true;
    }
    const revision = revisions.find((item) => item.id === revisionId);
    if (!revision) return false;
    loadRevision(revision);
    return true;
  }

  function requestRevisionChange(
    revisionId: string,
    revisions: readonly PolicyRevisionResponse[],
  ): 'loaded' | 'confirm' | 'unchanged' | 'blocked' | 'missing' {
    if (state.pendingSave || state.pendingActivation) {
      state.revisionChoice = state.selectedRevisionId ?? '';
      return 'blocked';
    }
    state.revisionChoice = revisionId;
    if (revisionId === (state.selectedRevisionId ?? '')) return 'unchanged';
    if (dirty.value) {
      state.pendingRevisionId = revisionId;
      state.revisionChoice = state.selectedRevisionId ?? '';
      return 'confirm';
    }
    const loaded = switchToRevision(revisionId, revisions);
    if (!loaded) {
      state.revisionChoice = state.selectedRevisionId ?? '';
      return 'missing';
    }
    return 'loaded';
  }

  function cancelRevisionChange(): void {
    if (state.pendingSave || state.pendingActivation) return;
    state.pendingRevisionId = null;
    state.revisionChoice = state.selectedRevisionId ?? '';
  }

  function discardAndLoadRevision(revisions: readonly PolicyRevisionResponse[]): boolean {
    if (state.pendingSave || state.pendingActivation || state.pendingRevisionId === null)
      return false;
    const pendingId = state.pendingRevisionId;
    return switchToRevision(pendingId, revisions);
  }

  function sameOverride(
    left: EditablePolicyDraft['overrides'][number] | undefined,
    right: EditablePolicyDraft['overrides'][number] | undefined,
  ): boolean {
    if (!left || !right) return left === right;
    return (
      left.ticker === right.ticker &&
      left.sleeve_key === right.sleeve_key &&
      (left.sub_sleeve_key ?? null) === (right.sub_sleeve_key ?? null)
    );
  }

  function reconcileSavedOverrides(
    submitted: EditablePolicyDraft['overrides'],
    current: EditablePolicyDraft['overrides'],
    returned: PolicyRevisionResponse['overrides'],
  ) {
    const submittedByTicker = new Map(submitted.map((override) => [override.ticker, override]));
    const currentByTicker = new Map(current.map((override) => [override.ticker, override]));
    const returnedTickers = new Set(returned.map((override) => override.ticker));
    const reconciled = returned.flatMap((serverOverride) => {
      const currentOverride = currentByTicker.get(serverOverride.ticker);
      const submittedOverride = submittedByTicker.get(serverOverride.ticker);
      return sameOverride(currentOverride, submittedOverride)
        ? [{ ...serverOverride }]
        : currentOverride
          ? [{ ...currentOverride }]
          : [];
    });
    for (const currentOverride of current) {
      if (
        !returnedTickers.has(currentOverride.ticker) &&
        !sameOverride(currentOverride, submittedByTicker.get(currentOverride.ticker))
      ) {
        reconciled.push({ ...currentOverride });
      }
    }
    return reconciled;
  }

  function reassignmentOverride(
    ticker: string,
    targetKey: string,
  ): EditablePolicyDraft['overrides'][number] | null {
    const target = state.draft.sleeves.find((sleeve) => sleeve.sleeve_key === targetKey);
    if (!target || target.enabled === false) return null;
    if (!target.parent_sleeve_key)
      return { ticker, sleeve_key: target.sleeve_key, sub_sleeve_key: null };
    const parent = state.draft.sleeves.find(
      (sleeve) => sleeve.sleeve_key === target.parent_sleeve_key,
    );
    if (!parent || parent.enabled === false) return null;
    return { ticker, sleeve_key: parent.sleeve_key, sub_sleeve_key: target.sleeve_key };
  }

  function applyChangedReassignments(
    submitted: EditablePolicyDraft,
    editedOverrideTickers: ReadonlySet<string>,
  ): void {
    for (const [sourceKey, targetKey] of Object.entries(state.draft.reassignments)) {
      if (!targetKey || submitted.reassignments[sourceKey] === targetKey) continue;
      for (const ticker of state.draft.reassignmentHoldings[sourceKey] ?? []) {
        if (
          submitted.overrides.some((override) => override.ticker === ticker) ||
          editedOverrideTickers.has(ticker)
        )
          continue;
        const override = reassignmentOverride(ticker, targetKey);
        if (!override) continue;
        const index = state.draft.overrides.findIndex((item) => item.ticker === ticker);
        if (index < 0) state.draft.overrides.push(override);
        else state.draft.overrides[index] = override;
      }
    }
  }

  function cloneDraft(draft: EditablePolicyDraft): EditablePolicyDraft {
    return JSON.parse(JSON.stringify(draft)) as EditablePolicyDraft;
  }

  async function saveDraft(allowSave = true): Promise<boolean> {
    if (!allowSave || state.pendingSave || state.pendingActivation) return false;
    const converted = policyDraftToPayload(state.draft, state.sourceRevisionId);
    if (!converted.payload) return false;
    const payload = converted.payload;
    const submitted = cloneDraft(state.draft);
    const submittedGeneration = editGeneration;
    const submittedSourceEpoch = sourceEpoch;
    state.pendingSave = true;
    try {
      const revision = await operations.saveDraft(payload);
      if (disposed || submittedSourceEpoch !== sourceEpoch) return true;

      const editedAfterSubmit = editGeneration !== submittedGeneration;

      withValidationWatcherSuppressed(() => {
        const currentOverrides = state.draft.overrides;
        const submittedOverridesByTicker = new Map(
          submitted.overrides.map((override) => [override.ticker, override]),
        );
        const currentOverridesByTicker = new Map(
          currentOverrides.map((override) => [override.ticker, override]),
        );
        const editedOverrideTickers = new Set(
          [...submittedOverridesByTicker.keys(), ...currentOverridesByTicker.keys()].filter(
            (ticker) =>
              !sameOverride(
                currentOverridesByTicker.get(ticker),
                submittedOverridesByTicker.get(ticker),
              ),
          ),
        );
        state.draft.overrides = reconcileSavedOverrides(
          submitted.overrides,
          currentOverrides,
          revision.overrides,
        );
        applyChangedReassignments(submitted, editedOverrideTickers);
        for (const [key, target] of Object.entries(submitted.reassignments)) {
          if (state.draft.reassignments[key] === target) {
            delete state.draft.reassignments[key];
            delete state.draft.reassignmentHoldings[key];
          }
        }
        for (const key of Object.keys(state.draft.reassignmentHoldings)) {
          if (!state.draft.reassignments[key]) delete state.draft.reassignmentHoldings[key];
        }
        const submittedBaseline = cloneDraft(submitted);
        submittedBaseline.overrides = revision.overrides.map((override) => ({ ...override }));
        submittedBaseline.reassignments = {};
        submittedBaseline.reassignmentHoldings = {};
        const exactSubmittedBaseline = policyDraftSignature(submittedBaseline);
        state.baselineSignature = editedAfterSubmit ? exactSubmittedBaseline : signature.value;
        state.sourceRevisionId = revision.id;
        state.selectedRevisionId = revision.id;
        state.revisionChoice = revision.id;
        state.savedRevisionId = revision.status === 'DRAFT' ? revision.id : null;
        state.lastSavedRevision = revision;
      });

      if (!editedAfterSubmit && revision.activation_errors != null) {
        cancelPendingValidation();
        state.validationErrors = [...revision.activation_errors];
        state.validationValid = revision.activation_errors.length === 0;
        state.validationRequestError = null;
        state.validatedSignature = signature.value;
      } else {
        void runValidationNow();
      }
      return true;
    } catch {
      return false;
    } finally {
      state.pendingSave = false;
    }
  }

  async function saveAndLoadRevision(
    revisions: readonly PolicyRevisionResponse[],
    allowSave = true,
  ): Promise<boolean> {
    const pendingId = state.pendingRevisionId;
    if (pendingId === null || !allowSave) return false;
    const didSave = await saveDraft(allowSave);
    if (!didSave || state.pendingRevisionId !== pendingId || dirty.value) return didSave;
    return discardAndLoadRevision(revisions);
  }

  async function activateSaved(): Promise<boolean> {
    if (!canActivate.value || !state.savedRevisionId) return false;
    const revisionId = state.savedRevisionId;
    const activationSourceEpoch = sourceEpoch;
    state.pendingActivation = true;
    try {
      const activated = await operations.activateRevision(revisionId);
      if (disposed || activationSourceEpoch !== sourceEpoch || state.savedRevisionId !== revisionId)
        return true;
      withValidationWatcherSuppressed(() => {
        state.lastSavedRevision = activated;
        state.savedRevisionId = null;
        state.sourceRevisionId = activated.id;
        state.selectedRevisionId = activated.id;
        state.revisionChoice = activated.id;
      });
      if (dirty.value) {
        void runValidationNow();
      } else {
        cancelPendingValidation();
        state.validationErrors = [];
        state.validationValid = true;
        state.validationRequestError = null;
        state.validatedSignature = signature.value;
      }
      return true;
    } catch {
      return false;
    } finally {
      state.pendingActivation = false;
    }
  }

  const beforeUnload = (event: BeforeUnloadEvent) => {
    if (!dirty.value && !state.pendingSave) return;
    event.preventDefault();
    event.returnValue = '';
  };
  if (typeof window !== 'undefined') {
    window.addEventListener('beforeunload', beforeUnload);
  }
  onScopeDispose(() => {
    disposed = true;
    cancelPendingValidation();
    if (typeof window !== 'undefined') {
      window.removeEventListener('beforeunload', beforeUnload);
    }
  });

  return {
    state,
    signature,
    dirty,
    syntaxIssues,
    validationErrors,
    validationCurrent,
    canActivate,
    initializeFromWorkspace,
    syncDefaults,
    requestRevisionChange,
    cancelRevisionChange,
    discardAndLoadRevision,
    saveDraft,
    saveAndLoadRevision,
    activateSaved,
    validateNow: runValidationNow,
  };
}
