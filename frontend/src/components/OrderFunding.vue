<template>
  <div class="mt-1 text-xs text-muted-foreground wrap-anywhere">
    <p v-if="!expanded || !links.length" class="m-0">{{ summary }}</p>
    <details v-if="!expanded || links.length" class="group" :open="expanded">
      <summary
        class="mt-1 flex min-h-7 w-fit cursor-pointer list-none items-center gap-1.5 rounded-sm font-semibold group-open:text-primary hover:underline focus-visible:ring-2 focus-visible:ring-ring [&::-webkit-details-marker]:hidden"
      >
        <ChevronRight aria-hidden="true" class="size-4 group-open:rotate-90" />
        <template v-if="expanded">{{
          missingLinks ? 'Funding links incomplete' : dependencyCount
        }}</template>
        <template v-else
          >View planned funding<span class="sr-only">
            for {{ leg.ticker }} (#{{ leg.sequence }})</span
          ></template
        >
      </summary>
      <slot />
      <p v-if="!expanded && links.length" class="my-1">{{ dependencyCount }}</p>
      <ul
        v-if="links.length"
        class="my-2 grid list-disc grid-cols-[repeat(auto-fit,minmax(min(100%,9rem),1fr))] gap-x-5 gap-y-1 ps-5"
      >
        <li v-for="{ id, sale } in links" :key="id">
          <template v-if="sale"
            >#{{ sale.sequence }} · SELL {{ sale.ticker ?? 'Ticker unavailable' }}</template
          >
          <template v-else>Unresolved funding SELL ID: {{ id || 'Unavailable' }}</template>
        </li>
      </ul>
      <p v-if="links.length" class="my-1">Check sale proceeds have settled before buying.</p>
    </details>
  </div>
</template>

<script setup lang="ts">
import { ChevronRight } from '@lucide/vue';
import { computed } from 'vue';
import { isOpeningCashFundedBuy } from '@/pages/recommendations-state';
import type { OptimizerRecommendationsResponse, RecommendationLegResponse } from '@/types/api';

const props = defineProps<{
  leg: RecommendationLegResponse;
  run: OptimizerRecommendationsResponse;
  selectedLegs: RecommendationLegResponse[];
  expanded?: boolean;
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
const dependencyCount = computed(
  () => `Depends on ${links.value.length} ${links.value.length === 1 ? 'sale' : 'sales'}`,
);
const summary = computed(() => {
  if (missingLinks.value) return 'Funding links incomplete';
  if (!links.value.length)
    return isOpeningCashFundedBuy(props.run, props.leg, props.selectedLegs)
      ? 'Funded by opening settled cash; no sales needed.'
      : 'Funding unknown; settled cash not verified.';
  const ticker = links.value[0]?.sale?.ticker;
  return links.value.length === 1 && ticker
    ? `Uses planned ${ticker} proceeds`
    : `Uses planned proceeds from ${links.value.length} ${links.value.length === 1 ? 'sale' : 'sales'}`;
});
</script>
