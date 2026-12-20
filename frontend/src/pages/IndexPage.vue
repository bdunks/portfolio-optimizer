<template>
  <section
    class="workspace-page overview-page mx-auto w-full gap-4 px-4 py-4"
    aria-labelledby="overview-title"
  >
    <WorkspacePageHeader
      eyebrow="Workspace overview"
      title="Overview"
      title-id="overview-title"
      subtitle="Current account state and API-supplied allocation context for a single local workspace."
    >
      <template #actions>
        <OverviewSyncStatus />
        <Button
          type="button"
          variant="outline"
          class="overview-page-action min-w-0 whitespace-normal"
          :disabled="store.actionState.syncPortfolio.pending || pricesPending"
          :aria-busy="store.actionState.syncPortfolio.pending"
          @click="syncPortfolio"
        >
          <LoaderCircle
            v-if="store.actionState.syncPortfolio.pending"
            aria-hidden="true"
            data-icon="inline-start"
            class="animate-spin"
          />
          <RefreshCw v-else aria-hidden="true" data-icon="inline-start" />
          {{ store.actionState.syncPortfolio.pending ? 'Syncing portfolio…' : 'Sync Portfolio' }}
        </Button>
        <Button
          type="button"
          variant="outline"
          class="overview-page-action min-w-0 whitespace-normal"
          :disabled="
            portfolio?.status !== 'ready' ||
            portfolio.source.toUpperCase() !== 'ETRADE' ||
            !portfolio.sync.complete ||
            portfolio.sync.generation < 1 ||
            pricesPending ||
            store.actionState.syncPortfolio.pending
          "
          :aria-busy="pricesPending"
          @click="refreshPrices"
        >
          <LoaderCircle
            v-if="pricesPending"
            aria-hidden="true"
            data-icon="inline-start"
            class="animate-spin"
          />
          {{ pricesPending ? 'Refreshing prices…' : 'Refresh Prices' }}
        </Button>
        <Button
          type="button"
          variant="outline"
          class="overview-page-action min-w-0 whitespace-normal"
          :disabled="!canRunOptimizer"
          :aria-busy="store.actionState.runOptimizer.pending"
          @click="runOptimizer"
        >
          <LoaderCircle
            v-if="store.actionState.runOptimizer.pending"
            aria-hidden="true"
            data-icon="inline-start"
            class="animate-spin"
          />
          <Play v-else aria-hidden="true" data-icon="inline-start" />
          {{ store.actionState.runOptimizer.pending ? 'Running optimizer…' : 'Run Optimizer' }}
        </Button>
        <ReviewTradesModal
          :run="overviewReviewRun"
          :presentation-state="
            overviewPending && overviewReviewRun
              ? 'pending'
              : overviewReviewRun
                ? 'current'
                : 'none'
          "
        >
          <Button variant="default" size="sm" :disabled="!overviewReviewRun">
            Review Trades <span aria-hidden="true">→</span>
          </Button>
        </ReviewTradesModal>
      </template>
    </WorkspacePageHeader>
    <OptimizerOperationNotice />
    <EtradeOAuthPanel />

    <OverviewStatusAlert :data-ready="workspaceReadiness.dataReady" />
    <section
      class="summary-grid overview-summary-grid grid grid-cols-1 gap-4 sm:grid-cols-2 xl:grid-cols-5"
      aria-label="Current optimization outcomes"
    >
      <Card class="summary-card min-w-0">
        <CardHeader class="gap-1 pb-2">
          <CardTitle
            role="heading"
            aria-level="2"
            class="text-sm font-medium text-muted-foreground"
          >
            Selected gross losses
          </CardTitle>
        </CardHeader>
        <CardContent class="grid gap-1">
          <p class="m-0! text-2xl font-semibold tracking-tight tabular-nums">
            {{
              overviewHasSelectedBasket && overviewGrossLossUsd !== null
                ? formatUsd(overviewGrossLossUsd)
                : 'Unavailable'
            }}
          </p>
          <CardDescription>
            {{
              overviewHasSelectedBasket
                ? 'Gross losses from selected SELL lots only'
                : 'No selected current recommendation basket'
            }}
          </CardDescription>
        </CardContent>
      </Card>
      <Card class="summary-card min-w-0">
        <CardHeader class="gap-1 pb-2">
          <CardTitle
            role="heading"
            aria-level="2"
            class="text-sm font-medium text-muted-foreground"
          >
            Estimated tax benefit
          </CardTitle>
        </CardHeader>
        <CardContent class="grid gap-1">
          <p
            class="m-0! text-2xl font-semibold tracking-tight tabular-nums"
            :class="
              usdTone(overviewHasSelectedBasket ? overviewRun?.estimated_tax_benefit_usd : null)
            "
          >
            {{ overviewTaxBenefitLabel }}
          </p>
          <CardDescription>{{ overviewTaxBenefitExplanation }}</CardDescription>
        </CardContent>
      </Card>
      <Card class="summary-card min-w-0">
        <CardHeader class="gap-1 pb-2">
          <CardTitle
            role="heading"
            aria-level="2"
            class="text-sm font-medium text-muted-foreground"
          >
            ST / LT realized P/L
          </CardTitle>
        </CardHeader>
        <CardContent class="grid gap-1">
          <p class="m-0! text-base font-medium tabular-nums">
            <span
              :class="
                usdTone(overviewHasSelectedBasket ? overviewRun?.estimated_realized_st_usd : null)
              "
              >ST {{ overviewRealizedStLabel }}</span
            >
            <span class="text-muted-foreground"> / </span>
            <span
              :class="
                usdTone(overviewHasSelectedBasket ? overviewRun?.estimated_realized_lt_usd : null)
              "
              >LT {{ overviewRealizedLtLabel }}</span
            >
          </p>
          <CardDescription>Signed run estimates for the selected current basket</CardDescription>
        </CardContent>
      </Card>
      <Card class="summary-card min-w-0">
        <CardHeader class="gap-1 pb-2">
          <CardTitle
            role="heading"
            aria-level="2"
            class="text-sm font-medium text-muted-foreground"
          >
            Direct equities
          </CardTitle>
        </CardHeader>
        <CardContent class="grid gap-1">
          <p class="m-0! text-2xl font-semibold tracking-tight tabular-nums">
            {{ usTransition?.direct_equity_count ?? 'Unavailable' }}
          </p>
          <CardDescription>Current US stock positions, excluding funds</CardDescription>
          <p class="m-0! text-xs text-muted-foreground tabular-nums">
            Account positions: {{ accountCounts.positionCount ?? 'Unavailable' }} · Tax lots:
            {{ accountCounts.lotCount ?? 'Unavailable' }}
          </p>
        </CardContent>
      </Card>
      <Card class="summary-card min-w-0">
        <CardHeader class="gap-1 pb-2">
          <CardTitle
            role="heading"
            aria-level="2"
            class="text-sm font-medium text-muted-foreground"
          >
            Approved ETF share
          </CardTitle>
        </CardHeader>
        <CardContent class="grid gap-1">
          <p class="m-0! text-2xl font-semibold tracking-tight tabular-nums">
            {{
              usTransition?.current.etf_pct == null
                ? 'Unavailable'
                : formatPercent(usTransition.current.etf_pct)
            }}
          </p>
          <CardDescription>Current composition of the US sleeve</CardDescription>
        </CardContent>
      </Card>
    </section>
    <section
      class="workspace-card transition-card min-w-0 rounded-xl border border-border bg-card p-4 shadow-sm"
    >
      <USAllocationTransition
        :transition="usTransition"
        :review="Boolean(overviewRun)"
        :allowed-etf-tickers="transitionEtfTickers"
      />
    </section>

    <section
      class="content-grid grid items-start gap-4 grid-cols-1 lg:grid-cols-[345px_minmax(0,1fr)]"
    >
      <div class="grid min-w-0 content-start gap-4">
        <Card class="workspace-card allocation-card min-w-0">
          <CardContent class="pt-4">
            <AllocationTargets
              :allocation="allocation"
              :labels="effectLabels"
              :exposure-cache="exposureCache"
              :exposure-pending="exposurePending"
              :exposure-error="exposureError"
              :exposure-load-error="exposureLoadError"
              @refresh="refreshExposure"
            />
          </CardContent>
        </Card>
        <Card class="workspace-card policy-card min-w-0">
          <CardHeader class="flex flex-row items-center justify-between gap-2 pb-2">
            <h2 class="m-0! text-base! font-semibold!">Allowed ETF Sets</h2>
            <Button as-child variant="outline" size="sm">
              <RouterLink to="/policy">Edit <span aria-hidden="true">→</span></RouterLink>
            </Button>
          </CardHeader>
          <CardContent class="grid gap-3">
            <template v-if="activePolicy">
              <ul class="m-0! grid gap-2 p-0!">
                <li
                  v-for="sleeve in activePolicy.sleeves"
                  :key="sleeve.sleeve_key"
                  class="flex flex-wrap items-center justify-between gap-2 list-none"
                >
                  <span class="text-sm">{{ sleeve.display_name }}</span>
                  <span v-if="sleeve.etfs.length" class="flex flex-wrap gap-1">
                    <Badge v-for="ticker in sleeve.etfs" :key="ticker" variant="outline">{{
                      ticker
                    }}</Badge>
                  </span>
                  <span v-else class="text-xs text-muted-foreground"
                    >No replacement candidates</span
                  >
                </li>
              </ul>
            </template>
            <p v-else class="m-0! text-sm text-muted-foreground">Saved ETF sets unavailable.</p>
          </CardContent>
        </Card>
        <Card class="workspace-card transition-rules-card min-w-0">
          <CardHeader class="pb-2"
            ><h2 class="m-0! text-base! font-semibold!">Transition Rules</h2></CardHeader
          >
          <CardContent>
            <ul class="m-0! grid gap-1 p-0! text-sm tabular-nums">
              <li class="list-none">
                ✓ Gain budget: {{ activeSettings ? gainBudgetLabel : 'unavailable' }}
              </li>
              <li class="list-none">
                ✓ Sell ticker batch limit:
                {{ activeSettings?.max_sell_tickers_per_batch ?? 'unavailable' }}
              </li>
              <li class="list-none">
                ✓ Sell lot batch limit:
                {{ activeSettings?.max_sell_lots_per_batch ?? 'unavailable' }}
              </li>
              <li class="list-none">
                ✓ Total order batch limit:
                {{ activeSettings?.max_total_orders_per_batch ?? 'unavailable' }}
              </li>
            </ul>
          </CardContent>
        </Card>
      </div>
      <OverviewRecommendations
        :run="overviewReviewRun"
        :pending="overviewPending"
        class="min-w-0"
      />
    </section>
  </section>
