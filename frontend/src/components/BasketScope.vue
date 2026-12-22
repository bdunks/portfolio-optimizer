<script setup lang="ts">
import { computed } from 'vue';
import type { OptimizerRecommendationsResponse } from '@/types/api';
import { confirmedPlanScopeLabel } from '@/utils/optimizer-mode';

const props = defineProps<{
  run: OptimizerRecommendationsResponse;
  hideCounts?: boolean;
  hideLabel?: boolean;
}>();
const scopeLabel = computed(() => confirmedPlanScopeLabel[props.run.mode] ?? 'Unavailable');
const countsLabel = computed(() => {
  const { orders_count: orders, lots_sold_count: lots } = props.run;
  return `${orders} ${orders === 1 ? 'order' : 'orders'} · ${lots} SELL ${lots === 1 ? 'lot' : 'lots'}`;
});
</script>

<template>
  <p class="m-0 text-sm tabular-nums">
    <strong :class="{ 'sr-only': hideLabel }">Confirmed plan scope:</strong>
    {{ hideCounts ? scopeLabel : `${scopeLabel} · ${countsLabel}` }}
  </p>
</template>
