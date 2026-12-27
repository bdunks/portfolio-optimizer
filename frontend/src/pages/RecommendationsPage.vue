<template>
  <div class="@container">
    <section
      class="workspace-report grid grid-cols-[minmax(0,1fr)] gap-3 @min-[680px]:gap-4"
      data-recommendations-root
      aria-labelledby="recommendations-title"
    >
      <div>
        <header class="flex flex-wrap items-center gap-x-2 gap-y-2 border-b pb-3">
          <h1
            id="recommendations-title"
            class="workspace-report-title me-auto min-w-0 basis-full wrap-anywhere @min-[480px]:basis-auto"
          >
            Recommendations
          </h1>
          <RecentPlans />
          <Button
            v-if="currentRun"
            type="button"
            variant="outline"
            :aria-expanded="newPlanOpen"
            aria-controls="new-plan-controls"
            @click="newPlanOpen = !newPlanOpen"
          >
            New plan
            <ChevronDown aria-hidden="true" data-icon="inline-end" />
          </Button>
          <RecommendationExport
            v-if="currentRun && canReviewPlan"
            :key="planKey"
            :run-id="currentRun.run_id"
            :revision="currentRun.basket_revision"
          />
          <Button v-if="!currentRun" as-child variant="outline">
            <RouterLink to="/activity">Open Activity</RouterLink>
          </Button>
        </header>
        <section
          v-show="!currentRun || newPlanOpen"
          id="new-plan-controls"
          aria-label="New plan controls"
          class="border-b py-4"
        >
          <h2 v-if="!currentRun" class="mb-2 text-base font-semibold">New plan</h2>
          <OptimizerStartControls :ready="workspaceReadiness.canRunOptimizer" />
          <section
            v-if="store.optimizerStartsAvailable === true && !workspaceReadiness.canRunOptimizer"
            class="mt-2"
            aria-label="Recommendation controls"
          >
            <p
              v-if="workspaceReadiness.unclassifiedHoldings"
              class="m-0 text-sm text-muted-foreground"
              role="status"
            >
              Unclassified holdings remain included in account value, but are not assigned to a
              sleeve or treated as equity, ETF, or cash. Review the broker classification, then
              choose Holdings or Sync All in Overview. New runs and re-solves are blocked until
              classification is supported.
            </p>
            <p v-else class="m-0 text-sm text-muted-foreground" role="status">
              A new run requires a usable saved portfolio, a healthy local API, and a valid active
              policy.
            </p>
          </section>
        </section>
      </div>

      <Alert
        v-if="workspaceReadiness.unrefreshedTickers.length"
        variant="warning"
        class="border-warning"
        role="status"
      >
        <AlertDescription>
          E*TRADE did not refresh {{ workspaceReadiness.unrefreshedTickers.join(', ') }}.
          <template v-if="workspaceReadiness.unpricedTickers.length">
            Missing prices block new plans until usable quotes are saved.
          </template>
          <template v-else>Plans can use the last usable quotes.</template>
          To try again, choose Prices from the sync menu on
          <RouterLink to="/" class="font-semibold underline underline-offset-3">Overview</RouterLink
          >.
        </AlertDescription>
      </Alert>

      <div class="grid min-w-0 gap-2 empty:hidden" aria-label="Recommendation request errors">
        <ApiActionError
          :error="store.actionState.loadHealth.error"
          title="Local API health could not be loaded"
          recovery="Check that the local API is running and ready, then reopen Recommendations."
        />
        <ApiActionError
          :error="store.actionState.loadPortfolio.error"
          title="Portfolio or allocation policy could not be loaded"
          recovery="Check portfolio sync status in Overview and the saved allocation policy before starting a plan."
        />
        <ApiActionError
          :error="store.actionState.runOptimizer.error"
          title="Recommendation run failed"
          recovery="Check local inputs and Technical details before trying again. If the request status is uncertain, observe it rather than starting another."
        />
        <ApiActionError
          :error="store.actionState.openSavedRun.error"
          title="Saved plan could not be opened"
          recovery="Refresh Recent plans or check Activity for the saved result before opening it again."
        />
        <ApiActionError
          :error="store.actionState.recalculateSelection.error"
          title="The group change was not confirmed"
          recovery="Check the displayed revision and request details before trying again. If the outcome is uncertain, observe the request first."
        />
      </div>
      <ResourceFreshnessNotice />
      <section v-if="currentRun" aria-labelledby="plan-identity-title">
        <div class="flex flex-wrap items-baseline gap-x-3 gap-y-1 text-sm wrap-anywhere">
          <h2 id="plan-identity-title" tabindex="-1" class="m-0 font-semibold">
            {{ planTitle }}
          </h2>
          <template v-if="canReviewPlan">
            <p class="m-0 text-muted-foreground">
              <span aria-hidden="true">Proposed</span
              ><span class="sr-only">Proposed trade date:</span>
              {{ formatCalendarDate(currentRun.proposed_trade_date) }}
            </p>
            <BasketScope :run="currentRun" hide-counts hide-label />
            <p class="m-0 text-muted-foreground">Revision {{ currentRun.basket_revision }}</p>
          </template>
        </div>
        <p
          class="mb-0 mt-1 text-sm text-muted-foreground"
          :class="{ 'sr-only': planStatus === 'Current API-confirmed plan' }"
          role="status"
        >
          {{ planStatus }}
        </p>
      </section>

      <OptimizerOperationNotice :result-presented="showConfirmedMetrics" />

      <section
        v-if="currentRun"
        class="flex min-w-0 flex-wrap items-start gap-y-1 text-sm @min-[680px]:gap-x-5"
        aria-label="Run summary"
        @toggle.capture="keepAnalysisSummaryInView"
      >
        <RecommendationOutcome v-if="showConfirmedMetrics" :run="currentRun" :result="result">
          <template #cautions>
            <p
              v-if="result?.noPlan || (result && !currentRun.orders_count)"
              class="m-0 basis-full"
              role="status"
            >
              {{ result.message }}
            </p>
            <Alert
              v-if="planWarnings.length || (result && !result.noPlan && currentRun.orders_count)"
              role="region"
              aria-label="Plan cautions"
              class="my-1 min-w-0 basis-full rounded-none border-0 border-s-3 border-warning bg-transparent py-0 ps-3 pe-0"
            >
              <AlertDescription class="grid gap-1 wrap-anywhere text-warning">
                <div v-if="result && !result.noPlan && currentRun.orders_count" role="status">
                  {{ result.message }}
                </div>
                <ul v-if="planWarnings.length" class="m-0 grid list-none gap-1 p-0">
                  <li v-for="warning in planWarnings" :key="warning">{{ warning }}</li>
                </ul>
              </AlertDescription>
            </Alert>
          </template>
          <template #rationale>
            <details v-if="!result?.noPlan" class="analysis-disclosure">
              <summary>Why this plan?</summary>
              <AllocationReview class="mt-2" :run="currentRun" condensed />
            </details>
          </template>
        </RecommendationOutcome>
        <details v-if="showConfirmedMetrics" class="analysis-disclosure">
          <summary>Assumptions and data times</summary>
          <PortfolioDataTimes
            class="mt-2 text-sm"
            source="frozen"
            :snapshot-at="currentRun.as_of"
            :prices-updated-at="currentRun.prices_updated_at"
          />
          <dl
            class="m-0 grid grid-cols-2 wrap-anywhere sm:grid-cols-[auto_minmax(0,1fr)] gap-x-3 gap-y-1"
          >
            <template
              v-for="[key, value] in assumptionEntries(currentRun.batch_settings)"
              :key="key"
            >
              <dt class="text-muted-foreground">{{ assumptionLabels[key] }}</dt>
              <dd class="m-0 break-words">{{ displayJsonValue(key, value) }}</dd>
            </template>
          </dl>
          <p v-if="!runDisplayContext?.available" class="mb-0 mt-2 text-sm">
            Frozen policy settings unavailable. Active policy is not used to reconstruct this
            historical run.
          </p>
          <div v-else class="mt-2 grid gap-2 text-sm">
            <p v-if="runDisplayContext.settings === null" class="m-0">
              Frozen policy settings: Unavailable
            </p>
            <dl
              v-else
              class="m-0 grid grid-cols-2 wrap-anywhere sm:grid-cols-[auto_minmax(0,1fr)] gap-x-3 gap-y-1"
            >
              <template
                v-for="[key, value] in assumptionEntries(runDisplayContext.settings)"
                :key="`setting-${key}`"
              >
                <dt class="text-muted-foreground">{{ assumptionLabels[key] }}</dt>
                <dd class="m-0 break-words">{{ displayJsonValue(key, value) }}</dd>
              </template>
            </dl>
            <p class="m-0" v-if="runDisplayContext.allowed_securities === null">
              Allowed securities: Unavailable
            </p>
            <ul v-else class="m-0 list-disc pl-5">
              <li
                v-for="security in runDisplayContext.allowed_securities"
                :key="`${security.ticker}-${security.sleeve_key}-${security.priority}`"
              >
                {{ security.ticker }} · {{ sleeveLabel(security.sleeve_key) }} · priority
                {{ security.priority }}
              </li>
            </ul>
            <p class="m-0" v-if="runDisplayContext.sleeves === null">
              Frozen sleeves and targets: Unavailable
            </p>
            <ul v-else class="m-0 list-disc pl-5">
              <li v-for="sleeve in runDisplayContext.sleeves" :key="sleeve.sleeve_key">
                {{ sleeve.display_name }} · target
                {{ formatPercentDetail(sleeve.target_pct) }}
              </li>
            </ul>
          </div>
        </details>
        <details class="analysis-disclosure">
          <summary>Technical details</summary>
          <dl class="my-2 grid grid-cols-[auto_1fr] gap-x-3 gap-y-1">
            <dt>Run ID</dt>
            <dd class="m-0">{{ currentRun.run_id || 'Unavailable' }}</dd>
            <dt>Policy revision ID</dt>
            <dd class="m-0">{{ currentRun.policy_revision_id || 'Unavailable' }}</dd>
            <dt>Source generation</dt>
            <dd class="m-0">{{ currentRun.source_generation ?? 'Unavailable' }}</dd>
            <dt>Basket revision</dt>
            <dd class="m-0">{{ currentRun.basket_revision ?? 'Unavailable' }}</dd>
            <dt>Run status code</dt>
            <dd class="m-0">{{ currentRun.status || 'Unavailable' }}</dd>
            <dt v-if="currentRun.optimizer_metrics?.optimizer_status">Optimizer status code</dt>
            <dd v-if="currentRun.optimizer_metrics?.optimizer_status" class="m-0">
              {{ currentRun.optimizer_metrics.optimizer_status }}
            </dd>
            <dt v-if="currentRun.estimated_tax_benefit_status">Original tax-benefit status</dt>
            <dd v-if="currentRun.estimated_tax_benefit_status" class="m-0">
              {{ currentRun.estimated_tax_benefit_status }}
            </dd>
            <dt v-if="runDisplayContext?.unavailable_reason">Frozen context diagnostic</dt>
            <dd v-if="runDisplayContext?.unavailable_reason" class="m-0">
              {{ runDisplayContext.unavailable_reason }}
            </dd>
          </dl>
          <p v-if="extractNoTradeReason(currentRun.no_trade_reason)" class="m-0">
            Original no-trade explanation: {{ extractNoTradeReason(currentRun.no_trade_reason) }}
          </p>
          <template v-if="currentRun.warnings?.length">
            <p class="m-0 font-medium">Original warnings</p>
            <ul class="my-1 list-disc pl-5">
              <li v-for="warning in new Set(currentRun.warnings)" :key="warning">{{ warning }}</li>
            </ul>
          </template>
          <template
            v-if="
              currentRun.optimizer_metrics?.search_evidence ||
              currentRun.optimizer_metrics?.comparisons
            "
          >
            <p class="m-0 font-medium">Original search and comparison diagnostics</p>
            <pre class="m-0 whitespace-pre-wrap break-words">{{
              JSON.stringify(
                currentRun.optimizer_metrics.search_evidence ??
                  currentRun.optimizer_metrics.comparisons,
                null,
                2,
              )
            }}</pre>
          </template>
        </details>
      </section>

      <WorkspaceEmptyState
        v-if="!currentRun"
        :title="planBusy ? 'Loading recommendations' : 'No recommendation run loaded'"
      >
        <template v-if="planBusy">The local API is preparing or reopening a run.</template>
      </WorkspaceEmptyState>

      <template v-else>
        <Collapsible v-if="transitionIdentity" :key="planKey" class="min-w-0">
          <CollapsibleTrigger as-child>
            <Button type="button" variant="outline" size="sm">Review budget impact</Button>
          </CollapsibleTrigger>
          <CollapsibleContent class="mt-3">
            <TransitionEstimateReview :identity="transitionIdentity" />
          </CollapsibleContent>
        </Collapsible>
        <p v-if="adjustmentDiscarded" role="status" class="m-0 text-sm text-muted-foreground">
          The draft was discarded because the confirmed plan or editing availability changed.
        </p>
        <RecommendationOrders
          v-if="showOrders || canAdjustPlan"
          :key="planKey"
          :run="currentRun"
          :show-orders="showOrders"
          :enable-reminders="Boolean(transitionIdentity)"
          :enable-order-review="!orderReviewUnavailable && route.path === '/recommendations'"
        >
          <template v-if="canAdjustPlan" #actions>
            <Button
              id="adjust-plan"
              type="button"
              variant="outline"
              size="sm"
              :aria-expanded="Boolean(adjustmentDraft)"
              :aria-controls="adjustmentDraft ? 'plan-adjustment' : undefined"
              @click="openAdjustment"
            >
              Adjust plan
            </Button>
          </template>
          <template #before-list>
            <p
              v-if="showOrders && orderReviewUnavailable"
              role="status"
              class="my-2 text-sm text-muted-foreground"
            >
              {{ orderReviewUnavailable }}
            </p>
            <section
              v-if="adjustmentDraft"
              id="plan-adjustment"
              class="grid min-w-0 gap-4 border-y border-border bg-muted/35 px-3 py-4 @min-[42rem]:px-4"
              aria-labelledby="plan-adjustment-title"
            >
              <header class="grid gap-1">
                <h2 id="plan-adjustment-title" tabindex="-1" class="m-0 text-base font-semibold">
                  Adjust plan
                </h2>
                <p class="m-0 text-sm font-medium tabular-nums">
                  Draft · Confirmed revision {{ currentRun.basket_revision }} still shown
                </p>
                <p class="m-0 text-sm text-muted-foreground">
                  Choose sale groups. Clear all to request no sales. Recalculation sizes purchases,
                  including any funded with available cash.
                  <template v-if="store.currentRunView === 'saved'">
                    Applying uses this plan’s frozen inputs and saves a new plan without changing
                    this one.
                  </template>
                </p>
              </header>
              <FieldSet>
                <FieldLegend>Sale groups by priority</FieldLegend>
                <FieldGroup class="gap-0 divide-y border-y border-border">
                  <Field
                    v-for="group in adjustableGroups"
                    :key="group.group_id"
                    orientation="horizontal"
                    class="items-start gap-3 py-3"
                  >
                    <Checkbox
                      :id="`adjust-group-${group.group_id}`"
                      :model-value="adjustmentDraft.has(group.group_id)"
                      @update:model-value="chooseGroup(group.group_id, $event)"
                    />
                    <FieldContent class="min-w-0 wrap-anywhere">
                      <FieldLabel :for="`adjust-group-${group.group_id}`"
                        >Include group {{ group.rank }} ·
                        {{
                          group.sleeve_key ? sleeveLabel(group.sleeve_key) : 'Sleeve unavailable'
                        }}</FieldLabel
                      >
                      <FieldDescription>{{ group.rationale }}</FieldDescription>
                      <FieldDescription>
                        <span
                          v-if="adjustmentDraft.has(group.group_id) !== group.selected"
                          class="font-medium text-primary"
                        >
                          {{ group.selected ? 'Removal staged' : 'Inclusion staged' }} ·
                        </span>
                        {{
                          group.selected ? 'In the confirmed plan.' : 'Not in the confirmed plan.'
                        }}
                        <template v-if="!group.selected">
                          Include to request its saved sales again.</template
                        >
                      </FieldDescription>
                      <template v-if="group.impact && group.selected">
                        <p class="m-0 text-xs text-muted-foreground">Confirmed effects</p>
                        <dl class="m-0 flex flex-wrap gap-x-5 gap-y-2 text-sm tabular-nums">
                          <div>
                            <dt class="text-xs text-muted-foreground">Sale proceeds</dt>
                            <dd class="m-0">
                              {{ formatUsdDetail(group.impact.sell_proceeds_usd) }}
                            </dd>
                          </div>
                          <div>
                            <dt class="text-xs text-muted-foreground">Realized gain / loss</dt>
                            <dd class="m-0">
                              {{
                                formatUsdDetail(
                                  sumExactUsd([
                                    group.impact.realized_st_usd,
                                    group.impact.realized_lt_usd,
                                  ]),
                                  undefined,
                                  true,
                                )
                              }}
                            </dd>
                          </div>
                          <div v-if="group.impact.replacement_buy_cost_usd !== null">
                            <dt class="text-xs text-muted-foreground">Attributed BUY cost</dt>
                            <dd class="m-0">
                              {{ formatUsdDetail(group.impact.replacement_buy_cost_usd) }}
                            </dd>
                          </div>
                        </dl>
                      </template>
                      <FieldDescription v-else-if="group.selected">
                        Confirmed group effects unavailable.
                      </FieldDescription>
                      <FieldDescription>Group reference: {{ group.group_id }}</FieldDescription>
                    </FieldContent>
                  </Field>
                </FieldGroup>
              </FieldSet>
              <footer class="flex flex-wrap items-center justify-between gap-3">
                <p role="status" class="m-0 text-sm text-muted-foreground">
                  {{
                    unappliedChanges === 0
                      ? 'No unapplied changes.'
                      : `${unappliedChanges} unapplied ${unappliedChanges === 1 ? 'change' : 'changes'}.`
                  }}
                  Orders, totals and exports stay confirmed until recalculation succeeds.
                </p>
                <div class="flex flex-wrap items-center gap-2">
                  <Button type="button" variant="outline" @click="cancelAdjustment">
                    Cancel draft
                  </Button>
                  <Button type="button" :disabled="!unappliedChanges" @click="applyAdjustment">
                    Apply &amp; recalculate
                  </Button>
                </div>
              </footer>
            </section>
          </template>
        </RecommendationOrders>

        <section
          v-if="showConfirmedMetrics && currentRun.groups.length"
          class="mt-3 min-w-0"
          aria-labelledby="groups-title"
        >
          <header class="flex flex-wrap items-center justify-between gap-2">
            <h2 id="groups-title" class="m-0 text-base font-semibold">Ranked trade groups</h2>
            <fieldset
              v-if="sleeveOptions.length > 2"
              class="flex flex-wrap items-center gap-2"
              aria-label="Filter groups by sleeve"
            >
              <legend class="sr-only">Filter groups by sleeve</legend>
              <Button
                v-for="option in sleeveOptions"
                :key="option.key ?? 'all'"
                type="button"
                size="sm"
                class="rounded-full"
                :variant="activeSleeve === option.key ? 'default' : 'outline'"
                :aria-pressed="activeSleeve === option.key"
                @click="activeSleeve = option.key"
                >{{ option.label }}</Button
              >
            </fieldset>
          </header>
          <div class="mt-2 min-w-0 divide-y border-y border-border">
            <TradeGroup
              v-for="group in filteredGroups"
              :key="group.group_id"
              :group="group"
              :sleeve-label="group.sleeve_key ? sleeveLabel(group.sleeve_key) : 'Unavailable'"
            />
          </div>
        </section>

        <Alert
          v-if="visibleUnlinkedLegs.length"
          class="mt-3"
          role="region"
          aria-label="Unlinked API legs"
        >
          <AlertDescription>
            <strong>Unlinked API legs — diagnostic only, not executable.</strong>
            <ul class="my-1 list-disc pl-5">
              <li v-for="leg in visibleUnlinkedLegs" :key="leg.leg_id">
                Sequence {{ leg.sequence }} · {{ leg.side }}
                {{ leg.ticker ?? 'ticker unavailable' }} · referenced groups unavailable or
                inconsistent
              </li>
            </ul>
          </AlertDescription>
        </Alert>
      </template>
    </section>
  </div>
