<template>
  <Card class="min-w-0 overflow-hidden">
    <CardHeader class="gap-2">
      <div class="flex items-start gap-3">
        <Checkbox
          :model-value="groupChecked"
          :disabled="!canChangeSelection || (!sellLots.length && group.selected)"
          :aria-label="`Select group ${group.group_id}`"
          @update:model-value="changeGroupSelection"
        />
        <div class="flex min-w-0 flex-1 flex-wrap items-start justify-between gap-2">
          <div class="min-w-0">
            <CardTitle>Priority {{ group.rank }} · {{ humanizedType }}</CardTitle>
            <CardDescription>{{ group.rationale }} · {{ sleeveLabel }}</CardDescription>
          </div>
          <div class="flex flex-wrap items-center gap-1">
            <Badge :variant="realizedTone" class="tabular-nums"
              >Realized P/L {{ realizedTotal }}</Badge
            >
            <Badge variant="outline" class="tabular-nums"
              >{{ selectedCount }}/{{ totalCount }} selected</Badge
            >
          </div>
        </div>
      </div>
    </CardHeader>
    <CardContent class="grid gap-3">
      <div class="min-w-0 max-w-full overflow-x-auto pb-1">
        <Table class="min-w-[820px]">
          <TableHeader
            ><TableRow
              ><TableHead>Selection</TableHead><TableHead>Side</TableHead
              ><TableHead>Security</TableHead><TableHead>Exact lot</TableHead
              ><TableHead>Qty</TableHead><TableHead>Realized P/L and ST/LT</TableHead
              ><TableHead>Purpose</TableHead></TableRow
            ></TableHeader
          >
          <TableBody>
            <template v-for="leg in legs" :key="leg.leg_id">
              <template v-if="leg.side === 'SELL'">
                <TableRow
                  v-for="lot in leg.selected_lots"
                  :key="`${leg.leg_id}:${lot.broker_lot_id}`"
                >
                  <TableCell>{{ lot.selected ? 'Included' : 'Not selected' }}</TableCell>
                  <TableCell><Badge variant="negative">SELL</Badge></TableCell>
                  <TableCell>{{ leg.ticker ?? 'Unavailable' }}</TableCell><TableCell>{{
                    lot.broker_lot_id
                  }}</TableCell
                  ><TableCell class="tabular-nums">{{ lot.shares }}</TableCell>
                  <TableCell class="tabular-nums"
                    ><span :class="usdTone(lot.realized_pl_usd)">{{
                      formatUsd(lot.realized_pl_usd)
                    }}</span>
                    · {{ lot.st_lt }}</TableCell
                  ><TableCell>{{ purpose(leg) }}</TableCell>
                </TableRow>
              </template>
              <TableRow v-else>
                <TableCell
                  ><Checkbox
                    :model-value="leg.selected"
                    disabled
                    aria-label="BUY is not independently selectable" /></TableCell
                ><TableCell
                  ><Badge variant="positive">BUY</Badge>
                  <Badge v-if="leg.group_ids.length > 1" variant="secondary"
                    >Shared BUY · auto-sized</Badge
                  ></TableCell
                >
                <TableCell>{{ leg.ticker ?? 'Unavailable' }}</TableCell><TableCell>—</TableCell
                ><TableCell class="tabular-nums">{{ leg.shares }}</TableCell>
                <TableCell class="tabular-nums">
                  <template
                    v-if="
                      (leg.net_st_realized_usd == null ||
                        isZeroExactUsd(leg.net_st_realized_usd) === true) &&
                      (leg.net_lt_realized_usd == null ||
                        isZeroExactUsd(leg.net_lt_realized_usd) === true)
                    "
                    >—</template
                  >
                  <template v-else>
                    <span :class="usdTone(leg.net_st_realized_usd)">{{
                      formatUsd(leg.net_st_realized_usd)
                    }}</span>
                    ST /
                    <span :class="usdTone(leg.net_lt_realized_usd)">{{
                      formatUsd(leg.net_lt_realized_usd)
                    }}</span>
                    LT
                  </template>
                </TableCell>
                <TableCell>
                  {{ purpose(leg) }}
                  <p v-if="leg.dependencies?.length" class="m-0 text-xs text-muted-foreground">
                    Depends on: {{ dependencySummary(leg, allLegs) }}
                  </p>
                </TableCell>
              </TableRow>
            </template>
            <TableRow v-if="!legs.length">
              <TableCell colspan="7">
                {{
                  canChangeSelection && !group.selected && !group.leg_ids.length
                    ? 'Select this group to restore its saved SELL lots.'
                    : 'No linked legs returned.'
                }}
              </TableCell>
            </TableRow>
          </TableBody>
        </Table>
      </div>
      <p v-if="group.impact && group.selected" class="m-0 text-sm tabular-nums">
        Group sale proceeds: {{ formatUsd(group.impact.sell_proceeds_usd) }}.
        <template v-if="group.impact.replacement_buy_cost_usd !== null">
          Attributed BUY cost: {{ formatUsd(group.impact.replacement_buy_cost_usd) }}.
        </template>
        Wash status: {{ group.impact.wash_status }}.
      </p>
      <p class="m-0 text-xs text-muted-foreground">
        Selection changes request an API re-solve; they do not approve or place trades. BUY
        quantities are auto-sized on re-solve.
      </p>
      <WashHistoryReview :group="group" />
      <ul v-if="group.warnings.length" class="m-0 list-disc pl-5 text-sm text-warning">
        <li v-for="warning in group.warnings" :key="warning">{{ warning }}</li>
      </ul>
    </CardContent>
  </Card>
