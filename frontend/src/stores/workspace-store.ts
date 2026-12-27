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
import { createWorkspaceSync } from '../composables/mutations/workspace-sync';
import { defineStore } from 'pinia';
import type {
  ActivityPageResponse,
  HealthResponse,
  SyncRequest,
  LotPageResponse,
  OptimizerRecommendationsResponse,
  OptimizerRunInput,
  EtradeAuthStatusResponse,
  PolicyUpdateInput,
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
import { policyDocumentToForm, policyFormToPayload } from '../pages/policy-form';
import type { ResourceFreshness, WorkspaceResourceFreshness } from '../types/workspace-resources';
import {
  createWorkspaceReviewController,
  type WorkspaceReviewState,
} from '../composables/mutations/workspace-review-controller';
import { createWorkspacePolicyEditor } from './workspace-policy-editor';
import { createSavedPlanReads } from '../composables/useSavedPlans';
import { createWorkspaceTransition } from './workspace-transition';
import { isPortfolioInputConflict, selectWorkspaceReadiness } from './workspace-selectors';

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
    const policySaveRefreshFailure = ref<'loadPortfolio' | 'loadHealth' | null>(null);
    const pendingCounts = new Map<WorkspaceAction, number>();
    const lotFilters = ref<LotQuery>({});
    const activityFilters = ref<ActivityQuery>({});
    const activityHistoryRevision = ref(0);
    const savedPlanReads = createSavedPlanReads(client);
    const currentRun = shallowRef<OptimizerRecommendationsResponse | null>(null);
    const optimizerMode = ref<NonNullable<OptimizerRunInput['mode']>>('orders_20');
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
        reviewState.currentRunView === 'current',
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
    const unrefreshedKey = (value: PortfolioResponse | null | undefined) =>
      value?.status === 'ready' ? JSON.stringify(value.unrefreshed_tickers ?? []) : '[]';
    const priceRefreshFailure = shallowRef<{
      generation: number | undefined;
      pricesUpdatedAt: string | null | undefined;
      unrefreshedTickers: string;
      published: boolean;
      awaitingWinner: boolean;
      supersedingSync?: 'unconfirmed' | number;
    } | null>(null);
    const priceRefreshOutcome = computed(() => {
      const error = actionState.refreshPrices.error;
      if (!error) return null;
      if (isPortfolioInputConflict(error.code)) return 'conflict';
      if (priceRefreshFailure.value?.published) return 'published';
      return [
        'network_error',
        'invalid_json',
        'http_error',
        'internal_error',
        'unexpected_error',
      ].includes(error.code)
        ? 'unconfirmed'
        : 'rejected';
    });
    const policy = computed(() => policyResource.value.data);
    const activePolicy = computed(() => {
      const document = policy.value?.policy;
      const token = policy.value?.policy_revision_id;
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
    let pendingActivityDeletion: Promise<void> | null = null;

    let etradeAuthRevision = 0;
    async function perform<T>(
      action: WorkspaceAction,
      operation: (isCurrent: () => boolean) => Promise<T>,
    ): Promise<T> {
      if (policySaveRefreshFailure.value === action) policySaveRefreshFailure.value = null;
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
          ? (policy.value?.policy_revision_id ?? null)
          : null;
      const current = portfolio.value;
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
      } else if (reviewState.observedSourceGeneration !== current.sync.generation) {
        inputBlockReason =
          'The local portfolio does not match the latest observed sync generation.';
      }
      return { policyToken, inputBlockReason };
    });
    const transition = createWorkspaceTransition(
      client,
      () => ({
        ...transitionInputs.value,
        policyDraftDirty: policyEditor.state.dirty,
        policySavePending: actionState.savePolicy.pending,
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
      // A read must not resolve a different failure that happened while it was in flight.
      const priceFailure = priceRefreshFailure.value;
      return perform('loadPortfolio', async (isCurrent) => {
        const [snapshot, savedPolicy] = await Promise.allSettled([
          client.getPortfolio(),
          client.getPolicy(),
        ]);
        if (!isCurrent()) return;
        if (policyEditor.isUnconfirmed()) {
          if (savedPolicy.status === 'rejected') throw savedPolicy.reason;
          const { policy, defaults, policy_revision_id } = savedPolicy.value;
          if (
            !defaults ||
            (policy === null
              ? policy_revision_id !== null
              : !policy || typeof policy_revision_id !== 'string' || !policy_revision_id) ||
            !policyFormToPayload(policyDocumentToForm(policy ?? defaults)).payload
          )
            throw new ApiError(
              'invalid_policy_readback',
              'The local API did not return a verifiable policy.',
            );
          policyEditor.reconcileReadback(savedPolicy.value);
        }
        if (savedPolicy.status === 'fulfilled') {
          confirm(policyResource, savedPolicy.value);
          review.observeActivePolicyRevision(savedPolicy.value.policy_revision_id);
        } else {
          fail(policyResource);
        }
        if (snapshot.status === 'rejected') {
          fail(portfolioResource);
          throw snapshot.reason;
        }
        const value = snapshot.value;
        if (
          value.status === 'ready' &&
          priceFailure &&
          priceRefreshFailure.value === priceFailure
        ) {
          const nextUnrefreshed = unrefreshedKey(value);
          const pricesChanged =
            (value.prices_updated_at && value.prices_updated_at !== priceFailure.pricesUpdatedAt) ||
            nextUnrefreshed !== priceFailure.unrefreshedTickers;
          const basisChanged =
            value.sync.generation > (priceFailure.generation ?? 0) || pricesChanged;
          const syncConfirmed =
            typeof priceFailure.supersedingSync === 'number' &&
            value.sync.complete &&
            value.sync.generation >= priceFailure.supersedingSync;
          if (
            priceFailure.published ||
            syncConfirmed ||
            (pricesChanged && !priceFailure.awaitingWinner)
          ) {
            priceRefreshFailure.value = null;
            actionState.refreshPrices.error = null;
          } else if (basisChanged) {
            // The first changed snapshot explains the conflict; it does not supersede it.
            priceFailure.generation = value.sync.generation;
            priceFailure.pricesUpdatedAt = value.prices_updated_at;
            priceFailure.unrefreshedTickers = nextUnrefreshed;
            priceFailure.awaitingWinner = false;
          }
        }
        confirm(portfolioResource, value);
        review.observePricesUpdatedAt(
          value.status === 'ready' ? (value.prices_updated_at ?? null) : null,
        );
        review.observeSourceGeneration(
          value.status === 'ready' && value.sync.complete ? value.sync.generation : null,
        );
        if (savedPolicy.status === 'rejected') throw savedPolicy.reason;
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
        ++activityHistoryRevision.value;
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
      if (!portfolio.value || !policy.value || policyEditor.isUnconfirmed())
        requests.push(loadPortfolioAndPolicy());
      initialLoad = Promise.allSettled(requests)
        .then(() => undefined)
        .finally(() => {
          initialWorkspacePending.value = false;
          initialLoad = null;
        });
      return initialLoad;
    }

    async function loadTransition() {
      const verifyingPolicy = policyEditor.isUnconfirmed();
      await ensureInitialWorkspace();
      if (!transition.state.loading || (verifyingPolicy && !policyEditor.isUnconfirmed()))
        await transition.load();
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

    function invalidateLots() {
      // Reads started before the confirmed input change cannot verify the cached lot values.
      actionSequence.set('loadLots', (actionSequence.get('loadLots') ?? 0) + 1);
      for (const entry of lotEntries.values()) {
        if (entry.value.data !== null) fail(entry);
      }
    }

    async function reconcilePortfolioConflict(
      action: 'syncPortfolio' | 'refreshPrices',
      error: ApiError,
    ) {
      fail(portfolioResource);
      if (error.code === 'etrade_sync_policy_changed') fail(policyResource);
      invalidateLots();
      actionState[action].error = error;
      // Local readback only. Keep the original mutation error even if this read fails too.
      await loadPortfolioAndPolicy().catch(() => undefined);
      if (error.code === 'etrade_sync_policy_changed') await reloadKnownTransition();
    }

    const sync = createWorkspaceSync(client);
    const syncPublishedGeneration = ref<number | null>(null);
    async function trackSync(start: boolean, scope?: SyncRequest['scope']) {
      if (actionState.syncPortfolio.pending || (start && actionState.refreshPrices.pending)) return;
      const priorError = actionState.syncPortfolio.error;
      const priceFailure = priceRefreshFailure.value;
      const tracksSupersedingSync =
        priceFailure &&
        (sync.syncUnconfirmed.value
          ? priceFailure.supersedingSync === 'unconfirmed'
          : start && priceFailure.supersedingSync === undefined);
      syncPublishedGeneration.value = null;
      await perform('syncPortfolio', async (isCurrent) => {
        const result = await sync.run(start, scope).catch(async (error: unknown) => {
          if (isCurrent()) {
            if (tracksSupersedingSync && priceRefreshFailure.value === priceFailure) {
              if (sync.syncUnconfirmed.value) priceFailure.supersedingSync = 'unconfirmed';
              else delete priceFailure.supersedingSync;
            }
            if (error instanceof ApiError && isPortfolioInputConflict(error.code))
              await reconcilePortfolioConflict('syncPortfolio', error);
          }
          throw error;
        });
        if (!isCurrent()) return;
        if (result) {
          syncPublishedGeneration.value = result.generation;
          if (tracksSupersedingSync && priceRefreshFailure.value === priceFailure) {
            // Remember the completed generation even if its first local read fails.
            if (sync.syncScope.value === 'all') priceFailure.supersedingSync = result.generation;
            else delete priceFailure.supersedingSync;
          }
          review.observeSourceGeneration(result.generation);
          await refreshWorkspace();
        } else if (!start && isPortfolioInputConflict(priorError?.code)) {
          // An empty observation does not replace the terminal outcome already seen in this tab.
          actionState.syncPortfolio.error = priorError;
        }
      });
    }

    async function refreshExposureCache() {
      const cache = await client.refreshExposureCache();
      review.invalidateExposure();
      return cache;
    }

    function refreshPrices() {
      return perform('refreshPrices', async (isCurrent) => {
        const base = portfolio.value;
        let published = false;
        try {
          const result = await client.refreshPrices();
          published = true;
          if (isCurrent()) {
            review.observePricesUpdatedAt(result.prices_updated_at);
            invalidateLots();
            await loadPortfolioAndPolicy();
            if (isCurrent()) priceRefreshFailure.value = null;
          }
          return result;
        } catch (error) {
          if (isCurrent()) {
            const conflict =
              !published && error instanceof ApiError && isPortfolioInputConflict(error.code);
            priceRefreshFailure.value = {
              generation: base?.sync.generation,
              pricesUpdatedAt: base?.status === 'ready' ? base.prices_updated_at : null,
              unrefreshedTickers: unrefreshedKey(base),
              published,
              awaitingWinner: conflict,
            };
            if (conflict) await reconcilePortfolioConflict('refreshPrices', error);
          }
          throw error;
        }
      });
    }

    function savePolicy(payload: PolicyUpdateInput) {
      return perform('savePolicy', async () => {
        let result: Awaited<ReturnType<ApiClient['savePolicy']>>;
        try {
          result = await client.savePolicy(payload);
          if (
            typeof result?.policy_revision_id !== 'string' ||
            !result.policy_revision_id ||
            !result.policy ||
            !policyFormToPayload(policyDocumentToForm(result.policy)).payload
          )
            throw new ApiError(
              'invalid_policy_receipt',
              'The local API did not return a saved policy.',
            );
        } catch (error) {
          const status = asApiError(error).status;
          if (status === null || status < 400 || status >= 500 || status === 408) {
            // Reads started before the failed receipt cannot settle whether this write committed.
            actionSequence.set('loadPortfolio', (actionSequence.get('loadPortfolio') ?? 0) + 1);
            fail(policyResource);
            fail(portfolioResource);
            invalidateLots();
            policyEditor.markUnconfirmed();
          }
          throw error;
        }
        confirm(policyResource, { ...result, defaults: policy.value?.defaults ?? result.policy });
        review.observeActivePolicyRevision(result.policy_revision_id);
        fail(portfolioResource);
        const refresh = refreshWorkspace();
        const reads = (['loadPortfolio', 'loadHealth'] as const).map((action) => ({
          action,
          sequence: actionSequence.get(action),
        }));
        await refresh.catch(() => undefined);
        // Only this save's immediate reads can attribute a refresh failure to the receipt.
        const failure = reads.find(({ action }) => actionState[action].error);
        policySaveRefreshFailure.value =
          failure && actionSequence.get(failure.action) === failure.sequence
            ? failure.action
            : null;
        return result;
      });
    }

    const overviewLotCountGeneration = computed(() => {
      const current = portfolio.value;
      return current?.status === 'ready' &&
        current.sync.complete &&
        portfolioResource.value.freshness.status === 'fresh' &&
        health.value?.status === 'ok' &&
        health.value.schema_ready &&
        healthResource.value.freshness.status === 'fresh' &&
        !workspaceResourceLoadPending.value &&
        !actionState.syncPortfolio.pending
        ? current.sync.generation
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
          openSavedRunPending: actionState.openSavedRun.pending,
          resourceReadsPending:
            workspaceResourceLoadPending.value ||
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
      policySaveRefreshFailed: computed(
        () =>
          policySaveRefreshFailure.value ===
          (actionState.loadPortfolio.error ? 'loadPortfolio' : 'loadHealth'),
      ),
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
      activityHistoryRevision: readonly(activityHistoryRevision),
      savedPlanReads,
      loadOverviewLotCount,
      ensureInitialWorkspace,
      refreshWorkspace,
      syncPortfolio: (scope?: SyncRequest['scope']) => trackSync(true, scope),
      observeSync: () => trackSync(false).catch(() => undefined),
      activeSyncScope: computed(() =>
        actionState.syncPortfolio.pending ? sync.syncScope.value : null,
      ),
      syncStage: sync.syncStage,
      syncUnconfirmed: sync.syncUnconfirmed,
      syncPublishedGeneration,
      refreshPrices,
      priceRefreshOutcome,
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
