<script setup lang="ts">
import { computed } from 'vue';
import TransitionBudgetTable from '@/components/TransitionBudgetTable.vue';
import USAllocationTransition from '@/components/USAllocationTransition.vue';
import {
  canonicalLegs,
  compareReportedUsd,
  postTradeNetLossUsd,
  reportedRecord,
  reportedText,
  selectedSellGainUsd,
  selectedSellGrossLossUsd,
} from '@/pages/recommendations-state';
import { frozenRunSleeveLabel } from '@/pages/run-context';
import type { JSONValue, OptimizerRecommendationsResponse } from '@/types/api';
import { formatPercentDetail, formatUsdDetail } from '@/utils/display-values';
import { sumExactUsd } from '@/utils/exact-usd';
import { grossLimitStatus } from '@/utils/transition-display';

const props = defineProps<{
  run: OptimizerRecommendationsResponse;
  compact?: boolean;
  result?: { message: string; noPlan: boolean } | null;
}>();
const review = computed(() => reportedRecord(props.run.optimizer_metrics?.allocation_review));
const requiresSettlementCheck = computed(
  () =>
    compareReportedUsd(review.value?.buy_cost_usd, '0') === 1 &&
    compareReportedUsd(review.value?.sale_proceeds_usd, '0') === 1,
);
const proposed = computed(() => reportedRecord(review.value?.proposed));
const transition = computed(() => props.run.portfolio_effects?.us_transition);
const stock = computed(() => transition.value?.stock_exit);
const retired = computed(
  () => stock.value?.retired_usd ?? reportedText(proposed.value?.retired_usd),
);
const net = computed(() =>
  props.run.constraints_satisfied === true
    ? sumExactUsd([props.run.estimated_realized_st_usd, props.run.estimated_realized_lt_usd])
    : null,
);
const unavailableTaxBenefit = computed(() => {
  switch (props.run.estimated_tax_benefit_status) {
    case 'tax_profile_incomplete':
      return 'Unavailable (saved tax profile is incomplete)';
    case 'optimizer_unavailable':
      return 'Unavailable (the optimizer did not provide a tax estimate)';
    default:
      return 'Unavailable';
  }
});
const context = computed(() => props.run.frozen_display_context);
const budget = computed(() => context.value?.provisional_transition);
const legs = computed(() => canonicalLegs(props.run));
const grossGain = computed(
  () =>
    reportedText(proposed.value?.gross_gain_usd) ?? selectedSellGainUsd(legs.value) ?? undefined,
);
const selectedSells = computed(() =>
  legs.value.filter((leg) => leg.selected && leg.side === 'SELL'),
);
const selectedBuys = computed(() => legs.value.filter((leg) => leg.selected && leg.side === 'BUY'));
const grossGainSign = computed(() => compareReportedUsd(grossGain.value, '0'));
const settlementCaution = computed(
  () => requiresSettlementCheck.value || selectedBuys.value.some((leg) => leg.dependencies.length),
);
const finding = computed(() => {
  if (!props.run.orders_count) return 'No proposed orders';
  const noGains =
    selectedSells.value.length > 0 && grossGainSign.value === 0
      ? ', with no projected gross gains'
      : '';
  if (compareReportedUsd(retired.value, '0') === 1)
    return `${formatUsdDetail(retired.value)} proposed reduction in individual stocks${noGains}.`;
  const proceeds = reportedText(review.value?.sale_proceeds_usd);
  if (compareReportedUsd(proceeds, '0') === 1)
    return `${formatUsdDetail(proceeds)} in proposed sales${noGains}.`;
  const purchases = reportedText(review.value?.buy_cost_usd);
  if (!selectedSells.value.length && compareReportedUsd(purchases, '0') === 1)
    return `${formatUsdDetail(purchases)} in proposed purchases.`;
  if (selectedSells.value.length && selectedBuys.value.length)
    return 'The plan proposes sales and purchases.';
  if (selectedSells.value.length) return 'The plan proposes sales.';
  if (selectedBuys.value.length) return 'The plan proposes purchases.';
  return 'The confirmed basket proposes orders.';
});
const orders = computed(() => {
  const limit = props.run.batch_settings?.order_limit;
  return props.run.mode === 'orders_20' && typeof limit === 'number' && limit > 0
    ? `${props.run.orders_count} of ${limit}`
    : String(props.run.orders_count);
});
const grossLoss = computed(() => selectedSellGrossLossUsd(legs.value));
const postTradeLoss = computed(() => postTradeNetLossUsd(props.run.optimizer_metrics));
const grossCap = computed(() => context.value?.settings?.gain_budget_usd);
const grossCapStatus = computed(() => {
  if (compareReportedUsd(grossGain.value, '0') !== 1) return null;
  const comparison = compareReportedUsd(grossGain.value, grossCap.value);
  if (comparison === 1) return 'Proposed gross gains exceed the frozen per-plan ceiling.';
  if (comparison === 0) return 'Proposed gross gains use the entire frozen per-plan ceiling.';
  return null;
});
const allocation = computed(() => props.run.portfolio_effects?.allocation);
const sleeveKeys = computed(() => [
  ...new Set([
    ...Object.keys(allocation.value?.current?.sleeve_weights_pct ?? {}),
    ...Object.keys(allocation.value?.proposed?.sleeve_weights_pct ?? {}),
    ...Object.keys(allocation.value?.target?.sleeve_weights_pct ?? {}),
  ]),
]);
function ceiling(value: JSONValue | undefined): string {
  return value === null ? 'Uncapped' : formatUsdDetail(reportedText(value));
}
</script>

