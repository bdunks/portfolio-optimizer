<template>
  <Card class="tw:min-w-0 tw:overflow-hidden">
    <CardHeader class="tw:gap-2">
      <div class="tw:flex tw:items-start tw:gap-3">
        <Checkbox
          :model-value="groupChecked"
          :disabled="!canChangeSelection || (!sellLots.length && group.selected)"
          :aria-label="`Select group ${group.group_id}`"
          @update:model-value="changeGroupSelection"
        />
        <div
          class="tw:flex tw:min-w-0 tw:flex-1 tw:flex-wrap tw:items-start tw:justify-between tw:gap-2"
        >
          <div class="tw:min-w-0">
            <CardTitle>Priority {{ group.rank }} · {{ humanizedType }}</CardTitle>
            <CardDescription>{{ group.rationale }} · {{ sleeveLabel }}</CardDescription>
          </div>
          <div class="tw:flex tw:flex-wrap tw:items-center tw:gap-1">
            <Badge variant="secondary">Realized P/L {{ realizedTotal }}</Badge>
            <Badge variant="outline">{{ selectedCount }}/{{ totalCount }} selected</Badge>
          </div>
        </div>
      </div>
    </CardHeader>
    <CardContent class="tw:grid tw:gap-3">
      <Table>
        <TableHeader
          ><TableRow
            ><TableHead>Select</TableHead><TableHead>Side</TableHead><TableHead>Security</TableHead
            ><TableHead>Exact lot</TableHead><TableHead>Qty</TableHead
            ><TableHead>Realized P/L and ST/LT</TableHead><TableHead>Purpose</TableHead></TableRow
          ></TableHeader
        >
        <TableBody>
          <template v-for="leg in legs" :key="leg.leg_id">
            <template v-if="leg.side === 'SELL'">
              <TableRow
                v-for="lot in leg.selected_lots"
                :key="`${leg.leg_id}:${lot.broker_lot_id}`"
              >
                <TableCell
                  ><Checkbox
                    :model-value="lot.selected"
                    :disabled="!canChangeSelection"
                    :aria-label="`SELL lot ${lot.broker_lot_id}`"
                    @update:model-value="
                      changeLotSelection(lot.broker_lot_id, $event)
                    " /></TableCell
                ><TableCell>SELL</TableCell>
                <TableCell>{{ leg.ticker ?? 'Unavailable' }}</TableCell><TableCell>{{
                  lot.broker_lot_id
                }}</TableCell
                ><TableCell>{{ lot.shares }}</TableCell>
                <TableCell>{{ formatUsd(lot.realized_pl_usd) }} · {{ lot.st_lt }}</TableCell
                ><TableCell>{{ group.rationale }}</TableCell>
              </TableRow>
            </template>
            <TableRow v-else>
              <TableCell
                ><Checkbox
                  :model-value="leg.selected"
                  disabled
                  aria-label="BUY is not independently selectable" /></TableCell
              ><TableCell
                >BUY
                <Badge v-if="leg.group_ids.length > 1" variant="secondary"
                  >Shared BUY · auto-sized</Badge
                ></TableCell
              >
              <TableCell>{{ leg.ticker ?? 'Unavailable' }}</TableCell><TableCell>—</TableCell
              ><TableCell>{{ leg.shares }}</TableCell>
              <TableCell
                ><template
                  v-if="
                    (leg.net_st_realized_usd == null ||
                      isZeroExactUsd(leg.net_st_realized_usd) === true) &&
                    (leg.net_lt_realized_usd == null ||
                      isZeroExactUsd(leg.net_lt_realized_usd) === true)
                  "
                  >—</template
                >
                <template v-else
                  >{{ formatUsd(leg.net_st_realized_usd) }} ST /
                  {{ formatUsd(leg.net_lt_realized_usd) }} LT</template
                ></TableCell
              ><TableCell>Replacement BUY</TableCell>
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
      <p class="tw:m-0 tw:text-xs tw:text-muted-foreground">
        Selection changes request an API re-solve; they do not approve or place trades. BUY
        quantities are auto-sized on re-solve.
      </p>
      <ul
        v-if="group.warnings.length"
        class="tw:m-0 tw:list-disc tw:pl-5 tw:text-sm tw:text-destructive"
      >
        <li v-for="warning in group.warnings" :key="warning">{{ warning }}</li>
      </ul>
    </CardContent>
  </Card>
</template>
<script setup lang="ts">
import { computed } from 'vue';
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
import type { GroupSelectionIntent, LotSelectionIntent } from '@/components/trade-review-types';
import type { RecommendationGroupResponse, RecommendationLegResponse } from '@/types/api';
import { formatUsd } from '@/utils/display-values';
import { isZeroExactUsd, sumExactUsd } from '@/utils/exact-usd';
const props = defineProps<{
  group: RecommendationGroupResponse;
  legs: RecommendationLegResponse[];
  sleeveLabel: string;
  canChangeSelection: boolean;
}>();
const emit = defineEmits<{
  groupSelection: [intent: GroupSelectionIntent];
  lotSelection: [intent: LotSelectionIntent];
}>();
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
const groupChecked = computed(() => {
  if (!sellLots.value.length) return false;
  const selected = sellLots.value.filter((lot) => lot.selected).length;
  return selected === 0 ? false : selected === sellLots.value.length ? true : 'indeterminate';
});
const realizedTotal = computed(() => {
  const impact = props.group.impact;
  const total = sumExactUsd([impact?.realized_st_usd, impact?.realized_lt_usd]);
  return formatUsd(
    total !== null && !total.startsWith('-') && isZeroExactUsd(total) === false
      ? `+${total}`
      : total,
  );
});
const humanizedType = computed(() =>
  props.group.group_type.replace(/_/g, ' ').replace(/\b\w/g, (c) => c.toUpperCase()),
);
function changeGroupSelection(value: boolean | 'indeterminate'): void {
  if (value === 'indeterminate') return;
  emit('groupSelection', { groupId: props.group.group_id, selected: value });
}
function changeLotSelection(lotId: string, value: boolean | 'indeterminate'): void {
  if (value === 'indeterminate') return;
  emit('lotSelection', { groupId: props.group.group_id, brokerLotId: lotId, selected: value });
}
</script>