</template>

<script setup lang="ts">
import { computed, onMounted, ref, watch } from 'vue';

import { Badge } from '@/components/ui/badge';
import { Button } from '@/components/ui/button';
import OptimizerOperationNotice from '@/components/OptimizerOperationNotice.vue';
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from '@/components/ui/card';
import { LoaderCircle, Play, RefreshCw } from '@lucide/vue';
import { RouterLink } from 'vue-router';
import AllocationTargets from '@/components/AllocationTargets.vue';

import OverviewRecommendations from './OverviewRecommendations.vue';
import ReviewTradesModal from '@/components/ReviewTradesModal.vue';
import WorkspacePageHeader from '@/components/WorkspacePageHeader.vue';
import { formatPercent, formatSignedUsd, formatUsd } from '@/utils/display-values';
import { isNegativeExactUsd, isZeroExactUsd } from '@/utils/exact-usd';
import USAllocationTransition from '@/components/USAllocationTransition.vue';
import { useWorkspaceStore } from '@/stores/workspace-store';
import {
  canonicalLegs,
  selectedSellGrossLossUsd,
  selectionFromRun,
  hasValidRunLinkage,
} from './recommendations-state';
import { api } from '@/services/api';
import { completeFrozenRunSleeveLabels } from './run-context';
import {
  selectWorkspaceRunPresentation,
  selectWorkspaceReadiness,
} from '@/stores/workspace-selectors';
import OverviewStatusAlert from './OverviewStatusAlert.vue';
import OverviewSyncStatus from './OverviewSyncStatus.vue';
import EtradeOAuthPanel from '@/components/EtradeOAuthPanel.vue';

