import { onScopeDispose, reactive } from 'vue';
import type { PolicyDocument, PolicyResponse, PolicyUpdateInput } from '../types/api';
import type { ApiError } from '../services/api';
import {
  createEmptyPolicyForm,
  policyDocumentToForm,
  type EditablePolicyForm,
} from '../pages/policy-form';

export type PolicyFieldError = {
  section: 'sleeves' | 'allowed_securities' | 'settings' | 'sector_drift';
  field: string;
  sleeve_key?: string;
  ticker?: string;
  message: string;
  code?: string;
};
export type PolicyEditorState = {
  form: EditablePolicyForm;
  initialized: boolean;
  dirty: boolean;
  saving: boolean;
  fieldErrors: PolicyFieldError[];
};
export type SavedPolicy = { policy: PolicyDocument; policyToken: string | null };

export function createWorkspacePolicyEditor(
  save: (payload: PolicyUpdateInput) => Promise<SavedPolicy>,
) {
  const state = reactive<PolicyEditorState>({
    form: createEmptyPolicyForm(),
    initialized: false,
    dirty: false,
    saving: false,
    fieldErrors: [],
  });

  function initialize(resource: (PolicyResponse & { policyToken: string | null }) | null): void {
    if (state.dirty || state.saving) return;
    const document = resource?.policy ?? resource?.defaults;
    if (!document) return;
    state.form = policyDocumentToForm(document);
    state.initialized = true;
    state.dirty = false;
    state.fieldErrors = [];
  }
  function markDirty(): void {
    if (state.saving) return;
    state.dirty = true;
    state.fieldErrors = [];
  }
  function setErrors(errors: PolicyFieldError[]): void {
    state.fieldErrors = errors;
  }
  async function savePolicy(payload: PolicyUpdateInput): Promise<boolean> {
    if (!state.initialized || state.saving) return false;
    state.saving = true;
    try {
      const result = await save(payload);
      state.form = policyDocumentToForm(result.policy);
      state.dirty = false;
      state.fieldErrors = [];
      return true;
    } catch (error) {
      const details = (error as ApiError | undefined)?.details;
      if (
        typeof details === 'object' &&
        details !== null &&
        'errors' in details &&
        Array.isArray(details.errors)
      ) {
        state.fieldErrors = details.errors.filter((item): item is PolicyFieldError => {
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
          return ['sleeves', 'allowed_securities', 'settings', 'sector_drift'].includes(
            item.section,
          );
        });
      }
      return false;
    } finally {
      state.saving = false;
    }
  }
  const beforeUnload = (event: BeforeUnloadEvent): void => {
    if (!state.dirty && !state.saving) return;
    event.preventDefault();
    event.returnValue = '';
  };
  if (typeof window !== 'undefined') window.addEventListener('beforeunload', beforeUnload);
  onScopeDispose(() => {
    if (typeof window !== 'undefined') window.removeEventListener('beforeunload', beforeUnload);
  });
  return { state, initialize, markDirty, setErrors, savePolicy };
}
