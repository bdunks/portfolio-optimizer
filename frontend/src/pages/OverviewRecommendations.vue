<script setup lang="ts">
import { computed } from 'vue';
import { ArrowRight } from '@lucide/vue';
import { RouterLink } from 'vue-router';
import { Button } from '@/components/ui/button';
import type { OptimizerRecommendationsResponse } from '@/types/api';
import { formatCalendarDate } from '@/utils/date-display';
import { formatSignedUsd, formatUsd } from '@/utils/display-values';
import { exactUsdRatio, sumExactUsd } from '@/utils/exact-usd';
import { optimizerModeLabel } from '@/utils/optimizer-mode';
import { grossLimitStatus } from '@/utils/transition-display';
import {
  canonicalLegs,
  compareReportedUsd,
  recommendationWarnings,
  reportedRecord,
  reportedText,
  selectedSellGainUsd,
  settlementCheckNeeded,
} from './recommendations-state';

const props = defineProps<{
  run: OptimizerRecommendationsResponse;
  title: string;
  status: string;
  showIdentity: boolean;
  showMetrics: boolean;
  canReview: boolean;
  canAdjust: boolean;
  resultMessage: string | undefined;
  counted: boolean;
}>();
const review = computed(() => reportedRecord(props.run.optimizer_metrics?.allocation_review));
const stock = computed(() => props.run.portfolio_effects?.us_transition?.stock_exit);
const grossGain = computed(
  () =>
    reportedText(reportedRecord(review.value?.proposed)?.gross_gain_usd) ??
    selectedSellGainUsd(canonicalLegs(props.run)),
);
const finding = computed(() => {
  if (!props.run.orders_count) return 'No proposed orders.';
  const retired = stock.value?.retired_usd;
  const change = compareReportedUsd(retired, '0');
  if (change !== 1) {
    if (stock.value?.already_exited) return 'No opening individual stock holdings.';
    return change === 0 ? 'No proposed stock reduction.' : 'Proposed stock reduction unavailable.';
  }
  const noGains =
    compareReportedUsd(grossGain.value, '0') === 0 ? ' No gross gains projected.' : '';
  return `${formatUsd(retired)} in proposed stock sales.${noGains}`;
});
const taxChange = computed(() => {
  const run = props.run;
  const benefit =
    run.estimated_tax_benefit_status === 'available' && run.estimated_tax_benefit_usd != null
      ? exactUsdRatio(run.estimated_tax_benefit_usd)
      : null;
  // The API reports benefit; the report shows added tax (positive) or savings (negative).
  return benefit ? `${-benefit.numerator}/${benefit.denominator}` : null;
});
const scope = computed(() => {
  const { mode, batch_settings, orders_count } = props.run;
  const orders = `${orders_count} ${orders_count === 1 ? 'order' : 'orders'}`;
  if (mode === 'full_portfolio') return `${optimizerModeLabel[mode]} · ${orders}`;
  const limit = batch_settings.order_limit;
  return typeof limit === 'number' && limit > 0
    ? `${orders_count} of ${limit} ${limit === 1 ? 'order' : 'orders'}`
    : `${optimizerModeLabel[mode]} scope · ${orders}`;
});
const cautions = computed(() => {
  const run = props.run;
  const warnings = recommendationWarnings(run, { includeFutureSteps: false }).map((warning) =>
    warning === 'Tax rates are incomplete; modeled tax benefit is unavailable.'
      ? 'Tax rates are incomplete; modeled tax change is unavailable.'
      : warning,
  );
  if (props.resultMessage && run.orders_count) warnings.unshift(props.resultMessage);
  if (props.showMetrics) {
    if (settlementCheckNeeded(run))
      warnings.unshift('Check settlement before buying with sale proceeds.');
    const gain = compareReportedUsd(grossGain.value, '0');
    const cap = compareReportedUsd(
      grossGain.value,
      run.frozen_display_context?.settings?.gain_budget_usd,
    );
    if (gain === 1 && cap === 0)
      warnings.push('Proposed gross gains use the entire frozen per-plan ceiling.');
    if (gain === 1 && cap === 1)
      warnings.push('Proposed gross gains exceed the frozen per-plan ceiling.');
    const budget = run.frozen_display_context?.provisional_transition;
    if (budget) {
      const grossLimit = grossLimitStatus(budget);
      if (grossLimit) warnings.push(`At planning time: ${grossLimit.toLowerCase()}.`);
      if (compareReportedUsd(budget.remaining_cumulative_tax_usd, '0') === -1)
        warnings.push(
          'The frozen transition estimate was over its cumulative modeled tax ceiling at planning time.',
        );
    }
  }
  return warnings;
});
</script>

