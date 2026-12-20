<template>
  <section
    class="workspace-page recommendations-page mx-auto my-0! min-w-0 px-4 py-4"
    data-recommendations-root
    aria-labelledby="recommendations-title"
  >
    <WorkspacePageHeader
      eyebrow="Planning review"
      title="Recommendations"
      title-id="recommendations-title"
      subtitle="Review ranked groups and proposed orders. Changing SELL groups re-solves the same frozen inputs; it never approves or places trades."
    />
    <OptimizerStartControls class="mt-3" :ready="workspaceReadiness.canRunOptimizer" />
    <OptimizerOperationNotice />

    <section
      v-if="store.optimizerStartsAvailable === true && !workspaceReadiness.canRunOptimizer"
      class="mt-4 grid min-w-0 gap-3"
      aria-label="Recommendation controls"
    >
      <p
        v-if="workspaceReadiness.unclassifiedHoldings"
        class="m-0 text-sm text-muted-foreground"
        role="status"
      >
        Unclassified holdings remain included in account value, but are not assigned to a sleeve or
        treated as equity, ETF, or cash. Review the broker classification and sync again; new runs
        and re-solves are blocked until classification is supported.
      </p>
      <p v-else class="m-0 text-sm text-muted-foreground" role="status">
        A new run requires a ready synchronized portfolio, healthy local API, and valid active
        policy.
      </p>
    </section>

    <div class="mt-3 grid min-w-0 gap-2" aria-label="Recommendation request errors">
      <ApiActionError
        :error="store.actionState.loadHealth.error"
        title="Local API health could not be loaded"
      />
      <ApiActionError
        :error="store.actionState.loadPortfolio.error"
        title="Portfolio or allocation policy could not be loaded"
      />
      <ApiActionError
        :error="store.actionState.runOptimizer.error"
        title="Recommendation run failed"
      />
      <ApiActionError
        :error="store.actionState.openSavedRun.error"
        title="Saved run could not be opened"
      />
      <ApiActionError
        :error="store.actionState.recalculateSelection.error"
        title="Selection re-solve failed; the last successful API selection remains in view"
      />
    </div>
    <ResourceFreshnessNotice />

    <WorkspaceEmptyState
      v-if="!currentRun"
      class="mt-4"
      :title="loadingRun ? 'Loading recommendations' : 'No recommendation run loaded'"
    >
      <template v-if="loadingRun">The local API is preparing or reopening a run.</template>
      <template v-else
        >Reopen a saved run from Activity<span v-if="store.optimizerStartsAvailable">
          or run the optimizer above</span
        >.</template
      >
    </WorkspaceEmptyState>

    <template v-else>
      <Alert
        v-if="runPresentation.state !== 'current' || linkageValid"
        class="mt-3"
        role="status"
        :variant="
          runPresentation.state === 'current'
            ? 'positive'
            : runPresentation.state === 'stale' || runPresentation.state === 'unverified'
              ? 'warning'
              : 'info'
        "
      >
        <AlertDescription>
          <template v-if="runPresentation.state === 'saved'"
            >Historical saved run · frozen API context · read-only. This is not the current
            portfolio basket.</template
          >
          <template
            v-else-if="runPresentation.state === 'stale' || store.currentRunView === 'stale'"
            >This run is stale and read-only. Returned values are not current portfolio
            recommendations.</template
          >
          <template v-else-if="runPresentation.state === 'pending'"
            >Selection update is awaiting API confirmation. Showing the last confirmed run and
            selection; selection is disabled.</template
          >
          <template v-else-if="runPresentation.state === 'unverified'"
            >Run provenance or recommendation linkage could not be verified. Values are not
            confirmed and review or selection is disabled.</template
          >
          <template v-else-if="linkageValid">Current API-confirmed run</template>
        </AlertDescription>
      </Alert>

      <section
        class="mt-3 grid min-w-0 gap-2 rounded-lg border border-border bg-card p-4"
        aria-label="Run summary"
      >
        <p class="m-0 text-sm"><strong>Run outcome:</strong> {{ currentRun.status }}</p>
        <BasketScope v-if="showConfirmedMetrics" :run="currentRun" />
        <p v-if="!showConfirmedMetrics" class="m-0 text-sm text-muted-foreground">
          Metrics and basket totals are unavailable because this run could not be verified.
        </p>
        <dl v-else class="m-0 grid grid-cols-1 gap-x-4 gap-y-2 text-sm sm:grid-cols-3">
          <div>
            <dt class="text-muted-foreground">Realized ST / LT</dt>
            <dd class="m-0 font-medium tabular-nums">
              <span :class="usdTone(currentRun.estimated_realized_st_usd)">{{
                formatUsd(currentRun.estimated_realized_st_usd)
              }}</span>
              /
              <span :class="usdTone(currentRun.estimated_realized_lt_usd)">{{
                formatUsd(currentRun.estimated_realized_lt_usd)
              }}</span>
            </dd>
          </div>
          <div>
            <dt class="text-muted-foreground">Estimated tax benefit</dt>
            <dd class="m-0 font-medium tabular-nums break-words">
              <span :class="usdTone(currentRun.estimated_tax_benefit_usd)">{{
                formatUsd(
                  currentRun.estimated_tax_benefit_usd,
                  `Unavailable (${currentRun.estimated_tax_benefit_status || 'not returned'})`,
                )
              }}</span>
            </dd>
          </div>
          <div>
            <dt class="text-muted-foreground">Cash before / after</dt>
            <dd class="m-0 font-medium tabular-nums">
              {{ formatUsd(currentRun.cash_before_usd) }} /
              {{ formatUsd(currentRun.cash_after_usd) }}
            </dd>
          </div>
        </dl>
        <p v-if="outcomeMessage" class="m-0 text-sm" role="status">{{ outcomeMessage }}</p>
        <AllocationReview v-if="showConfirmedMetrics" :run="currentRun" />
        <USAllocationTransition
          v-if="showConfirmedMetrics"
          :transition="currentRun.portfolio_effects?.us_transition ?? null"
          review
        />
        <ul
          v-if="currentRun.warnings.length"
          class="m-0 list-disc pl-5 text-sm text-warning wrap-anywhere"
        >
          <li v-for="warning in currentRun.warnings" :key="warning">
            {{ warningLabels[warning] ?? warning }}
          </li>
        </ul>
        <p v-if="!linkageValid" class="m-0 text-sm text-negative" role="alert">
          Recommendation leg references are missing or inconsistent. Group mutations and trade
          review are disabled.
        </p>
        <details v-if="showConfirmedMetrics" class="rounded-md border border-border px-3 py-2">
          <summary class="cursor-pointer font-medium">Frozen run assumptions</summary>
          <p class="mb-0 mt-2 text-sm">
            Proposed trade date: {{ currentRun.proposed_trade_date ?? 'Unavailable' }} · Basket
            revision: {{ currentRun.basket_revision }} · Quotes updated:
            {{ currentRun.prices_updated_at ?? 'Unavailable' }}
          </p>
          <dl class="m-0 grid grid-cols-[auto_1fr] gap-x-3 gap-y-1">
            <template v-for="(value, key) in currentRun.batch_settings" :key="key">
              <dt class="text-muted-foreground">{{ humanizeLabel(key) }}</dt>
              <dd class="m-0 break-words">{{ displayJsonValue(key, value) }}</dd>
            </template>
          </dl>
          <p v-if="!runDisplayContext?.available" class="mb-0 mt-2 text-sm">
            Frozen policy settings unavailable. Active policy is not used to reconstruct this
            historical run.
          </p>
          <div v-else class="mt-2 grid gap-2 text-sm">
            <p v-if="runDisplayContext.settings === null" class="m-0">
              Frozen policy settings: Unavailable
            </p>
            <dl v-else class="m-0 grid grid-cols-[auto_1fr] gap-x-3 gap-y-1">
              <template v-for="(value, key) in runDisplayContext.settings" :key="`setting-${key}`">
                <dt class="text-muted-foreground">{{ humanizeLabel(key) }}</dt>
                <dd class="m-0 break-words">{{ displayJsonValue(key, value) }}</dd>
              </template>
            </dl>
            <p class="m-0" v-if="runDisplayContext.allowed_securities === null">
              Allowed securities: Unavailable
            </p>
            <ul v-else class="m-0 list-disc pl-5">
              <li
                v-for="security in runDisplayContext.allowed_securities"
                :key="`${security.ticker}-${security.sleeve_key}-${security.priority}`"
              >
                {{ security.ticker }} · {{ sleeveLabel(security.sleeve_key) }} · priority
                {{ security.priority }}
              </li>
            </ul>
            <p class="m-0" v-if="runDisplayContext.sleeves === null">
              Frozen sleeves and targets: Unavailable
            </p>
            <ul v-else class="m-0 list-disc pl-5">
              <li v-for="sleeve in runDisplayContext.sleeves" :key="sleeve.sleeve_key">
                {{ sleeve.display_name }} · target
                {{ sleeve.target_pct === null ? 'Unavailable' : sleeve.target_pct }}
              </li>
            </ul>
          </div>
        </details>
      </section>

      <section v-if="currentRun.groups.length" class="mt-3 min-w-0" aria-labelledby="groups-title">
        <header class="flex flex-wrap items-center justify-between gap-2">
          <h2 id="groups-title" class="m-0 text-base font-semibold">Ranked trade groups</h2>
          <fieldset class="flex flex-wrap items-center gap-2" aria-label="Filter groups by sleeve">
            <legend class="sr-only">Filter groups by sleeve</legend>
            <Button
              v-for="option in sleeveOptions"
              :key="option.key ?? 'all'"
              type="button"
              size="sm"
              class="rounded-full"
              :variant="activeSleeve === option.key ? 'default' : 'outline'"
              :aria-pressed="activeSleeve === option.key"
              @click="activeSleeve = option.key"
              >{{ option.label }}</Button
            >
          </fieldset>
        </header>
        <div v-if="selectableSellGroups(currentRun).length" class="mt-2 flex flex-wrap gap-2">
          <Button
            type="button"
            variant="outline"
            size="sm"
            :aria-disabled="!canChangeSelection"
            class="disabled:opacity-50 aria-disabled:opacity-50"
            @click="selectAll"
            title="Select SELL groups across all sleeves"
          >
            Select all SELL groups
          </Button>
          <Button
            type="button"
            variant="outline"
            size="sm"
            :aria-disabled="!canChangeSelection"
            class="disabled:opacity-50 aria-disabled:opacity-50"
            title="Clear SELL groups across all sleeves. Available cash can still fund BUYs."
            @click="clearSelection"
          >
            Clear SELL groups
          </Button>
          <p v-if="!canChangeSelection" class="m-0 self-center text-sm text-muted-foreground">
            Selection is unavailable. The last confirmed basket is read-only.
          </p>
        </div>
        <div class="mt-2 grid min-w-0 gap-2">
          <TradeGroup
            v-for="group in filteredGroups"
            :key="group.group_id"
            :group="group"
            :legs="groupDetailLegs(group)"
            :all-legs="currentRun.consolidated_legs"
            :sleeve-label="group.sleeve_key ? sleeveLabel(group.sleeve_key) : 'Unavailable'"
            :can-change-selection="canChangeSelection"
            @group-selection="changeGroupSelection"
          />
        </div>
      </section>

      <Alert
        v-if="visibleUnlinkedLegs.length"
        class="mt-3"
        role="region"
        aria-label="Unlinked API legs"
      >
        <AlertDescription>
          <strong>Unlinked API legs — diagnostic only, not executable.</strong>
          <ul class="my-1 list-disc pl-5">
            <li v-for="leg in visibleUnlinkedLegs" :key="leg.leg_id">
              Sequence {{ leg.sequence }} · {{ leg.side }}
              {{ leg.ticker ?? 'ticker unavailable' }} · referenced groups unavailable or
              inconsistent
            </li>
          </ul>
        </AlertDescription>
      </Alert>

      <footer
        class="mt-4 flex min-w-0 flex-wrap items-center justify-between gap-3 border-t border-border pt-3"
        aria-label="Selected basket summary"
      >
        <div
          v-if="showConfirmedMetrics"
          class="flex flex-wrap items-center gap-x-5 gap-y-1 text-sm"
        >
          <span>
            <span class="text-muted-foreground">Signed net realized P/L:</span>
            {{ ' ' }}
            <span class="tabular-nums" :class="usdTone(signedRunTotal)"
              >{{
                signedRunTotal !== null &&
                isNegativeExactUsd(signedRunTotal) === false &&
                isZeroExactUsd(signedRunTotal) === false
                  ? '+'
                  : ''
              }}{{ formatUsd(signedRunTotal, 'Unavailable (ST/LT estimate not valid)') }}</span
            >
          </span>
          <span>
            <span class="text-muted-foreground">Estimated tax benefit:</span>
            {{ ' ' }}
            <span class="tabular-nums" :class="usdTone(currentRun.estimated_tax_benefit_usd)">{{
              formatUsd(
                currentRun.estimated_tax_benefit_usd,
                `Unavailable (${currentRun.estimated_tax_benefit_status || 'not returned'})`,
              )
            }}</span>
          </span>
        </div>
        <ReviewTradesModal
          enable-transition-advance
          :run="currentRun"
          :presentation-state="modalPresentationState"
        >
          <Button variant="outline" size="sm" :disabled="!linkageValid || !showConfirmedMetrics">
            Review Selected Trades<span aria-hidden="true"> →</span>
          </Button>
        </ReviewTradesModal>
      </footer>
    </template>
  </section>
