<template>
  <section
    v-if="review"
    class="grid min-w-0 gap-2 text-sm wrap-anywhere"
    aria-label="Allocation review"
  >
    <h3 v-if="!condensed" class="m-0 font-semibold">Why this basket</h3>
    <p v-if="review.decision" class="m-0">{{ review.decision }}</p>
    <p v-if="comparisonSummary" class="m-0 text-muted-foreground">{{ comparisonSummary }}</p>
    <p v-if="review.protection" class="m-0">{{ review.protection }}</p>
    <p v-if="!condensed" class="m-0">
      Opening settled buying power: {{ usd(review.settled_buying_power_usd) }} · Sale proceeds:
      {{ usd(review.sale_proceeds_usd) }} · Purchases: {{ usd(review.buy_cost_usd) }}.
      <template v-if="run.portfolio_effects?.us_transition?.net_out_of_us_usd == null">
        {{ formatUsEquityFlow(review.net_out_of_us_usd) }}.
      </template>
      Required replacements come first, then breached underweights.
    </p>
    <p v-if="hasMatchingMeasures" class="m-0 text-muted-foreground">
      Matching reported measures are grouped. This does not mean the trades are identical.
    </p>
    <component
      :is="view.original && hasMatchingMeasures ? 'details' : 'div'"
      v-for="view in comparisonViews"
      :key="String(view.original)"
    >
      <summary v-if="view.original && hasMatchingMeasures" class="cursor-pointer font-medium">
        Show all original comparison rows
      </summary>
      <div class="@container min-w-0">
        <table role="table" class="block w-full table-fixed text-sm @min-[70rem]:table">
          <caption class="sr-only">
            {{
              view.original && hasMatchingMeasures
                ? 'Original basket comparison'
                : 'Basket comparison'
            }}
          </caption>
          <TableHeader
            role="rowgroup"
            class="sr-only @min-[70rem]:not-sr-only @min-[70rem]:table-header-group"
          >
            <TableRow role="row">
              <TableHead role="columnheader" scope="col" class="whitespace-normal"
                >Basket</TableHead
              >
              <TableHead
                v-for="[key, heading] in comparisonColumns"
                :key="key"
                role="columnheader"
                scope="col"
                class="whitespace-normal"
                >{{ heading }}</TableHead
              >
            </TableRow>
          </TableHeader>
          <TableBody role="rowgroup" class="block @min-[70rem]:table-row-group">
            <TableRow
              v-for="{ label, measures } in view.rows"
              :key="label"
              role="row"
              class="grid grid-cols-2 gap-1 py-2 tabular-nums @min-[42rem]:grid-cols-4 @min-[70rem]:table-row"
            >
              <TableHead
                role="rowheader"
                scope="row"
                class="col-span-full h-auto whitespace-normal p-2 align-top"
                >{{ label }}</TableHead
              >
              <template v-if="measures">
                <TableCell
                  v-for="[key, heading] in comparisonColumns"
                  :key="key"
                  role="cell"
                  class="min-w-0 whitespace-normal align-top"
                >
                  <span
                    aria-hidden="true"
                    class="block text-xs text-muted-foreground @min-[70rem]:hidden"
                    >{{ heading }}</span
                  >
                  {{
                    key === 'orders'
                      ? `${measures.orders ?? 'Unavailable'} / ${measures.lots ?? 'Unavailable'}`
                      : usd(measures[key])
                  }}
                </TableCell>
              </template>
              <TableCell
                v-else
                role="cell"
                :colspan="comparisonColumns.length"
                class="col-span-full whitespace-normal"
                >Unavailable</TableCell
              >
            </TableRow>
          </TableBody>
        </table>
      </div>
    </component>
    <details v-if="exactComparisonAmounts.length">
      <summary class="cursor-pointer font-medium">Exact reported comparison amounts</summary>
      <p class="my-1 text-muted-foreground">
        These original amounts distinguish rows that may look the same when rounded.
      </p>
      <ul class="my-1 list-disc pl-5 tabular-nums">
        <li v-for="{ heading, amounts } in exactComparisonAmounts" :key="heading">
          <strong>{{ heading }} (USD)</strong>
          <ul class="list-disc pl-5">
            <li v-for="{ label, value } in amounts" :key="label">{{ label }}: {{ value }}</li>
          </ul>
        </li>
      </ul>
    </details>
    <p
      v-if="condensed && run.portfolio_effects?.us_transition?.net_out_of_us_usd == null"
      class="m-0"
    >
      {{ formatUsEquityFlow(review.net_out_of_us_usd) }}.
    </p>
    <template v-if="fullExit">
      <p v-if="difference" class="m-0 tabular-nums">
        <strong>Compared with the strongest validated loss-first alternative:</strong>
        {{ usd(difference.extra_retired_usd) }} more stock retired ·
        {{ usd(difference.extra_tax_usd, true) }} incremental modeled tax cost.
        <template v-if="baselineSource">Source: {{ baselineSource }}.</template>
      </p>
      <p v-else-if="rows.loss_first" class="m-0">No gain-enabled alternative was selected.</p>
      <p v-else-if="!selection || comparisons?.loss_first" class="m-0 text-muted-foreground">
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
                <TableCell v-if="compareReportedUsd(rows[key].direct_usd, '0') === 0" colspan="3"
                  >Fully exited</TableCell
                >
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
          stocks. ETFs and cash are excluded. Unknown sectors stay in the total. IVV guides trims
          and warns about concentration; it does not veto sales.
        </p>
      </details>
      <p
        v-else-if="
          !condensed &&
          !suppressMissingIvv &&
          !run.portfolio_effects?.us_transition?.stock_exit?.already_exited
        "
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
          {{ usd(record(row)?.drift_usd, true) }} from target ·
          {{ usd(record(row)?.outside_band_usd, true) }} outside band
        </li>
      </ul>
    </details>
  </section>
  <p v-else class="m-0 text-sm text-muted-foreground">
    No validated allocation review was returned for this basket.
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
import {
  compareReportedUsd,
  formatUsEquityFlow,
  optimizerComparisonSummary,
  reportedRecord as record,
} from '@/pages/recommendations-state';
import type { JSONValue, OptimizerRecommendationsResponse } from '@/types/api';
import { formatPercentagePoints, formatUsdDetail } from '@/utils/display-values';
import { exactUsdRatio } from '@/utils/exact-usd';

