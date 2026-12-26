<template>
  <div class="@container">
    <section class="workspace-report overview-report" aria-labelledby="overview-title">
      <header class="report-heading flex flex-wrap items-center justify-between gap-x-3 gap-y-2">
        <div class="flex flex-wrap items-baseline gap-x-3 gap-y-1">
          <h1 id="overview-title" class="workspace-report-title">Overview</h1>
          <Button
            v-if="currentRun"
            variant="link"
            size="sm"
            class="px-0!"
            aria-controls="overview-plan-summary"
            @click="jumpToPlan"
          >
            {{
              summaryTitle === 'Current plan'
                ? 'Current plan'
                : summaryTitle.startsWith('Stale plan')
                  ? 'Stale plan'
                  : 'Plan summary'
            }}
            <ArrowDown aria-hidden="true" data-icon="inline-end" />
          </Button>
        </div>
        <div
          v-if="readyPortfolio"
          class="report-actions flex flex-wrap items-center gap-x-3 gap-y-2"
        >
          <Button
            type="button"
            variant="link"
            class="prices-action"
            :aria-disabled="!canRefreshPrices"
            :aria-describedby="connectionOpen ? 'overview-prices-scope' : undefined"
            :aria-busy="pricesPending"
            @click="refreshPrices"
          >
            <LoaderCircle
              v-if="pricesPending"
              aria-hidden="true"
              data-icon="inline-start"
              class="animate-spin"
            />
            <RefreshCw v-else aria-hidden="true" data-icon="inline-start" />
            {{ pricesPending ? 'Refreshing prices…' : 'Refresh Prices' }}
          </Button>
          <Button
            type="button"
            variant="outline"
            :aria-disabled="syncPending || pricesPending"
            :aria-describedby="connectionOpen ? 'overview-sync-scope' : undefined"
            :aria-busy="store.actionState.syncPortfolio.pending"
            @click="syncPortfolio"
          >
            {{ syncLabel }}
          </Button>
          <Button
            id="overview-plan-trigger"
            :variant="planOpen ? 'outline' : 'default'"
            type="button"
            aria-controls="overview-planner"
            :aria-expanded="planOpen"
            @click="planOpen = !planOpen"
          >
            New plan <ChevronDown aria-hidden="true" data-icon="inline-end" />
          </Button>
        </div>
      </header>

      <h2 v-if="!portfolio" class="finding mt-4">
        {{
          store.actionState.loadPortfolio?.error ? 'Portfolio unavailable' : 'Loading portfolio…'
        }}
      </h2>
      <Button
        v-if="!portfolio && checkSyncStatus"
        class="mt-3"
        variant="outline"
        type="button"
        :disabled="syncPending"
        @click="syncPortfolio"
        >{{ syncLabel }}</Button
      >
      <div v-if="readyPortfolio" class="report-meta">
        <div class="account-line">
          <strong v-if="readyPortfolio">{{ readyPortfolio.account.display_name }}</strong>
          <Button
            v-if="readyPortfolio"
            variant="link"
            type="button"
            class="data-action"
            id="overview-connection-trigger"
            aria-controls="overview-connection"
            :aria-expanded="connectionOpen"
            @click="connectionOpen = !connectionOpen"
          >
            Data &amp; connection <ChevronDown aria-hidden="true" data-icon="inline-end" />
          </Button>
        </div>
        <div v-if="readyPortfolio" class="data-dates">
          <span
            >Portfolio as of
            <time :datetime="readyPortfolio.as_of">{{
              formatEasternInstant(readyPortfolio.as_of)
            }}</time></span
          >
          <span v-if="readyPortfolio.positions.length">
            Oldest held quote
            <time v-if="oldestQuote" :datetime="oldestQuote">{{
              formatEasternInstant(oldestQuote)
            }}</time>
            <template v-else>Unavailable</template>
          </span>
          <span v-else>No holdings to price</span>
        </div>
      </div>
      <section
        v-show="!readyPortfolio || connectionOpen"
        id="overview-connection"
        :class="{ 'connection-panel': readyPortfolio }"
        aria-label="Data and connection"
      >
        <EtradeOAuthPanel
          v-if="portfolio"
          :first="!readyPortfolio"
          :show-recovery="
            !!store.actionState.syncPortfolio.error || !!portfolio.sync.last_error_code
          "
          :show-sync-status="checkSyncStatus || !!store.syncStage"
        >
          <Button
            data-first-sync
            size="lg"
            class="@max-[680px]:min-h-11"
            type="button"
            :aria-disabled="syncPending"
            :aria-busy="syncPending"
            @click="syncPortfolio"
            >{{ syncLabel }}</Button
          >
        </EtradeOAuthPanel>
        <OverviewSyncStatus
          :portfolio="readyPortfolio"
          :oldest-quote="oldestQuote"
          :lot-count="lotCount"
        />
      </section>

      <div class="status-area" :class="{ 'first-status': !readyPortfolio }">
        <p role="status" class="progress empty:sr-only">{{ updateStatus }}</p>
        <OverviewStatusAlert
          :first="!readyPortfolio"
          :check-sync-status="checkSyncStatus"
          :assignment="assignment"
          @connection="openConnection"
        />
      </div>
      <div ref="operationFeedback" class="planning-feedback">
        <OptimizerOperationNotice
          v-if="
            store.optimizerOperationTracked ||
            store.optimizerOperationNotice ||
            store.optimizerOperation ||
            (readyPortfolio && store.optimizerStartsAvailable === false)
          "
          :result-presented="summaryMetrics || noConfirmedProposal"
          class="planning-notice"
          role="region"
          aria-label="Optimizer operation"
        />
        <ApiActionError
          :error="store.actionState.runOptimizer?.error ?? null"
          title="Recommendation run failed"
          recovery="Check local inputs and Technical details. If the request status is uncertain, observe it rather than starting another."
        />
        <ApiActionError
          :error="store.actionState.recalculateSelection?.error ?? null"
          title="The group change was not confirmed"
          recovery="Check the displayed revision and request details before trying again. If the outcome is uncertain, observe the request first."
        />
        <p v-if="store.actionState.openSavedRun.pending" role="status" class="progress">
          Opening saved plan…
        </p>
        <p role="status" class="sr-only">{{ confirmedAnnouncement }}</p>
        <p v-if="currentAdvance" role="status" class="estimate-counted">
          <strong>Estimate counted.</strong> This changes provisional limits, not holdings. After
          external trades, sync before planning again to update lots, cash and wash history. Sync is
          optional.
        </p>
      </div>
      <section
        v-show="readyPortfolio && planOpen"
        id="overview-planner"
        class="planner"
        aria-labelledby="overview-planner-title"
      >
        <header class="flex flex-wrap items-center justify-between gap-2">
          <h2 id="overview-planner-title" class="text-base font-semibold">New plan</h2>
          <Button variant="link" size="sm" class="px-0! @max-[680px]:min-h-11" @click="closePlanner"
            >Close</Button
          >
        </header>
        <p v-if="confirmedPolicy" class="planner-caps">
          {{
            confirmedPolicy.settings.stock_exit === 'full'
              ? 'Exit individual stocks over time'
              : 'Hold individual stocks'
          }}
          · Gross gains allowed
          <strong>{{ formatUsd(confirmedPolicy.settings.gain_budget_usd, 'Uncapped') }}</strong> ·
          Maximum added tax
          <strong>{{
            formatUsd(confirmedPolicy.settings.max_incremental_tax_cost_usd, 'Uncapped')
          }}</strong>
        </p>
        <p v-else class="planner-caps text-muted-foreground">Saved planning rules unavailable.</p>
        <p v-if="transitionStatus" class="planner-caps">
          <strong>{{ transitionStatus }}</strong>
          <template v-if="transitionBudget">
            · Provisional gross gains remaining
            <strong>{{
              formatUsd(
                transitionBudget.remaining_gain_budget_usd,
                transitionBudget.effective_gain_cap_usd === null ? 'Uncapped' : 'Unavailable',
              )
            }}</strong>
            · Provisional added tax remaining
            <strong>{{
              formatUsd(
                transitionBudget.remaining_cumulative_tax_usd,
                transitionBudget.effective_cumulative_tax_cap_usd === null
                  ? 'Uncapped'
                  : 'Unavailable',
              )
            }}</strong>
            <template v-if="grossLimitStatus(transitionBudget)">
              · {{ grossLimitStatus(transitionBudget) }}</template
            >
          </template>
          <template v-else> · Provisional allowances unavailable.</template>
        </p>
        <OptimizerStartControls overview :ready="plannerReady" @started="closePlanner" />
        <p v-if="plannerBlock" role="status" class="planner-hint">{{ plannerBlock }}</p>
        <p v-else-if="inputsUncertain" class="planner-hint">
          The update is unconfirmed. Planning uses the latest saved local inputs.
        </p>
      </section>

      <template v-if="readyPortfolio && finding">
        <section aria-labelledby="overview-finding">
          <h2 id="overview-finding" class="finding">{{ finding.title }}</h2>
          <p class="lead">{{ finding.detail }}</p>
          <dl class="metrics">
            <div>
              <dt>Portfolio value</dt>
              <dd>{{ formatUsd(readyPortfolio.portfolio_total_usd) }}</dd>
            </div>
            <div>
              <dt>Investable cash</dt>
              <dd>{{ formatUsd(readyPortfolio.cash_usd) }}</dd>
            </div>
            <div>
              <dt>Settled buying power</dt>
              <dd>{{ formatUsd(readyPortfolio.settled_buying_power_usd) }}</dd>
            </div>
            <div>
              <dt>
                {{
                  stockCount === null
                    ? 'Individual stocks'
                    : `${stockCount} individual ${stockCount === 1 ? 'stock' : 'stocks'}`
                }}
              </dt>
              <dd>{{ formatUsd(stockValue) }}</dd>
            </div>
          </dl>
        </section>
        <AllocationTargets
          :portfolio="readyPortfolio"
          :comparison-available="comparisonAvailable"
          :lot-count="lotCount"
        />
      </template>

      <OverviewDisclosures
        v-if="readyPortfolio"
        :portfolio="readyPortfolio"
        :policy="confirmedPolicy"
        :comparison-available="comparisonAvailable"
        :transition="verifiedTransition"
        :budget="transitionBudget"
        :exposure-cache="exposureCache"
        :exposure-pending="exposurePending"
        :exposure-error="exposureError"
        :exposure-load-error="exposureLoadError"
        @refresh="refreshExposure"
      />
      <OverviewRecommendations
        v-if="currentRun"
        :run="currentRun"
        :title="summaryTitle"
        :status="summaryStatus"
        :show-identity="canReviewPlan"
        :show-metrics="summaryMetrics"
        :can-review="canOpenReview"
        :can-adjust="canAdjust"
        :result-message="result?.message"
        :counted="estimateCounted"
      />
    </section>
  </div>
