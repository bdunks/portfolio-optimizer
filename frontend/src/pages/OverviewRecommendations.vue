<template>
  <Card class="tw:min-w-0 tw:overflow-hidden">
    <CardHeader>
      <CardTitle><h2 class="tw:m-0 tw:text-base tw:font-semibold">Recommendations</h2></CardTitle>
    </CardHeader>
    <CardContent class="tw:grid tw:min-w-0 tw:gap-3">
      <p v-if="pending" class="tw:m-0 tw:text-sm tw:text-muted-foreground" role="status">
        {{ pendingCopy }}
      </p>
      <p v-else-if="!run" class="tw:m-0 tw:text-sm tw:text-muted-foreground">
        No confirmed recommendations are available. Sync the portfolio or run the optimizer to
        review recommendations.
      </p>
      <template v-else>
        <p v-if="outcomeMessage" class="tw:m-0 tw:text-sm" role="status">
          {{ outcomeMessage }}
        </p>
        <ToggleGroupRoot
          v-if="run.groups.length"
          :model-value="activeSleeve"
          type="single"
          @update:model-value="selectSleeve"
          aria-label="Filter recommendations by sleeve"
          class="tw:flex tw:min-w-0 tw:flex-wrap tw:gap-1"
        >
          <ToggleGroupItem
            v-for="option in sleeveOptions"
            :key="option.key"
            :value="option.key"
            class="tw:rounded-md tw:border tw:border-input tw:px-3 tw:py-1.5 tw:text-sm tw:data-[state=on]:bg-primary tw:data-[state=on]:text-primary-foreground"
          >
            {{ option.label }}
          </ToggleGroupItem>
        </ToggleGroupRoot>
        <p
          v-if="!visibleRows.length && !hasRunOutcome"
          class="tw:m-0 tw:text-sm tw:text-muted-foreground"
        >
          No recommendation rows are available for this sleeve.
        </p>
        <div v-if="visibleRows.length" class="tw:min-w-0 tw:max-w-full tw:overflow-x-auto">
          <Table class="tw:min-w-[1050px]">
            <TableHeader>
              <TableRow>
                <TableHead>Select</TableHead>
                <TableHead>Action</TableHead>
                <TableHead>Sleeve</TableHead>
                <TableHead>Security</TableHead>
                <TableHead>Specific lot or group</TableHead>
                <TableHead>Qty</TableHead>
                <TableHead>Realized P/L (ST/LT)</TableHead>
                <TableHead>Reason</TableHead>
              </TableRow>
            </TableHeader>
            <TableBody>
              <TableRow v-for="row in visibleSellRows" :key="`sell-${row.group.group_id}`">
                <TableCell>
                  <Checkbox
                    :model-value="groupSelectionValue(row.group)"
                    :disabled="
                      !canChangeSelection || (row.lotIds.length === 0 && row.group.selected)
                    "
                    :aria-label="`Select SELL group rank ${row.group.rank} for run ${run.run_id}`"
                    @update:model-value="toggleGroup(row.group.group_id, $event)"
                  />
                </TableCell>
                <TableCell>SELL</TableCell>
                <TableCell>{{ groupSleeve(row.group) }}</TableCell>
                <TableCell>{{ row.tickers }}</TableCell>
                <TableCell>{{ row.specificLots }}</TableCell>
                <TableCell>{{ row.quantity }}</TableCell>
                <TableCell>{{ groupPnl(row.group) }}</TableCell>
                <TableCell>{{ row.group.rationale || 'Unavailable' }}</TableCell>
              </TableRow>
              <TableRow v-for="leg in visibleBuyLegs" :key="`buy-${leg.leg_id}`">
                <TableCell>
                  <Checkbox
                    :model-value="leg.selected"
                    disabled
                    :aria-label="`BUY leg ${leg.sequence} selection is API-controlled in run ${run.run_id}`"
                  />
                </TableCell>
                <TableCell>
                  BUY
                  <Badge v-if="leg.group_ids.length > 1" variant="secondary">Shared BUY</Badge>
                </TableCell>
                <TableCell>{{ buySleeves(leg) }}</TableCell>
                <TableCell>{{ leg.ticker ?? 'Unavailable' }}</TableCell>
                <TableCell
                  >Group
                  {{ leg.group_ids.map(groupRankLabel).join(', ') || 'unavailable' }}</TableCell
                >
                <TableCell>{{ leg.shares }}</TableCell>
                <TableCell>N/A</TableCell>
                <TableCell>{{ buyDependencies(leg) }}</TableCell>
              </TableRow>
            </TableBody>
          </Table>
        </div>
        <footer
          class="tw:flex tw:min-w-0 tw:flex-wrap tw:items-center tw:justify-between tw:gap-3 tw:border-t tw:border-border tw:pt-3"
        >
          <div
            class="tw:flex tw:flex-wrap tw:gap-x-5 tw:gap-y-1 tw:text-sm"
            aria-label="Selected basket summary"
          >
            <span>{{ selectedCanonicalLegCount }} orders selected</span>
            <span>
              <span class="tw:text-muted-foreground">Signed net realized P/L:</span>
              {{
                formatSignedUsd(
                  confirmedNetRealized,
                  'Unavailable (no confirmed selection metrics)',
                )
              }}
            </span>
          </div>
          <ReviewTradesModal :run="run" :presentation-state="modalPresentationState">
            <Button type="button" variant="outline" size="sm" :disabled="!canReview">
              Review Basket<span aria-hidden="true"> →</span>
            </Button>
          </ReviewTradesModal>
        </footer>
      </template>
    </CardContent>
  </Card>
