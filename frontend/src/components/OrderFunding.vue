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
    <p v-else-if="cashFunded" class="m-0">
      Funded from the plan’s opening settled cash; no proposed sale dependencies.
    </p>
    <p v-else class="m-0">Funding source unavailable; settled cash funding is not verified.</p>
    <p v-if="links.length" class="my-1">
      Check that required sale proceeds have settled before buying.
    </p>
  </div>
</template>

<script setup lang="ts">
import { computed } from 'vue';
import { compareReportedUsd, reportedRecord } from '@/pages/recommendations-state';
import type { OptimizerRecommendationsResponse, RecommendationLegResponse } from '@/types/api';
import { sumExactUsd } from '@/utils/exact-usd';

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
const cashFunded = computed(() => {
  if (!props.run.constraints_satisfied || props.leg.dependencies?.length !== 0) return false;
  // An empty dependency list alone does not prove settled funding in a saved payload.
  const explicit = props.leg.details?.depends_on_leg_ids;
  const review = reportedRecord(props.run.optimizer_metrics?.allocation_review);
  const noSales =
    !props.selectedLegs.some((leg) => leg.side === 'SELL') &&
    compareReportedUsd(review?.sale_proceeds_usd, '0') === 0;
  if (!(Array.isArray(explicit) ? explicit.length === 0 : explicit === undefined && noSales))
    return false;
  const cashBuyCost = sumExactUsd(
    props.selectedLegs
      .filter((leg) => leg.side === 'BUY' && leg.dependencies?.length === 0)
      .map((leg) => leg.estimated_notional_usd),
  );
  return (
    compareReportedUsd(cashBuyCost ?? undefined, '0') === 1 &&
    (compareReportedUsd(review?.settled_buying_power_usd, cashBuyCost ?? undefined) ?? -1) >= 0
  );
});
</script>