</template>
<script setup lang="ts">
import { computed } from 'vue';
import WashHistoryReview from '@/components/WashHistoryReview.vue';
import { Badge } from '@/components/ui/badge';
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from '@/components/ui/card';
import { Checkbox } from '@/components/ui/checkbox';
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from '@/components/ui/table';
import type { GroupSelectionIntent } from '@/components/trade-review-types';
import type { RecommendationGroupResponse, RecommendationLegResponse } from '@/types/api';
import { dependencySummary } from '@/pages/recommendations-state';
import { formatUsd } from '@/utils/display-values';
import { isNegativeExactUsd, isZeroExactUsd, sumExactUsd } from '@/utils/exact-usd';
const props = defineProps<{
  group: RecommendationGroupResponse;
  legs: RecommendationLegResponse[];
  allLegs: RecommendationLegResponse[];
  sleeveLabel: string;
  canChangeSelection: boolean;
}>();
const emit = defineEmits<{
  groupSelection: [intent: GroupSelectionIntent];
}>();
function purpose(leg: RecommendationLegResponse): string {
  const details = leg.details;
  if (typeof details?.purpose !== 'string') {
    return leg.side === 'SELL' ? props.group.rationale : 'BUY purpose unavailable';
  }
  return typeof details.sleeve_label === 'string' && details.sleeve_label
    ? `${details.purpose} · ${details.sleeve_label}`
    : details.purpose;
}
const sellLots = computed(() =>
  props.legs.flatMap((leg) => (leg.side === 'SELL' ? leg.selected_lots : [])),
);
const selectedCount = computed(
  () =>
    sellLots.value.filter((lot) => lot.selected).length +
    props.legs.filter((leg) => leg.side === 'BUY' && leg.selected).length,
);
const totalCount = computed(
  () => sellLots.value.length + props.legs.filter((leg) => leg.side === 'BUY').length,
);
const groupChecked = computed(() => props.group.selected);
const realizedTotal = computed(() => {
  const impact = props.group.impact;
  const total = sumExactUsd([impact?.realized_st_usd, impact?.realized_lt_usd]);
  return formatUsd(
    total !== null && !total.startsWith('-') && isZeroExactUsd(total) === false
      ? `+${total}`
      : total,
  );
});
const realizedTone = computed<'positive' | 'negative' | 'secondary'>(() => {
  const total = sumExactUsd([
    props.group.impact?.realized_st_usd,
    props.group.impact?.realized_lt_usd,
  ]);
  if (isZeroExactUsd(total) !== false) return 'secondary';
  return isNegativeExactUsd(total) ? 'negative' : 'positive';
});
const humanizedType = computed(() =>
  props.group.group_type.replace(/_/g, ' ').replace(/\b\w/g, (c) => c.toUpperCase()),
);
function changeGroupSelection(value: boolean | 'indeterminate'): void {
  if (value === 'indeterminate') return;
  emit('groupSelection', { groupId: props.group.group_id, selected: value });
}

function usdTone(value: string | null | undefined): string {
  if (isZeroExactUsd(value) !== false) return '';
  return isNegativeExactUsd(value) ? 'text-negative' : 'text-positive';
}
</script>