</template>

<script setup lang="ts">
import { computed, onMounted, ref, watch } from 'vue';
import AllocationReview from '@/components/AllocationReview.vue';
import USAllocationTransition from '@/components/USAllocationTransition.vue';
import ApiActionError from '@/components/ApiActionError.vue';
import ResourceFreshnessNotice from '@/components/ResourceFreshnessNotice.vue';
import ReviewTradesModal from '@/components/ReviewTradesModal.vue';
import TradeGroup from '@/components/TradeGroup.vue';
import WorkspaceEmptyState from '@/components/WorkspaceEmptyState.vue';
import WorkspacePageHeader from '@/components/WorkspacePageHeader.vue';
import { Alert, AlertDescription } from '@/components/ui/alert';
import { Button } from '@/components/ui/button';
import OptimizerOperationNotice from '@/components/OptimizerOperationNotice.vue';
import OptimizerStartControls from '@/components/OptimizerStartControls.vue';
import BasketScope from '@/components/BasketScope.vue';
import { optimizerModeLabel } from '@/utils/optimizer-mode';

import { useWorkspaceStore } from '@/stores/workspace-store';
import type {
  JSONValue,
  RecommendationGroupResponse,
  RecommendationLegResponse,
} from '@/types/api';
import { formatUsd } from '@/utils/display-values';
import { isNegativeExactUsd, isZeroExactUsd, sumExactUsd } from '@/utils/exact-usd';
import {
  groupLegs,
  selectableSellGroups,
  requestGroupSelection,
  requestAllGroupSelection,
  extractNoTradeReason,
  optimizerOutcomeMessage,
  hasValidRunLinkage,
  unlinkedLegs,
} from './recommendations-state';
import { frozenRunSleeveLabel } from './run-context';
import {
  selectWorkspaceRunPresentation,
  selectWorkspaceReadiness,
} from '@/stores/workspace-selectors';