</template>

<script setup lang="ts">
import { computed, nextTick, onMounted, ref, watch } from 'vue';
import { ArrowDown, ChevronDown, LoaderCircle, RefreshCw } from '@lucide/vue';
import { Button } from '@/components/ui/button';
import AllocationTargets from '@/components/AllocationTargets.vue';
import ApiActionError from '@/components/ApiActionError.vue';
import EtradeOAuthPanel from '@/components/EtradeOAuthPanel.vue';
import OptimizerOperationNotice from '@/components/OptimizerOperationNotice.vue';
import OptimizerStartControls from '@/components/OptimizerStartControls.vue';
import OverviewDisclosures from '@/components/OverviewDisclosures.vue';
import { holdingAssignmentIssues, portfolioFinding } from '@/components/overview-values';
import { useWorkspaceStore } from '@/stores/workspace-store';
import { formatEasternInstant } from '@/utils/date-display';
import { formatUsd } from '@/utils/display-values';
import OverviewRecommendations from './OverviewRecommendations.vue';
import { selectableSellGroups } from './recommendations-state';
import { useRecommendationPlan } from './useRecommendationPlan';
import { grossLimitStatus } from '@/utils/transition-display';
import { api } from '@/services/api';
import {
  isPortfolioInputConflict,
  selectRequiredPortfolioCoverage,
} from '@/stores/workspace-selectors';
import OverviewStatusAlert from './OverviewStatusAlert.vue';
import OverviewSyncStatus from './OverviewSyncStatus.vue';