<template>
  <section id="overview-plan-summary" class="plan-summary" aria-labelledby="overview-plan-title">
    <header class="flex flex-wrap items-center justify-between gap-x-3 gap-y-1">
      <div class="flex flex-wrap items-baseline gap-x-3 gap-y-1">
        <h2 id="overview-plan-title" tabindex="-1" class="scroll-mt-6 text-base font-semibold">
          {{ title }}
        </h2>
        <p v-if="showIdentity" class="quiet">
          Proposed <time>{{ formatCalendarDate(run.proposed_trade_date) }}</time> · Revision
          {{ run.basket_revision }}
        </p>
      </div>
      <div v-if="canReview" class="flex flex-wrap items-center gap-2">
        <Button v-if="canAdjust" as-child variant="ghost" class="adjust-link">
          <RouterLink to="/recommendations#adjust-plan">Adjust plan</RouterLink>
        </Button>
        <Button as-child variant="outline" class="review-link">
          <RouterLink to="/recommendations#plan-identity-title">
            Review plan <ArrowRight aria-hidden="true" data-icon="inline-end" />
          </RouterLink>
        </Button>
      </div>
    </header>
    <p v-if="status" class="caution" role="status">{{ status }}</p>
    <p v-if="counted" class="caution">
      This estimate was counted toward provisional limits, not recorded as trades. Holdings did not
      change by counting it.
    </p>
    <template v-if="showMetrics">
      <p class="proposed">{{ finding }}</p>
      <p v-if="resultMessage && !run.orders_count" role="status">{{ resultMessage }}</p>
      <div class="figures">
        <p>
          {{ scope }} · {{ run.lots_sold_count }}
          {{ run.lots_sold_count === 1 ? 'sell lot' : 'sell lots' }}
        </p>
        <p>
          Est. net gain / loss
          <strong>{{
            formatSignedUsd(
              sumExactUsd([run.estimated_realized_st_usd, run.estimated_realized_lt_usd]),
            )
          }}</strong>
        </p>
        <p>
          Modeled tax change <strong>{{ formatSignedUsd(taxChange) }}</strong>
        </p>
        <p>
          Cash after <strong>{{ formatUsd(run.cash_after_usd) }}</strong>
        </p>
      </div>
      <p v-if="cautions.length" class="caution">{{ cautions.join(' ') }}</p>
    </template>
    <p v-else-if="showIdentity" class="quiet mt-1">
      {{ optimizerModeLabel[run.mode] }} · Frozen scope
    </p>
  </section>
</template>

<style scoped>
.plan-summary {
  padding-top: 22px;
}
.quiet {
  color: var(--muted-foreground);
  font-size: 0.8125rem;
}
.proposed {
  margin-top: 10px;
  font-size: 1.0625rem;
  line-height: 1.4;
  font-weight: 600;
}
.figures {
  display: flex;
  flex-wrap: wrap;
  gap: 4px 20px;
  margin-top: 6px;
}
.caution {
  margin-top: 12px;
  max-width: 86ch;
  padding: 2px 0 2px 12px;
  border-inline-start: 3px solid var(--warning);
  color: var(--warning);
}
.adjust-link {
  padding-inline: 0;
  color: var(--primary);
}
.adjust-link:hover {
  background: transparent;
  color: var(--primary);
  text-decoration: underline;
  text-underline-offset: 3px;
}
.review-link {
  min-height: 36px;
  border-radius: 6px;
  padding-inline: 12px;
}
@container (width < 680px) {
  .figures {
    column-gap: 16px;
  }
  .plan-summary :deep(a[data-slot='button']) {
    min-height: 44px;
  }
}
</style>
