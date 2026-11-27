<template>
  <section
    class="workspace-page overview-page tw:mx-auto tw:w-full tw:max-w-[1800px] tw:gap-4 tw:px-4 tw:py-4"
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
          class="overview-page-action tw:min-w-0 tw:whitespace-normal"
          :disabled="store.actionState.syncPortfolio.pending"
          :aria-busy="store.actionState.syncPortfolio.pending"
          @click="syncPortfolio"
        >
          <LoaderCircle
            v-if="store.actionState.syncPortfolio.pending"
            aria-hidden="true"
            data-icon="inline-start"
            class="tw:animate-spin"
          />
          <RefreshCw v-else aria-hidden="true" data-icon="inline-start" />
          {{ store.actionState.syncPortfolio.pending ? 'Syncing portfolio…' : 'Sync Portfolio' }}
        </Button>
        <Button
          type="button"
          variant="outline"
          class="overview-page-action tw:min-w-0 tw:whitespace-normal"
          :disabled="!canRunOptimizer"
          :aria-busy="store.actionState.runOptimizer.pending"
          @click="runOptimizer"
        >
          <LoaderCircle
            v-if="store.actionState.runOptimizer.pending"
            aria-hidden="true"
            data-icon="inline-start"
            class="tw:animate-spin"
          />
          <Play v-else aria-hidden="true" data-icon="inline-start" />
          {{ store.actionState.runOptimizer.pending ? 'Running optimizer…' : 'Run Optimizer' }}
        </Button>
        <ReviewTradesModal
          :run="overviewRun"
          :presentation-state="overviewRun ? 'current' : overviewPending ? 'pending' : 'none'"
        >
          <Button variant="default" size="sm" :disabled="!overviewRun">
            Review Trades <span aria-hidden="true">→</span>
          </Button>
        </ReviewTradesModal>
      </template>
    </WorkspacePageHeader>

    <OverviewStatusAlert :data-ready="workspaceReadiness.dataReady" />
    <section
      class="summary-grid overview-summary-grid tw:grid tw:grid-cols-1 tw:gap-4 tw:sm:grid-cols-2 tw:xl:grid-cols-5"
      aria-label="Current optimization outcomes"
    >
      <Card class="summary-card tw:min-w-0">
        <CardHeader class="tw:gap-1 tw:pb-2">
          <CardTitle
            role="heading"
            aria-level="2"
            class="tw:text-sm tw:font-medium tw:text-muted-foreground"
          >
            Selected gross losses
          </CardTitle>
        </CardHeader>
        <CardContent class="tw:grid tw:gap-1">
          <p class="tw:m-0! tw:text-2xl tw:font-semibold tw:tracking-tight tw:tabular-nums">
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
      <Card class="summary-card tw:min-w-0">
        <CardHeader class="tw:gap-1 tw:pb-2">
          <CardTitle
            role="heading"
            aria-level="2"
            class="tw:text-sm tw:font-medium tw:text-muted-foreground"
          >
            Estimated tax benefit
          </CardTitle>
        </CardHeader>
        <CardContent class="tw:grid tw:gap-1">
          <p class="tw:m-0! tw:text-2xl tw:font-semibold tw:tracking-tight tw:tabular-nums">
            {{ overviewTaxBenefitLabel }}
          </p>
          <CardDescription>{{ overviewTaxBenefitExplanation }}</CardDescription>
        </CardContent>
      </Card>
      <Card class="summary-card tw:min-w-0">
        <CardHeader class="tw:gap-1 tw:pb-2">
          <CardTitle
            role="heading"
            aria-level="2"
            class="tw:text-sm tw:font-medium tw:text-muted-foreground"
          >
            ST / LT realized P/L
          </CardTitle>
        </CardHeader>
        <CardContent class="tw:grid tw:gap-1">
          <p class="tw:m-0! tw:text-base tw:font-medium tw:tabular-nums">
            ST {{ overviewRealizedStLabel }} <span class="tw:text-muted-foreground">/</span> LT
            {{ overviewRealizedLtLabel }}
          </p>
          <CardDescription>Signed run estimates for the selected current basket</CardDescription>
        </CardContent>
      </Card>
      <Card class="summary-card tw:min-w-0">
        <CardHeader class="tw:gap-1 tw:pb-2">
          <CardTitle
            role="heading"
            aria-level="2"
            class="tw:text-sm tw:font-medium tw:text-muted-foreground"
          >
            Direct equities
          </CardTitle>
        </CardHeader>
        <CardContent class="tw:grid tw:gap-1">
          <p class="tw:m-0! tw:text-2xl tw:font-semibold tw:tracking-tight tw:tabular-nums">
            {{ usTransition?.direct_equity_count ?? 'Unavailable' }}
          </p>
          <CardDescription>Direct equity positions in US transition</CardDescription>
          <p class="tw:m-0! tw:text-xs tw:text-muted-foreground">
            Account positions: {{ accountCounts.positionCount ?? 'Unavailable' }} · Tax lots:
            {{ accountCounts.lotCount ?? 'Unavailable' }}
          </p>
        </CardContent>
      </Card>
      <Card class="summary-card tw:min-w-0">
        <CardHeader class="tw:gap-1 tw:pb-2">
          <CardTitle
            role="heading"
            aria-level="2"
            class="tw:text-sm tw:font-medium tw:text-muted-foreground"
          >
            US ETF transition
          </CardTitle>
        </CardHeader>
        <CardContent class="tw:grid tw:gap-1">
          <p class="tw:m-0! tw:text-2xl tw:font-semibold tw:tracking-tight tw:tabular-nums">
            {{
              usTransition?.current.etf_pct == null
                ? 'Unavailable'
                : formatPercent(usTransition.current.etf_pct)
            }}
          </p>
          <progress
            v-if="usTransition?.current.etf_pct != null"
            class="tw:h-1 tw:w-full"
            :value="Math.min(100, Math.max(0, Number(usTransition.current.etf_pct)))"
            max="100"
            aria-label="US ETF transition percentage"
          />
          <CardDescription>Current ETF allocation</CardDescription>
        </CardContent>
      </Card>
    </section>
    <section class="workspace-card transition-card tw:min-w-0">
      <USAllocationTransition
        :transition="usTransition"
        :allowed-etf-tickers="transitionEtfTickers"
      />
    </section>

    <section
      class="content-grid tw:grid tw:items-start tw:gap-4 tw:grid-cols-1 tw:lg:grid-cols-[345px_minmax(0,1fr)]"
    >
      <div class="tw:grid tw:min-w-0 tw:content-start tw:gap-4">
        <Card class="workspace-card allocation-card tw:min-w-0">
          <CardContent class="tw:pt-4">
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
        <Card class="workspace-card policy-card tw:min-w-0">
          <CardHeader
            class="tw:flex tw:flex-row tw:items-center tw:justify-between tw:gap-2 tw:pb-2"
          >
            <h2 class="tw:m-0! tw:text-base! tw:font-semibold!">Allowed ETF Sets</h2>
            <Button as-child variant="outline" size="sm">
              <RouterLink to="/policy">Edit <span aria-hidden="true">→</span></RouterLink>
            </Button>
          </CardHeader>
          <CardContent class="tw:grid tw:gap-3">
            <template v-if="activePolicy">
              <ul class="tw:m-0! tw:grid tw:gap-2 tw:p-0!">
                <li
                  v-for="sleeve in activePolicy.sleeves"
                  :key="sleeve.sleeve_key"
                  class="tw:flex tw:flex-wrap tw:items-center tw:justify-between tw:gap-2 tw:list-none"
                >
                  <span class="tw:text-sm">{{ sleeve.display_name }}</span>
                  <span v-if="sleeve.etfs.length" class="tw:flex tw:flex-wrap tw:gap-1">
                    <Badge v-for="ticker in sleeve.etfs" :key="ticker" variant="outline">{{
                      ticker
                    }}</Badge>
                  </span>
                  <span v-else class="tw:text-xs tw:text-muted-foreground"
                    >No replacement candidates</span
                  >
                </li>
              </ul>
            </template>
            <p v-else class="tw:m-0! tw:text-sm tw:text-muted-foreground">
              Saved ETF sets unavailable.
            </p>
          </CardContent>
        </Card>
        <Card class="workspace-card transition-rules-card tw:min-w-0">
          <CardHeader class="tw:pb-2"
            ><h2 class="tw:m-0! tw:text-base! tw:font-semibold!">Transition Rules</h2></CardHeader
          >
          <CardContent>
            <ul class="tw:m-0! tw:grid tw:gap-1 tw:p-0! tw:text-sm">
              <li class="tw:list-none">
                ✓ Gain budget: {{ activeSettings ? gainBudgetLabel : 'unavailable' }}
              </li>
              <li class="tw:list-none">
                ✓ Sell ticker batch limit:
                {{ activeSettings?.max_sell_tickers_per_batch ?? 'unavailable' }}
              </li>
              <li class="tw:list-none">
                ✓ Sell lot batch limit:
                {{ activeSettings?.max_sell_lots_per_batch ?? 'unavailable' }}
              </li>
              <li class="tw:list-none">
                ✓ Total order batch limit:
                {{ activeSettings?.max_total_orders_per_batch ?? 'unavailable' }}
              </li>
            </ul>
          </CardContent>
        </Card>
      </div>
      <OverviewRecommendations :run="overviewRun" :pending="overviewPending" class="tw:min-w-0" />
    </section>
  </section>