const store = useWorkspaceStore();
const {
  currentRun,
  runPresentation,
  workspaceReadiness,
  planTitle,
  planStatus,
  planBusy,
  canReviewPlan,
  showConfirmedMetrics,
  canChangeSelection,
  result,
} = useRecommendationPlan(store);
const exposureCache = ref<Awaited<ReturnType<typeof api.getExposureCache>> | null>(null);
const exposurePending = ref(false);
const exposureError = ref<string | null>(null);
const exposureLoadError = ref<string | null>(null);
let exposureReadRevision = 0;
async function loadExposureCache(): Promise<void> {
  const revision = exposureReadRevision;
  try {
    const result = await api.getExposureCache();
    if (revision !== exposureReadRevision) return;
    exposureCache.value = result;
    exposureLoadError.value = null;
  } catch (error) {
    if (revision !== exposureReadRevision) return;
    exposureLoadError.value =
      error instanceof Error ? error.message : 'Look-through cache status could not be loaded.';
  }
}

async function refreshExposure(): Promise<void> {
  if (exposurePending.value) return;
  exposurePending.value = true;
  exposureError.value = null;
  try {
    // Invalidate any mount-time status read so it cannot overwrite this newer refresh result.
    exposureReadRevision += 1;
    exposureCache.value = await store.refreshExposureCache();
    exposureLoadError.value = null;
  } catch (error) {
    exposureError.value =
      error instanceof Error ? error.message : 'ETF look-through refresh failed.';
    await loadExposureCache();
  } finally {
    exposurePending.value = false;
  }
}
const portfolio = computed(() => store.portfolio);
const readyPortfolio = computed(() =>
  portfolio.value?.status === 'ready' ? portfolio.value : null,
);
const activePolicy = computed(() => store.activePolicy);
const confirmedPolicy = computed(() =>
  store.resourceFreshness.policy.status === 'fresh' && !store.workspaceResourceLoadPending
    ? activePolicy.value
    : null,
);
const pricesPending = computed(() => !!store.actionState.refreshPrices?.pending);
const syncPending = computed(() => store.actionState.syncPortfolio.pending);
const checkingSync = ref(false);
const updateNotice = ref('');
const updateStatus = computed(() => {
  if (store.syncStage) {
    return `Syncing portfolio · ${store.syncStage}. Reloading will not restart the sync.`;
  }
  if (
    (pricesPending.value && store.priceRefreshOutcome === 'conflict') ||
    (syncPending.value && isPortfolioInputConflict(store.actionState.syncPortfolio.error?.code))
  )
    return 'Checking the saved portfolio and policy…';
  if (pricesPending.value) return 'Refreshing held prices…';
  if (checkingSync.value) return 'Checking portfolio sync status…';
  return syncPending.value ? '' : updateNotice.value;
});
const planOpen = ref(false);
const connectionOpen = ref(false);
const canRefreshPrices = computed(
  () =>
    readyPortfolio.value?.source.toUpperCase() === 'ETRADE' &&
    readyPortfolio.value.sync.complete &&
    readyPortfolio.value.sync.generation > 0 &&
    !pricesPending.value &&
    !store.actionState.syncPortfolio.pending,
);
const checkSyncStatus = computed(
  () =>
    checkingSync.value ||
    store.syncUnconfirmed ||
    ['network_error', 'http_error', 'invalid_json', 'operation_id_mismatch'].includes(
      store.actionState.syncPortfolio.error?.code ?? '',
    ),
);
const syncLabel = computed(() =>
  store.actionState.syncPortfolio.pending
    ? checkingSync.value && !store.syncStage
      ? 'Checking sync status…'
      : 'Syncing portfolio…'
    : checkSyncStatus.value
      ? 'Check sync status'
      : 'Sync Portfolio',
);
const oldestQuote = computed(
  () =>
    readyPortfolio.value?.positions
      .flatMap(({ quote_as_of, last_price_usd, quote_source }) =>
        quote_as_of &&
        Number.isFinite(Date.parse(quote_as_of)) &&
        last_price_usd != null &&
        quote_source?.toUpperCase() === 'ETRADE'
          ? [quote_as_of]
          : [],
      )
      .sort((a, b) => Date.parse(a) - Date.parse(b))[0] ?? null,
);
const lotCount = computed(() =>
  readyPortfolio.value && store.overviewLotCountGeneration === readyPortfolio.value.sync.generation
    ? store.overviewLotCount
    : null,
);
const assignmentVerified = computed(
  () =>
    workspaceReadiness.value.dataReady &&
    !store.workspaceResourceLoadPending &&
    !syncPending.value &&
    !pricesPending.value,
);
const assignment = computed(() =>
  readyPortfolio.value
    ? holdingAssignmentIssues(readyPortfolio.value, assignmentVerified.value)
    : null,
);
const comparisonAvailable = computed(
  () => assignmentVerified.value && !readyPortfolio.value?.unpriced_tickers?.length,
);
const finding = computed(() => {
  const current = readyPortfolio.value;
  if (!current || !assignment.value) return null;
  const useLastRead = Boolean(
    checkSyncStatus.value ||
    store.priceRefreshOutcome === 'rejected' ||
    store.priceRefreshOutcome === 'unconfirmed' ||
    (store.actionState.syncPortfolio.error &&
      !isPortfolioInputConflict(store.actionState.syncPortfolio.error.code)) ||
    ((current.sync.last_error_code || current.sync.last_error_summary) &&
      !isPortfolioInputConflict(current.sync.last_error_code)) ||
    (current.positions.length > 0 && current.coverage.quotes !== true) ||
    selectRequiredPortfolioCoverage(current.source).some((key) => current.coverage[key] !== true),
  );
  return portfolioFinding(current, assignment.value, comparisonAvailable.value, useLastRead);
});
const stockExit = computed(() =>
  comparisonAvailable.value ? readyPortfolio.value?.us_transition?.stock_exit : null,
);
const stockCount = computed(() =>
  stockExit.value ? (readyPortfolio.value?.us_transition?.direct_equity_count ?? null) : null,
);
const stockValue = computed(() => stockExit.value?.opening_usd ?? null);
const transitionBudget = computed(() => store.transition.currentBudget?.() ?? null);
const currentAdvance = computed(() => store.transition.hasCurrentAdvance());
const verifiedTransition = computed(() => {
  const { ready, loading, writing, value } = store.transition.state;
  return ready && !loading && !writing ? value : null;
});
const transitionStatus = computed(() => {
  const value = verifiedTransition.value;
  if (!value) return null;
  if (value.planning_block_reason === 'paused') return 'Transition paused';
  if (value.planning_block_reason) return 'Transition needs review';
  return value.status === 'active' ? 'Active transition' : null;
});
const estimateCounted = computed(() => {
  const run = currentRun.value;
  const identity = store.transition.state.receipt?.identity;
  return (
    !!run &&
    !!identity &&
    identity.run_id === run.run_id &&
    identity.basket_revision === run.basket_revision &&
    identity.transition_id ===
      run.frozen_display_context?.provisional_transition?.budget.transition_id &&
    identity.expected_transition_revision === run.frozen_display_context?.transition_revision
  );
});
const inputsUncertain = computed(
  () => checkSyncStatus.value || store.priceRefreshOutcome === 'unconfirmed',
);
const inputsUpdating = computed(() => syncPending.value || pricesPending.value);
const plannerBlock = computed(() => {
  const portfolio = readyPortfolio.value;
  if (!portfolio) return '';
  if (portfolio.unpriced_tickers?.length)
    return 'New plans need usable prices. Select Refresh Prices above.';
  if (assignment.value?.unsupported.length || assignment.value?.unassigned.length)
    return 'Resolve the holding issues above before planning.';
  if (inputsUpdating.value) return 'Wait for the portfolio update to finish.';
  if (!workspaceReadiness.value.dataReady)
    return 'Planning needs a verified portfolio and saved policy.';
  if (store.optimizerStartsAvailable === null) return 'Checking optimizer availability…';
  return '';
});
const plannerReady = computed(
  () => workspaceReadiness.value.canRunOptimizer && !plannerBlock.value,
);
const currentnessPending = computed(
  () =>
    runPresentation.value.state === 'current' && (inputsUncertain.value || inputsUpdating.value),
);
const noConfirmedProposal = computed(
  () =>
    showConfirmedMetrics.value &&
    (result.value?.noPlan || currentRun.value?.constraints_satisfied !== true),
);
const summaryMetrics = computed(
  () => showConfirmedMetrics.value && !currentnessPending.value && !noConfirmedProposal.value,
);
const canOpenReview = computed(
  () =>
    canReviewPlan.value &&
    !planBusy.value &&
    !currentnessPending.value &&
    !noConfirmedProposal.value,
);
const canAdjust = computed(
  () =>
    canOpenReview.value &&
    canChangeSelection.value &&
    plannerReady.value &&
    !!currentRun.value &&
    selectableSellGroups(currentRun.value).length > 0,
);
const summaryTitle = computed(() => {
  if (currentnessPending.value) return 'Previous confirmed plan · Read-only';
  if (noConfirmedProposal.value) return 'No confirmed proposal';
  if (planTitle.value === 'Stale plan' || planTitle.value === 'Saved plan')
    return `${planTitle.value} · Read-only`;
  return planTitle.value;
});
const summaryStatus = computed(() => {
  if (currentnessPending.value)
    return 'The current inputs are not yet verified. The last confirmed revision is read-only; estimates are withheld.';
  if (noConfirmedProposal.value)
    return (
      result.value?.message ??
      'The result did not confirm a valid basket. Plan figures and adjustments are unavailable.'
    );
  if (planBusy.value || !canReviewPlan.value) return planStatus.value;
  if (planTitle.value === 'Stale plan')
    return 'Inputs changed. These estimates use the original holdings and prices.';
  if (planTitle.value === 'Saved plan')
    return 'Historical saved run. Estimates use frozen inputs, not today’s holdings.';
  return '';
});
const confirmedAnnouncement = computed(() =>
  summaryMetrics.value && runPresentation.value.state === 'current' && currentRun.value
    ? `Plan summary available. Revision ${currentRun.value.basket_revision} · ${currentRun.value.orders_count} proposed ${currentRun.value.orders_count === 1 ? 'order' : 'orders'}.`
    : '',
);

