import { onScopeDispose, reactive } from 'vue';
import type { PolicyResponse, PolicySaveResponse, PolicyUpdateInput } from '../types/api';
import type { ApiError } from '../services/api';
import {
  createEmptyPolicyForm,
  policyDocumentToForm,
  type EditablePolicyForm,
} from '../pages/policy-form';

export type PolicyFieldError = {
  section: 'sleeves' | 'allowed_securities' | 'settings';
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
  fieldErrors: PolicyFieldError[];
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
  });

  function initialize(resource: PolicyResponse | null): void {
    if (state.dirty || isSaving()) return;
    const document = resource?.policy ?? resource?.defaults;
    if (!document) return;
    state.form = policyDocumentToForm(document);
    state.initialized = true;
    state.dirty = false;
    state.fieldErrors = [];
  }
  function markDirty(): void {
    if (isSaving()) return;
    state.dirty = true;
    state.fieldErrors = [];
  }
  function setErrors(errors: PolicyFieldError[]): void {
    state.fieldErrors = errors;
  }
  async function savePolicy(payload: PolicyUpdateInput): Promise<boolean> {
    if (!state.initialized || isSaving()) return false;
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
  return { state, initialize, markDirty, setErrors, savePolicy };
}
