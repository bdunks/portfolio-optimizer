<template>
  <section
    class="@container min-w-0 rounded-lg border bg-card px-4 py-4 text-card-foreground"
    aria-labelledby="orders-title"
  >
    <div class="flex flex-wrap items-center justify-between gap-x-4 gap-y-2">
      <div class="grid gap-1">
        <p
          v-if="showOrders"
          class="m-0 text-[0.6875rem] font-bold tracking-widest text-primary uppercase"
        >
          Recommendations
        </p>
        <h2
          id="orders-title"
          tabindex="-1"
          class="m-0 text-[1.375rem] leading-tight font-semibold tracking-tight"
        >
          {{ showOrders ? 'Proposed orders' : 'Order tools' }}
        </h2>
        <p v-if="showOrders" class="m-0 text-[0.8125rem] text-muted-foreground tabular-nums">
          {{ tradeDate }} · {{ sellCount }} {{ sellCount === 1 ? 'sell' : 'sells' }} ·
          {{ orders.length - sellCount }} {{ orders.length - sellCount === 1 ? 'buy' : 'buys' }}
          <span class="sr-only"> · {{ lotCount }} {{ lotCount === 1 ? 'lot' : 'lots' }}</span>
        </p>
      </div>
      <div class="flex min-w-0 flex-wrap items-center gap-x-2 gap-y-1">
        <template v-if="showOrders">
          <div class="relative min-w-0 max-w-full">
            <Label for="order-ticker-search" class="sr-only">Find ticker</Label>
            <Search
              aria-hidden="true"
              class="pointer-events-none absolute inset-s-2 top-1/2 size-4 -translate-y-1/2 text-muted-foreground"
            />
            <Input
              id="order-ticker-search"
              v-model="query"
              autocomplete="off"
              placeholder="Find ticker"
              class="w-32 ps-7 @min-[680px]:w-36"
            />
          </div>
          <Button v-if="query" type="button" size="sm" variant="ghost" @click="clearSearch">
            <span aria-hidden="true">Clear</span><span class="sr-only">Clear search</span>
          </Button>
          <div class="flex items-center gap-1">
            <Label for="order-sort" class="text-xs text-muted-foreground">Sort</Label>
            <Select v-model="sortBy">
              <SelectTrigger id="order-sort" aria-label="Sort proposed orders by">
                <SelectValue />
              </SelectTrigger>
              <SelectContent>
                <SelectGroup>
                  <SelectItem value="plan">Plan order</SelectItem>
                  <SelectItem value="ticker">Ticker</SelectItem>
                  <SelectItem value="amount">Proceeds / cost</SelectItem>
                  <SelectItem value="gain">Gain / Loss</SelectItem>
                  <SelectItem value="lots">Lot count</SelectItem>
                </SelectGroup>
              </SelectContent>
            </Select>
            <Button
              v-if="sortBy !== 'plan'"
              type="button"
              size="icon-sm"
              variant="outline"
              :aria-label="descending ? 'Sort ascending' : 'Sort descending'"
              :title="descending ? 'Sort ascending' : 'Sort descending'"
              @click="descending = !descending"
            >
              <ArrowDown v-if="descending" aria-hidden="true" />
              <ArrowUp v-else aria-hidden="true" />
            </Button>
          </div>
          <Button
            type="button"
            size="sm"
            variant="ghost"
            :disabled="!visibleSales.length"
            :aria-label="allVisibleOpen ? 'Collapse lots shown' : 'Expand lots shown'"
            @click="toggleVisibleSales"
          >
            {{ allVisibleOpen ? 'Collapse lots' : 'Expand lots' }}
          </Button>
        </template>
        <slot name="actions" />
        <Button
          v-if="showOrders && enableReminders"
          type="button"
          size="sm"
          variant="outline"
          :aria-expanded="checklistActive"
          :aria-controls="checklistActive ? 'trade-checklist' : undefined"
          @click="toggleChecklist"
        >
          {{ checklistActive ? 'End trade checklist' : 'Start trade checklist' }}
        </Button>
      </div>
    </div>
    <section
      v-if="checklistActive"
      id="trade-checklist"
      class="my-2 grid gap-1 border-l-2 border-info bg-info-surface px-3 py-2 text-info-foreground"
      aria-labelledby="trade-checklist-title"
    >
      <h3 id="trade-checklist-title" class="m-0 text-sm font-semibold">
        Temporary trade checklist
      </h3>
      <p class="m-0 text-sm">
        Checks are reminders only. They don’t record fills, approve trades, change groups or count
        the estimate. They clear when you end the checklist, leave the review, clear Activity or
        switch plans or revisions.
      </p>
    </section>
    <slot name="before-list" />
    <template v-if="showOrders">
      <p role="status" :class="query.trim() ? 'my-2 text-xs font-medium' : 'sr-only'">
        {{ visibleOrders.length }} of {{ orders.length }} orders shown<template
          v-if="!visibleOrders.length && query.trim()"
        >
          · No matching ticker.</template
        >
      </p>
      <p v-if="statusError" role="alert">
        Saved order status unavailable. Check Debug Tools before proceeding.
      </p>
      <div v-if="unresolvedTickers.length" role="alert" class="my-2 text-sm">
        {{ unresolvedTickers.join(', ') }}: May have been placed. Do not resubmit. Check Debug Tools
        and E*TRADE.
        <Button v-if="query.trim()" type="button" variant="outline" size="sm" @click="query = ''"
          >Show affected orders</Button
        >
      </div>
      <ol v-if="visibleOrders.length" role="list" class="m-0 mt-4 list-none divide-y border-t p-0">
        <li
          v-for="{ leg, lots, priorities, gainLoss } in visibleOrders"
          :key="leg.leg_id"
          class="min-w-0 py-4 text-sm wrap-anywhere tabular-nums last:pb-0"
        >
          <div class="flex flex-wrap items-center gap-x-3 gap-y-1">
            <div class="flex flex-wrap items-center gap-2">
              <Badge
                :variant="leg.side === 'SELL' ? 'negative' : 'info'"
                class="h-6 rounded px-1.5 text-[0.6875rem] font-bold tracking-wide"
                >{{ leg.side }}</Badge
              >
              <strong class="text-base font-semibold">{{
                leg.ticker ?? 'Ticker unavailable'
              }}</strong>
              <span class="text-[0.8125rem]">{{ leg.shares }} shares</span>
            </div>
            <div class="ms-auto text-end">
              <span class="block text-xs text-muted-foreground">{{
                leg.side === 'SELL' ? 'Est. proceeds' : 'Est. cost'
              }}</span>
              <strong class="font-semibold">{{ formatUsd(leg.estimated_notional_usd) }}</strong>
            </div>
            <Button
              v-if="!submission(leg.leg_id)"
              :id="`${reviewId}-preview-${leg.leg_id}`"
              type="button"
              size="sm"
              variant="outline"
              class="h-8 border-primary/35 text-xs font-semibold text-primary hover:bg-accent hover:text-primary @max-[29rem]:ms-auto"
              :disabled="!reviewableOrders.includes(leg)"
              :aria-label="`Preview with E*TRADE · ${leg.side} ${leg.ticker} (#${leg.sequence})`"
              aria-haspopup="dialog"
              :aria-disabled="preview?.legId === leg.leg_id && preview.pending ? 'true' : undefined"
              @click="requestPreview(leg, $event.currentTarget as HTMLElement)"
              @keydown.esc="preview?.legId === leg.leg_id && closePreview(true)"
              >Preview with E*TRADE</Button
            >
          </div>
          <template v-if="leg.side === 'SELL'">
            <p class="m-0 mt-1 text-xs text-muted-foreground">
              {{
                lots.length
                  ? `${lots.length} ${lots.length === 1 ? 'lot' : 'lots'}`
                  : 'Lots unavailable'
              }}
              · {{ plannedResult(gainLoss) }}
            </p>
            <SaleWashNotices :leg="leg" :run="run" kind="blocking" />
            <Collapsible
              v-if="lots.length"
              :open="openSales.has(leg.leg_id)"
              @update:open="setSaleOpen(leg.leg_id, $event)"
            >
              <CollapsibleTrigger as-child>
                <Button
                  type="button"
                  variant="link"
                  size="sm"
                  class="group mt-1 gap-1.5 px-0 text-xs font-semibold text-muted-foreground aria-expanded:text-primary"
                  :aria-label="`View planned lots · ${lots.length} SELL ${lots.length === 1 ? 'lot' : 'lots'} for ${leg.ticker ?? 'order'} (#${leg.sequence})`"
                >
                  <ChevronRight aria-hidden="true" class="size-4 group-aria-expanded:rotate-90" />
                  View planned lots
                </Button>
              </CollapsibleTrigger>
              <CollapsibleContent class="pt-1">
                <OrderLotTable :leg="leg">
                  <template #context>
                    <p class="m-0 flex items-center gap-1.5 text-xs text-muted-foreground">
                      <Info aria-hidden="true" class="size-3.5 shrink-0" />
                      From the saved plan.<template
                        v-if="reviewableOrders.includes(leg) && !submission(leg.leg_id)"
                      >
                        Preview to request these lots from E*TRADE.</template
                      >
                    </p>
                  </template>
                  <template #reminder="{ lot }">
                    <div v-if="checklistActive" class="mt-2 flex flex-wrap items-center gap-2">
                      <Checkbox
                        :id="reminderKey(leg.leg_id, lot.broker_lot_id)"
                        :aria-label="`Reminder for SELL ${leg.ticker ?? 'ticker unavailable'} lot ${lot.broker_lot_id} · ${lot.shares} shares · order #${leg.sequence}`"
                        :model-value="reminders.has(reminderKey(leg.leg_id, lot.broker_lot_id))"
                        @update:model-value="
                          updateReminder(reminderKey(leg.leg_id, lot.broker_lot_id), $event)
                        "
                      />
                      <Label
                        class="flex min-h-8 cursor-pointer items-center"
                        :for="reminderKey(leg.leg_id, lot.broker_lot_id)"
                        >Reminder</Label
                      >
                    </div>
                  </template>
                </OrderLotTable>
                <SaleWashNotices :leg="leg" :run="run" kind="conditional" />
                <details class="mt-2 text-xs text-muted-foreground">
                  <summary class="cursor-pointer">Broker lot IDs &amp; basis details</summary>
                  <p class="my-1">
                    Funding sequence #{{ leg.sequence
                    }}<template v-if="reportedText(leg.details.purpose)">
                      · {{ leg.details.purpose }}</template
                    >
                  </p>
                  <p v-if="run.prices_updated_at" class="m-0">
                    Plan prices {{ formatEasternInstant(run.prices_updated_at) }}
                  </p>
                  <p v-if="run.groups.length > 1 && priorities.length" class="m-0">
                    {{ priorities.length > 1 ? 'Shared by group priorities' : 'Group priority' }}:
                    {{ priorities.join(', ') }}
                  </p>
                  <ul class="my-1 list-disc ps-5">
                    <li v-for="lot in lots" :key="lot.broker_lot_id">
                      {{ formatCalendarDate(lot.acquired_date) }} · {{ lot.broker_lot_id }} ·
                      {{ lot.shares }} shares · {{ formatUsd(lot.adjusted_basis_usd) }} per
                      share<template v-if="approximateLotIds.includes(lot.broker_lot_id)">
                        · Approximate</template
                      >
                      · {{ formatUsdDetail(lot.realized_pl_usd, undefined, true) }}
                    </li>
                  </ul>
                  <p v-if="lots.some((lot) => approximateLotIds.includes(lot.broker_lot_id))">
                    {{ approximateBasisNote }}
                  </p>
                </details>
              </CollapsibleContent>
            </Collapsible>
          </template>
          <template v-else>
            <OrderFunding :leg="leg" :run="run" :selected-legs="selectedLegs">
              <p class="my-1">
                {{
                  [
                    reportedText(leg.details.purpose),
                    reportedText(leg.details.sleeve_label),
                    `Est. price ${formatUsdDetail(leg.estimated_unit_price_usd)}/share`,
                  ]
                    .filter(Boolean)
                    .join(' · ')
                }}
              </p>
              <p class="my-1">Funding sequence #{{ leg.sequence }}</p>
              <p v-if="run.groups.length > 1 && priorities.length" class="m-0">
                {{ priorities.length > 1 ? 'Shared by group priorities' : 'Group priority' }}:
                {{ priorities.join(', ') }}
              </p>
            </OrderFunding>
            <div v-if="checklistActive" class="mt-2 flex items-center gap-2">
              <Checkbox
                :id="reminderKey(leg.leg_id)"
                :aria-label="`Reminder for BUY ${leg.ticker ?? 'ticker unavailable'} · ${leg.shares} shares · order #${leg.sequence}`"
                :model-value="reminders.has(reminderKey(leg.leg_id))"
                @update:model-value="updateReminder(reminderKey(leg.leg_id), $event)"
              />
              <Label class="flex min-h-8 cursor-pointer items-center" :for="reminderKey(leg.leg_id)"
                >Reminder</Label
              >
            </div>
          </template>
          <div v-if="submission(leg.leg_id)" class="grid gap-1 rounded-md bg-muted/60 p-3">
            <div class="flex flex-wrap items-center justify-between gap-2">
              <p
                :id="`${reviewId}-status-${leg.leg_id}`"
                role="status"
                tabindex="-1"
                class="m-0 text-sm font-medium"
              >
                {{ submission(leg.leg_id)?.text }}
              </p>
              <Button
                v-if="submission(leg.leg_id)?.state !== 'sending'"
                type="button"
                size="sm"
                variant="outline"
                :disabled="!!checking"
                @click="checkStatus(leg.leg_id)"
              >
                {{ checking === ticketKey(leg.leg_id) ? 'Checking…' : 'Check status' }}
              </Button>
            </div>
            <p v-if="leg.side === 'SELL'" class="m-0 text-xs text-muted-foreground">
              Requested lots only. Final lot assignment is not verified here.
            </p>
            <p v-if="submission(leg.leg_id)?.notice" role="status" class="m-0 text-xs">
              {{ submission(leg.leg_id)?.notice }}
            </p>
          </div>
          <template v-else>
            <ApiActionError
              :error="placementErrors.get(ticketKey(leg.leg_id)) ?? null"
              title="Order not placed"
            />
            <template v-if="preview?.legId === leg.leg_id">
              <OrderPreviewDialog
                v-if="preview.result"
                :preview="preview.result"
                :leg="leg"
                :as-of="run.as_of"
                :pending="preview.pending"
                :error="preview.error"
                @dismiss="closePreview(true)"
                @refresh="requestPreview(leg)"
                @place="placeOrder"
              >
                <template #funding
                  ><OrderFunding :leg="leg" :run="run" :selected-legs="selectedLegs" expanded
                /></template>
                <SaleWashNotices
                  v-if="leg.side === 'SELL'"
                  :leg="leg"
                  :run="run"
                  kind="conditional"
                />
                <ul v-if="reviewWashNotices.length" class="m-0 list-disc ps-5 text-sm">
                  <li v-for="[key, notice] in reviewWashNotices" :key="key">
                    Manual wash history review for {{ notice.proposed_trade_date }}.
                    <template v-if="notice.broker_lot_ids.length"
                      >Affected lots: {{ notice.broker_lot_ids.join(', ') }}.</template
                    >
                    Verified coverage:
                    {{ formatWashHistoryInterval(notice.verified_interval) }}. Uncovered dates:
                    {{ formatWashHistoryMissingIntervals(notice.missing_intervals) }}.
                    {{ notice.verification_instruction }}
                  </li>
                </ul>
              </OrderPreviewDialog>
              <p
                v-else-if="preview.pending"
                role="status"
                class="my-1 text-sm text-muted-foreground"
              >
                Requesting an E*TRADE preview…
              </p>
              <ApiActionError v-else :error="preview.error" title="Broker preview unavailable" />
            </template>
          </template>
        </li>
      </ol>
    </template>
  </section>