const operationFeedback = ref<HTMLElement | null>(null);
watch(
  [
    () => store.optimizerOperation,
    () => store.optimizerOperationTracked,
    () => store.optimizerOperationNotice,
    () => store.canStopTrackingOptimizer,
  ],
  async () => {
    const focused = document.activeElement;
    if (!focused || !operationFeedback.value?.contains(focused)) return;
    await nextTick();
    if (!focused.isConnected && document.activeElement === document.body)
      document.getElementById('overview-plan-trigger')?.focus();
  },
);

function closePlanner() {
  planOpen.value = false;
  document.getElementById('overview-plan-trigger')?.focus();
}

function jumpToPlan() {
  const title = document.getElementById('overview-plan-title');
  title?.focus({ preventScroll: true });
  title?.scrollIntoView({ block: 'start' });
}

async function openConnection() {
  connectionOpen.value = true;
  await nextTick();
  document.getElementById('overview-connection-trigger')?.focus();
}

function recheckConnection() {
  const actions = store.actionState;
  if (
    !actions.loadEtradeAuthStatus.pending &&
    !actions.startEtradeAuth.pending &&
    !actions.verifyEtradeAuth.pending
  ) {
    void store.loadEtradeAuthStatus().catch(() => undefined);
  }
}

async function syncPortfolio(): Promise<void> {
  if (syncPending.value || pricesPending.value) return;
  updateNotice.value = '';
  try {
    // An uncertain request can only be looked up, never replaced by a new start.
    if (checkSyncStatus.value) {
      checkingSync.value = true;
      await store.observeSync();
    } else await store.syncPortfolio();
  } catch {
    // Keep the store's structured error visible beside the operation.
  } finally {
    checkingSync.value = false;
    recheckConnection();
  }
}