</template>

<script setup lang="ts">
import { computed, nextTick, onMounted, ref, watch } from 'vue';
import { ChevronDown } from '@lucide/vue';
import { RouterLink, useRoute } from 'vue-router';
import AllocationReview from '@/components/AllocationReview.vue';
import RecommendationOutcome from '@/components/RecommendationOutcome.vue';
import ApiActionError from '@/components/ApiActionError.vue';
import ResourceFreshnessNotice from '@/components/ResourceFreshnessNotice.vue';
import RecommendationExport from '@/components/RecommendationExport.vue';
import TransitionEstimateReview from '@/components/TransitionEstimateReview.vue';
import { Collapsible, CollapsibleContent, CollapsibleTrigger } from '@/components/ui/collapsible';
import RecommendationOrders from '@/components/RecommendationOrders.vue';
import TradeGroup from '@/components/TradeGroup.vue';
import WorkspaceEmptyState from '@/components/WorkspaceEmptyState.vue';
import { Alert, AlertDescription } from '@/components/ui/alert';
import { Button } from '@/components/ui/button';
import OptimizerOperationNotice from '@/components/OptimizerOperationNotice.vue';
import OptimizerStartControls from '@/components/OptimizerStartControls.vue';
import BasketScope from '@/components/BasketScope.vue';
import PortfolioDataTimes from '@/components/PortfolioDataTimes.vue';
import { Checkbox } from '@/components/ui/checkbox';
import {
  Field,
  FieldContent,
  FieldDescription,
  FieldGroup,
  FieldLabel,
  FieldLegend,
  FieldSet,
} from '@/components/ui/field';
import { useLocalBuyReview } from '@/composables/useLocalBuyReview';
import { usePlanAdjustment } from '@/composables/usePlanAdjustment';
import { formatCalendarDate } from '@/utils/date-display';
import { optimizerModeLabel } from '@/utils/optimizer-mode';

