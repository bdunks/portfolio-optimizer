<template>
  <Dialog v-model:open="open">
    <DialogTrigger as-child :disabled="!canReview">
      <slot />
    </DialogTrigger>
    <DialogContent
      class="min-w-0"
      aria-describedby="review-trades-description"
      @open-auto-focus="focusReviewTitle"
    >
      <DialogHeader>
        <DialogTitle as-child
          ><h2 ref="reviewTitle" tabindex="-1">Review selected trade orders</h2></DialogTitle
        >
        <DialogDescription id="review-trades-description">
          Selected API-confirmed trade details and totals.
        </DialogDescription>
      </DialogHeader>

      <Alert
        :variant="
          presentationState === 'current'
            ? 'positive'
            : presentationState === 'stale'
              ? 'warning'
              : presentationState === 'unverified'
                ? 'negative'
                : 'info'
        "
        role="status"
        aria-live="polite"
      >
        <AlertDescription>
          {{ stateMessage }} No orders will be placed. Broker preview and authorization are
          disabled.
        </AlertDescription>
      </Alert>
      <ApiActionError
        :error="store.actionState.exportRun.error"
        title="Recommendation export failed"
      />

      <template v-if="canShowRunDetails && run">
        <BasketScope :run="run" />
        <section class="grid gap-2" aria-labelledby="selected-order-summary-title">
          <h3 id="selected-order-summary-title" class="m-0! text-sm font-semibold">
            Selected order summary
          </h3>
          <dl class="m-0! grid grid-cols-1 gap-x-4 gap-y-2 text-sm sm:grid-cols-2">
            <div class="sm:col-span-2">
              <dt class="text-muted-foreground">API run provenance</dt>
              <dd class="m-0! break-words font-medium">
                Run {{ run.run_id }} · policy revision {{ run.policy_revision_id }} · source
                generation {{ run.source_generation }} · as of {{ run.as_of }}
              </dd>
            </div>
            <div>
              <dt class="text-muted-foreground">Basket revision · quote update</dt>
              <dd class="m-0! font-medium tabular-nums">
                {{ run.basket_revision }} · {{ run.prices_updated_at ?? 'Unavailable' }}
              </dd>
            </div>
            <div>
              <dt class="text-muted-foreground">Gross harvested losses · selected SELL lots</dt>
              <dd class="m-0! font-medium tabular-nums">
                {{
                  formatUsd(
                    grossLossUsd,
                    'Unavailable (selected-lot realized P/L is missing or malformed)',
                  )
                }}
              </dd>
            </div>
            <div>
              <dt class="text-muted-foreground">Signed ST / LT realized P/L</dt>
              <dd class="m-0! font-medium tabular-nums">
                <span :class="usdTone(realizedStUsd)">{{ formatUsd(realizedStUsd) }}</span> /
                <span :class="usdTone(realizedLtUsd)">{{ formatUsd(realizedLtUsd) }}</span>
              </dd>
            </div>
            <div>
              <dt class="text-muted-foreground">Signed net realized P/L</dt>
              <dd class="m-0! font-medium tabular-nums" :class="usdTone(netRealizedUsd)">
                {{ formatUsd(netRealizedUsd, 'Unavailable (ST/LT estimate not valid)') }}
              </dd>
            </div>
            <div>
              <dt class="text-muted-foreground">Estimated tax benefit</dt>
              <dd
                class="m-0! font-medium tabular-nums"
                :class="usdTone(run.estimated_tax_benefit_usd)"
              >
                {{
                  formatUsd(
                    run.estimated_tax_benefit_usd,
                    `Unavailable (${run.estimated_tax_benefit_status || 'not returned by API'})`,
                  )
                }}
              </dd>
            </div>
            <div>
              <dt class="text-muted-foreground">Cash before / after</dt>
              <dd class="m-0! font-medium tabular-nums">
                {{ formatUsd(run.cash_before_usd, 'Unavailable (not returned by API)') }} /
                {{ formatUsd(run.cash_after_usd, 'Unavailable (not returned by API)') }}
              </dd>
            </div>
            <div>
              <dt class="text-muted-foreground">Gross gains used / frozen ceiling</dt>
              <dd class="m-0! font-medium tabular-nums">
                {{ formatUsd(gainUsedUsd) }} / {{ frozenCeiling('gain_budget_usd') }}
              </dd>
            </div>
            <div>
              <dt class="text-muted-foreground">Frozen maximum added tax</dt>
              <dd class="m-0! font-medium tabular-nums">
                {{ frozenCeiling('max_incremental_tax_cost_usd') }}
              </dd>
            </div>
            <div>
              <dt class="text-muted-foreground">
                Post-trade net loss / frozen carryforward credit cap
              </dt>
              <dd class="m-0! font-medium tabular-nums">
                {{
                  formatUsd(
                    postTradeNetLoss,
                    'Unavailable (API tax assessment net is missing or malformed)',
                  )
                }}
                / {{ frozenSetting('target_retained_net_loss_usd') }}
              </dd>
            </div>
          </dl>
        </section>
        <AllocationReview :run="run" />
        <USAllocationTransition :transition="run.portfolio_effects?.us_transition ?? null" review />

        <WorkspaceEmptyState v-if="selectedLegs.length === 0" title="No orders selected">
          The API confirms this basket contains no selected orders. No trades were placed.
        </WorkspaceEmptyState>
        <section v-else class="grid gap-2" aria-labelledby="selected-orders-title">
          <h3 id="selected-orders-title" class="m-0! text-sm font-semibold">Selected orders</h3>
          <p v-if="transitionIdentity" class="m-0 text-sm text-muted-foreground">
            Temporary reminders below are not optimizer group selections and do not record fills or
            affect the estimate, orders, holdings, tax or cash.
          </p>
          <ol class="m-0! grid gap-2 p-0!">
            <li
              v-for="leg in selectedLegs"
              :key="leg.leg_id"
              class="list-none rounded-md border border-border p-3 text-sm"
            >
              <p class="m-0! font-medium tabular-nums">
                #{{ leg.sequence }} ·
                <Badge :variant="leg.side === 'BUY' ? 'positive' : 'negative'">{{
                  leg.side
                }}</Badge>
                {{ leg.ticker ?? 'Ticker unavailable' }} · {{ leg.shares }} shares
              </p>
              <p class="mb-0! mt-1 text-muted-foreground">
                Estimated {{ formatUsd(leg.estimated_unit_price_usd) }}/share ·
                {{ formatUsd(leg.estimated_notional_usd) }} total
                <template v-if="typeof leg.details.sleeve_label === 'string'">
                  · {{ leg.details.sleeve_label }}
                </template>
              </p>
              <p v-if="typeof leg.details.purpose === 'string'" class="mb-0! mt-1">
                {{ leg.details.purpose }}
              </p>
              <p v-if="leg.side === 'BUY'" class="mb-0! mt-1 text-muted-foreground">
                <template v-if="leg.dependencies.length">
                  Depends on: {{ dependencySummary(leg, selectedLegs) }}. Verify that required
                  proceeds have settled before buying.
                </template>
                <template v-else
                  >Funded by available settled cash; no proposed SELL dependency.</template
                >
              </p>
              <div
                v-if="leg.side === 'BUY' && transitionIdentity"
                class="mt-2 flex items-center gap-2"
              >
                <Checkbox
                  :id="reminderKey(leg.leg_id)"
                  :model-value="reminders.has(reminderKey(leg.leg_id))"
                  @update:model-value="updateReminder(reminderKey(leg.leg_id), $event)"
                />
                <label :for="reminderKey(leg.leg_id)"
                  >Reminder for BUY {{ leg.ticker }} · {{ leg.shares }} shares</label
                >
              </div>
              <template v-if="leg.side === 'SELL'">
                <ul class="m-0! mt-2 grid gap-1 p-0!">
                  <li
                    v-for="lot in selectedLots(leg)"
                    :key="lot.broker_lot_id"
                    class="list-none rounded-md border border-border p-3 text-sm"
                  >
                    <p class="m-0! tabular-nums">
                      SELL lot {{ lot.broker_lot_id }} · {{ lot.shares }} shares · {{ lot.st_lt }} ·
                      acquired {{ lot.acquired_date }} · adjusted basis per share
                      {{ formatUsd(lot.adjusted_basis_usd) }} · P/L
                      <span :class="usdTone(lot.realized_pl_usd)">{{
                        formatUsd(lot.realized_pl_usd)
                      }}</span>
                    </p>
                    <p
                      v-if="isApproximateUnitBasis(lot.broker_lot_id)"
                      class="mb-0! mt-1 text-warning"
                    >
                      Unit basis is rounded for display; broker total cost is authoritative.
                    </p>
                    <p
                      v-if="saleWashRestriction(leg, lot) !== null"
                      class="mb-0! mt-1 text-warning"
                    >
                      Proposed-sale conditional wash restriction (not executed/live):
                      {{ saleWashRestriction(leg, lot) }}
                    </p>
                    <div v-if="transitionIdentity" class="mt-2 flex items-center gap-2">
                      <Checkbox
                        :id="reminderKey(leg.leg_id, lot.broker_lot_id)"
                        :model-value="reminders.has(reminderKey(leg.leg_id, lot.broker_lot_id))"
                        @update:model-value="
                          updateReminder(reminderKey(leg.leg_id, lot.broker_lot_id), $event)
                        "
                      />
                      <label :for="reminderKey(leg.leg_id, lot.broker_lot_id)"
                        >Reminder for SELL {{ leg.ticker }} lot {{ lot.broker_lot_id }} ·
                        {{ lot.shares }} shares</label
                      >
                    </div>
                  </li>
                </ul>
              </template>
            </li>
          </ol>
        </section>

        <section
          v-if="selectedGroups.length"
          class="grid gap-2"
          aria-labelledby="selected-group-notes-title"
        >
          <h3 id="selected-group-notes-title" class="m-0! text-sm font-semibold">
            Selected group wash status and warnings
          </h3>
          <ul class="m-0! grid gap-2 p-0!">
            <li v-for="group in selectedGroups" :key="group.group_id" class="list-none text-sm">
              <span class="font-medium">Group {{ group.group_id }}</span> · wash status
              {{ group.impact?.wash_status ?? 'Unavailable (not returned by API)' }}
              <span class="text-warning" v-if="group.warnings.length">
                · {{ group.warnings.join('; ') }}</span
              >
              <span v-else-if="!group.wash_history_reviews?.length">
                · No group warnings returned</span
              >
              <WashHistoryReview class="mt-2" :group="group" />
            </li>
          </ul>
        </section>
        <details v-if="run.frozen_display_context?.provisional_transition" class="grid gap-2">
          <summary>Budget frozen when this basket was planned (not current headroom)</summary>
          <TransitionBudgetTable :budget="run.frozen_display_context.provisional_transition" />
        </details>
        <template v-if="transitionIdentity && open">
          <TransitionEstimateReview
            v-if="enableTransitionAdvance"
            :key="reviewKey"
            :identity="transitionIdentity"
          />
          <p v-else class="m-0 text-sm">
            To sync and review this frozen estimate for counting, open the basket on
            <RouterLink to="/recommendations" class="underline">Recommendations</RouterLink>.
          </p>
        </template>
      </template>

      <DialogFooter>
        <Button
          v-if="canShowRunDetails && run"
          type="button"
          variant="outline"
          :disabled="exportBlocked"
          @click="exportRun('csv')"
        >
          Export CSV
        </Button>
        <Button
          v-if="canShowRunDetails && run"
          type="button"
          variant="outline"
          :disabled="exportBlocked"
          @click="exportRun('json')"
        >
          Export JSON
        </Button>
        <DialogClose as-child>
          <Button type="button" variant="outline">Close</Button>
        </DialogClose>
      </DialogFooter>
    </DialogContent>
  </Dialog>