async function refreshPrices(): Promise<void> {
  if (!canRefreshPrices.value) return;
  updateNotice.value = '';
  try {
    const result = await store.refreshPrices();
    updateNotice.value = result.unrefreshed_tickers?.length
      ? ''
      : 'Held prices updated. Holdings, lots and cash are unchanged.';
  } catch {
    // Keep the store's structured error visible beside the operation.
  } finally {
    recheckConnection();
  }
}

onMounted(() => {
  watch(
    () => !!readyPortfolio.value,
    (ready) => {
      if (ready) void loadExposureCache();
    },
    { immediate: true },
  );
  watch(
    () => portfolio.value?.sync.generation,
    async (generation, prior) => {
      if (generation == null || prior == null || generation === prior || !syncPending.value) return;
      const focusedFirstSync = document.activeElement?.hasAttribute('data-first-sync');
      if (generation === store.syncPublishedGeneration) updateNotice.value = 'Portfolio synced.';
      if (focusedFirstSync) {
        await nextTick();
        document.getElementById('overview-connection-trigger')?.focus();
      }
    },
  );
  void store.loadTransition();
  void store.observeSync();
  void store.observeOptimizer();
  watch(
    () => store.overviewLotCountGeneration,
    (generation, _previous, onCleanup) => {
      if (generation === null) return;
      const demand = new AbortController();
      onCleanup(() => demand.abort());
      void store.loadOverviewLotCount(generation, demand.signal).catch(() => undefined);
    },
    { immediate: true },
  );
});
</script>

