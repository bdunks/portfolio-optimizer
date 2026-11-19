// @vitest-environment jsdom
import { flushPromises } from '@vue/test-utils';
import { effectScope } from 'vue';
import { afterEach, describe, expect, it, vi } from 'vitest';
import type {
  PolicyDefaultsResponse,
  PolicyDraftInput,
  PolicyResponse,
  PolicyRevisionResponse,
  PolicySettingsResponse,
  PolicyValidateResponse,
} from '../types/api';
import { policyDraftSignature } from '../pages/policy-form';
import {
  createWorkspacePolicyEditor,
  POLICY_VALIDATION_DEBOUNCE_MS,
} from './workspace-policy-editor';

const canonicalDefaults: PolicySettingsResponse = {
  short_term_tax_rate: null,
  long_term_tax_rate: null,
  st_loss_carryforward_usd: '0',
  lt_loss_carryforward_usd: '0',
  ytd_realized_st_usd: '0',
  ytd_realized_lt_usd: '0',
  target_retained_net_loss_usd: '3000.00',
  ordinary_income_deduction_limit_usd: '3000.00',
  carryforward_loss_discount_factor: '0.50',
  min_tlh_loss_pct: '3.0',
  min_tlh_loss_usd: '100.00',
  gain_budget_usd: '0',
  max_incremental_tax_cost_usd: null,
  st_gain_limit_usd: null,
  lt_gain_limit_usd: null,
  max_sell_tickers_per_batch: 10,
  max_sell_lots_per_batch: 20,
  max_total_orders_per_batch: 12,
  max_batch_turnover_pct: '5.0',
  max_sector_drift_pp: null,
  objective_band_weight: '1.0',
  objective_allocation_weight: '1.0',
  objective_tax_weight: '1.0',
  objective_cleanup_weight: '1.0',
};

const settings: PolicySettingsResponse = {
  short_term_tax_rate: '0.2500',
  long_term_tax_rate: null,
  st_loss_carryforward_usd: '0.00',
  lt_loss_carryforward_usd: '15.20',
  ytd_realized_st_usd: '-4.01',
  ytd_realized_lt_usd: '0.00',
  target_retained_net_loss_usd: '3000.00',
  ordinary_income_deduction_limit_usd: '3000.00',
  carryforward_loss_discount_factor: '0.5000',
  min_tlh_loss_pct: '3.0',
  min_tlh_loss_usd: '100.00',
  gain_budget_usd: null,
  max_incremental_tax_cost_usd: '25.00',
  st_gain_limit_usd: null,
  lt_gain_limit_usd: '100.00',
  max_sell_tickers_per_batch: 10,
  max_sell_lots_per_batch: 20,
  max_total_orders_per_batch: 12,
  max_batch_turnover_pct: '5.00',
  max_sector_drift_pp: null,
  objective_band_weight: '1.0',
  objective_allocation_weight: '1.0',
  objective_tax_weight: '1.0',
  objective_cleanup_weight: '1.0',
};

function revision(
  id: string,
  number: number,
  status: PolicyRevisionResponse['status'] = 'ACTIVE',
  overrides: PolicyRevisionResponse['overrides'] = [],
): PolicyRevisionResponse {
  return {
    id,
    revision_number: number,
    status,
    created_at: `2025-01-${String(number).padStart(2, '0')}T00:00:00Z`,
    activated_at: status === 'ACTIVE' ? '2025-01-01T00:00:00Z' : null,
    settings,
    sleeves: [
      {
        sleeve_key: `sleeve-${id}`,
        display_name: `Sleeve ${id}`,
        sort_order: 0,
        parent_sleeve_key: null,
        target_pct: '100.0000',
        drift_band_pp: '2.2500',
        is_direct_index_container: false,
        is_direct_index_sleeve: false,
        is_transition_destination: false,
        is_cash_sleeve: false,
        enabled: true,
      },
    ],
    allowed_securities: [],
    overrides,
    activation_errors: [],
  };
}

function policy(
  drafts: PolicyRevisionResponse[] = [],
  active: PolicyRevisionResponse | null = null,
  superseded: PolicyRevisionResponse[] = [],
  defaults: PolicySettingsResponse = canonicalDefaults,
): PolicyResponse {
  return { active, drafts, superseded, defaults: { settings: defaults } };
}