</template>

<script setup lang="ts">
import { computed, ref, useId, watch } from 'vue';
import { Alert, AlertDescription } from '@/components/ui/alert';
import { Badge } from '@/components/ui/badge';
import { Button } from '@/components/ui/button';
import {
  Dialog,
  DialogClose,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
  DialogTrigger,
} from '@/components/ui/dialog';
import ApiActionError from '@/components/ApiActionError.vue';
import AllocationReview from '@/components/AllocationReview.vue';
import TransitionEstimateReview from '@/components/TransitionEstimateReview.vue';
import TransitionBudgetTable from '@/components/TransitionBudgetTable.vue';
import { Checkbox } from '@/components/ui/checkbox';
import type { TransitionEstimatePreviewInput } from '@/types/api';
import BasketScope from '@/components/BasketScope.vue';
import USAllocationTransition from '@/components/USAllocationTransition.vue';
import WashHistoryReview from '@/components/WashHistoryReview.vue';
import WorkspaceEmptyState from '@/components/WorkspaceEmptyState.vue';
import { useWorkspaceStore } from '@/stores/workspace-store';
import type { OptimizerRecommendationsResponse, RecommendationLegResponse } from '@/types/api';
import type { ExportFormat } from '@/services/api';
import {
  canonicalLegs,
  dependencySummary,
  postTradeNetLossUsd,
  selectedSellGainUsd,
  selectedSellGrossLossUsd,
} from '@/pages/recommendations-state';
import { formatUsd } from '@/utils/display-values';
import { isNegativeExactUsd, isZeroExactUsd, sumExactUsd } from '@/utils/exact-usd';

