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
      {{ usd(review.sale_proceeds_usd) }} · Purchases: {{ usd(review.buy_cost_usd) }}.
      <template v-if="run.portfolio_effects?.us_transition?.net_out_of_us_usd == null">
        Net out of US equities (negative means inflow): {{ usd(review.net_out_of_us_usd) }}.
      </template>
      Required replacements come first, then breached underweights.
    </p>
    <Table aria-label="Basket comparison">
      <TableHeader>
        <TableRow>
          <TableHead>Basket</TableHead>
          <TableHead>Cash after</TableHead>
          <TableHead>Total outside bands</TableHead>
          <TableHead>Cash needed to reach lower bands</TableHead>
          <TableHead>Total modeled tax benefit</TableHead>
          <TableHead v-if="fullExit">Stocks retired</TableHead>
          <TableHead v-if="fullExit">Gross gains</TableHead>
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
            <TableCell v-if="fullExit">{{ usd(rows[key].retired_usd) }}</TableCell>
            <TableCell v-if="fullExit">{{ usd(rows[key].gross_gain_usd) }}</TableCell>
            <TableCell>{{ rows[key].orders }} / {{ rows[key].lots }}</TableCell>
          </template>
          <TableCell v-else :colspan="fullExit ? 7 : 5">Unavailable</TableCell>
        </TableRow>
      </TableBody>
    </Table>
    <template v-if="fullExit">
      <p v-if="difference" class="m-0 tabular-nums">
        <strong>Compared with loss-first:</strong>
        {{ usd(difference.extra_retired_usd) }} more stock retired ·
        {{ usd(difference.extra_tax_usd) }} change in modeled tax.
      </p>
      <p v-else-if="rows.loss_first" class="m-0">
        The confirmed basket is loss-first. No gain alternative was selected.
      </p>
      <p v-else class="m-0 text-muted-foreground">
        Loss-first comparison unavailable. Gains cannot be recommended without it.
      </p>
      <p class="m-0">
        Gains matched by losses in this basket:
        {{ usd(review.gains_matched_by_basket_losses_usd) }}. Losses do not reduce gross gain cap
        usage.
      </p>
      <details v-if="review.ivv_as_of_date">
        <summary class="cursor-pointer font-medium">
          Direct stocks vs IVV · {{ review.ivv_as_of_date }}
        </summary>
        <Table aria-label="Direct stocks vs IVV">
          <TableHeader>
            <TableRow>
              <TableHead>Basket</TableHead>
              <TableHead>Direct stocks</TableHead>
              <TableHead>Largest ticker gap</TableHead>
              <TableHead>Largest sector gap</TableHead>
              <TableHead>Unknown sector</TableHead>
            </TableRow>
          </TableHeader>
          <TableBody>
            <TableRow v-for="(label, key) in labels" :key="key" class="tabular-nums">
              <TableCell>{{ label }}</TableCell>
              <template v-if="rows[key]">
                <TableCell>{{ usd(rows[key].direct_usd) }}</TableCell>
                <TableCell v-if="rows[key].direct_usd === '0'" colspan="3">Fully exited</TableCell>
                <template v-else>
                  <TableCell
                    >{{ rows[key].largest_ticker }} {{ points(rows[key].ticker_gap_pp) }}</TableCell
                  >
                  <TableCell
                    >{{ rows[key].largest_sector }} {{ points(rows[key].sector_gap_pp) }}</TableCell
                  >
                  <TableCell>{{ usd(rows[key].unclassified_usd) }}</TableCell>
                </template>
              </template>
              <TableCell v-else colspan="4">Unavailable</TableCell>
            </TableRow>
          </TableBody>
        </Table>
        <p class="m-0 text-muted-foreground">
          Gaps are percentage points (pp) above or below IVV, as a share of remaining individual
          stocks. ETFs and cash are excluded. Unknown sectors stay in the total.
        </p>
      </details>
      <p
        v-else-if="!run.portfolio_effects?.us_transition?.stock_exit?.already_exited"
        class="m-0 text-muted-foreground"
      >
        Direct-stock comparison unavailable for this run.
      </p>
    </template>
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
const fullExit = computed(() => review.value?.stock_exit === 'full');
const difference = computed(() => record(review.value?.versus_loss_first));
function points(value: JSONValue | undefined): string {
  return typeof value === 'string' ? `${value} pp` : 'Unavailable';
}
const labels = computed(() => ({
  no_trade: 'No trade',
  cash_only: 'Cash only',
  ...(fullExit.value ? { loss_first: 'Loss-first' } : {}),
  proposed: 'Confirmed basket',
}));
const rows = computed(() => ({
  no_trade: record(review.value?.no_trade),
  cash_only: record(review.value?.cash_only),
  loss_first: record(review.value?.loss_first),
  proposed: record(review.value?.proposed),
}));
const tax = computed(() => record(props.run.optimizer_metrics?.tax_assessment));
const harvests = computed(() => record(review.value?.harvest_values_usd));
const sleeves = computed(() => record(review.value?.sleeves));
</script>