function scopedEditor(operations?: {
  saveDraft?: (payload: PolicyDraftInput) => Promise<PolicyRevisionResponse>;
  activateRevision?: (id: string) => Promise<PolicyRevisionResponse>;
  validateDraft?: (
    payload: PolicyDraftInput,
    options?: { signal?: AbortSignal },
  ) => Promise<PolicyValidateResponse>;
  getDefaults?: () => Promise<PolicyDefaultsResponse>;
}) {
  const scope = effectScope();
  let editor!: ReturnType<typeof createWorkspacePolicyEditor>;
  scope.run(() => {
    editor = createWorkspacePolicyEditor({
      saveDraft:
        operations?.saveDraft ?? (() => Promise.resolve(revision('saved-result', 20, 'DRAFT'))),
      activateRevision:
        operations?.activateRevision ?? ((id) => Promise.resolve(revision(id, 20, 'ACTIVE'))),
      validateDraft:
        operations?.validateDraft ?? (() => Promise.resolve({ valid: true, errors: [] })),
      getDefaults:
        operations?.getDefaults ?? (() => Promise.resolve({ settings: canonicalDefaults })),
    });
  });
  return { editor, dispose: () => scope.stop() };
}

function beforeUnloadEvent(): BeforeUnloadEvent {
  return new Event('beforeunload', { cancelable: true });
}

function deferred<T>() {
  let resolve!: (value: T) => void;
  let reject!: (reason?: unknown) => void;
  const promise = new Promise<T>((res, rej) => {
    resolve = res;
    reject = rej;
  });
  return { promise, resolve, reject };
}

afterEach(() => {
  vi.useRealTimers();
});