<template>
  <div :class="compact ? 'min-w-0' : 'contents'">
    <div v-if="!result?.noPlan" class="grid min-w-0 basis-full gap-2 text-sm wrap-anywhere">
      <template v-if="compact">
        <p v-if="reportedText(review?.decision)" class="m-0">{{ review?.decision }}</p>
        <p v-if="stock?.already_exited" class="m-0">
          Individual stocks are already exited; there were no opening stock holdings.
        </p>
        <p v-else-if="compareReportedUsd(retired, '0') === 1" class="m-0">
          Proposed individual stock reduction: <strong>{{ formatUsdDetail(retired) }}</strong>.
        </p>
        <p v-if="run.positions_exited_count > 0" class="m-0">
          Full position exits: <strong>{{ run.positions_exited_count }}</strong>.
        </p>
      </template>
      <template v-else>
        <h2
          class="m-0 text-[1.375rem]/[1.75rem] font-semibold tracking-tight @min-[680px]:text-2xl @min-[1024px]:text-[1.75rem]/[2.125rem]"
        >
          {{ finding }}
        </h2>
        <p
          v-if="stock?.already_exited || run.positions_exited_count > 0 || settlementCaution"
          class="m-0"
        >
          <template v-if="stock?.already_exited">
            Individual stocks are already exited; there were no opening stock holdings.
          </template>
          <template v-if="run.positions_exited_count > 0">
            {{ run.positions_exited_count }}
            {{ run.positions_exited_count === 1 ? 'position' : 'positions' }} would fully close.
          </template>
          <template v-if="settlementCaution">
            Verify settlement before using sale proceeds to fund
            {{ selectedBuys.length || '' }}
            {{ selectedBuys.length === 1 ? 'purchase' : 'purchases' }}.
          </template>
        </p>
      </template>
      <dl
        class="m-0 grid gap-2"
        :class="
          compact
            ? 'grid-cols-1 sm:grid-cols-3'
            : 'my-1 grid-cols-2 border-y py-2 @min-[1024px]:grid-cols-4 [&>div]:row-span-2 [&>div]:grid [&>div]:min-w-0 [&>div]:grid-rows-subgrid [&>div]:gap-1 [&_dt]:text-xs [&_dd]:text-lg/6 [&_dd]:font-semibold @min-[1024px]:[&_dd]:text-xl/7'
        "
      >
        <div v-if="!compact">
          <dt class="text-muted-foreground">Proposed orders</dt>
          <dd class="m-0 tabular-nums">{{ orders }}</dd>
        </div>
        <div>
          <dt class="text-muted-foreground">Estimated net gain / loss</dt>
          <dd class="m-0 font-medium tabular-nums">{{ formatUsdDetail(net, undefined, true) }}</dd>
        </div>
        <div>
          <dt class="text-muted-foreground">Estimated tax benefit (modeled)</dt>
          <dd class="m-0 font-medium tabular-nums">
            {{ formatUsdDetail(run.estimated_tax_benefit_usd, unavailableTaxBenefit) }}
          </dd>
        </div>
        <div>
          <dt class="text-muted-foreground">Cash after</dt>
          <dd class="m-0 font-medium tabular-nums">{{ formatUsdDetail(run.cash_after_usd) }}</dd>
        </div>
      </dl>
      <p v-if="compact && requiresSettlementCheck" class="m-0">
        Verify settlement before using sale proceeds to fund purchases.
      </p>
      <p v-if="!compact && grossGainSign === 1 && run.orders_count > 0" class="m-0">
        Proposed gross gains: {{ formatUsdDetail(grossGain) }}.
      </p>
      <p
        v-if="
          compareReportedUsd(proposed?.band_gap_usd, '0') === 1 ||
          compareReportedUsd(proposed?.cash_needed_usd, '0') === 1
        "
        class="m-0"
      >
        After this plan: {{ formatUsdDetail(reportedText(proposed?.band_gap_usd)) }} total outside
        bands · {{ formatUsdDetail(reportedText(proposed?.cash_needed_usd)) }} cash needed to reach
        lower bands.
      </p>
      <p v-if="grossCapStatus" class="m-0">{{ grossCapStatus }}</p>
      <p v-if="budget && grossLimitStatus(budget)" class="m-0">
        At planning time: {{ grossLimitStatus(budget) }}.
      </p>
      <p v-if="compareReportedUsd(budget?.remaining_cumulative_tax_usd, '0') === -1" class="m-0">
        The frozen transition estimate was over its cumulative modeled tax ceiling at planning time.
      </p>
      <p v-if="compact && budget" class="m-0 text-muted-foreground">
        These are estimates, not trades or counted amounts. Review any provisional budget impact in
        Recommendations.
      </p>
    </div>
    <h2 v-else class="m-0 basis-full text-xl font-semibold">No confirmed proposal</h2>
    <slot name="cautions" />
    <slot name="rationale" />
    <details v-if="!compact && !result?.noPlan" class="analysis-disclosure">
      <summary>Funding, tax and allocation changes</summary>
      <div class="mt-2 grid min-w-0 gap-2">
        <p class="m-0">
          Cash before / after: {{ formatUsdDetail(run.cash_before_usd) }} /
          {{ formatUsdDetail(run.cash_after_usd) }}.
        </p>
        <p class="m-0">
          Realized ST / LT estimates:
          {{
            formatUsdDetail(net === null ? null : run.estimated_realized_st_usd, undefined, true)
          }}
          /
          {{
            formatUsdDetail(net === null ? null : run.estimated_realized_lt_usd, undefined, true)
          }}.
        </p>
        <p class="m-0">
          Proposed gross gains: {{ formatUsdDetail(grossGain) }} · Frozen per-plan gross gain
          ceiling: {{ ceiling(grossCap) }} · Frozen maximum added tax:
          {{ ceiling(context?.settings?.max_incremental_tax_cost_usd) }}.
        </p>
        <p class="m-0">
          Gross harvested losses from selected SELL lots: {{ formatUsdDetail(grossLoss) }}.
        </p>
        <p class="m-0">
          Post-trade net loss: {{ formatUsdDetail(postTradeLoss) }} · Frozen carryforward credit
          cap: {{ formatUsdDetail(reportedText(context?.settings?.target_retained_net_loss_usd)) }}.
        </p>
        <p v-if="review" class="m-0">
          Opening settled buying power:
          {{ formatUsdDetail(reportedText(review.settled_buying_power_usd)) }} · Sale proceeds:
          {{ formatUsdDetail(reportedText(review.sale_proceeds_usd)) }} · Purchases:
          {{ formatUsdDetail(reportedText(review.buy_cost_usd)) }}. Required replacements come
          first, then breached underweights.
        </p>
        <template v-if="budget">
          <h3 class="m-0 font-semibold">Budget frozen at planning time (not current headroom)</h3>
          <TransitionBudgetTable :budget="budget" />
        </template>
        <template v-if="sleeveKeys.length">
          <h3 class="m-0 font-semibold">Sleeve weights · opening / proposed / target</h3>
          <ul class="m-0 list-disc pl-5">
            <li v-for="key in sleeveKeys" :key="key">
              {{ frozenRunSleeveLabel(context, key) }}:
              {{ formatPercentDetail(allocation?.current?.sleeve_weights_pct[key]) }} /
              {{ formatPercentDetail(allocation?.proposed?.sleeve_weights_pct[key]) }} /
              {{ formatPercentDetail(allocation?.target?.sleeve_weights_pct[key]) }}
            </li>
          </ul>
        </template>
        <USAllocationTransition :transition="transition ?? null" review />
      </div>
    </details>
  </div>
</template>