import { useWorkspaceStore } from '@/stores/workspace-store';
import type { JSONValue, TransitionEstimatePreviewInput } from '@/types/api';
import {
  formatPercentDetail,
  formatPercentagePoints,
  formatUsdDetail,
} from '@/utils/display-values';
import { fractionToPercentString, sumExactUsd } from '@/utils/exact-usd';
import {
  recommendationWarnings,
  extractNoTradeReason,
  unlinkedLegs,
} from './recommendations-state';
import { frozenRunSleeveLabel } from './run-context';
import RecentPlans from './RecentPlans.vue';
import { useRecommendationPlan } from './useRecommendationPlan';

const store = useWorkspaceStore();
const route = useRoute();

const activeSleeve = ref<string | null>(null);
const newPlanOpen = ref(false);
const {
  currentRun,
  runPresentation,
  workspaceReadiness,
  planBusy,
  canReviewPlan,
  showConfirmedMetrics,
  canChangeSelection,
  planTitle,
  planStatus,
  result,
} = useRecommendationPlan(store);
const runDisplayContext = computed(() => runPresentation.value.displayContext);
const showOrders = computed(
  () =>
    showConfirmedMetrics.value &&
    !result.value?.noPlan &&
    (currentRun.value?.orders_count ?? 0) > 0,
);
watch(
  () => Boolean(currentRun.value),
  (hasRun) => {
    if (!hasRun) newPlanOpen.value = false;
  },
);
const assumptionLabels: Record<string, string> = {
  mode: 'Planning mode',
  order_limit: 'Order limit',
  gain_budget_usd: 'Gross gains allowed',
  max_incremental_tax_cost_usd: 'Maximum added tax',
  short_term_tax_rate: 'Short-term tax rate',
  long_term_tax_rate: 'Long-term tax rate',
  st_loss_carryforward_usd: 'Short-term loss carryforward',
  lt_loss_carryforward_usd: 'Long-term loss carryforward',
  ytd_realized_st_usd: 'Year-to-date short-term realized gain / loss',
  ytd_realized_lt_usd: 'Year-to-date long-term realized gain / loss',
  target_retained_net_loss_usd: 'Retained-loss credit cap',
  ordinary_deduction_usd: 'Ordinary loss deduction limit',
  retained_loss_discount: 'Retained-loss credit discount',
  min_tlh_loss_pct: 'Minimum loss per lot (percent)',
  min_tlh_loss_usd: 'Minimum loss per lot (dollars)',
  stock_exit: 'Stock-sale permission',
  benchmark: 'Direct-stock benchmark',
  ticker_warning_pp: 'Ticker gap warning threshold',
  sector_warning_pp: 'Sector gap warning threshold',
  extra_retirement_usd: 'Minimum additional stock reduction to realize gains',
};
function assumptionEntries(settings: Record<string, JSONValue> | null | undefined) {
  return Object.entries(settings ?? {}).filter(([key]) => Object.hasOwn(assumptionLabels, key));
}
function displayJsonValue(key: string, value: JSONValue): string {
  if (value === null) {
    return key === 'gain_budget_usd' ||
      key === 'max_incremental_tax_cost_usd' ||
      (key === 'order_limit' && currentRun.value?.mode === 'full_portfolio')
      ? 'Uncapped'
      : 'Unavailable';
  }
  if (key === 'mode' && (value === 'orders_20' || value === 'full_portfolio')) {
    return optimizerModeLabel[value];
  }
  if (key === 'stock_exit') {
    return value === 'full'
      ? 'Full exit enabled'
      : value === 'hold'
        ? 'Hold individual stocks'
        : 'Unavailable';
  }
  if (typeof value === 'string') {
    if (key.endsWith('_usd')) return formatUsdDetail(value);
    if (key.endsWith('_pp')) return formatPercentagePoints(value);
    if (key.endsWith('_pct')) return formatPercentDetail(value);
    if (
      key === 'short_term_tax_rate' ||
      key === 'long_term_tax_rate' ||
      key === 'retained_loss_discount'
    ) {
      return formatPercentDetail(fractionToPercentString(value));
    }
  }
  return typeof value === 'string' || typeof value === 'number' ? String(value) : 'Unavailable';
}
function sleeveLabel(key: string): string {
  return frozenRunSleeveLabel(runDisplayContext.value, key);
}
const visibleUnlinkedLegs = computed(() =>
  currentRun.value ? unlinkedLegs(currentRun.value) : [],
);
const canAdjustSelection = computed(
  () =>
    canChangeSelection.value ||
    (store.currentRunView === 'saved' &&
      store.optimizerControlsAvailable &&
      canReviewPlan.value &&
      currentRun.value?.constraints_satisfied === true),
);
const {
  groups: adjustableGroups,
  available: canAdjustPlan,
  draft: adjustmentDraft,
  discarded: adjustmentDiscarded,
  changes: unappliedChanges,
  begin: beginAdjustment,
  choose: chooseGroup,
  cancel: discardAdjustment,
  apply: submitAdjustment,
} = usePlanAdjustment(currentRun, canAdjustSelection, store.recalculateSelection);
const planKey = computed(() =>
  JSON.stringify([currentRun.value?.run_id, currentRun.value?.basket_revision]),
);
const transitionIdentity = computed<TransitionEstimatePreviewInput | null>(() => {
  const run = currentRun.value;
  const context = run?.frozen_display_context;
  const transitionId = context?.provisional_transition?.budget.transition_id;
  if (
    !canReviewPlan.value ||
    !run ||
    !transitionId ||
    typeof context?.transition_revision !== 'number'
  )
    return null;
  return {
    run_id: run.run_id,
    basket_revision: run.basket_revision,
    transition_id: transitionId,
    expected_transition_revision: context.transition_revision,
  };
});
const { checkConnection, localReviewBlock } = useLocalBuyReview(store);
const hasFrozenOrderBudget = computed(() =>
  Boolean(currentRun.value?.frozen_display_context?.provisional_transition?.budget),
);
watch(
  [currentRun, showOrders, hasFrozenOrderBudget, () => store.health?.broker_mode],
  ([, visible, hasBudget]) => {
    if (visible && hasBudget) void checkConnection();
  },
  { immediate: true },
);
const orderReviewUnavailable = computed(() =>
  hasFrozenOrderBudget.value
    ? localReviewBlock.value
    : 'Order review requires a plan with a frozen transition budget.',
);
const planWarnings = computed(() => {
  const run = currentRun.value;
  if (!run) return [];
  const warnings = recommendationWarnings(run);
  const sync = store.portfolio?.sync;
  if (sync?.omitted_tickers?.length && run.source_generation === sync.generation) {
    warnings.unshift(
      `Plan excludes holdings without tax lots: ${sync.omitted_tickers.join(', ')}.`,
    );
  }
  return warnings;
});
const returnedSleeves = computed(() =>
  [
    ...new Set(
      currentRun.value?.groups.flatMap((group) =>
        group.sleeve_key === null ? [] : [group.sleeve_key],
      ) ?? [],
    ),
  ].sort(),
);
const sleeveOptions = computed(() => [
  { key: null as string | null, label: 'All sleeves' },
  ...returnedSleeves.value.map((key) => ({ key, label: sleeveLabel(key) })),
]);
watch(
  returnedSleeves,
  (keys) => {
    if (activeSleeve.value !== null && !keys.includes(activeSleeve.value))
      activeSleeve.value = null;
  },
  { immediate: true },
);
const filteredGroups = computed(() => {
  const run = currentRun.value;
  if (!run) return [];
  return run.groups
    .filter((group) => activeSleeve.value === null || group.sleeve_key === activeSleeve.value)
    .sort((left, right) => left.rank - right.rank);
});
function keepAnalysisSummaryInView(event: Event): void {
  const summary = document.activeElement;
  if (!summary?.matches('.analysis-disclosure > summary') || summary.parentElement !== event.target)
    return;

  // The toggle can wrap the summary onto a different line. Leave room for its focus ring.
  const { top, bottom } = summary.getBoundingClientRect();
  const ring = 4; // 2px outline plus 2px offset
  const height = document.documentElement.clientHeight;
  const delta = top < ring ? Math.floor(top - ring) : Math.ceil(bottom + ring - height);
  if (top < ring || delta > 0) window.scrollBy({ top: delta, behavior: 'instant' });
}
async function openAdjustment(): Promise<void> {
  beginAdjustment();
  await nextTick();
  document.getElementById('plan-adjustment-title')?.focus();
}
async function cancelAdjustment(): Promise<void> {
  discardAdjustment();
  await nextTick();
  document.getElementById('adjust-plan')?.focus();
}
async function applyAdjustment(): Promise<void> {
  if (!canAdjustPlan.value || !adjustmentDraft.value || !unappliedChanges.value) return;
  const pending = submitAdjustment().catch(() => {
    // The request notice or structured error reports the outcome; the confirmed plan is untouched here.
  });
  await nextTick();
  document.getElementById('plan-identity-title')?.focus();
  await pending;
}
const followAdjustmentLink = ref(false);
watch(
  [followAdjustmentLink, canAdjustPlan],
  ([linked, available]) => {
    if (!linked || !available || route?.hash !== '#adjust-plan') return;
    followAdjustmentLink.value = false;
    void openAdjustment();
  },
  { flush: 'post' },
);
onMounted(async () => {
  const workspace = store.ensureInitialWorkspace();
  const observation = store.observeOptimizer();
  await Promise.allSettled([workspace, observation]);
  followAdjustmentLink.value = route?.path === '/recommendations' && route.hash === '#adjust-plan';
});
</script>

<style scoped>
:deep(.analysis-disclosure) {
  width: 100%;
  min-width: 0;
  overflow-wrap: anywhere;
}

:deep(.analysis-disclosure > summary) {
  padding-block: 0.375rem;
  color: var(--primary);
  cursor: pointer;
  font-weight: 500;
}

:deep(.analysis-disclosure > summary:hover) {
  text-decoration: underline;
}

@container (width >= 680px) {
  :deep(.analysis-disclosure:not([open])) {
    width: auto;
  }
}
</style>