describe('workspace-owned policy editor', () => {
  it('initializes new policy drafts from canonical API defaults with dirty=false and zero syntax errors', async () => {
    const validateDraft = vi.fn(() =>
      Promise.resolve({
        valid: false,
        errors: [
          {
            code: 'missing_top_level_sleeves',
            message: 'At least one enabled top-level sleeve is required',
            section: 'sleeves' as const,
            field: 'sleeves',
            sleeve_key: null,
            ticker: null,
          },
        ],
      }),
    );
    const { editor, dispose } = scopedEditor({ validateDraft });

    editor.initializeFromWorkspace(policy([], null, [], canonicalDefaults));
    expect(editor.state.initialized).toBe(true);
    expect(editor.dirty.value).toBe(false);
    expect(editor.syntaxIssues.value).toEqual([]);
    expect(editor.state.draft.settings.gain_budget_usd).toBe('0');
    expect(editor.state.draft.settings.min_tlh_loss_pct).toBe('3.0');
    expect(editor.state.draft.settings.min_tlh_loss_usd).toBe('100.00');
    expect(editor.state.draft.settings.max_sell_tickers_per_batch).toBe('10');
    expect(editor.state.draft.settings.max_sector_drift_pp).toBeNull();

    await flushPromises();
    expect(validateDraft).toHaveBeenCalledTimes(1);
    expect(editor.validationErrors.value[0]?.code).toBe('missing_top_level_sleeves');
    expect(editor.canActivate.value).toBe(false);
    dispose();
  });

  it('fetches canonical defaults via getDefaults when workspace policy lacks defaults', async () => {
    const getDefaults = vi.fn(() => Promise.resolve({ settings: canonicalDefaults }));
    const validateDraft = vi.fn(() => Promise.resolve({ valid: true, errors: [] }));
    const { editor, dispose } = scopedEditor({ getDefaults, validateDraft });

    editor.initializeFromWorkspace(null);
    expect(getDefaults).toHaveBeenCalledTimes(1);
    await flushPromises();

    expect(editor.dirty.value).toBe(false);
    expect(editor.syntaxIssues.value).toEqual([]);
    expect(editor.state.draft.settings.target_retained_net_loss_usd).toBe('3000.00');
    expect(editor.state.draft.settings.gain_budget_usd).toBe('0');
    expect(validateDraft).toHaveBeenCalledTimes(1);
    dispose();
  });

  it('pre-populates canonical defaults when switching to + New Policy and discarding dirty edits', async () => {
    const source = revision('source', 1, 'ACTIVE');
    const validateDraft = vi.fn(() => Promise.resolve({ valid: true, errors: [] }));
    const { editor, dispose } = scopedEditor({ validateDraft });

    editor.initializeFromWorkspace(policy([], source));
    await flushPromises();

    expect(editor.requestRevisionChange('', [source])).toBe('loaded');
    expect(editor.dirty.value).toBe(false);
    expect(editor.syntaxIssues.value).toEqual([]);
    expect(editor.state.draft.settings.gain_budget_usd).toBe('0');
    expect(editor.state.draft.settings.min_tlh_loss_usd).toBe('100.00');

    expect(editor.requestRevisionChange(source.id, [source])).toBe('loaded');
    editor.state.draft.settings.min_tlh_loss_usd = '999.00';
    expect(editor.requestRevisionChange('', [source])).toBe('confirm');
    expect(editor.discardAndLoadRevision([source])).toBe(true);
    expect(editor.dirty.value).toBe(false);
    expect(editor.state.draft.settings.min_tlh_loss_usd).toBe('100.00');
    dispose();
  });

  it('debounces stateless /validate calls without calling saveDraft and cancels timers on dispose', async () => {
    vi.useFakeTimers();
    const saveDraft = vi.fn(() => Promise.resolve(revision('saved-result', 20, 'DRAFT')));
    const validateDraft = vi.fn<(payload: PolicyDraftInput) => Promise<PolicyValidateResponse>>(
      () => Promise.resolve({ valid: true, errors: [] }),
    );
    const { editor, dispose } = scopedEditor({ saveDraft, validateDraft });

    const source = revision('source', 1, 'ACTIVE');
    editor.initializeFromWorkspace(policy([], source));
    await flushPromises();
    expect(validateDraft).toHaveBeenCalledTimes(1);

    editor.state.draft.settings.min_tlh_loss_usd = '110.00';
    await vi.advanceTimersByTimeAsync(100);
    editor.state.draft.settings.min_tlh_loss_usd = '120.00';
    await vi.advanceTimersByTimeAsync(POLICY_VALIDATION_DEBOUNCE_MS - 1);
    expect(validateDraft).toHaveBeenCalledTimes(1);
    expect(saveDraft).not.toHaveBeenCalled();

    await vi.advanceTimersByTimeAsync(1);
    await flushPromises();
    expect(validateDraft).toHaveBeenCalledTimes(2);
    expect(validateDraft.mock.calls[1]?.[0].settings.min_tlh_loss_usd).toBe('120.00');
    expect(saveDraft).not.toHaveBeenCalled();

    editor.state.draft.settings.min_tlh_loss_usd = '130.00';
    dispose();
    await vi.advanceTimersByTimeAsync(POLICY_VALIDATION_DEBOUNCE_MS + 100);
    expect(validateDraft).toHaveBeenCalledTimes(2);
  });

  it('ignores stale out-of-order validation responses and aborts superseded requests', async () => {
    vi.useFakeTimers();
    const first = deferred<PolicyValidateResponse>();
    const second = deferred<PolicyValidateResponse>();
    const signals: Array<AbortSignal | undefined> = [];
    const validateDraft = vi
      .fn<
        (
          payload: PolicyDraftInput,
          options?: { signal?: AbortSignal },
        ) => Promise<PolicyValidateResponse>
      >()
      .mockImplementationOnce(async (_payload, options) => {
        signals.push(options?.signal);
        return Promise.resolve({ valid: true, errors: [] });
      })
      .mockImplementationOnce(async (_payload, options) => {
        signals.push(options?.signal);
        return first.promise;
      })
      .mockImplementationOnce(async (_payload, options) => {
        signals.push(options?.signal);
        return second.promise;
      });

    const { editor, dispose } = scopedEditor({ validateDraft });
    const source = revision('source', 1, 'DRAFT');
    editor.initializeFromWorkspace(policy([source]));
    await flushPromises();

    editor.state.draft.settings.min_tlh_loss_usd = '111.00';
    await vi.advanceTimersByTimeAsync(POLICY_VALIDATION_DEBOUNCE_MS);
    expect(editor.state.validating).toBe(true);

    editor.state.draft.settings.min_tlh_loss_usd = '222.00';
    expect(signals[1]?.aborted).toBe(true);
    await vi.advanceTimersByTimeAsync(POLICY_VALIDATION_DEBOUNCE_MS);
    expect(editor.state.validating).toBe(true);

    // Newer response resolves first.
    second.resolve({
      valid: false,
      errors: [
        {
          code: 'invalid_min_tlh_loss_usd',
          message: 'Newer validation error',
          section: 'settings',
          field: 'min_tlh_loss_usd',
          sleeve_key: null,
          ticker: null,
        },
      ],
    });
    await flushPromises();
    expect(editor.state.validating).toBe(false);
    expect(editor.validationErrors.value).toHaveLength(1);
    expect(editor.validationErrors.value[0]?.message).toBe('Newer validation error');

    // Older out-of-order response resolves late and must be ignored.
    first.resolve({
      valid: false,
      errors: [
        {
          code: 'stale_error',
          message: 'Stale error that must be ignored',
          section: 'settings',
          field: 'min_tlh_loss_usd',
          sleeve_key: null,
          ticker: null,
        },
      ],
    });
    await flushPromises();
    expect(editor.validationErrors.value).toHaveLength(1);
    expect(editor.validationErrors.value[0]?.message).toBe('Newer validation error');
    dispose();
  });

  it('keeps canActivate false while reverting an edit before debounce validation completes', async () => {
    vi.useFakeTimers();
    const validateDraft = vi.fn(() => Promise.resolve({ valid: true, errors: [] }));
    const { editor, dispose } = scopedEditor({ validateDraft });
    const draft = revision('draft-valid', 5, 'DRAFT');

    editor.initializeFromWorkspace(policy([draft]));
    await flushPromises();
    expect(editor.validationCurrent.value).toBe(true);
    expect(editor.canActivate.value).toBe(true);

    const originalLoss = editor.state.draft.settings.min_tlh_loss_usd;
    editor.state.draft.settings.min_tlh_loss_usd = '250.00';
    expect(editor.dirty.value).toBe(true);
    expect(editor.validationCurrent.value).toBe(false);
    expect(editor.canActivate.value).toBe(false);

    editor.state.draft.settings.min_tlh_loss_usd = originalLoss;
    expect(editor.dirty.value).toBe(false);
    expect(editor.validationCurrent.value).toBe(false);
    expect(editor.canActivate.value).toBe(false);

    await vi.advanceTimersByTimeAsync(POLICY_VALIDATION_DEBOUNCE_MS);
    await flushPromises();
    expect(editor.validationCurrent.value).toBe(true);
    expect(editor.canActivate.value).toBe(true);
    dispose();
  });

  it('applies in-flight canonical defaults after switching away from and back to + New Policy', async () => {
    const pendingDefaults = deferred<PolicyDefaultsResponse>();
    const getDefaults = vi.fn(() => pendingDefaults.promise);
    const validateDraft = vi.fn(() => Promise.resolve({ valid: true, errors: [] }));
    const source = revision('source', 1, 'ACTIVE');
    const { editor, dispose } = scopedEditor({ getDefaults, validateDraft });

    editor.initializeFromWorkspace(null);
    expect(getDefaults).toHaveBeenCalledTimes(1);

    expect(editor.requestRevisionChange(source.id, [source])).toBe('loaded');
    expect(editor.state.sourceRevisionId).toBe(source.id);

    expect(editor.requestRevisionChange('', [source])).toBe('loaded');
    expect(getDefaults).toHaveBeenCalledTimes(1);
    expect(editor.state.sourceRevisionId).toBeNull();

    pendingDefaults.resolve({ settings: canonicalDefaults });
    await flushPromises();

    expect(editor.dirty.value).toBe(false);
    expect(editor.state.draft.settings.min_tlh_loss_pct).toBe(canonicalDefaults.min_tlh_loss_pct);
    expect(editor.state.draft.settings.min_tlh_loss_usd).toBe(canonicalDefaults.min_tlh_loss_usd);
    expect(validateDraft).toHaveBeenCalledTimes(2);
    dispose();
  });

  it('surfaces transport/422 errors from /validate and blocks activation without stale valid=true', async () => {
    const validateDraft = vi
      .fn()
      .mockResolvedValueOnce({ valid: true, errors: [] })
      .mockRejectedValueOnce(new Error('422 payload invalid'));

    const draft = revision('draft-err', 5, 'DRAFT');
    const { editor, dispose } = scopedEditor({ validateDraft });
    editor.initializeFromWorkspace(policy([draft]));
    await flushPromises();
    expect(editor.state.validationValid).toBe(true);
    expect(editor.canActivate.value).toBe(true);

    await editor.validateNow();
    expect(editor.state.validationValid).toBe(false);
    expect(editor.state.validationRequestError?.message).toContain('422 payload invalid');
    expect(editor.canActivate.value).toBe(false);
    dispose();
  });

  it('selects the latest draft and ignores later refreshes', async () => {
    const { editor, dispose } = scopedEditor();
    const draft4 = revision('draft-4', 4, 'DRAFT');
    const draft11 = revision('draft-11', 11, 'DRAFT');
    editor.initializeFromWorkspace(policy([draft4, draft11], revision('active', 9)));
    await flushPromises();
    expect(editor.state.sourceRevisionId).toBe('draft-11');
    expect(editor.dirty.value).toBe(false);

    editor.state.draft.settings.min_tlh_loss_usd = '77.00';
    editor.initializeFromWorkspace(policy([revision('newly-returned', 100, 'DRAFT')], null));
    expect(editor.state.sourceRevisionId).toBe('draft-11');
    expect(editor.state.draft.settings.min_tlh_loss_usd).toBe('77.00');
    expect(editor.dirty.value).toBe(true);
    dispose();
  });

  it('selects the latest revision overall when active is newer than an older draft', async () => {
    const { editor, dispose } = scopedEditor();
    const olderDraft = revision('draft-5', 5, 'DRAFT');
    const newerActive = revision('active-7', 7, 'ACTIVE');
    const superseded = revision('superseded-6', 6, 'SUPERSEDED');
    editor.initializeFromWorkspace(policy([olderDraft], newerActive, [superseded]));
    await flushPromises();
    expect(editor.state.sourceRevisionId).toBe('active-7');
    expect(editor.state.selectedRevisionId).toBe('active-7');
    expect(editor.state.revisionChoice).toBe('active-7');
    expect(editor.dirty.value).toBe(false);
    dispose();
  });

  it('keeps a submitted snapshot baseline and later edits when a save resolves', async () => {
    let resolveSave!: (result: PolicyRevisionResponse) => void;
    let submittedPayload!: PolicyDraftInput;
    const { editor, dispose } = scopedEditor({
      saveDraft: vi.fn((payload) => {
        submittedPayload = payload;
        return new Promise<PolicyRevisionResponse>((resolve) => {
          resolveSave = resolve;
        });
      }),
    });
    const source = revision('source', 1);
    const other = revision('other', 2, 'DRAFT');
    editor.initializeFromWorkspace(policy([], source));
    await flushPromises();
    editor.state.draft.settings.min_tlh_loss_usd = '1.00';
    const submitted = JSON.parse(JSON.stringify(editor.state.draft)) as typeof editor.state.draft;
    const savePending = editor.saveDraft();
    expect(editor.state.pendingSave).toBe(true);

    editor.state.draft.settings.min_tlh_loss_usd = '2.00';
    editor.state.draft.sleeves[0]!.target_pct = '99.99999999999999999999';
    expect(editor.requestRevisionChange(other.id, [source, other])).toBe('blocked');
    expect(editor.state.sourceRevisionId).toBe(source.id);

    const authoritative = [{ ticker: 'AAPL', sleeve_key: 'server', sub_sleeve_key: null }];
    const saved = revision('saved-result', 3, 'DRAFT', authoritative);
    resolveSave(saved);
    expect(await savePending).toBe(true);

    expect(submittedPayload.source_revision_id).toBe(source.id);
    expect(submittedPayload.settings.min_tlh_loss_usd).toBe('1.00');
    expect(editor.state.sourceRevisionId).toBe(saved.id);
    expect(editor.state.draft.settings.min_tlh_loss_usd).toBe('2.00');
    expect(editor.state.draft.sleeves[0]?.target_pct).toBe('99.99999999999999999999');
    expect(editor.state.draft.overrides).toEqual(authoritative);
    submitted.overrides = authoritative;
    submitted.reassignments = {};
    expect(editor.state.baselineSignature).toBe(policyDraftSignature(submitted));
    expect(editor.dirty.value).toBe(true);
    expect(editor.state.pendingSave).toBe(false);
    dispose();
  });

  it('reconciles changed pending reassignment commands onto exact generated holding overrides', async () => {
    const pendingResolves: Array<(result: PolicyRevisionResponse) => void> = [];
    const submittedPayloads: PolicyDraftInput[] = [];
    const { editor, dispose } = scopedEditor({
      saveDraft: vi.fn((payload) => {
        submittedPayloads.push(payload);
        return new Promise<PolicyRevisionResponse>((resolve) => pendingResolves.push(resolve));
      }),
    });
    const source = revision('source', 1);
    editor.initializeFromWorkspace(policy([], source));
    await flushPromises();
    const baseSleeve = editor.state.draft.sleeves[0]!;
    editor.state.draft.sleeves = [
      { ...baseSleeve, sleeve_key: 'target-a', display_name: 'Target A' },
      { ...baseSleeve, sleeve_key: 'target-b', display_name: 'Target B' },
      { ...baseSleeve, sleeve_key: 'other', display_name: 'Other' },
    ];
    editor.state.draft.overrides = [
      { ticker: 'VTI', sleeve_key: 'other', sub_sleeve_key: null },
      { ticker: 'BND', sleeve_key: 'other', sub_sleeve_key: null },
    ];
    editor.state.draft.reassignments = { retired: 'target-a' };
    editor.state.draft.reassignmentHoldings = { retired: ['AAPL', 'MSFT', 'VTI'] };

    const firstSave = editor.saveDraft();
    expect(submittedPayloads[0]?.reassignments).toEqual({ retired: 'target-a' });
    editor.state.draft.reassignments.retired = 'target-b';
    editor.state.draft.overrides[1]!.sleeve_key = 'target-b';
    const firstOverrides = [
      { ticker: 'AAPL', sleeve_key: 'target-a', sub_sleeve_key: null },
      { ticker: 'MSFT', sleeve_key: 'target-a', sub_sleeve_key: null },
      { ticker: 'VTI', sleeve_key: 'other', sub_sleeve_key: null },
      { ticker: 'BND', sleeve_key: 'other', sub_sleeve_key: null },
    ];
    pendingResolves[0]!(revision('saved-a', 2, 'DRAFT', firstOverrides));
    expect(await firstSave).toBe(true);

    expect(editor.state.sourceRevisionId).toBe('saved-a');
    expect(editor.state.draft.reassignments).toEqual({ retired: 'target-b' });
    expect(editor.state.draft.overrides).toEqual([
      { ticker: 'AAPL', sleeve_key: 'target-b', sub_sleeve_key: null },
      { ticker: 'MSFT', sleeve_key: 'target-b', sub_sleeve_key: null },
      { ticker: 'VTI', sleeve_key: 'other', sub_sleeve_key: null },
      { ticker: 'BND', sleeve_key: 'target-b', sub_sleeve_key: null },
    ]);
    expect(editor.state.draft.reassignmentHoldings).toEqual({ retired: ['AAPL', 'MSFT', 'VTI'] });
    expect(editor.dirty.value).toBe(true);

    const secondSave = editor.saveDraft();
    expect(submittedPayloads[1]?.source_revision_id).toBe('saved-a');
    expect(submittedPayloads[1]?.overrides).toEqual(editor.state.draft.overrides);
    expect(submittedPayloads[1]?.reassignments).toEqual({ retired: 'target-b' });
    pendingResolves[1]!(
      revision('saved-b', 3, 'DRAFT', [
        { ticker: 'AAPL', sleeve_key: 'target-b', sub_sleeve_key: null },
        { ticker: 'MSFT', sleeve_key: 'target-b', sub_sleeve_key: null },
        { ticker: 'VTI', sleeve_key: 'other', sub_sleeve_key: null },
        { ticker: 'BND', sleeve_key: 'target-b', sub_sleeve_key: null },
      ]),
    );
    expect(await secondSave).toBe(true);
    expect(editor.state.draft.overrides).toEqual([
      { ticker: 'AAPL', sleeve_key: 'target-b', sub_sleeve_key: null },
      { ticker: 'MSFT', sleeve_key: 'target-b', sub_sleeve_key: null },
      { ticker: 'VTI', sleeve_key: 'other', sub_sleeve_key: null },
      { ticker: 'BND', sleeve_key: 'target-b', sub_sleeve_key: null },
    ]);
    expect(editor.state.draft.reassignments).toEqual({});
    expect(editor.state.draft.reassignmentHoldings).toEqual({});
    expect(editor.dirty.value).toBe(false);
    dispose();
  });

  it('does not overwrite edits made while activation is pending', async () => {
    let resolveActivation!: (result: PolicyRevisionResponse) => void;
    const draft = revision('draft', 5, 'DRAFT');
    const { editor, dispose } = scopedEditor({
      activateRevision: () =>
        new Promise<PolicyRevisionResponse>((resolve) => {
          resolveActivation = resolve;
        }),
    });
    editor.initializeFromWorkspace(policy([draft]));
    expect(editor.canActivate.value).toBe(false);
    await flushPromises();
    const originalBaseline = editor.state.baselineSignature;
    expect(editor.canActivate.value).toBe(true);
    const activationPending = editor.activateSaved();
    expect(editor.state.pendingActivation).toBe(true);
    editor.state.draft.settings.min_tlh_loss_usd = '9.00';

    resolveActivation({ ...draft, status: 'ACTIVE', activated_at: '2025-02-01T00:00:00Z' });
    expect(await activationPending).toBe(true);
    expect(editor.state.draft.settings.min_tlh_loss_usd).toBe('9.00');
    expect(editor.state.sourceRevisionId).toBe(draft.id);
    expect(editor.state.savedRevisionId).toBeNull();
    expect(editor.state.lastSavedRevision?.status).toBe('ACTIVE');
    expect(editor.state.baselineSignature).toBe(originalBaseline);
    expect(editor.dirty.value).toBe(true);
    expect(editor.state.pendingActivation).toBe(false);
    dispose();
  });

  it('supports explicit revision-switch cancel, discard, and save choices', async () => {
    const source = revision('source', 1);
    const target = revision('target', 2, 'DRAFT');
    const saved = revision('intermediate-save', 3, 'DRAFT');
    const { editor, dispose } = scopedEditor({ saveDraft: () => Promise.resolve(saved) });
    editor.initializeFromWorkspace(policy([], source));
    await flushPromises();

    editor.state.draft.settings.min_tlh_loss_usd = '1.00';
    expect(editor.requestRevisionChange(target.id, [source, target])).toBe('confirm');
    expect(editor.state.pendingRevisionId).toBe(target.id);
    editor.cancelRevisionChange();
    expect(editor.state.sourceRevisionId).toBe(source.id);
    expect(editor.state.draft.settings.min_tlh_loss_usd).toBe('1.00');
    expect(editor.state.pendingRevisionId).toBeNull();

    expect(editor.requestRevisionChange(target.id, [source, target])).toBe('confirm');
    expect(editor.discardAndLoadRevision([source, target])).toBe(true);
    expect(editor.state.sourceRevisionId).toBe(target.id);
    expect(editor.dirty.value).toBe(false);

    editor.state.draft.settings.min_tlh_loss_usd = '2.00';
    const next = revision('next', 4, 'DRAFT');
    expect(editor.requestRevisionChange(next.id, [target, next])).toBe('confirm');
    expect(await editor.saveAndLoadRevision([target, next])).toBe(true);
    expect(editor.state.sourceRevisionId).toBe(next.id);
    expect(editor.state.draft.settings.min_tlh_loss_usd).toBe(settings.min_tlh_loss_usd);
    expect(editor.dirty.value).toBe(false);
    dispose();
  });

  it('warns on beforeunload while dirty and releases the listener with the store scope', async () => {
    const { editor, dispose } = scopedEditor();
    const source = revision('source', 1);
    editor.initializeFromWorkspace(policy([], source));
    await flushPromises();
    const cleanUnload = beforeUnloadEvent();
    window.dispatchEvent(cleanUnload);
    expect(cleanUnload.defaultPrevented).toBe(false);

    editor.state.draft.settings.min_tlh_loss_usd = '1.00';
    const dirtyUnload = beforeUnloadEvent();
    window.dispatchEvent(dirtyUnload);
    expect(dirtyUnload.defaultPrevented).toBe(true);

    dispose();
    const afterDispose = beforeUnloadEvent();
    window.dispatchEvent(afterDispose);
    expect(afterDispose.defaultPrevented).toBe(false);
  });
});