const store = useWorkspaceStore();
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
const activePolicy = computed(() => store.activePolicy);
const runPresentation = computed(() => selectWorkspaceRunPresentation(store, store.currentRun));
const runDisplayContext = computed(() => runPresentation.value.displayContext);
const currentRunMatches = computed(() => runPresentation.value.currentRunMatches);

const overviewPending = computed(
  () =>
    store.workspaceResourceLoadPending ||
    store.actionState.syncPortfolio.pending ||
    store.actionState.runOptimizer.pending ||
    store.optimizerOperationPending,
);
const overviewRun = computed(() => {
  const run = store.currentRun;
  if (!run || !currentRunMatches.value) return null;
  return hasValidRunLinkage(run) ? run : null;
});
const overviewReviewRun = computed(() => {
  const run = store.currentRun;
  if (store.optimizerOperationPending && run && hasValidRunLinkage(run)) return run;
  return overviewRun.value;
});
const overviewSelection = computed(() => {
  const run = overviewRun.value;
  if (!run) return null;
  try {
    return selectionFromRun(run);
  } catch {
    return null;
  }
});
const overviewSelectedGroupIds = computed(() => overviewSelection.value?.selected_group_ids ?? []);
const overviewHasSelectedBasket = computed(() => overviewSelectedGroupIds.value.length > 0);
const overviewGrossLossUsd = computed(() => {
  const run = overviewRun.value;
  if (!run || !overviewHasSelectedBasket.value) return null;
  try {
    return selectedSellGrossLossUsd(canonicalLegs(run));
  } catch {
    return null;
  }
});
const overviewTaxBenefitLabel = computed(() => {
  const run = overviewRun.value;
  if (!run || !overviewHasSelectedBasket.value || run.estimated_tax_benefit_usd === null) {
    return 'Unavailable';
  }
  return formatUsd(run.estimated_tax_benefit_usd);
});
const overviewTaxBenefitExplanation = computed(() => {
  const run = overviewRun.value;
  if (!run || !overviewHasSelectedBasket.value) return 'No selected current recommendation basket';
  if (run.estimated_tax_benefit_usd === null) {
    return `Estimate unavailable · ${run.estimated_tax_benefit_status.replaceAll('_', ' ')}`;
  }
  return 'API estimate for the selected current basket';
});
const overviewRealizedStLabel = computed(() =>
  overviewRun.value && overviewHasSelectedBasket.value
    ? formatSignedUsd(overviewRun.value.estimated_realized_st_usd)
    : 'Unavailable',
);
const overviewRealizedLtLabel = computed(() =>
  overviewRun.value && overviewHasSelectedBasket.value
    ? formatSignedUsd(overviewRun.value.estimated_realized_lt_usd)
    : 'Unavailable',
);
const policyLabels = computed(() =>
  Object.fromEntries(
    (activePolicy.value?.sleeves ?? []).map((sleeve) => [sleeve.sleeve_key, sleeve.display_name]),
  ),
);
const runAllocation = computed(() => overviewRun.value?.portfolio_effects?.allocation ?? null);
const allocation = computed(() => runAllocation.value ?? portfolio.value?.allocation ?? null);
const effectLabels = computed(() => {
  if (!runAllocation.value) return policyLabels.value;
  const sleeveKeys = [
    ...Object.keys(runAllocation.value.current?.sleeve_weights_pct ?? {}),
    ...Object.keys(runAllocation.value.proposed?.sleeve_weights_pct ?? {}),
    ...Object.keys(runAllocation.value.target?.sleeve_weights_pct ?? {}),
  ];
  return completeFrozenRunSleeveLabels(runDisplayContext.value, sleeveKeys);
});
const usTransition = computed(() => {
  if (overviewRun.value) return overviewRun.value.portfolio_effects?.us_transition ?? null;
  return workspaceReadiness.value.dataReady &&
    !store.workspaceResourceLoadPending &&
    !store.actionState.syncPortfolio.pending
    ? (portfolio.value?.us_transition ?? null)
    : null;
});
const transitionEtfTickers = computed(() => {
  const key = usTransition.value?.sleeve_key;
  if (overviewRun.value) {
    return runDisplayContext.value?.allowed_securities
      ?.filter((item) => item.sleeve_key === key)
      .sort((a, b) => a.priority - b.priority)
      .map((item) => item.ticker);
  }
  if (store.resourceFreshness.policy.status !== 'fresh') return;
  return activePolicy.value?.sleeves.find((sleeve) => sleeve.sleeve_key === key)?.etfs;
});