const store = useWorkspaceStore();

const warningLabels: Record<string, string> = {
  etf_harvest_variants_truncated: 'Some basket alternatives were skipped at the search limit.',
  tax_region_search_incomplete_solver: 'The solver did not complete part of the tax search.',
  share_quantity_grid_search_incomplete_continuous_relaxation_repaired:
    'Not every share quantity was searched. The result is not proof of optimality.',
  search_incomplete_no_feasibility_claim: 'No basket was confirmed before the search stopped.',
  tax_profile_incomplete_estimated_benefit_null:
    'Tax rates are incomplete; modeled tax benefit is unavailable.',
  tax_regions_not_enumerated_incomplete_rates:
    'Tax alternatives were not searched with incomplete rates.',
};

const activeSleeve = ref<string | null>(null);
const currentRun = computed(() => store.currentRun);
const runPresentation = computed(() => selectWorkspaceRunPresentation(store, currentRun.value));
const workspaceReadiness = computed(() =>
  selectWorkspaceReadiness({
    health: store.health,
    portfolio: store.portfolio,
    activePolicy: store.activePolicy,
    resourceFreshness: store.resourceFreshness,
    resourceReadsPending: store.workspaceResourceLoadPending,
    syncPending:
      store.actionState.syncPortfolio.pending || store.actionState.refreshPrices?.pending,
    runPending: store.actionState.runOptimizer.pending,
    openSavedRunPending: store.actionState.openSavedRun.pending,
  }),
);
const loadingRun = computed(
  () => store.actionState.runOptimizer.pending || store.actionState.openSavedRun.pending,
);
const runDisplayContext = computed(() => runPresentation.value.displayContext);
function humanizeLabel(key: string): string {
  const labels: Record<string, string> = {
    mode: 'Planning mode',
    order_limit: 'Order limit',
    gain_budget_usd: 'Gross gains allowed',
    max_incremental_tax_cost_usd: 'Maximum added tax',
    short_term_tax_rate: 'Short-term tax rate',
    long_term_tax_rate: 'Long-term tax rate',
    stock_exit: 'Stock-sale permission',
  };
  return labels[key] ?? key.replaceAll('_', ' ').replace(/\b\w/g, (letter) => letter.toUpperCase());
}
function displayJsonValue(key: string, value: JSONValue): string {
  if (value === null) {
    return key === 'gain_budget_usd' ||
      key === 'max_incremental_tax_cost_usd' ||
      (key === 'order_limit' && currentRun.value?.mode === 'full_portfolio')
      ? 'Uncapped'
      : 'Unavailable';
  }
  if (key === 'mode' && (value === 'orders_20' || value === 'full_portfolio')) {
    return optimizerModeLabel[value];
  }
  if (typeof value === 'object') return JSON.stringify(value);
  return String(value);
}
function sleeveLabel(key: string): string {
  return frozenRunSleeveLabel(runDisplayContext.value, key);
}
const visibleUnlinkedLegs = computed(() =>
  currentRun.value ? unlinkedLegs(currentRun.value) : [],
);
const linkageValid = computed(() =>
  Boolean(currentRun.value && hasValidRunLinkage(currentRun.value)),
);
const invalidLegIds = computed(() => new Set(visibleUnlinkedLegs.value.map((leg) => leg.leg_id)));
const canChangeSelection = computed(
  () =>
    store.canChangeOptimizerSelection &&
    runPresentation.value.currentRunMatches &&
    store.currentRunView === 'current' &&
    !workspaceReadiness.value.unclassifiedHoldings &&
    !store.actionState.syncPortfolio.pending &&
    !runPresentation.value.reviewMutationPending &&
    linkageValid.value,
);
const showConfirmedMetrics = computed(
  () =>
    linkageValid.value &&
    ['current', 'saved', 'pending', 'stale'].includes(runPresentation.value.state),
);
const modalPresentationState = computed(() =>
  !currentRun.value || linkageValid.value
    ? store.currentRunView === 'stale'
      ? 'stale'
      : runPresentation.value.state
    : 'unverified',
);
const outcomeMessage = computed(() => {
  const run = currentRun.value;
  return run ? (optimizerOutcomeMessage(run) ?? extractNoTradeReason(run.no_trade_reason)) : null;
});
const returnedSleeves = computed(() =>
  [
    ...new Set(
      currentRun.value?.groups.flatMap((group) =>
        group.sleeve_key === null ? [] : [group.sleeve_key],
      ) ?? [],
    ),
  ].sort(),
);
const sleeveOptions = computed(() => [
  { key: null as string | null, label: 'All sleeves' },
  ...returnedSleeves.value.map((key) => ({ key, label: sleeveLabel(key) })),
]);
watch(
  returnedSleeves,
  (keys) => {
    if (activeSleeve.value !== null && !keys.includes(activeSleeve.value))
      activeSleeve.value = null;
  },
  { immediate: true },
);
const filteredGroups = computed(() => {
  const run = currentRun.value;
  if (!run) return [];
  return run.groups
    .filter((group) => activeSleeve.value === null || group.sleeve_key === activeSleeve.value)
    .sort((left, right) => left.rank - right.rank);
});
const signedRunTotal = computed(() =>
  currentRun.value
    ? sumExactUsd([
        currentRun.value.estimated_realized_st_usd,
        currentRun.value.estimated_realized_lt_usd,
      ])
    : null,
);
function groupDetailLegs(group: RecommendationGroupResponse): RecommendationLegResponse[] {
  if (!currentRun.value) return [];
  return groupLegs(currentRun.value, group)
    .filter((leg) => leg.leg_id && !invalidLegIds.value.has(leg.leg_id))
    .sort((left, right) => left.sequence - right.sequence);
}
async function recalculate(
  selection: Parameters<typeof store.recalculateSelection>[0],
): Promise<void> {
  if (!canChangeSelection.value) return;
  try {
    await store.recalculateSelection(selection);
  } catch {
    /* Retain last confirmed response and structured error. */
  }
}
function changeGroupSelection({ groupId, selected }: { groupId: string; selected: boolean }): void {
  if (!canChangeSelection.value || !currentRun.value) return;
  void recalculate(requestGroupSelection(currentRun.value, groupId, selected));
}
function selectAll(): void {
  const run = currentRun.value;
  if (!canChangeSelection.value || !run) return;
  const selection = requestAllGroupSelection(run);
  void recalculate(selection);
}
function clearSelection(): void {
  if (!canChangeSelection.value) return;
  void recalculate({ selected_group_ids: [] });
}
onMounted(() => {
  void store.ensureInitialWorkspace();
  void store.observeOptimizer();
});
function usdTone(value: string | null | undefined): string {
  if (isZeroExactUsd(value) !== false) return '';
  return isNegativeExactUsd(value) ? 'text-negative' : 'text-positive';
}
</script>
