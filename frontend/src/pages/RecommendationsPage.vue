<template>
  <section
    class="workspace-page recommendations-page tw:mx-auto tw:my-0! tw:min-w-0 tw:max-w-[1600px] tw:px-4 tw:py-4"
    data-recommendations-root
    aria-labelledby="recommendations-title"
  >
    <WorkspacePageHeader
      eyebrow="Small-batch review"
      title="Recommendations"
      title-id="recommendations-title"
      subtitle="Review ranked groups and API-proposed legs. Selection requests a backend re-solve; it never approves or places trades."
    >
      <template #actions>
        <Button
          type="button"
          variant="default"
          size="sm"
          class="primary-button"
          :disabled="!canRunOptimizer"
          @click="runOptimizer"
        >
          {{
            store.actionState.runOptimizer.pending ? 'Running recommendations…' : 'Run Optimizer'
          }}
        </Button>
      </template>
    </WorkspacePageHeader>

    <section
      v-if="!canRunOptimizer"
      class="tw:mt-4 tw:grid tw:min-w-0 tw:gap-3"
      aria-label="Recommendation controls"
    >
      <p class="tw:m-0 tw:text-sm tw:text-muted-foreground" role="status">
        A new run requires a ready synchronized portfolio, healthy local API, and valid active
        policy.
      </p>
    </section>

    <div class="tw:mt-3 tw:grid tw:min-w-0 tw:gap-2" aria-label="Recommendation request errors">
      <ApiActionError
        :error="store.actionState.loadHealth.error"
        title="Local API health could not be loaded"
      />
      <ApiActionError
        :error="store.actionState.loadPortfolio.error"
        title="Portfolio snapshot could not be loaded"
      />
      <ApiActionError
        :error="store.actionState.loadPolicy.error"
        title="Active policy could not be loaded"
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
      class="tw:mt-4"
      :title="loadingRun ? 'Loading recommendations' : 'No recommendation run loaded'"
    >
      <template v-if="loadingRun">The local API is preparing or reopening a run.</template>
      <template v-else>Run the optimizer above, or reopen a saved run from Activity.</template>
    </WorkspaceEmptyState>

    <template v-else>
      <Alert
        v-if="runPresentation.state !== 'current' || linkageValid"
        class="tw:mt-3"
        role="status"
        :variant="
          runPresentation.state === 'stale' || runPresentation.state === 'unverified'
            ? 'destructive'
            : 'default'
        "
      >
        <AlertDescription>
          <template v-if="runPresentation.state === 'saved'"
            >Historical saved run · frozen API context · read-only. This is not the current
            portfolio basket.</template
          >
          <template v-else-if="runPresentation.state === 'pending'"
            >Selection update is awaiting API confirmation. Showing the last confirmed run and
            selection; selection is disabled.</template
          >
          <template v-else-if="runPresentation.state === 'stale'"
            >This run is stale and read-only. Returned values are not current portfolio
            recommendations.</template
          >
          <template v-else-if="runPresentation.state === 'unverified'"
            >Run provenance or recommendation linkage could not be verified. Values are not
            confirmed and review or selection is disabled.</template
          >
          <template v-else-if="linkageValid">Current API-confirmed run</template>
        </AlertDescription>
      </Alert>

      <section class="tw:mt-3 tw:grid tw:min-w-0 tw:gap-2" aria-label="Run summary">
        <p class="tw:m-0 tw:text-sm"><strong>Run outcome:</strong> {{ currentRun.status }}</p>
        <h2 class="tw:m-0 tw:text-base tw:font-semibold">
          {{ currentRun.solver_version }}
        </h2>
        <p v-if="!showConfirmedMetrics" class="tw:m-0 tw:text-sm tw:text-muted-foreground">
          {{
            runPresentation.state === 'pending'
              ? 'Prior metrics and basket totals are withheld while the re-solve is pending.'
              : 'Metrics and basket totals are withheld because this run is stale or unverified.'
          }}
        </p>
        <dl
          v-else
          class="tw:m-0 tw:grid tw:grid-cols-2 tw:gap-x-4 tw:gap-y-1 tw:text-sm tw:sm:grid-cols-3"
        >
          <div>
            <dt class="tw:text-muted-foreground">Realized ST / LT</dt>
            <dd class="tw:m-0 tw:font-medium">
              {{ formatUsd(currentRun.estimated_realized_st_usd) }} /
              {{ formatUsd(currentRun.estimated_realized_lt_usd) }}
            </dd>
          </div>
          <div>
            <dt class="tw:text-muted-foreground">Estimated tax benefit</dt>
            <dd class="tw:m-0 tw:font-medium">
              {{
                formatUsd(
                  currentRun.estimated_tax_benefit_usd,
                  `Unavailable (${currentRun.estimated_tax_benefit_status || 'not returned'})`,
                )
              }}
            </dd>
          </div>
          <div>
            <dt class="tw:text-muted-foreground">Cash before / after</dt>
            <dd class="tw:m-0 tw:font-medium">
              {{ formatUsd(currentRun.cash_before_usd) }} /
              {{ formatUsd(currentRun.cash_after_usd) }}
            </dd>
          </div>
        </dl>
        <p
          v-if="noTradeReason !== null || currentRun.status === 'no_trade'"
          class="tw:m-0 tw:text-sm"
        >
          <strong>No-trade reason:</strong>
          {{ noTradeReason ?? 'No trade-specific reason returned.' }}
        </p>
        <ul
          v-if="currentRun.warnings.length"
          class="tw:m-0 tw:list-disc tw:pl-5 tw:text-sm tw:text-destructive"
        >
          <li v-for="warning in currentRun.warnings" :key="warning">{{ warning }}</li>
        </ul>
        <p v-if="!linkageValid" class="tw:m-0 tw:text-sm tw:text-destructive" role="alert">
          Recommendation leg references are missing or inconsistent. Group mutations and trade
          review are disabled.
        </p>
        <details
          v-if="runPresentation.state === 'saved'"
          class="tw:rounded-md tw:border tw:border-border tw:px-3 tw:py-2"
        >
          <summary class="tw:cursor-pointer tw:font-medium">Frozen run assumptions</summary>
          <p class="tw:mb-0 tw:mt-2 tw:text-sm">
            Proposed trade date: {{ currentRun.proposed_trade_date ?? 'Unavailable' }}
          </p>
          <dl class="tw:m-0 tw:grid tw:grid-cols-[auto_1fr] tw:gap-x-3 tw:gap-y-1">
            <template v-for="(value, key) in currentRun.batch_settings" :key="key">
              <dt class="tw:text-muted-foreground">{{ humanizeLabel(key) }}</dt>
              <dd class="tw:m-0 tw:break-words">{{ displayJsonValue(value) }}</dd>
            </template>
          </dl>
          <p v-if="!runDisplayContext?.available" class="tw:mb-0 tw:mt-2 tw:text-sm">
            Frozen policy settings unavailable. Active policy is not used to reconstruct this
            historical run.
          </p>
          <div v-else class="tw:mt-2 tw:grid tw:gap-2 tw:text-sm">
            <p v-if="runDisplayContext.settings === null" class="tw:m-0">
              Frozen policy settings: Unavailable
            </p>
            <dl v-else class="tw:m-0 tw:grid tw:grid-cols-[auto_1fr] tw:gap-x-3 tw:gap-y-1">
              <template v-for="(value, key) in runDisplayContext.settings" :key="`setting-${key}`">
                <dt class="tw:text-muted-foreground">{{ humanizeLabel(key) }}</dt>
                <dd class="tw:m-0 tw:break-words">{{ displayJsonValue(value) }}</dd>
              </template>
            </dl>
            <p class="tw:m-0" v-if="runDisplayContext.allowed_securities === null">
              Allowed securities: Unavailable
            </p>
            <ul v-else class="tw:m-0 tw:list-disc tw:pl-5">
              <li
                v-for="security in runDisplayContext.allowed_securities"
                :key="`${security.ticker}-${security.sleeve_key}-${security.priority}`"
              >
                {{ security.ticker }} · {{ sleeveLabel(security.sleeve_key) }} · priority
                {{ security.priority }}
              </li>
            </ul>
            <p class="tw:m-0" v-if="runDisplayContext.sleeves === null">
              Frozen sleeves and targets: Unavailable
            </p>
            <ul v-else class="tw:m-0 tw:list-disc tw:pl-5">
              <li v-for="sleeve in runDisplayContext.sleeves" :key="sleeve.sleeve_key">
                {{ sleeve.display_name }} · target
                {{ sleeve.target_pct === null ? 'Unavailable' : sleeve.target_pct }}
              </li>
            </ul>
          </div>
        </details>
      </section>

      <section
        v-if="currentRun.groups.length"
        class="tw:mt-3 tw:min-w-0"
        aria-labelledby="groups-title"
      >
        <header class="tw:flex tw:flex-wrap tw:items-center tw:justify-between tw:gap-2">
          <h2 id="groups-title" class="tw:m-0 tw:text-base tw:font-semibold">
            Ranked trade groups
          </h2>
          <fieldset
            class="tw:flex tw:flex-wrap tw:items-center tw:gap-2"
            aria-label="Filter groups by sleeve"
          >
            <legend class="tw:sr-only">Filter groups by sleeve</legend>
            <Button
              v-for="option in sleeveOptions"
              :key="option.key ?? 'all'"
              type="button"
              size="sm"
              class="tw:rounded-full"
              :variant="activeSleeve === option.key ? 'default' : 'outline'"
              :aria-pressed="activeSleeve === option.key"
              @click="activeSleeve = option.key"
              >{{ option.label }}</Button
            >
          </fieldset>
        </header>
        <div class="tw:mt-2 tw:flex tw:flex-wrap tw:gap-2">
          <Button
            type="button"
            variant="outline"
            size="sm"
            :aria-disabled="!canChangeSelection"
            class="tw:disabled:opacity-50 tw:aria-disabled:opacity-50"
            @click="selectAll"
            title="Select groups across all sleeves"
          >
            Select all
          </Button>
          <Button
            type="button"
            variant="outline"
            size="sm"
            :aria-disabled="!canChangeSelection"
            class="tw:disabled:opacity-50 tw:aria-disabled:opacity-50"
            title="Clear selection across all sleeves"
            @click="clearSelection"
          >
            Clear
          </Button>
          <p
            v-if="!canChangeSelection"
            class="tw:m-0 tw:self-center tw:text-sm tw:text-muted-foreground"
          >
            Saved, stale, pending, or unverified runs are read-only.
          </p>
        </div>
        <div class="tw:mt-2 tw:grid tw:min-w-0 tw:gap-2">
          <TradeGroup
            v-for="group in filteredGroups"
            :key="group.group_id"
            :group="group"
            :legs="groupDetailLegs(group)"
            :sleeve-label="group.sleeve_key ? sleeveLabel(group.sleeve_key) : 'Unavailable'"
            :can-change-selection="canChangeSelection"
            @group-selection="changeGroupSelection"
            @lot-selection="changeLotSelection"
          />
        </div>
      </section>

      <Alert
        v-if="visibleUnlinkedLegs.length"
        class="tw:mt-3"
        role="region"
        aria-label="Unlinked API legs"
      >
        <AlertDescription>
          <strong>Unlinked API legs — diagnostic only, not executable.</strong>
          <ul class="tw:my-1 tw:list-disc tw:pl-5">
            <li v-for="leg in visibleUnlinkedLegs" :key="leg.leg_id">
              Sequence {{ leg.sequence }} · {{ leg.side }}
              {{ leg.ticker ?? 'ticker unavailable' }} · referenced groups unavailable or
              inconsistent
            </li>
          </ul>
        </AlertDescription>
      </Alert>

      <footer
        class="tw:mt-4 tw:flex tw:min-w-0 tw:flex-wrap tw:items-center tw:justify-between tw:gap-3 tw:border-t tw:border-border tw:pt-3"
        aria-label="Selected basket summary"
      >
        <div
          v-if="showConfirmedMetrics"
          class="tw:flex tw:flex-wrap tw:items-center tw:gap-x-5 tw:gap-y-1 tw:text-sm"
        >
          <span class="tw:font-medium">{{ selectedCanonicalLegCount }} orders selected</span>
          <span>
            <span class="tw:text-muted-foreground">Signed net realized P/L:</span>
            {{
              signedRunTotal !== null &&
              isNegativeExactUsd(signedRunTotal) === false &&
              isZeroExactUsd(signedRunTotal) === false
                ? '+'
                : ''
            }}{{ formatUsd(signedRunTotal, 'Unavailable (ST/LT estimate not valid)') }}
          </span>
          <span>
            <span class="tw:text-muted-foreground">Estimated tax benefit:</span>
            {{
              formatUsd(
                currentRun.estimated_tax_benefit_usd,
                `Unavailable (${currentRun.estimated_tax_benefit_status || 'not returned'})`,
              )
            }}
          </span>
        </div>
        <ReviewTradesModal :run="currentRun" :presentation-state="modalPresentationState">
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
import ApiActionError from '@/components/ApiActionError.vue';
import ResourceFreshnessNotice from '@/components/ResourceFreshnessNotice.vue';
import ReviewTradesModal from '@/components/ReviewTradesModal.vue';
import TradeGroup from '@/components/TradeGroup.vue';
import WorkspaceEmptyState from '@/components/WorkspaceEmptyState.vue';
import WorkspacePageHeader from '@/components/WorkspacePageHeader.vue';
import { Alert, AlertDescription } from '@/components/ui/alert';
import { Button } from '@/components/ui/button';