const props = defineProps<{
  enableTransitionAdvance?: boolean;
  run: OptimizerRecommendationsResponse | null;
  presentationState: 'none' | 'current' | 'saved' | 'stale' | 'unverified' | 'pending';
}>();
const store = useWorkspaceStore();
const open = ref(false);
const transitionIdentity = computed<TransitionEstimatePreviewInput | null>(() => {
  const run = props.run;
  const context = run?.frozen_display_context;
  const transitionId = context?.provisional_transition?.budget.transition_id;
  if (!run || !transitionId || typeof context?.transition_revision !== 'number') return null;
  return {
    run_id: run.run_id,
    basket_revision: run.basket_revision,
    transition_id: transitionId,
    expected_transition_revision: context.transition_revision,
  };
});
const reviewKey = computed(() => JSON.stringify(transitionIdentity.value));
const reminders = ref(new Set<string>());
const reminderId = useId();
watch([open, reviewKey], () => reminders.value.clear(), { flush: 'sync' });
function reminderKey(legId: string, lotId?: string) {
  return `${reminderId}-${encodeURIComponent(JSON.stringify([legId, lotId]))}`;
}
function updateReminder(key: string, value: unknown) {
  if (value === true) reminders.value.add(key);
  else reminders.value.delete(key);
}
const canReview = computed(
  () =>
    props.run !== null &&
    ['current', 'saved', 'pending', 'stale'].includes(props.presentationState),
);
const canShowRunDetails = computed(
  () =>
    canReview.value &&
    props.run !== null &&
    Array.isArray(props.run.groups) &&
    Array.isArray(props.run.consolidated_legs),
);
const selectedLegs = computed(() =>
  canShowRunDetails.value && props.run
    ? canonicalLegs(props.run).filter((leg) => leg.selected)
    : [],
);
const selectedGroups = computed(() =>
  canShowRunDetails.value && props.run ? props.run.groups.filter((group) => group.selected) : [],
);
const grossLossUsd = computed(() =>
  canShowRunDetails.value ? selectedSellGrossLossUsd(selectedLegs.value) : null,
);
const gainUsedUsd = computed(() =>
  canShowRunDetails.value ? selectedSellGainUsd(selectedLegs.value) : null,
);
const postTradeNetLoss = computed(() =>
  canShowRunDetails.value ? postTradeNetLossUsd(props.run?.optimizer_metrics) : null,
);
function frozenCeiling(key: 'gain_budget_usd' | 'max_incremental_tax_cost_usd'): string {
  const value = props.run?.frozen_display_context?.settings?.[key];
  return value === null ? 'Uncapped' : formatUsd(typeof value === 'string' ? value : null);
}
const reviewTitle = ref<HTMLElement | null>(null);
const realizedStUsd = computed(() =>
  props.run ? validApiUsd(props.run.estimated_realized_st_usd) : null,
);
const realizedLtUsd = computed(() =>
  props.run ? validApiUsd(props.run.estimated_realized_lt_usd) : null,
);
const netRealizedUsd = computed(() => sumExactUsd([realizedStUsd.value, realizedLtUsd.value]));
const exportBlocked = computed(
  () =>
    store.actionState.exportRun.pending ||
    !canShowRunDetails.value ||
    !props.run ||
    !canReview.value,
);
const stateMessage = computed(() => {
  if (props.presentationState === 'current') {
    return canShowRunDetails.value
      ? 'Current API-confirmed selection. This informational review is not order approval.'
      : 'A current run is confirmed, but recommendation details are unavailable. No orders or totals are shown.';
  }
  if (props.presentationState === 'saved') {
    return canShowRunDetails.value
      ? 'Historical saved run · frozen API context · read-only. This is not the current portfolio basket.'
      : 'Historical run details are unavailable. No orders or totals are shown.';
  }
  if (props.presentationState === 'pending') {
    return 'An optimizer operation is pending. The last confirmed basket is unchanged and remains read-only.';
  }
  if (props.presentationState === 'stale') {
    return 'Stale basket · frozen API context · read-only. These are not current portfolio recommendations.';
  }
  if (props.presentationState === 'unverified') {
    return 'Run provenance could not be verified. Orders and totals are withheld.';
  }
  return 'No recommendation run is loaded. Orders and totals are unavailable.';
});

