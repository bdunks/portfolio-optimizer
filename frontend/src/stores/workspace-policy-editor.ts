import { onScopeDispose, reactive } from 'vue';
import type { PolicyResponse, PolicySaveResponse, PolicyUpdateInput } from '../types/api';
import type { ApiError } from '../services/api';
import {
  createEmptyPolicyForm,
  policyDocumentToForm,
  policyFormToPayload,
  samePolicyPayload,
  type EditablePolicyForm,
  type PolicyValidationErrorResponse,
} from '../pages/policy-form';

export type PolicyEditorState = {
  form: EditablePolicyForm;
  initialized: boolean;
  dirty: boolean;
  fieldErrors: PolicyValidationErrorResponse[];
  saveStatus: 'idle' | 'confirmed' | 'failed' | 'unconfirmed';
};

export function createWorkspacePolicyEditor(
  save: (payload: PolicyUpdateInput) => Promise<PolicySaveResponse>,
  isSaving: () => boolean,
) {
  const state = reactive<PolicyEditorState>({
    form: createEmptyPolicyForm(),
    initialized: false,
    dirty: false,
    fieldErrors: [],
    saveStatus: 'idle',
  });

  let baseline: PolicyUpdateInput | null = null;
  let loadedDocument: PolicyResponse['policy'] = null;

  function loadDocument(document: NonNullable<PolicyResponse['policy']>, keepDraft = false): void {
    const form = policyDocumentToForm(document);
    baseline = policyFormToPayload(form).payload;
    loadedDocument = document;
    if (!keepDraft || !state.initialized) state.form = form;
    state.initialized = true;
    updateDirty();
    state.fieldErrors = [];
  }
  function initialize(resource: PolicyResponse | null): void {
    if (state.dirty || isSaving()) return;
    const document = resource?.policy ?? resource?.defaults;
    if (!document || document === loadedDocument) return;
    loadDocument(document);
  }
  function updateDirty(): void {
    const { payload } = policyFormToPayload(state.form);
    state.dirty = !payload || !baseline || !samePolicyPayload(payload, baseline);
  }
  function markDirty(): void {
    if (isSaving() || isUnconfirmed()) return;
    updateDirty();
    state.saveStatus = 'idle';
    state.fieldErrors = [];
  }
  const isUnconfirmed = () => state.saveStatus === 'unconfirmed';
  function markUnconfirmed(): void {
    state.saveStatus = 'unconfirmed';
    state.dirty = true;
  }
  function reconcileReadback(resource: PolicyResponse): void {
    loadDocument(resource.policy ?? resource.defaults, true);
    state.saveStatus = 'idle';
  }
  async function savePolicy(payload: PolicyUpdateInput): Promise<boolean> {
    if (!state.initialized || !state.dirty || isSaving() || isUnconfirmed()) return false;
    state.fieldErrors = [];
    try {
      const result = await save(payload);
      loadDocument(result.policy);
      state.saveStatus = 'confirmed';
      return true;
    } catch (error) {
      if (isUnconfirmed()) return false;
      state.saveStatus = 'failed';
      const details = (error as ApiError | undefined)?.details;
      if (
        typeof details === 'object' &&
        details !== null &&
        'errors' in details &&
        Array.isArray(details.errors)
      ) {
        state.fieldErrors = details.errors.filter((item): item is PolicyValidationErrorResponse => {
          if (
            typeof item !== 'object' ||
            item === null ||
            !('message' in item) ||
            typeof item.message !== 'string' ||
            !('section' in item) ||
            !('field' in item) ||
            typeof item.field !== 'string' ||
            typeof item.section !== 'string'
          )
            return false;
          return ['sleeves', 'allowed_securities', 'settings'].includes(item.section);
        });
      }
      return false;
    }
  }
  const beforeUnload = (event: BeforeUnloadEvent): void => {
    if (!state.dirty && !isSaving()) return;
    event.preventDefault();
    event.returnValue = '';
  };
  if (typeof window !== 'undefined') window.addEventListener('beforeunload', beforeUnload);
  onScopeDispose(() => {
    if (typeof window !== 'undefined') window.removeEventListener('beforeunload', beforeUnload);
  });
  return {
    state,
    initialize,
    markDirty,
    isUnconfirmed,
    markUnconfirmed,
    reconcileReadback,
    savePolicy,
  };
}