</template>

<script setup lang="ts">
import { computed, onMounted, ref } from 'vue';

import { Badge } from '@/components/ui/badge';
import { Button } from '@/components/ui/button';
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from '@/components/ui/card';
import { LoaderCircle, Play, RefreshCw } from '@lucide/vue';
import { RouterLink } from 'vue-router';
import AllocationTargets from '@/components/AllocationTargets.vue';

import OverviewRecommendations from './OverviewRecommendations.vue';
import ReviewTradesModal from '@/components/ReviewTradesModal.vue';
import WorkspacePageHeader from '@/components/WorkspacePageHeader.vue';
import { formatPercent, formatSignedUsd, formatUsd } from '@/utils/display-values';
import { isZeroExactUsd } from '@/utils/exact-usd';
import USAllocationTransition from '@/components/USAllocationTransition.vue';
import { useWorkspace } from '@/composables/use-workspace';
import {
  canonicalLegs,
  selectedSellGrossLossUsd,
  selectionFromRun,
  unlinkedLegs,
} from './recommendations-state';
import { api } from '@/services/api';
import { completeFrozenRunSleeveLabels } from './run-context';
import { useQuery } from '@tanstack/vue-query';
import { selectRunPresentation, selectWorkspaceReadiness } from '@/stores/workspace-selectors';
import OverviewStatusAlert from './OverviewStatusAlert.vue';
import OverviewSyncStatus from './OverviewSyncStatus.vue';