function validApiUsd(value: string | null | undefined): string | null {
  return isNegativeExactUsd(value) === null ? null : (value ?? null);
}

function focusReviewTitle(event: {
  preventDefault: () => void;
  currentTarget?: EventTarget | null;
}): void {
  event.preventDefault();
  const eventTarget = event.currentTarget;
  const title =
    reviewTitle.value ??
    (eventTarget instanceof HTMLElement
      ? eventTarget.querySelector<HTMLElement>('h2[tabindex="-1"]')
      : null) ??
    document.querySelector<HTMLElement>('[role="dialog"] h2[tabindex="-1"]');
  title?.focus();
}

function saleWashRestriction(
  leg: RecommendationLegResponse,
  lot: { broker_lot_id: string; realized_pl_usd: string },
): string | null {
  const metrics = metricRecord(props.run?.optimizer_metrics);
  if (metrics && 'sale_wash_assessments' in metrics) {
    const assessments = metrics.sale_wash_assessments;
    if (!Array.isArray(assessments)) return null;
    const assessment = assessments
      .map(metricRecord)
      .find(
        (row) =>
          row?.broker_lot_id === lot.broker_lot_id &&
          typeof row.ticker === 'string' &&
          row.ticker.toUpperCase() === leg.ticker?.toUpperCase(),
      );
    if (
      !assessment ||
      typeof assessment.no_buy_through !== 'string' ||
      typeof assessment.next_eligible_purchase_date !== 'string'
    ) {
      return null;
    }
    return `no-buy-through ${assessment.no_buy_through} · next eligible purchase ${assessment.next_eligible_purchase_date}`;
  }
  return null;
}