</template>

<script setup lang="ts">
import { ArrowDown, ArrowUp, ChevronRight, Info, Search } from '@lucide/vue';
import { computed, onMounted, ref, toRef, useId, watch } from 'vue';
import { Badge } from '@/components/ui/badge';
import { Button } from '@/components/ui/button';
import { Checkbox } from '@/components/ui/checkbox';
import { Collapsible, CollapsibleContent, CollapsibleTrigger } from '@/components/ui/collapsible';
import { Input } from '@/components/ui/input';
import { Label } from '@/components/ui/label';
import {
  Select,
  SelectContent,
  SelectGroup,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from '@/components/ui/select';
import ApiActionError from '@/components/ApiActionError.vue';
import OrderFunding from '@/components/OrderFunding.vue';
import OrderLotTable from '@/components/OrderLotTable.vue';
import OrderPreviewDialog from '@/components/OrderPreviewDialog.vue';
import SaleWashNotices from '@/components/SaleWashNotices.vue';
import {
  approximateBasisLotIds,
  approximateBasisNote,
  canonicalLegs,
  type OrderSort,
  proposedOrderRows,
  formatWashHistoryInterval,
  formatWashHistoryMissingIntervals,
  reportedText,
  washHistoryEvidence,
} from '@/pages/recommendations-state';
import { useOrderReview } from '@/composables/useOrderReview';
import type { OptimizerRecommendationsResponse } from '@/types/api';
import { formatCalendarDate, formatEasternInstant } from '@/utils/date-display';
import { formatSignedUsd, formatUsd, formatUsdDetail } from '@/utils/display-values';
import { isZeroExactUsd } from '@/utils/exact-usd';

const props = defineProps<{
  run: OptimizerRecommendationsResponse;
  showOrders: boolean;
  enableReminders?: boolean;
  enableOrderReview?: boolean;
}>();
const query = ref('');
const sortBy = ref<OrderSort>('plan');
const descending = ref(false);
watch(sortBy, (field) => {
  descending.value = field === 'amount' || field === 'lots';
});
const openSales = ref(new Set<string>());
const reminders = ref(new Set<string>());
const checklistActive = ref(false);
function endChecklist(): void {
  checklistActive.value = false;
  reminders.value.clear();
}
function toggleChecklist(): void {
  if (checklistActive.value) endChecklist();
  else if (props.enableReminders) checklistActive.value = true;
}
watch(
  [() => props.enableReminders, () => props.run.run_id, () => props.run.basket_revision],
  endChecklist,
  { flush: 'sync' },
);
const reminderId = useId();
function reminderKey(legId: string, lotId?: string) {
  return `${reminderId}-${encodeURIComponent(JSON.stringify([legId, lotId]))}`;
}
function updateReminder(key: string, value: unknown) {
  if (!checklistActive.value) return;
  if (value === true) reminders.value.add(key);
  else reminders.value.delete(key);
}
const selectedLegs = computed(() => canonicalLegs(props.run).filter((leg) => leg.selected));
const orders = computed(() =>
  proposedOrderRows(selectedLegs.value, props.run.groups, sortBy.value, descending.value),
);
const sellCount = computed(() => orders.value.filter(({ leg }) => leg.side === 'SELL').length);
const lotCount = computed(() => orders.value.reduce((count, { lots }) => count + lots.length, 0));
const approximateLotIds = computed(() => approximateBasisLotIds(props.run));
const visibleOrders = computed(() => {
  const ticker = query.value.trim().toUpperCase();
  return ticker
    ? orders.value.filter(({ leg }) => leg.ticker?.toUpperCase().includes(ticker))
    : orders.value;
});
const reviewId = useId();
const reviewableOrders = computed(() =>
  props.enableOrderReview &&
  props.showOrders &&
  props.run.status === 'complete' &&
  props.run.constraints_satisfied === true
    ? visibleOrders.value
        .filter(({ leg, lots }) => leg.ticker && (leg.side === 'BUY' || lots.length > 0))
        .map(({ leg }) => leg)
    : [],
);
const {
  preview,
  ticketKey,
  checking,
  checkStatus,
  placementErrors,
  closePreview,
  requestPreview,
  placeOrder,
  submission,
  restoreSubmissions,
  statusError,
  isUnresolved,
} = useOrderReview(
  toRef(() => props.run),
  reviewableOrders,
  reviewId,
);

onMounted(() => {
  watch([() => props.run.run_id, () => props.run.basket_revision], () => restoreSubmissions(), {
    immediate: true,
  });
});
const unresolvedTickers = computed(() =>
  orders.value.filter(({ leg }) => isUnresolved(leg.leg_id)).map(({ leg }) => leg.ticker),
);
const reviewWashNotices = computed(() => [
  ...new Map(
    props.run.groups.flatMap((group) =>
      (group.wash_history_reviews ?? [])
        .filter(
          (notice) =>
            notice.side === preview.value?.result?.review.side &&
            notice.leg_id === preview.value?.legId,
        )
        .map((notice) => [JSON.stringify(washHistoryEvidence(notice)), notice] as const),
    ),
  ),
]);
const visibleSales = computed(() => visibleOrders.value.filter(({ lots }) => lots.length));
const allVisibleOpen = computed(
  () =>
    visibleSales.value.length > 0 &&
    visibleSales.value.every(({ leg }) => openSales.value.has(leg.leg_id)),
);

const tradeDate = computed(() => {
  const date = formatCalendarDate(props.run.proposed_trade_date);
  return date === 'Unavailable'
    ? date
    : new Date(date).toLocaleDateString('en-US', { dateStyle: 'medium', timeZone: 'UTC' });
});

function plannedResult(total: string | null): string {
  if (total === null) return 'Planned gain/loss unavailable';
  if (isZeroExactUsd(total)) return 'No planned gain or loss';
  return `Planned ${total.startsWith('-') ? 'loss' : 'gain'} ${formatSignedUsd(total)}`;
}
function clearSearch(): void {
  document.getElementById('order-ticker-search')?.focus();
  query.value = '';
}
function setSaleOpen(id: string, open: boolean): void {
  if (open) openSales.value.add(id);
  else openSales.value.delete(id);
}
function toggleVisibleSales(): void {
  const open = !allVisibleOpen.value;
  for (const { leg } of visibleSales.value) setSaleOpen(leg.leg_id, open);
}
</script>
