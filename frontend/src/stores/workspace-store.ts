import {
  computed,
  onScopeDispose,
  reactive,
  readonly,
  ref,
  shallowReactive,
  shallowRef,
  toRefs,
  type ShallowRef,
} from 'vue';
import { defineStore } from 'pinia';
import type {
  ActivityPageResponse,
  HealthResponse,
  LotPageResponse,
  OptimizerRecommendationsResponse,
  OptimizerRunInput,
  EtradeAuthStatusResponse,
  PolicyUpdateInput,
  SyncResponseDTO,
  WashSalesResponse,
} from '../types/api';
import {
  api,
  ApiError,
  type ApiClient,
  type ActivityQuery,
  type ExportFormat,
  type LotQuery,
  type PortfolioResponse,
} from '../services/api';
import type { ResourceFreshness, WorkspaceResourceFreshness } from '../types/workspace-resources';
import {
  createWorkspaceReviewController,
  type WorkspaceReviewState,
} from '../composables/mutations/workspace-review-controller';
import { createWorkspacePolicyEditor } from './workspace-policy-editor';
import { createWorkspaceTransition } from './workspace-transition';
import { selectWorkspaceReadiness } from './workspace-selectors';

const actionNames = [
  'loadHealth',
  'loadEtradeAuthStatus',
  'startEtradeAuth',
  'verifyEtradeAuth',
  'loadPortfolio',
  'loadLots',
  'loadWashSales',
  'loadActivity',
  'deleteActivity',
  'loadOverviewLotCount',
  'refreshWorkspace',
  'syncPortfolio',
  'refreshPrices',
  'runOptimizer',
  'openSavedRun',
  'recalculateSelection',

  'savePolicy',
  'exportRun',
] as const;

export type WorkspaceAction = (typeof actionNames)[number];
type ActionStatus = { pending: boolean; error: ApiError | null };
type PolicyData = Awaited<ReturnType<ApiClient['getPolicy']>>;
type Resource<T> = ShallowRef<{ data: T | null; freshness: ResourceFreshness }>;

const notLoaded = Object.freeze<ResourceFreshness>({ status: 'not-loaded', confirmedAt: null });

function resource<T>(): Resource<T> {
  return shallowRef({ data: null, freshness: notLoaded });
}

function confirm<T>(entry: Resource<T>, data: T): void {
  entry.value = { data, freshness: { status: 'fresh', confirmedAt: new Date().toISOString() } };
}

function fail<T>(entry: Resource<T>): void {
  const { data, freshness } = entry.value;
  entry.value = {
    data,
    freshness: { status: data === null ? 'error' : 'stale', confirmedAt: freshness.confirmedAt },
  };
}

function filterKey(filters: LotQuery | ActivityQuery): string {
  return JSON.stringify(filters, Object.keys(filters).sort());
}

function filteredEntry<T>(entries: Map<string, Resource<T>>, key: string): Resource<T> {
  const existing = entries.get(key);
  if (existing) return existing;
  const entry = resource<T>();
  entries.set(key, entry);
  return entry;
}

function asApiError(error: unknown): ApiError {
  if (error instanceof ApiError) return error;
  const message = error instanceof Error ? error.message : 'The action could not be completed';
  return new ApiError('unexpected_error', message);
}