const props = defineProps<{
  run: OptimizerRecommendationsResponse;
  condensed?: boolean;
  suppressMissingIvv?: boolean;
}>();

function usd(value: JSONValue | undefined, signed = false): string {
  return formatUsdDetail(typeof value === 'string' ? value : null, undefined, signed);
}

const review = computed(() => record(props.run.optimizer_metrics?.allocation_review));
const comparisons = computed(() => record(props.run.optimizer_metrics?.comparisons));
// Fresh runs start at revision 1; only a confirmed group re-solve advances it.
const selection = computed(() => props.run.basket_revision > 1);
const comparisonSummary = computed(() =>
  optimizerComparisonSummary(comparisons.value, selection.value),
);
const fundedNoGain = computed(() => record(review.value?.funded_no_gain));
const baselineSources: Record<string, string> = {
  funded_no_gain: 'funded no-gain basket',
  loss_first: 'loss-first search',
  proposed_no_gain: 'confirmed no-gain basket',
  cash_only: 'cash-only basket',
  no_trade: 'no trade',
};
const baselineSource = computed(() => {
  const source = review.value?.loss_first_source;
  return typeof source === 'string' ? baselineSources[source] : undefined;
});
const fullExit = computed(() => review.value?.stock_exit === 'full');
const comparisonColumns = computed(
  () =>
    [
      ['cash_after_usd', 'Cash after'],
      ['band_gap_usd', 'Total outside bands'],
      ['cash_needed_usd', 'Cash needed to reach lower bands'],
      ['tax_benefit_usd', 'Total modeled tax benefit'],
      ...(fullExit.value
        ? ([
            ['retired_usd', 'Stocks retired'],
            ['gross_gain_usd', 'Gross gains'],
          ] as const)
        : []),
      ['orders', 'Orders / lots'],
    ] as const,
);
const difference = computed(() => record(review.value?.versus_loss_first));
function points(value: JSONValue | undefined): string {
  return formatPercentagePoints(typeof value === 'string' ? value : null, true);
}
const labels = computed(() => ({
  no_trade: 'No trade',
  ...(!selection.value || rows.value.cash_only ? { cash_only: 'Cash only' } : {}),
  ...((fullExit.value && !selection.value) ||
  ((fullExit.value || props.condensed) && rows.value.loss_first)
    ? { loss_first: selection.value ? 'Selected-scope loss-first' : 'Strongest loss-first' }
    : {}),
  ...(fundedNoGain.value || comparisons.value?.funded_no_gain
    ? { funded_no_gain: 'Funded no-gain' }
    : {}),
  proposed: 'Confirmed basket',
}));
const rows = computed(() => ({
  no_trade: record(review.value?.no_trade),
  cash_only: record(review.value?.cash_only),
  loss_first: record(review.value?.loss_first),
  funded_no_gain: fundedNoGain.value,
  proposed: record(review.value?.proposed),
}));
type Measures = Record<string, JSONValue>;
function equalMeasures(left: Measures | null, right: Measures | null): boolean {
  if (!left || !right) return false;
  const keys = new Set([...Object.keys(left), ...Object.keys(right)]);
  const numeric = (key: string) => key.endsWith('_usd') || key.endsWith('_pp');
  // Do not group rows for which all economic measurements are missing.
  const hasNumber = [...keys].some((key) =>
    numeric(key) ? compareReportedUsd(left[key], left[key]) === 0 : typeof left[key] === 'number',
  );
  return (
    hasNumber &&
    [...keys].every((key) =>
      numeric(key) && typeof left[key] === 'string' && typeof right[key] === 'string'
        ? compareReportedUsd(left[key], right[key]) === 0
        : left[key] === right[key],
    )
  );
}

