<template>
  <section
    v-if="review"
    class="grid min-w-0 gap-2 text-sm wrap-anywhere"
    aria-label="Allocation review"
  >
    <h3 class="m-0 font-semibold">Why this basket</h3>
    <p class="m-0">{{ review.decision }}</p>
    <p
      v-if="run.optimizer_metrics?.optimizer_status !== 'search_incomplete'"
      class="m-0 text-muted-foreground"
    >
      The planned search finished within its limits.
    </p>
    <p v-if="review.protection" class="m-0">{{ review.protection }}</p>
    <p class="m-0">
      Opening settled buying power: {{ usd(review.settled_buying_power_usd) }} · Sale proceeds:
      {{ usd(review.sale_proceeds_usd) }} · Purchases: {{ usd(review.buy_cost_usd) }} · Net out of
      US equities (negative means inflow): {{ usd(review.net_out_of_us_usd) }}. Required
      replacements come first, then breached underweights.
    </p>
    <Table aria-label="Basket comparison">
      <TableHeader>
        <TableRow>
          <TableHead>Basket</TableHead>
          <TableHead>Cash after</TableHead>
          <TableHead>Total outside bands</TableHead>
          <TableHead>Cash needed to reach lower bands</TableHead>
          <TableHead>Total modeled tax benefit</TableHead>
          <TableHead>Orders / lots</TableHead>
        </TableRow>
      </TableHeader>
      <TableBody>
        <TableRow v-for="(label, key) in labels" :key="key" class="tabular-nums">
          <TableCell>{{ label }}</TableCell>
          <template v-if="rows[key]">
            <TableCell>{{ usd(rows[key].cash_after_usd) }}</TableCell>
            <TableCell>{{ usd(rows[key].band_gap_usd) }}</TableCell>
            <TableCell>{{ usd(rows[key].cash_needed_usd) }}</TableCell>
            <TableCell>{{ usd(rows[key].tax_benefit_usd) }}</TableCell>
            <TableCell>{{ rows[key].orders }} / {{ rows[key].lots }}</TableCell>
          </template>
          <TableCell v-else colspan="5">Unavailable</TableCell>
        </TableRow>
      </TableBody>
    </Table>
    <p v-if="tax" class="m-0">
      Modeled tax before / after: {{ usd(tax.baseline_tax_usd) }} /
      {{ usd(tax.post_trade_tax_usd) }}.
    </p>
    <p v-if="harvests && Object.keys(harvests).length" class="m-0">
      Marginal modeled tax benefit:
      <span v-for="(value, ticker) in harvests" :key="ticker">{{ ticker }} {{ usd(value) }}. </span>
      Each compares removing just that sale. Do not add these amounts; the basket total accounts for
      tax netting.
    </p>
    <details>
      <summary class="cursor-pointer font-medium">Remaining drift by sleeve</summary>
      <p class="my-1 text-muted-foreground">
        At a fixed portfolio value of {{ usd(review.denominator_usd) }}. Negative values are
        underweight; positive values are overweight. A deposit would change the denominator.
      </p>
      <ul class="m-0 list-disc pl-5 tabular-nums">
        <li v-for="(row, key) in sleeves" :key="key">
          {{ frozenRunSleeveLabel(run.frozen_display_context, key) }}:
          {{ usd(record(row)?.drift_usd) }} from target ·
          {{ usd(record(row)?.outside_band_usd) }} outside band
        </li>
      </ul>
    </details>
  </section>
  <p v-else class="m-0 text-sm text-muted-foreground">
    Allocation review and cash-only comparison unavailable for this run.
  </p>
</template>

<script setup lang="ts">
import { computed } from 'vue';
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from '@/components/ui/table';
import { frozenRunSleeveLabel } from '@/pages/run-context';
import type { JSONValue, OptimizerRecommendationsResponse } from '@/types/api';
import { formatUsd } from '@/utils/display-values';

const props = defineProps<{ run: OptimizerRecommendationsResponse }>();

function record(value: JSONValue | undefined): Record<string, JSONValue> | null {
  return value && typeof value === 'object' && !Array.isArray(value) ? value : null;
}
function usd(value: JSONValue | undefined): string {
  return formatUsd(typeof value === 'string' ? value : null);
}

const review = computed(() => record(props.run.optimizer_metrics?.allocation_review));
const labels = { no_trade: 'No trade', cash_only: 'Cash only', proposed: 'Confirmed basket' };
const rows = computed(() => ({
  no_trade: record(review.value?.no_trade),
  cash_only: record(review.value?.cash_only),
  proposed: record(review.value?.proposed),
}));
const tax = computed(() => record(props.run.optimizer_metrics?.tax_assessment));
const harvests = computed(() => record(review.value?.harvest_values_usd));
const sleeves = computed(() => record(review.value?.sleeves));
</script>
