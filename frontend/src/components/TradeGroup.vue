<template>
  <div class="grid min-w-0 gap-2 py-3 wrap-anywhere">
    <div class="flex flex-wrap items-baseline justify-between gap-x-4 gap-y-1">
      <h3 class="m-0 text-sm font-semibold">Priority {{ group.rank }} · {{ humanizedType }}</h3>
      <p class="m-0 text-xs text-muted-foreground">
        {{ group.selected ? 'In the confirmed plan' : 'Not in the confirmed plan' }}
      </p>
    </div>
    <p class="m-0 text-sm">{{ group.rationale }} · {{ sleeveLabel }}</p>
    <dl class="m-0 flex flex-wrap gap-x-5 gap-y-2 text-sm tabular-nums">
      <div v-if="group.impact && group.selected">
        <dt class="text-xs text-muted-foreground">Sale proceeds</dt>
        <dd class="m-0">{{ formatUsdDetail(group.impact.sell_proceeds_usd) }}</dd>
      </div>
      <div>
        <dt class="text-xs text-muted-foreground">Realized gain / loss</dt>
        <dd class="m-0">{{ realizedTotal }}</dd>
      </div>
      <div v-if="group.impact && group.selected && group.impact.replacement_buy_cost_usd !== null">
        <dt class="text-xs text-muted-foreground">Attributed BUY cost</dt>
        <dd class="m-0">{{ formatUsdDetail(group.impact.replacement_buy_cost_usd) }}</dd>
      </div>
      <div v-if="group.impact && group.selected">
        <dt class="text-xs text-muted-foreground">Wash status</dt>
        <dd class="m-0">{{ group.impact.wash_status }}</dd>
      </div>
    </dl>
    <WashHistoryReview :group="group" />
    <ul v-if="group.warnings.length" class="m-0 list-disc pl-5 text-sm text-warning">
      <li v-for="warning in group.warnings" :key="warning">{{ warning }}</li>
    </ul>
    <p class="m-0 text-xs text-muted-foreground">Group reference: {{ group.group_id }}</p>
  </div>
</template>

<script setup lang="ts">
import { computed } from 'vue';
import WashHistoryReview from '@/components/WashHistoryReview.vue';
import type { RecommendationGroupResponse } from '@/types/api';
import { formatUsdDetail } from '@/utils/display-values';
import { sumExactUsd } from '@/utils/exact-usd';

const props = defineProps<{
  group: RecommendationGroupResponse;
  sleeveLabel: string;
}>();
const realizedTotal = computed(() => {
  const impact = props.group.impact;
  return formatUsdDetail(
    sumExactUsd([impact?.realized_st_usd, impact?.realized_lt_usd]),
    undefined,
    true,
  );
});
const humanizedType = computed(() =>
  props.group.group_type.replace(/_/g, ' ').replace(/\b\w/g, (c) => c.toUpperCase()),
);
</script>