const store = useWorkspace();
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
    exposureCache.value = await api.refreshExposureCache();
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
const runPresentation = computed(() =>
  selectRunPresentation({
    run: store.currentRun,

    view: store.currentRunView,
    proposedRunIsStale: store.proposedRunIsStale,
    health: store.health,
    portfolio: portfolio.value,
    activePolicy: activePolicy.value,
    resourceFreshness: store.resourceFreshness,

    resourceReadsPending: store.workspaceResourceLoadPending,
    reviewMutationPending: store.reviewMutationPending,
  }),
);
const runDisplayContext = computed(() => runPresentation.value.displayContext);
const currentRunMatches = computed(() => runPresentation.value.currentRunMatches);

const overviewPending = computed(
  () =>
    store.workspaceResourceLoadPending ||
    store.actionState.syncPortfolio.pending ||
    store.actionState.runOptimizer.pending ||
    store.reviewMutationPending,
);
const overviewRun = computed(() => {
  const run = store.currentRun;
  if (!run || !currentRunMatches.value || overviewPending.value) return null;
  try {
    const canonicalIds = new Set(canonicalLegs(run).map((leg) => leg.leg_id));
    if (unlinkedLegs(run).length > 0) return null;
    if (run.groups.some((group) => group.leg_ids.some((id) => !canonicalIds.has(id)))) return null;
    return run;
  } catch {
    return null;
  }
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
  const runTransition = overviewRun.value?.portfolio_effects?.us_transition;
  if (runTransition) return runTransition;
  return workspaceReadiness.value.dataReady &&
    !store.workspaceResourceLoadPending &&
    !store.actionState.syncPortfolio.pending
    ? (portfolio.value?.us_transition ?? null)
    : null;
});
const transitionEtfTickers = computed(() => {
  if (store.resourceFreshness.policy.status !== 'fresh') return [];
  const transition = usTransition.value;
  if (!transition) return [];
  return (
    activePolicy.value?.sleeves.find((sleeve) => sleeve.sleeve_key === transition.sleeve_key)
      ?.etfs ?? []
  );
});

const activeSettings = computed(() => activePolicy.value?.settings ?? null);
const gainBudgetLabel = computed(() => {
  const budget = activeSettings.value?.gain_budget_usd;
  if (budget == null) return 'Uncapped';
  const isZero = isZeroExactUsd(budget);
  if (isZero === null) return 'Unavailable';
  return isZero ? 'Blocks appreciated gains' : `${formatUsd(budget)} cap`;
});
const workspaceReadiness = computed(() =>
  selectWorkspaceReadiness({
    health: store.health,
    portfolio: portfolio.value,
    activePolicy: activePolicy.value,
    resourceFreshness: store.resourceFreshness,

    resourceReadsPending: store.workspaceResourceLoadPending,
    syncPending: store.actionState.syncPortfolio.pending,
    runPending: store.actionState.runOptimizer.pending,
  }),
);
const canRunOptimizer = computed(() => workspaceReadiness.value.canRunOptimizer);
const lotTotalQuery = useQuery({
  queryKey: computed(() => ['overview-lot-total', workspaceReadiness.value.sourceGeneration]),
  queryFn: () => api.getLots({ limit: 1, offset: 0 }),
  enabled: computed(
    () =>
      workspaceReadiness.value.dataReady &&
      !store.workspaceResourceLoadPending &&
      !store.actionState.syncPortfolio.pending,
  ),
});
const accountCounts = computed(() => {
  const confirmedPortfolio =
    workspaceReadiness.value.dataReady &&
    !store.workspaceResourceLoadPending &&
    !store.actionState.syncPortfolio.pending
      ? portfolio.value
      : null;
  const response = lotTotalQuery.data.value;
  const lotCount =
    confirmedPortfolio &&
    lotTotalQuery.isSuccess.value &&
    !lotTotalQuery.isFetching.value &&
    response?.source_generation === confirmedPortfolio.sync.generation
      ? response.total
      : null;
  return {
    positionCount:
      confirmedPortfolio?.status === 'ready' ? confirmedPortfolio.position_count : null,
    lotCount,
  };
});

async function syncPortfolio(): Promise<void> {
  try {
    await store.syncPortfolio();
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
});
</script>
