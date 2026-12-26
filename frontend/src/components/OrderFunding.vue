<template>
  <div class="my-1 text-xs text-muted-foreground [overflow-wrap:anywhere]">
    <details v-if="links.length">
      <summary
        class="w-fit cursor-pointer rounded-sm py-1 font-medium text-primary hover:underline focus-visible:ring-2 focus-visible:ring-ring focus-visible:ring-offset-2 focus-visible:ring-offset-card"
      >
        {{
          missingLinks
            ? 'Funding links incomplete'
            : `Depends on ${links.length} ${links.length === 1 ? 'sale' : 'sales'}`
        }}
      </summary>
      <ul class="my-1 list-disc pl-5">
        <li v-for="{ id, sale } in links" :key="id">
          <template v-if="sale"
            >#{{ sale.sequence }} · SELL {{ sale.ticker ?? 'Ticker unavailable' }}</template
          >
          <template v-else>Unresolved funding SELL ID: {{ id || 'Unavailable' }}</template>
        </li>
      </ul>
    </details>
    <p v-else-if="cashFunded" class="m-0">Funded by opening settled cash; no sales needed.</p>
    <p v-else class="m-0">Funding unknown; settled cash not verified.</p>
    <p v-if="links.length" class="my-1">Check sale proceeds have settled before buying.</p>
  </div>
</template>

<script setup lang="ts">
import { computed } from 'vue';
import { isOpeningCashFundedBuy } from '@/pages/recommendations-state';
import type { OptimizerRecommendationsResponse, RecommendationLegResponse } from '@/types/api';

const props = defineProps<{
  leg: RecommendationLegResponse;
  run: OptimizerRecommendationsResponse;
  selectedLegs: RecommendationLegResponse[];
}>();
const links = computed(() =>
  [...new Set(props.leg.dependencies ?? [])].map((id) => ({
    id,
    sale: props.selectedLegs.find(
      (leg) => leg.leg_id === id && leg.side === 'SELL' && leg.sequence < props.leg.sequence,
    ),
  })),
);
const missingLinks = computed(() => links.value.some(({ sale }) => !sale));
const cashFunded = computed(() => isOpeningCashFundedBuy(props.run, props.leg, props.selectedLegs));
</script>