import { useWorkspace } from '@/composables/use-workspace';
import type {
  JSONValue,
  RecommendationGroupResponse,
  RecommendationLegResponse,
} from '@/types/api';
import { formatUsd } from '@/utils/display-values';
import { isNegativeExactUsd, isZeroExactUsd, sumExactUsd } from '@/utils/exact-usd';
import {
  groupLegs,
  requestGroupSelection,
  requestLotSelection,
  requestAllGroupSelection,
  unlinkedLegs,
  canonicalLegs,
} from './recommendations-state';
import { frozenRunSleeveLabel } from './run-context';
import { selectRunPresentation, selectWorkspaceReadiness } from '@/stores/workspace-selectors';

const store = useWorkspace();

const activeSleeve = ref<string | null>(null);
const currentRun = computed(() => store.currentRun);
const runPresentation = computed(() =>
  selectRunPresentation({
    run: currentRun.value,
    view: store.currentRunView,
    proposedRunIsStale: store.proposedRunIsStale,
    health: store.health,
    portfolio: store.portfolio,
    activePolicy: store.activePolicy,
    resourceFreshness: store.resourceFreshness,
    resourceReadsPending: store.workspaceResourceLoadPending,
    reviewMutationPending: store.reviewMutationPending,
  }),
);
const workspaceReadiness = computed(() =>
  selectWorkspaceReadiness({
    health: store.health,
    portfolio: store.portfolio,
    activePolicy: store.activePolicy,
    resourceFreshness: store.resourceFreshness,
    resourceReadsPending: store.workspaceResourceLoadPending,
    syncPending: store.actionState.syncPortfolio.pending,
    runPending: store.actionState.runOptimizer.pending,
    openSavedRunPending: store.actionState.openSavedRun.pending,
  }),
);
const canRunOptimizer = computed(() => workspaceReadiness.value.canRunOptimizer);
const loadingRun = computed(
  () => store.actionState.runOptimizer.pending || store.actionState.openSavedRun.pending,
);
const runDisplayContext = computed(() => runPresentation.value.displayContext);
function humanizeLabel(key: string): string {
  return key.replaceAll('_', ' ').replace(/\b\w/g, (letter) => letter.toUpperCase());
}
function displayJsonValue(value: JSONValue): string {
  if (value === null) return 'Unavailable';
  if (typeof value === 'object') return JSON.stringify(value);
  return String(value);
}
function sleeveLabel(key: string): string {
  return frozenRunSleeveLabel(runDisplayContext.value, key);
}
const visibleUnlinkedLegs = computed(() =>
  currentRun.value ? unlinkedLegs(currentRun.value) : [],
);
const linkageValid = computed(() => {
  const run = currentRun.value;
  if (!run) return false;
  const canonicalIds = new Set(canonicalLegs(run).map((leg) => leg.leg_id));
  const hasMissingReference = run.groups.some((group) =>
    group.leg_ids.some((id) => !canonicalIds.has(id)),
  );
  return visibleUnlinkedLegs.value.length === 0 && !hasMissingReference;
});
const invalidLegIds = computed(() => new Set(visibleUnlinkedLegs.value.map((leg) => leg.leg_id)));
const canChangeSelection = computed(
  () =>
    Boolean(currentRun.value) &&
    runPresentation.value.currentRunMatches &&
    store.currentRunView === 'current' &&
    !store.actionState.syncPortfolio.pending &&
    !runPresentation.value.reviewMutationPending &&
    linkageValid.value,
);
const showConfirmedMetrics = computed(
  () =>
    linkageValid.value &&
    (runPresentation.value.state === 'current' || runPresentation.value.state === 'saved'),
);
const modalPresentationState = computed(() =>
  !currentRun.value || linkageValid.value ? runPresentation.value.state : 'unverified',
);
const noTradeReason = computed(() => {
  const reason: unknown = currentRun.value?.no_trade_reason;
  if (typeof reason === 'string' && reason.trim()) return reason;
  if (typeof reason === 'object' && reason !== null && !Array.isArray(reason)) {
    const message = (reason as { message?: unknown }).message;
    if (typeof message === 'string' && message.trim()) return message;
  }
  return null;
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
const selectedCanonicalLegCount = computed(() =>
  currentRun.value ? canonicalLegs(currentRun.value).filter((leg) => leg.selected).length : 0,
);
function groupDetailLegs(group: RecommendationGroupResponse): RecommendationLegResponse[] {
  if (!currentRun.value) return [];
  return groupLegs(currentRun.value, group)
    .filter((leg) => leg.leg_id && !invalidLegIds.value.has(leg.leg_id))
    .sort((left, right) => left.sequence - right.sequence);
}
async function runOptimizer(): Promise<void> {
  if (!canRunOptimizer.value) return;
  try {
    await store.runOptimizer({});
  } catch {
    /* Store retains the structured API error. */
  }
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
function changeLotSelection({
  groupId,
  brokerLotId,
  selected,
}: {
  groupId: string;
  brokerLotId: string;
  selected: boolean;
}): void {
  if (!canChangeSelection.value || !currentRun.value) return;
  void recalculate(requestLotSelection(currentRun.value, groupId, brokerLotId, selected));
}
function selectAll(): void {
  const run = currentRun.value;
  if (!canChangeSelection.value || !run) return;
  const selection = requestAllGroupSelection(run);
  void recalculate(selection);
}
function clearSelection(): void {
  if (!canChangeSelection.value) return;
  void recalculate({ selected_group_ids: [], selected_sell_lots: {} });
}
onMounted(() => {
  void store.ensureInitialWorkspace();
});
</script>