<style scoped>
.overview-report {
  font-size: 0.875rem;
  line-height: 1.42858;
  font-variant-numeric: tabular-nums;
  overflow-wrap: anywhere;
}
.planner > header {
  margin-bottom: 4px;
}
.planner {
  padding: 10px 0 18px;
  margin-bottom: 18px;
  border-bottom: 1px solid var(--border);
}
.planner-caps + .planner-caps {
  margin-top: 4px;
}
.planner-hint {
  margin-top: 4px;
  font-size: 0.8125rem;
  line-height: 1.385;
  color: var(--muted-foreground);
}
.planning-feedback:has(> :not(.sr-only)) {
  display: grid;
  gap: 8px;
  margin-block: 12px;
}
.planning-feedback :deep(.planning-notice),
.estimate-counted {
  margin: 0;
  max-width: 86ch;
  padding: 2px 0 2px 12px;
  border: 0;
  border-inline-start: 3px solid currentColor;
  border-radius: 0;
  background: transparent;
}
.planning-feedback :deep(.planning-notice) {
  color: var(--info);
}
.planning-feedback :deep(.planning-notice:has([role='alert'])) {
  color: var(--negative);
}
.planning-feedback :deep(.planning-notice [data-slot='alert-description']) {
  color: inherit;
  text-wrap: wrap;
}
.planning-feedback :deep(.planning-notice [data-slot='alert-description'] > p:not(:last-child)) {
  margin-bottom: 4px;
}
.estimate-counted {
  color: var(--warning);
}
@container (width < 680px) {
  .planner {
    padding-bottom: 12px;
    margin-bottom: 16px;
  }
}
.report-heading {
  padding-bottom: 14px;
  border-bottom: 1px solid var(--border);
}
.report-actions > button {
  border-radius: 6px;
  padding-inline: 12px;
  height: auto;
  min-height: 36px;
  white-space: normal;
  font-weight: 550;
}
.report-actions > button[aria-expanded='true'] {
  background: var(--accent);
  border-color: var(--primary);
  color: var(--primary);
}
.report-actions > button[aria-expanded='true'] svg,
.data-action[aria-expanded='true'] svg {
  rotate: 180deg;
}
.report-actions > .prices-action,
.data-action {
  padding-inline: 0;
}
.report-meta,
.account-line,
.data-dates {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 4px 20px;
}
.report-meta {
  margin: 12px 0 6px;
  gap: 4px 16px;
  justify-content: space-between;
  color: var(--muted-foreground);
  font-size: 0.8125rem;
  line-height: 1.385;
}
.report-meta strong {
  color: var(--foreground);
  font-weight: 630;
}
.data-action {
  height: 32px;
  font-size: inherit;
  gap: 5px;
}
.data-action svg {
  width: 12px;
  height: 12px;
}
.connection-panel {
  display: flex;
  flex-wrap: wrap;
  align-items: start;
  gap: 12px 24px;
  margin-bottom: 16px;
  padding: 16px 20px;
  border-radius: 6px;
  background: color-mix(in oklch, var(--muted) 52%, var(--card));
}
.connection-panel > :deep(div) {
  flex: 1 1 200px;
  min-width: 0;
}
.connection-panel > :deep(details) {
  flex: 1 1 100%;
  min-width: 0;
}
@container (width < 1024px) {
  .connection-panel {
    padding: 12px 16px;
  }
}
@container (width < 680px) {
  .connection-panel {
    padding: 12px;
    row-gap: 14px;
  }
}
.data-action[aria-expanded='true'] {
  background: var(--accent);
}
.overview-report :deep(button[aria-disabled='true']) {
  opacity: 0.5;
  cursor: default;
}
.status-area:has(> :not(.progress), > .progress:not(:empty)) {
  display: grid;
  gap: 8px;
  margin-block: 12px;
}
.first-status {
  max-width: 68ch;
}
.progress:not(:empty) {
  max-width: 86ch;
  padding: 2px 0 2px 12px;
  border-inline-start: 3px solid var(--info);
  color: var(--info);
}
.finding {
  font-size: 1.75rem;
  line-height: 1.215;
  font-weight: 600;
  letter-spacing: -0.03em;
  text-wrap: pretty;
}
.lead {
  margin-top: 6px;
  font-size: 0.9375rem;
  line-height: 1.47;
  max-width: 80ch;
  text-wrap: pretty;
}
.metrics {
  --metric-columns: 4;
  --metric-gap: 20px;
  display: flex;
  flex-wrap: wrap;
  gap: 16px var(--metric-gap);
  margin-top: 18px;
  border-block: 1px solid var(--border);
  padding: 14px 0 16px;
}
.metrics > div {
  flex: 1 0 calc((100% - (var(--metric-columns) - 1) * var(--metric-gap)) / var(--metric-columns));
  min-width: min-content;
}
dt {
  color: var(--muted-foreground);
  font-size: 0.8125rem;
  line-height: 1.385;
}
dd {
  margin-top: 4px;
  font-size: 1.3125rem;
  line-height: 1.33334;
  font-weight: 600;
  letter-spacing: -0.02em;
  white-space: nowrap;
}
@container (860px <= width < 965px) {
  .report-meta {
    justify-content: flex-start;
  }
  .account-line {
    width: 100%;
    justify-content: space-between;
  }
  .data-dates {
    margin-bottom: 8px;
  }
}
@container (width < 1024px) {
  .finding {
    font-size: 1.5rem;
    line-height: 1.25;
  }
  .metrics {
    --metric-columns: 2;
    row-gap: 14px;
  }
}
@container (width < 860px) {
  .report-meta {
    margin: 6px 0 16px;
    gap: 2px 12px;
  }
  .account-line {
    flex-basis: 100%;
    justify-content: space-between;
    gap: 2px 12px;
  }
  .data-dates {
    gap: 4px 16px;
  }
  .lead {
    font-size: 0.875rem;
  }
}
@container (width < 680px) {
  .report-heading {
    padding-bottom: 12px;
  }
  .finding {
    font-size: 1.375rem;
    line-height: 1.273;
    text-wrap: balance;
  }
  .lead {
    line-height: 1.43;
  }
  .report-actions {
    gap: 6px 8px;
    justify-content: space-between;
  }
  .report-actions > button {
    min-height: 44px;
    font-size: 0.8125rem;
    padding-inline: 10px;
  }
  .report-actions > .prices-action {
    padding-inline: 0;
  }
  .report-meta {
    margin: 2px 0 16px;
    gap: 0 10px;
  }
  .report-meta,
  dt {
    font-size: 0.78125rem;
    line-height: 18px;
  }
  .data-action {
    height: 40px;
  }
  .data-dates {
    gap: 2px 12px;
  }
  .metrics {
    margin-top: 16px;
    padding: 12px 0;
    --metric-gap: 10px;
  }
  dd {
    font-size: 1.125rem;
  }
}
@container (width < 510px) {
  .report-actions {
    width: 100%;
  }
}
@container (width < 365px) {
  .report-actions {
    gap: 4px;
  }
  .report-actions > button {
    padding-inline: 2px;
  }
  .prices-action:not([aria-busy='true']) :deep(svg) {
    display: none;
  }
  #overview-plan-trigger {
    gap: 4px;
  }
  #overview-plan-trigger :deep(svg) {
    width: 12px;
    height: 12px;
  }
  .report-meta {
    margin-top: 4px;
  }
  .account-line {
    gap: 4px;
  }
  .metrics {
    --metric-gap: 12px;
    row-gap: 12px;
  }
  dt {
    font-size: 0.75rem;
  }
}
</style>