export function createWorkspaceStore(client: ApiClient = api) {
  return defineStore('workspace', () => {
    const actionState = reactive(
      Object.fromEntries(
        actionNames.map((name) => [name, { pending: false, error: null }]),
      ) as Record<WorkspaceAction, ActionStatus>,
    );
    const actionSequence = new Map<WorkspaceAction, number>();
    const pendingCounts = new Map<WorkspaceAction, number>();
    const lotFilters = ref<LotQuery>({});
    const activityFilters = ref<ActivityQuery>({});
    const currentRun = shallowRef<OptimizerRecommendationsResponse | null>(null);
    const optimizerMode = ref<NonNullable<OptimizerRunInput['mode']>>('orders_20');
    const lastSync = shallowRef<SyncResponseDTO | null>(null);
    const etradeAuthStatus = shallowRef<EtradeAuthStatusResponse | null>(null);
    const reviewState = shallowReactive<WorkspaceReviewState>({
      currentRunView: null,
      operation: null,
      operationId: null,
      operationUnknown: false,
      canStopTrackingOptimizer: false,
      optimizerStartsAvailable: null,
      operationNotice: null,
      operationObserving: false,
      observedSourceGeneration: null,
    });
    const optimizerOperationTracked = computed(() => reviewState.operationId !== null);
    const optimizerOperationPending = computed(
      () => optimizerOperationTracked.value && !reviewState.operationUnknown,
    );
    const reviewMutationPending = computed(
      () => optimizerOperationPending.value && reviewState.operation?.kind === 'selection',
    );
    const optimizerControlsAvailable = computed(
      () =>
        reviewState.optimizerStartsAvailable === true &&
        !optimizerOperationTracked.value &&
        !reviewState.operationObserving &&
        !actionState.runOptimizer.pending &&
        !actionState.recalculateSelection.pending,
    );
    const canChangeOptimizerSelection = computed(
      () =>
        optimizerControlsAvailable.value &&
        Boolean(currentRun.value?.mode) &&
        transitionPlanningAvailable.value &&
        reviewState.currentRunView === 'current' &&
        !actionState.syncPortfolio.pending &&
        !actionState.refreshPrices.pending,
    );
    const proposedRunIsStale = computed(() => reviewState.currentRunView === 'stale');

    const healthResource = resource<HealthResponse>();
    const portfolioResource = resource<PortfolioResponse>();
    const policyResource = resource<PolicyData>();
    const washSalesResource = resource<WashSalesResponse>();
    const lotEntries = shallowReactive(new Map<string, Resource<LotPageResponse>>());
    const activityEntries = shallowReactive(new Map<string, Resource<ActivityPageResponse>>());
    const lotsResource = computed(() => lotEntries.get(filterKey(lotFilters.value)));
    const activityResource = computed(() => activityEntries.get(filterKey(activityFilters.value)));

    const health = computed(() => healthResource.value.data);
    const portfolio = computed(() => portfolioResource.value.data);
    const policy = computed(() => policyResource.value.data);
    const activePolicy = computed(() => {
      const document = policy.value?.policy;
      const token = policy.value?.policyToken;
      return document && token ? { ...document, id: token } : null;
    });
    const lots = computed(() => lotsResource.value?.value.data ?? null);
    const washSales = computed(() => washSalesResource.value.data);
    const activity = computed(() => activityResource.value?.value.data ?? null);
    const resourceFreshness = computed<WorkspaceResourceFreshness>(() => ({
      health: healthResource.value.freshness,
      portfolio: portfolioResource.value.freshness,
      policy: policyResource.value.freshness,
      lots: lotsResource.value?.value.freshness ?? notLoaded,
      washSales: washSalesResource.value.freshness,
      activity: activityResource.value?.value.freshness ?? notLoaded,
    }));
    const workspaceResourceLoadPending = computed(
      () => actionState.loadHealth.pending || actionState.loadPortfolio.pending,
    );
    const initialWorkspacePending = ref(false);
    let initialLoad: Promise<void> | null = null;
    let portfolioSequence = 0;
    let pendingActivityDeletion: Promise<void> | null = null;

    let etradeAuthRevision = 0;
    async function perform<T>(
      action: WorkspaceAction,
      operation: (isCurrent: () => boolean) => Promise<T>,
    ): Promise<T> {
      const sequence = (actionSequence.get(action) ?? 0) + 1;
      actionSequence.set(action, sequence);
      const isCurrent = () => actionSequence.get(action) === sequence;
      const status = actionState[action];
      pendingCounts.set(action, (pendingCounts.get(action) ?? 0) + 1);
      status.pending = true;
      status.error = null;
      try {
        return await operation(isCurrent);
      } catch (error) {
        if (isCurrent()) status.error = asApiError(error);
        throw error;
      } finally {
        const pending = (pendingCounts.get(action) ?? 1) - 1;
        pendingCounts.set(action, pending);
        status.pending = pending > 0;
      }
    }

    const review = createWorkspaceReviewController({
      client,
      currentRun,
      state: reviewState,
      perform,
      dismissActionError(action) {
        actionSequence.set(action, (actionSequence.get(action) ?? 0) + 1);
        actionState[action].error = null;
      },
    });
    onScopeDispose(review.dispose);

    const policyEditor = createWorkspacePolicyEditor(
      savePolicy,
      () => actionState.savePolicy.pending,
    );

    const transitionInputs = computed(() => {
      const policyToken =
        policyResource.value.freshness.status === 'fresh'
          ? (policy.value?.policyToken ?? null)
          : null;
      const current = portfolio.value;
      const syncGeneration =
        current?.status === 'ready' &&
        current.sync.complete &&
        portfolioResource.value.freshness.status === 'fresh' &&
        reviewState.observedSourceGeneration === current.sync.generation
          ? current.sync.generation
          : null;
      let inputBlockReason = null;
      if (
        policyResource.value.freshness.status !== 'fresh' ||
        portfolioResource.value.freshness.status !== 'fresh'
      ) {
        inputBlockReason = 'Saved policy or portfolio evidence is unverified.';
      } else if (!policyToken) {
        inputBlockReason = 'A current saved policy is required.';
      } else if (current?.status !== 'ready' || !current.sync.complete) {
        inputBlockReason = 'A complete published portfolio sync is required.';
      } else if (syncGeneration === null) {
        inputBlockReason =
          'The local portfolio does not match the latest observed sync generation.';
      }
      return { policyToken, syncGeneration, inputBlockReason };
    });
    const transition = createWorkspaceTransition(
      client,
      () => ({
        ...transitionInputs.value,
        policyDraftDirty: policyEditor.state.dirty,
        busy:
          actionState.syncPortfolio.pending ||
          actionState.refreshPrices.pending ||
          actionState.loadPortfolio.pending ||
          actionState.savePolicy.pending ||
          actionState.deleteActivity.pending ||
          optimizerOperationTracked.value ||
          reviewState.operationObserving ||
          actionState.runOptimizer.pending ||
          actionState.recalculateSelection.pending,
        run: currentRun.value,
      }),
      review.observeTransitionRevision,
      loadPortfolioAndPolicy,
    );

    async function reloadKnownTransition() {
      if (transition.state.value || transition.state.loading || transition.state.readError)
        await transition.load();
    }

    function load<T>(
      action: WorkspaceAction,
      entry: Resource<T>,
      request: () => Promise<T>,
      onAcceptedSuccess?: (data: T) => void,
    ): Promise<T> {
      return perform(action, async (isCurrent) => {
        let result: T;
        try {
          result = await request();
        } catch (error) {
          if (isCurrent()) fail(entry);
          throw error;
        }
        if (isCurrent()) {
          confirm(entry, result);
          onAcceptedSuccess?.(result);
        }
        return result;
      });
    }

    function loadPortfolioAndPolicy(): Promise<void> {
      const sequence = ++portfolioSequence;
      const isCurrent = () => sequence === portfolioSequence;
      return perform('loadPortfolio', async () => {
        const publishPolicy = (value: PolicyData) => {
          confirm(policyResource, value);
          review.observeActivePolicyRevision(value.policyToken);
        };
        const failPortfolio = () => {
          if (isCurrent()) fail(portfolioResource);
        };
        const failOpeningPolicyRead = () => {
          failPortfolio();
          if (!isCurrent()) return;
          const latestReadable = latestPolicy ?? policy.value;
          if (latestReadable) publishPolicy(latestReadable);
          fail(policyResource);
        };
        let latestPolicy: PolicyData | null = null;
        for (let attempt = 0; attempt < 2; attempt += 1) {
          if (!isCurrent()) return;
          let before: PolicyData;
          try {
            before = await client.getPolicy();
          } catch (error) {
            failOpeningPolicyRead();
            if (!isCurrent()) return;
            throw error;
          }
          let portfolioValue: PortfolioResponse;
          try {
            portfolioValue = await client.getPortfolio();
          } catch (error) {
            if (!isCurrent()) return;
            failPortfolio();
            publishPolicy(before);
            throw error;
          }
          let after: PolicyData;
          try {
            after = await client.getPolicy();
          } catch (error) {
            failPortfolio();
            if (!isCurrent()) return;
            publishPolicy(before);
            fail(policyResource);
            throw error;
          }
          latestPolicy = after;
          if (!isCurrent()) return;
          const bracketMatches =
            (before.policy === null &&
              after.policy === null &&
              before.policyToken === null &&
              after.policyToken === null) ||
            (before.policy !== null &&
              before.policy !== undefined &&
              after.policy !== null &&
              after.policy !== undefined &&
              typeof before.policyToken === 'string' &&
              before.policyToken.length > 0 &&
              before.policyToken === after.policyToken);
          if (bracketMatches) {
            // Publish both resources in one continuation only after the policy bracket matches.
            publishPolicy(after);
            confirm(portfolioResource, portfolioValue);
            review.observePricesUpdatedAt(
              portfolioValue.status === 'ready' ? (portfolioValue.prices_updated_at ?? null) : null,
            );
            review.observeSourceGeneration(
              portfolioValue.status === 'ready' && portfolioValue.sync.complete
                ? portfolioValue.sync.generation
                : null,
            );
            return;
          }
        }
        const terminalError = new Error('policy changed while loading portfolio; refresh');
        if (!isCurrent()) return;
        failPortfolio();
        if (latestPolicy) publishPolicy(latestPolicy);
        throw terminalError;
      });
    }

    function loadHealth() {
      return load('loadHealth', healthResource, () => client.getHealth());
    }

    function loadEtradeAuthStatus() {
      const revision = ++etradeAuthRevision;
      return perform('loadEtradeAuthStatus', async () => {
        const result = await client.getEtradeAuthStatus();
        if (revision === etradeAuthRevision) etradeAuthStatus.value = result;
        return result;
      });
    }

    function startEtradeAuth() {
      etradeAuthRevision += 1;
      return perform('startEtradeAuth', () => client.startEtradeAuth());
    }

    function verifyEtradeAuth(verifier: string) {
      const revision = ++etradeAuthRevision;
      return perform('verifyEtradeAuth', async () => {
        const result = await client.verifyEtradeAuth(verifier);
        if (revision === etradeAuthRevision) etradeAuthStatus.value = result;
        return result;
      });
    }

    function loadLots(query?: LotQuery) {
      if (query) lotFilters.value = { ...query };
      const filters = { ...lotFilters.value };
      return load(
        'loadLots',
        filteredEntry(lotEntries, filterKey(filters)),
        () => client.getLots(filters),
        (value) => review.observeSourceGeneration(value.source_generation),
      );
    }

    function loadWashSales() {
      return load('loadWashSales', washSalesResource, () => client.getWashSales());
    }

    function loadActivity(query?: ActivityQuery) {
      if (query) activityFilters.value = { ...query };
      const filters = { ...activityFilters.value };
      return load('loadActivity', filteredEntry(activityEntries, filterKey(filters)), () =>
        client.getActivity(filters),
      );
    }

    function deleteActivity(): Promise<void> {
      if (pendingActivityDeletion) return pendingActivityDeletion;
      const request = perform('deleteActivity', async () => {
        await client.deleteActivity();
        for (const action of [
          'loadActivity',
          'loadWashSales',
          'runOptimizer',
          'openSavedRun',
          'recalculateSelection',
        ] as const) {
          actionSequence.set(action, (actionSequence.get(action) ?? 0) + 1);
          actionState[action].error = null;
        }
        activityEntries.clear();
        activityFilters.value = {};
        const cachedWashSales = washSalesResource.value;
        if (cachedWashSales.data) {
          washSalesResource.value = {
            data: { ...cachedWashSales.data, proposed_restrictions: [] },
            freshness: {
              status: 'stale',
              confirmedAt: cachedWashSales.freshness.confirmedAt,
            },
          };
        }
        void loadWashSales().catch(() => undefined);
        review.clearCurrentRun();
        transition.resetHistory();
        await reloadKnownTransition();
      });
      pendingActivityDeletion = request.finally(() => {
        pendingActivityDeletion = null;
      });
      return pendingActivityDeletion;
    }
    function ensureInitialWorkspace(): Promise<void> {
      if (initialLoad) return initialLoad;
      initialWorkspacePending.value = true;
      const requests: Promise<unknown>[] = [];
      if (!health.value) requests.push(loadHealth());
      if (!portfolio.value || !policy.value) requests.push(loadPortfolioAndPolicy());
      initialLoad = Promise.allSettled(requests)
        .then(() => undefined)
        .finally(() => {
          initialWorkspacePending.value = false;
          initialLoad = null;
        });
      return initialLoad;
    }

    async function loadTransition() {
      await ensureInitialWorkspace();
      if (!transition.state.loading) await transition.load();
    }

    async function refreshTransitionEvidence() {
      if (
        transition.state.writing ||
        transition.state.loading ||
        actionState.loadPortfolio.pending ||
        actionState.syncPortfolio.pending ||
        actionState.savePolicy.pending
      )
        return;
      await loadPortfolioAndPolicy().catch(() => undefined);
      await transition.load();
    }

    async function refreshWorkspace(): Promise<void> {
      await perform('refreshWorkspace', async () => {
        await Promise.allSettled([
          loadHealth(),
          loadPortfolioAndPolicy(),
          loadLots(),
          loadWashSales(),
          loadActivity(),
        ]);
        await reloadKnownTransition();
      });
    }

    function syncPortfolio(): Promise<SyncResponseDTO> {
      return perform('syncPortfolio', async (isCurrent) => {
        const result = await client.syncPortfolio();
        if (isCurrent()) {
          lastSync.value = result;
          review.observeSourceGeneration(result.generation);
          await refreshWorkspace();
        }
        return result;
      });
    }

    async function refreshExposureCache() {
      const cache = await client.refreshExposureCache();
      review.invalidateExposure();
      return cache;
    }

    function refreshPrices() {
      return perform('refreshPrices', async (isCurrent) => {
        const result = await client.refreshPrices();
        if (isCurrent()) {
          review.observePricesUpdatedAt(result.prices_updated_at);
          // A lot read started before publication must not confirm old P/L after this refresh.
          actionSequence.set('loadLots', (actionSequence.get('loadLots') ?? 0) + 1);
          for (const entry of lotEntries.values()) {
            if (entry.value.data !== null) fail(entry);
          }
          await loadPortfolioAndPolicy();
        }
        return result;
      });
    }

    function savePolicy(payload: PolicyUpdateInput) {
      return perform('savePolicy', async () => {
        const result = await client.savePolicy(payload);
        portfolioSequence += 1;
        confirm(policyResource, { ...result, defaults: policy.value?.defaults ?? result.policy });
        review.observeActivePolicyRevision(result.policyToken);
        fail(portfolioResource);
        await refreshWorkspace().catch(() => undefined);
        return result;
      });
    }

    const overviewLotCountGeneration = computed(() => {
      const readiness = selectWorkspaceReadiness({
        health: health.value,
        portfolio: portfolio.value,
        activePolicy: activePolicy.value,
        resourceFreshness: resourceFreshness.value,
      });
      return readiness.dataReady &&
        !workspaceResourceLoadPending.value &&
        !actionState.syncPortfolio.pending
        ? readiness.sourceGeneration
        : null;
    });
    const confirmedLotCount = shallowRef<{ generation: number; total: number } | null>(null);
    const overviewLotCount = computed(() =>
      confirmedLotCount.value?.generation === overviewLotCountGeneration.value
        ? confirmedLotCount.value.total
        : null,
    );

    async function loadOverviewLotCount(generation: number, signal: AbortSignal): Promise<void> {
      if (
        signal.aborted ||
        generation !== overviewLotCountGeneration.value ||
        generation === confirmedLotCount.value?.generation
      )
        return;
      await perform('loadOverviewLotCount', async (isCurrent) => {
        const result = await client.getLots({ limit: 1, offset: 0 });
        if (
          !signal.aborted &&
          isCurrent() &&
          generation === overviewLotCountGeneration.value &&
          result.source_generation === generation
        ) {
          confirmedLotCount.value = { generation, total: result.total };
        }
      });
    }

    function exportRun(runId: string, revision: number, format: ExportFormat = 'json') {
      return perform('exportRun', () => client.exportRun(runId, revision, format));
    }

    const reviewRefs = toRefs(reviewState);
    const transitionPlanningAvailable = computed(
      () =>
        transition.state.ready &&
        !transition.state.loading &&
        !transition.state.writing &&
        transition.state.value?.planning_block_reason === null &&
        !transition.evidenceBlockReason(),
    );
    const canStartOptimizer = computed(
      () =>
        transitionPlanningAvailable.value &&
        optimizerControlsAvailable.value &&
        selectWorkspaceReadiness({
          health: health.value,
          portfolio: portfolio.value,
          activePolicy: activePolicy.value,
          resourceFreshness: resourceFreshness.value,
          syncPending: actionState.syncPortfolio.pending,
          openSavedRunPending: actionState.openSavedRun.pending,
          resourceReadsPending:
            workspaceResourceLoadPending.value ||
            actionState.refreshPrices.pending ||
            actionState.savePolicy.pending ||
            actionState.deleteActivity.pending,
        }).canRunOptimizer,
    );
    function planNextBatch() {
      if (!canStartOptimizer.value || transition.state.value?.status !== 'active') return;
      return review.runOptimizer({ mode: optimizerMode.value });
    }
    return {
      transition,
      canStartOptimizer,
      loadTransition,
      refreshTransitionEvidence,
      transitionPlanningAvailable,
      planNextBatch,
      currentRunView: reviewRefs.currentRunView,
      observedSourceGeneration: reviewRefs.observedSourceGeneration,
      lotFilters,
      activityFilters,
      currentRun,
      proposedRunIsStale,
      reviewMutationPending,
      optimizerOperationPending,
      optimizerOperationTracked,
      optimizerControlsAvailable,
      optimizerMode,
      canChangeOptimizerSelection,
      optimizerOperation: reviewRefs.operation,
      optimizerStartsAvailable: reviewRefs.optimizerStartsAvailable,
      optimizerOperationNotice: reviewRefs.operationNotice,
      optimizerOperationObserving: reviewRefs.operationObserving,
      observeOptimizer: review.observeOptimizer,
      cancelOptimizer: review.cancelOptimizer,
      canStopTrackingOptimizer: computed(() => reviewState.canStopTrackingOptimizer),
      stopTrackingOptimizer: review.stopTrackingOptimizer,
      policyEditor,
      actionState: readonly(actionState),
      workspaceResourceLoadPending,
      health,
      portfolio,
      etradeAuthStatus,
      policy,
      activePolicy,
      lots,
      washSales,
      activity,
      lastSync,
      resourceFreshness,
      initialWorkspacePending,
      overviewLotCount,
      overviewLotCountGeneration,
      loadHealth,
      loadEtradeAuthStatus,
      startEtradeAuth,
      verifyEtradeAuth,
      loadLots,
      loadWashSales,
      loadActivity,
      deleteActivity,
      loadOverviewLotCount,
      ensureInitialWorkspace,
      refreshWorkspace,
      syncPortfolio,
      refreshPrices,
      refreshExposureCache,
      savePolicy,
      exportRun,
      runOptimizer: review.runOptimizer,
      openSavedRun: review.openSavedRun,
      recalculateSelection: review.recalculateSelection,
    };
  });
}

export const useWorkspaceStore = createWorkspaceStore();