const activeSettings = computed(() => activePolicy.value?.settings ?? null);
const gainBudgetLabel = computed(() => {
  const budget = activeSettings.value?.gain_budget_usd;
  if (budget == null) return 'Uncapped';
  const isZero = isZeroExactUsd(budget);
  if (isZero === null) return 'Unavailable';
  return isZero ? 'Blocks appreciated gains' : `${formatUsd(budget)} cap`;
});
const pricesPending = computed(() => !!store.actionState.refreshPrices?.pending);
const workspaceReadiness = computed(() =>
  selectWorkspaceReadiness({
    health: store.health,
    portfolio: portfolio.value,
    activePolicy: activePolicy.value,
    resourceFreshness: store.resourceFreshness,

    resourceReadsPending: store.workspaceResourceLoadPending,
    syncPending: store.actionState.syncPortfolio.pending || pricesPending.value,
    runPending: store.actionState.runOptimizer.pending,
  }),
);
const canRunOptimizer = computed(
  () => store.optimizerControlsAvailable && workspaceReadiness.value.canRunOptimizer,
);
const accountCounts = computed(() => {
  const confirmedPortfolio = store.overviewLotCountGeneration !== null ? portfolio.value : null;
  return {
    positionCount:
      confirmedPortfolio?.status === 'ready' ? confirmedPortfolio.position_count : null,
    lotCount: store.overviewLotCount,
  };
});

async function syncPortfolio(): Promise<void> {
  try {
    await store.syncPortfolio();
  } catch {
    // The store retains a structured ApiError for visible presentation in this page.
  }
}

async function refreshPrices(): Promise<void> {
  try {
    await store.refreshPrices();
  } catch {
    // The store retains a structured ApiError for visible presentation in this page.
  }
}

async function runOptimizer(): Promise<void> {
  if (!canRunOptimizer.value) return;
  try {
    await store.runOptimizer({});
  } catch {
    // The store retains a structured ApiError for visible presentation in this page.
  }
}

onMounted(() => {
  void loadExposureCache();
  void store.ensureInitialWorkspace();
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

function usdTone(value: string | null | undefined): string {
  if (isZeroExactUsd(value) !== false) return '';
  return isNegativeExactUsd(value) ? 'text-negative' : 'text-positive';
}
</script>