</template>

<script setup lang="ts">
import { computed, ref, watch } from 'vue';
import ReviewTradesModal from '@/components/ReviewTradesModal.vue';
import { Badge } from '@/components/ui/badge';
import { Button } from '@/components/ui/button';
import { Card, CardContent, CardHeader, CardTitle } from '@/components/ui/card';
import { Checkbox } from '@/components/ui/checkbox';
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from '@/components/ui/table';
import { useWorkspace } from '@/composables/use-workspace';
import type {
  OptimizerRecommendationsResponse,
  RecommendationGroupResponse,
  RecommendationLegResponse,
} from '@/types/api';
import { formatSignedUsd } from '@/utils/display-values';
import { sumExactUsd } from '@/utils/exact-usd';
import {
  canonicalLegs,
  groupLegs,
  groupSellLotIds,
  requestGroupSelection,
  optimizerOutcomeMessage,
  selectedSellLotIds,
} from './recommendations-state';
import { frozenRunSleeveLabel } from './run-context';
import { selectRunPresentation } from '@/stores/workspace-selectors';
import { ToggleGroupItem, ToggleGroupRoot } from 'reka-ui';

const props = defineProps<{
  run: OptimizerRecommendationsResponse | null;
  pending: boolean;
}>();

const outcomeMessage = computed(() => (props.run ? optimizerOutcomeMessage(props.run) : null));
const hasRunOutcome = computed(() => outcomeMessage.value !== null);
const store = useWorkspace();
const activeSleeve = ref('all');
function selectSleeve(value: unknown): void {
  if (typeof value === 'string' && value) activeSleeve.value = value;
}
const sleeves = computed(() => [
  ...new Set(
    (props.run?.groups ?? []).flatMap((group) => (group.sleeve_key ? [group.sleeve_key] : [])),
  ),
]);
const sleeveOptions = computed(() => [
  { key: 'all', label: 'All' },
  ...sleeves.value.map((key) => ({
    key: `sleeve:${key}`,
    label: frozenRunSleeveLabel(props.run?.frozen_display_context ?? null, key),
  })),
]);
watch(
  () => props.run,
  (run) => {
    if (
      run &&
      activeSleeve.value !== 'all' &&
      !sleeveOptions.value.some((option) => option.key === activeSleeve.value)
    )
      activeSleeve.value = 'all';
  },
  { immediate: true },
);
const pendingCopy = computed(() =>
  store.actionState.syncPortfolio.pending
    ? 'Portfolio sync is pending; recommendations are withheld until current data is confirmed.'
    : store.reviewMutationPending || store.actionState.recalculateSelection.pending
      ? 'Selection recalculation is pending API confirmation; recommendations are withheld.'
      : 'Recommendations are being refreshed; the prior run is not shown as current.',
);
const displayedGroups = computed(() =>
  (props.run?.groups ?? [])
    .filter(
      (group) =>
        activeSleeve.value === 'all' || `sleeve:${group.sleeve_key}` === activeSleeve.value,
    )
    .sort((left, right) => left.rank - right.rank),
);
const sellRows = computed(() => {
  const run = props.run;
  if (!run) return [];
  return displayedGroups.value.flatMap((group) => {
    const sells = groupLegs(run, group).filter((leg) => leg.side === 'SELL');
    if (!sells.length) {
      if (group.selected || group.leg_ids.length > 0) return [];
      return [
        {
          group,
          lotIds: groupSellLotIds(run, group),
          tickers: 'Unavailable',
          specificLots: 'Unavailable',
          quantity: 'Unavailable',
        },
      ];
    }
    const legDetails = sells.map((leg) => {
      const exclusive = leg.group_ids.length === 1 && leg.group_ids[0] === group.group_id;
      const details = exclusive
        ? `${leg.ticker ?? 'Unavailable'}: ${leg.selected_lots.map((lot) => lot.broker_lot_id).join(', ') || 'lot unavailable'}`
        : `${leg.ticker ?? 'Unavailable'}: Group rank ${group.rank} (shared portion; lot and shares unavailable)`;
      const quantity = exclusive ? `${leg.ticker ?? 'Unavailable'}: ${leg.shares}` : 'Unavailable';
      return { details, quantity };
    });
    return [
      {
        group,
        lotIds: groupSellLotIds(run, group),
        tickers:
          [...new Set(sells.flatMap((leg) => (leg.ticker ? [leg.ticker] : [])))].join(', ') ||
          'Unavailable',
        specificLots: legDetails.map((item) => item.details).join('; '),
        quantity: legDetails.map((item) => item.quantity).join('; '),
      },
    ];
  });
});
const visibleBuyLegs = computed(() => {
  const run = props.run;
  if (!run) return [];
  const groups = new Map(run.groups.map((group) => [group.group_id, group]));
  return canonicalLegs(run).filter((leg) => {
    if (leg.side !== 'BUY') return false;
    if (activeSleeve.value === 'all') return true;
    return leg.group_ids.some((groupId) => {
      const group = groups.get(groupId);
      return Boolean(group && `sleeve:${group.sleeve_key}` === activeSleeve.value);
    });
  });
});
const visibleSellRows = computed(() => sellRows.value);
const visibleRows = computed(() => [...visibleSellRows.value, ...visibleBuyLegs.value]);
const displayContext = computed(() => props.run?.frozen_display_context ?? null);
function groupSleeve(group: RecommendationGroupResponse): string {
  return group.sleeve_key
    ? frozenRunSleeveLabel(displayContext.value, group.sleeve_key)
    : 'Unavailable';
}
function groupSelectionValue(group: RecommendationGroupResponse): boolean | 'indeterminate' {
  const run = props.run;
  if (!run) return false;
  const allLots = groupSellLotIds(run, group);
  const selectedLots = selectedSellLotIds(run, group);
  if (allLots.length) {
    if (selectedLots.length > 0 && selectedLots.length < allLots.length) return 'indeterminate';
    return selectedLots.length === allLots.length;
  }
  return group.selected;
}
function toggleGroup(groupId: string, value: boolean | 'indeterminate'): void {
  const run = props.run;
  if (!run || value === 'indeterminate' || !canChangeSelection.value) return;
  const selection = requestGroupSelection(run, groupId, value);
  void recalculateSelection(selection);
}
async function recalculateSelection(
  selection: Parameters<typeof store.recalculateSelection>[0],
): Promise<void> {
  if (!props.run || !canChangeSelection.value) return;
  try {
    await store.recalculateSelection(selection);
  } catch {
    // The workspace store retains the structured API error for OverviewStatusAlert.
  }
}
const canChangeSelection = computed(
  () =>
    Boolean(props.run) &&
    !props.pending &&
    !store.reviewMutationPending &&
    !store.actionState.recalculateSelection.pending &&
    !store.actionState.syncPortfolio.pending,
);
const selectedCanonicalLegCount = computed(() =>
  props.run ? canonicalLegs(props.run).filter((leg) => leg.selected).length : 0,
);
const confirmedNetRealized = computed(() =>
  props.run && !props.pending && selectedCanonicalLegCount.value > 0
    ? sumExactUsd([props.run.estimated_realized_st_usd, props.run.estimated_realized_lt_usd])
    : null,
);
function groupPnl(group: RecommendationGroupResponse): string {
  return group.impact
    ? `${formatSignedUsd(group.impact.realized_st_usd)} ST / ${formatSignedUsd(group.impact.realized_lt_usd)} LT`
    : 'Unavailable';
}
const groupRankLabel = (groupId: string): string => {
  const group = props.run?.groups.find((item) => item.group_id === groupId);
  return group ? `#${group.rank}` : 'unavailable';
};
const buySleeves = (leg: RecommendationLegResponse): string => {
  const run = props.run;
  if (!run) return 'Unavailable';
  const groups = new Map(run.groups.map((group) => [group.group_id, group]));
  const keys = [
    ...new Set(
      leg.group_ids.flatMap((groupId) => {
        const group = groups.get(groupId);
        return group?.sleeve_key ? [group.sleeve_key] : [];
      }),
    ),
  ];
  return keys.length
    ? keys.map((key) => frozenRunSleeveLabel(displayContext.value, key)).join(', ')
    : 'Unavailable';
};
const buyDependencies = (leg: RecommendationLegResponse): string => {
  const run = props.run;
  if (!run || leg.dependencies.length === 0) return 'Unavailable';
  const canonical = new Map(canonicalLegs(run).map((item) => [item.leg_id, item]));
  return leg.dependencies
    .map((id) => {
      const dependency = canonical.get(id);
      return dependency
        ? `Depends on ${dependency.side} #${dependency.sequence}`
        : 'Dependency unavailable';
    })
    .join(', ');
};
const presentationState = computed(() => {
  if (
    props.pending ||
    store.reviewMutationPending ||
    store.actionState.syncPortfolio.pending ||
    store.actionState.recalculateSelection.pending
  )
    return 'pending' as const;
  return props.run ? ('current' as const) : ('none' as const);
});
const modalPresentationState = computed(() => {
  const presentation = selectRunPresentation({
    run: props.run,
    view: store.currentRunView,
    proposedRunIsStale: store.proposedRunIsStale,
    health: store.health,
    portfolio: store.portfolio,
    activePolicy: store.activePolicy,
    resourceFreshness: store.resourceFreshness,
    resourceReadsPending: store.workspaceResourceLoadPending,
    reviewMutationPending: store.reviewMutationPending,
  });
  if (presentationState.value === 'pending' || presentation.state === 'pending') return 'pending';
  return presentationState.value === 'current' && presentation.state === 'current'
    ? 'current'
    : 'none';
});
const canReview = computed(() => Boolean(props.run) && modalPresentationState.value === 'current');
</script>
