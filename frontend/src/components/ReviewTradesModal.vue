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
        <section
          v-if="selectedLegs.length > 0"
          class="grid gap-2"
          aria-labelledby="selected-order-summary-title"
        >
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
              <dt class="text-muted-foreground">Selected canonical orders</dt>
              <dd class="m-0! font-medium tabular-nums">{{ selectedLegs.length }}</dd>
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
              <dt class="text-muted-foreground">Gain budget used / frozen cap</dt>
              <dd class="m-0! font-medium tabular-nums">
                {{
                  formatUsd(
                    gainUsedUsd,
                    'Unavailable (selected SELL lot realized P/L is missing or malformed)',
                  )
                }}
                / {{ frozenGainCap }}
              </dd>
            </div>
            <div>
              <dt class="text-muted-foreground">
                Post-trade net loss / frozen retained TLH target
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
            <div>
              <dt class="text-muted-foreground">API exposure coverage</dt>
              <dd class="m-0! font-medium tabular-nums">{{ exposureCoverageLabel }}</dd>
            </div>
          </dl>
        </section>

        <WorkspaceEmptyState v-if="selectedLegs.length === 0" title="No orders selected">
          The API confirms this {{ presentationState === 'saved' ? 'historical ' : '' }}run has an
          empty selected basket. No order details or basket totals are shown.
        </WorkspaceEmptyState>
        <section v-else class="grid gap-2" aria-labelledby="selected-orders-title">
          <h3 id="selected-orders-title" class="m-0! text-sm font-semibold">Selected orders</h3>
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
              <template v-if="leg.side === 'BUY'">
                <p class="mb-0! mt-1 text-muted-foreground">
                  Depends on:
                  {{
                    dependencyIds(leg).length
                      ? dependencyIds(leg).map(dependencyLabel).join(', ')
                      : 'No dependency IDs returned'
                  }}
                </p>
              </template>
              <template v-else>
                <ul class="m-0! mt-2 grid gap-1 p-0!">
                  <li
                    v-for="lot in selectedLots(leg)"
                    :key="lot.broker_lot_id"
                    class="list-none rounded-md border border-border p-3 text-sm"
                  >
                    <p class="m-0! tabular-nums">
                      SELL lot {{ lot.broker_lot_id }} · {{ lot.shares }} shares · {{ lot.st_lt }} ·
                      P/L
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
              <span v-else> · No group warnings returned</span>
            </li>
          </ul>
        </section>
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
import { computed, ref } from 'vue';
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
import WorkspaceEmptyState from '@/components/WorkspaceEmptyState.vue';
import { useWorkspaceStore } from '@/stores/workspace-store';
import type { OptimizerRecommendationsResponse, RecommendationLegResponse } from '@/types/api';
import type { ExportFormat } from '@/services/api';
import {
  canonicalLegs,
  postTradeNetLossUsd,
  selectedSellGainUsd,
  selectedSellGrossLossUsd,
} from '@/pages/recommendations-state';
import { formatUsd } from '@/utils/display-values';
import { isNegativeExactUsd, isZeroExactUsd, sumExactUsd } from '@/utils/exact-usd';

const props = defineProps<{
  run: OptimizerRecommendationsResponse | null;
  presentationState: 'none' | 'current' | 'saved' | 'stale' | 'unverified' | 'pending';
}>();
const store = useWorkspaceStore();
const open = ref(false);
const canReview = computed(
  () =>
    props.run !== null &&
    (props.presentationState === 'current' || props.presentationState === 'saved'),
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
const frozenGainCap = computed(() => {
  const settings = props.run?.frozen_display_context?.settings;
  if (!settings || !('gain_budget_usd' in settings))
    return 'Unavailable (not returned in frozen settings)';
  const value = settings.gain_budget_usd;
  if (value === null) return 'Uncapped (no frozen cap)';
  return typeof value === 'string'
    ? formatUsd(value)
    : 'Unavailable (not returned as a valid API decimal)';
});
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
    return 'A selection update is pending API confirmation. Previous orders and totals are withheld.';
  }
  if (props.presentationState === 'stale') {
    return 'This run is stale. Orders and totals are withheld until a current run is verified.';
  }
  if (props.presentationState === 'unverified') {
    return 'Run provenance could not be verified. Orders and totals are withheld.';
  }
  return 'No recommendation run is loaded. Orders and totals are unavailable.';
});
const exposureCoverageLabel = computed(() => {
  const coverage = metricRecord(props.run?.optimizer_metrics?.exposure_coverage);
  if (!coverage) return 'Unavailable (not returned by API)';
  if (typeof coverage.complete === 'boolean') return coverage.complete ? 'Complete' : 'Incomplete';
  return 'Coverage details returned; completion unavailable';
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

function dependencyIds(leg: RecommendationLegResponse): string[] {
  return Array.isArray(leg.dependencies) ? leg.dependencies : [''];
}

function dependencyLabel(dependencyId: string): string {
  const dependency = selectedLegs.value.find((leg) => leg.leg_id === dependencyId);
  return dependency
    ? `#${dependency.sequence} · ${dependency.side} ${dependency.ticker ?? 'Ticker unavailable'}`
    : `Unresolved dependency ID: ${dependencyId || 'unavailable ID'}`;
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
  return isNegativeExactUsd(lot.realized_pl_usd) === true
    ? 'Legacy run; restriction dates unavailable from its saved exact wash assessment'
    : null;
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
    const result = await store.exportRun(props.run.run_id, format);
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