const originalRows = computed(() =>
  Object.entries(labels.value).map(([key, label]) => ({
    label,
    measures: rows.value[key as keyof typeof rows.value],
  })),
);
const exactComparisonAmounts = computed(() =>
  comparisonColumns.value.flatMap(([key, heading]) => {
    if (key === 'orders') return [];
    const amounts = originalRows.value.flatMap(({ label, measures }) => {
      const value = measures?.[key];
      if (typeof value !== 'string') return [];
      const ratio = exactUsdRatio(value);
      return ratio
        ? [{ label, value, subCentPrecision: (ratio.numerator * 100n) % ratio.denominator !== 0n }]
        : [];
    });
    return amounts.some((amount) => amount.subCentPrecision) ? [{ heading, amounts }] : [];
  }),
);
const groupedRows = computed(() => {
  if (!props.condensed) return originalRows.value;
  const groups: typeof originalRows.value = [];
  for (const row of originalRows.value) {
    const match = groups.find((group) => equalMeasures(group.measures, row.measures));
    if (match) match.label += ` / ${row.label}`;
    else groups.push({ ...row });
  }
  return groups;
});
const hasMatchingMeasures = computed(() => groupedRows.value.length < originalRows.value.length);
const comparisonViews = computed(() => [
  ...(hasMatchingMeasures.value ? [{ original: false, rows: groupedRows.value }] : []),
  { original: true, rows: originalRows.value },
]);
const tax = computed(() => record(props.run.optimizer_metrics?.tax_assessment));
const harvests = computed(() => record(review.value?.harvest_values_usd));
const sleeves = computed(() => record(review.value?.sleeves));
</script>