function isApproximateUnitBasis(brokerLotId: string): boolean {
  const ids = metricRecord(props.run?.optimizer_metrics)?.approximate_unit_basis_lot_ids;
  return Array.isArray(ids) && ids.includes(brokerLotId);
}
function selectedLots(leg: RecommendationLegResponse) {
  return Array.isArray(leg.selected_lots) ? leg.selected_lots.filter((lot) => lot.selected) : [];
}

function metricRecord(value: unknown): Record<string, unknown> | null {
  return typeof value === 'object' && value !== null && !Array.isArray(value)
    ? (value as Record<string, unknown>)
    : null;
}

function frozenSetting(key: string, nullableMeansNotConfigured = false): string {
  const settings = props.run?.frozen_display_context?.settings;
  if (!settings || !(key in settings)) return 'Unavailable (not returned in frozen settings)';
  const value = settings[key];
  if (typeof value === 'string') return formatUsd(value);
  if (value === null && nullableMeansNotConfigured) return 'Not configured';
  return 'Unavailable (not returned as a valid API decimal)';
}

async function exportRun(format: ExportFormat): Promise<void> {
  if (exportBlocked.value || !props.run) return;
  try {
    const result = await store.exportRun(props.run.run_id, props.run.basket_revision, format);
    const url = URL.createObjectURL(result.blob);
    const anchor = document.createElement('a');
    anchor.href = url;
    anchor.download = result.filename;
    document.body.append(anchor);
    anchor.click();
    anchor.remove();
    URL.revokeObjectURL(url);
  } catch {
    // The workspace store retains the structured API error for its callers.
  }
}
function usdTone(value: string | null | undefined): string {
  if (isZeroExactUsd(value) !== false) return '';
  return isNegativeExactUsd(value) ? 'text-negative' : 'text-positive';
}
</script>
