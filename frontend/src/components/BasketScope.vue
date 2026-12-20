<script setup lang="ts">
import type { OptimizerRecommendationsResponse } from '@/types/api';
import { optimizerModeLabel } from '@/utils/optimizer-mode';

defineProps<{ run: OptimizerRecommendationsResponse }>();
</script>

<template>
  <p class="m-0 text-sm tabular-nums">
    <strong>Confirmed plan scope:</strong>
    {{ optimizerModeLabel[run.mode] ?? 'Unavailable' }} · {{ run.orders_count }} orders ·
    {{ run.lots_sold_count }} SELL lots
  </p>
</template>
