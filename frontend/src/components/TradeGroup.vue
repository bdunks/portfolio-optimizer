<template>
  <Card class="min-w-0 overflow-hidden">
    <CardHeader class="gap-2">
      <div class="flex min-w-0 flex-1 flex-wrap items-start justify-between gap-2">
        <div class="min-w-0">
          <CardTitle>Priority {{ group.rank }} · {{ humanizedType }}</CardTitle>
          <CardDescription>{{ group.rationale }} · {{ sleeveLabel }}</CardDescription>
          <p class="m-0 text-xs text-muted-foreground [overflow-wrap:anywhere]">
            Group reference: {{ group.group_id }}
          </p>
        </div>
        <div class="flex flex-wrap items-center gap-1">
          <Badge :variant="realizedTone" class="tabular-nums"
            >Realized P/L {{ realizedTotal }}</Badge
          >
        </div>
      </div>
    </CardHeader>
    <CardContent class="grid gap-3">
      <p class="m-0 text-xs text-muted-foreground">
        {{
          group.selected ? 'Included in the confirmed plan' : 'Not included in the confirmed plan'
        }}
      </p>
      <p v-if="group.impact && group.selected" class="m-0 text-sm tabular-nums">
        Group sale proceeds: {{ formatUsd(group.impact.sell_proceeds_usd) }}.
        <template v-if="group.impact.replacement_buy_cost_usd !== null">
          Attributed BUY cost: {{ formatUsd(group.impact.replacement_buy_cost_usd) }}.
        </template>
        Wash status: {{ group.impact.wash_status }}.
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
import type { RecommendationGroupResponse } from '@/types/api';
import { formatSignedUsd, formatUsd } from '@/utils/display-values';
import { isNegativeExactUsd, isZeroExactUsd, sumExactUsd } from '@/utils/exact-usd';
const props = defineProps<{
  group: RecommendationGroupResponse;
  sleeveLabel: string;
}>();
const realizedTotal = computed(() => {
  const impact = props.group.impact;
  const total = sumExactUsd([impact?.realized_st_usd, impact?.realized_lt_usd]);
  return formatSignedUsd(total);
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
</script>
