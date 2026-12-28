<template>
  <section class="min-w-0 border-t pt-3" aria-labelledby="orders-title">
    <div class="flex flex-wrap items-center justify-between gap-x-4 gap-y-2">
      <div class="flex min-w-0 flex-wrap items-baseline gap-x-3 gap-y-1">
        <h2
          id="orders-title"
          tabindex="-1"
          class="m-0 text-base font-semibold @min-[680px]:text-lg"
        >
          {{ showOrders ? 'Proposed orders' : 'Order tools' }}
        </h2>
        <p v-if="showOrders" class="m-0 text-xs text-muted-foreground tabular-nums">
          {{ sellCount }} {{ sellCount === 1 ? 'sell' : 'sells' }} · {{ lotCount }}
          {{ lotCount === 1 ? 'lot' : 'lots' }} · {{ orders.length - sellCount }}
          {{ orders.length - sellCount === 1 ? 'buy' : 'buys' }}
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
      <div class="my-2 flex flex-wrap items-baseline gap-x-3 gap-y-1 text-xs text-muted-foreground">
        <p :class="run.groups.length > 1 ? 'm-0' : 'sr-only'">
          Order numbers show funding order<span v-if="run.groups.length > 1"
            >, not group priority</span
          >.
        </p>
        <p role="status" :class="query.trim() ? 'm-0 font-medium' : 'sr-only'">
          {{ visibleOrders.length }} of {{ orders.length }} orders shown<template
            v-if="!visibleOrders.length && query.trim()"
          >
            · No matching ticker.</template
          >
        </p>
      </div>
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
      <div v-if="visibleOrders.length" class="order-report">
        <div
          class="order-head order-grid border-b border-border bg-card text-xs font-medium text-muted-foreground"
          aria-hidden="true"
        >
          <span>Order / side</span>
          <span>Security</span>
          <span>Lots</span>
          <span>Shares</span>
          <span>Est. value</span>
          <span>Est. gain / loss</span>
        </div>
        <ol role="list" class="m-0 list-none divide-y divide-border border-b border-border p-0">
          <li
            v-for="{ leg, lots, priorities } in visibleOrders"
            :key="leg.leg_id"
            class="min-w-0 text-sm"
          >
            <Collapsible
              :open="openSales.has(leg.leg_id)"
              @update:open="setSaleOpen(leg.leg_id, $event)"
            >
              <div
                class="order-grid order-row"
                :class="{ 'bg-accent/55': openSales.has(leg.leg_id) }"
              >
                <span class="order-side">
                  <span class="me-1 text-xs text-muted-foreground">#{{ leg.sequence }}</span>
                  {{ leg.side }}
                </span>
                <strong class="order-security font-semibold">{{
                  leg.ticker ?? 'Ticker unavailable'
                }}</strong>
                <div class="order-lots">
                  <CollapsibleTrigger v-if="leg.side === 'SELL' && lots.length" as-child>
                    <button
                      type="button"
                      class="lot-trigger inline-flex cursor-pointer min-h-9 max-w-full items-center gap-1 rounded-sm px-1 text-xs font-medium text-primary hover:underline focus-visible:ring-2 focus-visible:ring-ring focus-visible:ring-offset-2 focus-visible:ring-offset-card @min-[680px]:min-h-7 @min-[680px]:text-sm"
                      :aria-label="`${openSales.has(leg.leg_id) ? 'Hide' : 'Show'} ${lotLabel(lots.length)} for ${leg.ticker ?? 'order'} (#${leg.sequence})`"
                    >
                      {{ lots.length
                      }}<span class="@min-[680px]:hidden">{{
                        lots.length === 1 ? 'lot' : 'lots'
                      }}</span>
                      <ChevronDown
                        aria-hidden="true"
                        class="size-4 shrink-0"
                        :class="{ 'rotate-180': openSales.has(leg.leg_id) }"
                      />
                    </button>
                  </CollapsibleTrigger>
                  <span v-else-if="leg.side === 'SELL'" class="text-xs text-muted-foreground"
                    >Lots unavailable</span
                  >
                  <span v-else aria-hidden="true" class="text-muted-foreground">—</span>
                </div>
                <span class="order-shares">
                  <span class="sr-only">Shares</span>
                  {{ leg.shares }}<span aria-hidden="true" class="narrow-label"> shares</span>
                </span>
                <span class="order-value">
                  <span class="sr-only">Estimated value</span>
                  {{ formatUsd(leg.estimated_notional_usd) }}
                </span>
                <span v-if="leg.side === 'SELL'" class="order-gain">
                  <span class="sr-only">Estimated gain / loss</span>
                  <span aria-hidden="true" class="narrow-label">P/L</span>
                  {{
                    formatSignedUsd(sumExactUsd([leg.net_st_realized_usd, leg.net_lt_realized_usd]))
                  }}
                </span>
                <span v-else aria-hidden="true" class="order-gain text-muted-foreground">—</span>
              </div>
              <div
                v-if="leg.side === 'BUY' || !lots.length"
                class="order-evidence px-0 pb-3 @min-[680px]:px-3"
              >
                <p
                  v-if="run.groups.length > 1 && priorities.length"
                  class="m-0 text-xs text-muted-foreground"
                >
                  {{ priorities.length > 1 ? 'Shared by group priorities' : 'Group priority' }}:
                  {{ priorities.join(', ') }}
                </p>
                <template v-if="leg.side === 'BUY'">
                  <p class="m-0 text-xs text-muted-foreground">
                    {{
                      [reportedText(leg.details.purpose), reportedText(leg.details.sleeve_label)]
                        .filter(Boolean)
                        .join(' · ')
                    }}<template
                      v-if="
                        reportedText(leg.details.purpose) || reportedText(leg.details.sleeve_label)
                      "
                    >
                      · </template
                    >Est. price {{ formatUsdDetail(leg.estimated_unit_price_usd) }}/share
                  </p>
                  <OrderFunding :leg="leg" :run="run" :selected-legs="selectedLegs" />
                  <div v-if="checklistActive" class="mt-2 flex items-center gap-2">
                    <Checkbox
                      :id="reminderKey(leg.leg_id)"
                      :aria-label="`Reminder for BUY ${leg.ticker ?? 'ticker unavailable'} · ${leg.shares} shares · order #${leg.sequence}`"
                      :model-value="reminders.has(reminderKey(leg.leg_id))"
                      @update:model-value="updateReminder(reminderKey(leg.leg_id), $event)"
                    />
                    <Label
                      class="flex min-h-8 cursor-pointer items-center"
                      :for="reminderKey(leg.leg_id)"
                      >Reminder</Label
                    >
                  </div>
                </template>
              </div>
              <SaleWashNotices
                v-if="leg.side === 'SELL'"
                :leg="leg"
                :run="run"
                kind="blocking"
                class="mx-0 @min-[680px]:mx-3"
              />
              <CollapsibleContent
                v-if="leg.side === 'SELL'"
                class="order-evidence bg-muted/50 px-3 pt-3 pb-2 @min-[680px]:px-5"
              >
                <p v-if="reportedText(leg.details.purpose)" class="m-0 font-medium">
                  {{ leg.details.purpose }}
                </p>
                <div class="mt-1 flex flex-wrap gap-x-4 gap-y-1 text-xs text-muted-foreground">
                  <p v-if="leg.estimated_unit_price_usd" class="m-0">
                    Est. price {{ formatUsdDetail(leg.estimated_unit_price_usd) }}/share
                  </p>
                  <p v-if="run.prices_updated_at" class="m-0">
                    Plan prices {{ formatEasternInstant(run.prices_updated_at) }}
                  </p>
                  <p v-if="run.groups.length > 1 && priorities.length" class="m-0">
                    {{ priorities.length > 1 ? 'Shared by group priorities' : 'Group priority' }}:
                    {{ priorities.join(', ') }}
                  </p>
                </div>
                <SaleWashNotices :leg="leg" :run="run" kind="conditional" />
                <table
                  role="table"
                  :aria-label="`${leg.ticker ?? 'Security'} SELL lots for order #${leg.sequence}`"
                  class="lot-table mt-2 w-full text-[0.8125rem] tabular-nums"
                >
                  <thead role="rowgroup" class="lot-head text-muted-foreground">
                    <tr role="row">
                      <th role="columnheader" scope="col">Broker lot ID</th>
                      <th role="columnheader" scope="col">Acquired</th>
                      <th role="columnheader" scope="col">Term</th>
                      <th role="columnheader" scope="col">Shares</th>
                      <th role="columnheader" scope="col">Adjusted basis / share</th>
                      <th role="columnheader" scope="col">Est. gain / loss</th>
                    </tr>
                  </thead>
                  <tbody role="rowgroup">
                    <tr v-for="lot in lots" :key="lot.broker_lot_id" role="row">
                      <th role="rowheader" scope="row">
                        <span class="font-mono">{{ lot.broker_lot_id }}</span>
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
                      </th>
                      <td role="cell">
                        <span aria-hidden="true" class="narrow-label">Acquired</span
                        >{{ formatCalendarDate(lot.acquired_date) }}
                      </td>
                      <td role="cell">
                        <span aria-hidden="true" class="narrow-label">Term</span
                        >{{ lot.st_lt === 'ST' ? 'Short-term' : 'Long-term' }}
                      </td>
                      <td role="cell">
                        <span aria-hidden="true" class="narrow-label">Shares</span>{{ lot.shares }}
                      </td>
                      <td role="cell">
                        <span aria-hidden="true" class="narrow-label">Basis / share</span
                        >{{ formatUsdDetail(lot.adjusted_basis_usd)
                        }}<template v-if="approximateLotIds.includes(lot.broker_lot_id)">
                          · Approximate</template
                        >
                      </td>
                      <td role="cell">
                        <span aria-hidden="true" class="narrow-label">Est. gain / loss</span
                        >{{ formatUsdDetail(lot.realized_pl_usd, undefined, true) }}
                      </td>
                    </tr>
                  </tbody>
                </table>
                <p
                  v-if="lots.some((lot) => approximateLotIds.includes(lot.broker_lot_id))"
                  class="my-1 text-xs text-muted-foreground"
                >
                  {{ approximateBasisNote }}
                </p>
              </CollapsibleContent>
            </Collapsible>
            <div class="order-evidence pb-2 @min-[680px]:px-3">
              <Button
                type="button"
                size="sm"
                variant="outline"
                :disabled="!reviewableOrders.includes(leg)"
                :aria-label="`Review order · ${leg.side} ${leg.ticker} (#${leg.sequence})`"
                :aria-expanded="review?.legId === leg.leg_id"
                :aria-controls="review?.legId === leg.leg_id ? reviewId : undefined"
                @click="toggleReview(leg, $event.currentTarget as HTMLElement)"
                @keydown.esc="review?.legId === leg.leg_id && closeReview(true)"
              >
                Review order
                <ChevronDown
                  aria-hidden="true"
                  data-icon="inline-end"
                  :class="{ 'rotate-180': review?.legId === leg.leg_id }"
                />
              </Button>
              <p
                v-if="submission(leg.leg_id)"
                :id="`${reviewId}-status-${leg.leg_id}`"
                role="status"
                tabindex="-1"
                class="m-0 text-sm font-medium"
              >
                {{ submission(leg.leg_id) }}
              </p>
              <section
                v-if="review?.legId === leg.leg_id"
                :id="reviewId"
                class="my-2 grid gap-3 border-s-2 border-primary bg-muted/40 px-3 py-3 @min-[680px]:px-4"
                :aria-labelledby="`${reviewId}-title`"
                @keydown.esc.stop="closeReview(true)"
              >
                <div class="flex flex-wrap items-center justify-between gap-2">
                  <h3 :id="`${reviewId}-title`" tabindex="-1" class="m-0 text-sm font-semibold">
                    Review {{ leg.side }} {{ leg.ticker }}
                  </h3>
                  <Button type="button" size="sm" variant="ghost" @click="closeReview(true)"
                    >Close</Button
                  >
                </div>
                <p
                  v-if="!preview?.result?.approval_token && !submission(leg.leg_id)"
                  class="m-0 text-sm"
                >
                  Reviewing or previewing never sends an order.
                </p>
                <p v-if="!review.error" role="status" class="m-0 text-sm text-muted-foreground">
                  {{
                    review.result
                      ? 'Frozen order details. Current inputs are checked only when you request a preview.'
                      : 'Loading local order review…'
                  }}
                </p>
                <ApiActionError :error="review.error" title="Order review unavailable" />
                <template v-if="review.result">
                  <dl class="m-0 grid gap-x-4 gap-y-2 tabular-nums @min-[680px]:grid-cols-3">
                    <div v-for="[label, value] in reviewFacts" :key="label">
                      <dt class="text-xs text-muted-foreground">{{ label }}</dt>
                      <dd class="m-0 font-medium">{{ value }}</dd>
                    </div>
                  </dl>
                  <section
                    v-if="leg.side === 'SELL'"
                    aria-label="Planned specific-lot allocation"
                    class="text-sm"
                  >
                    <h4 class="m-0 font-semibold">Planned specific-lot allocation</h4>
                    <ul class="m-0 list-disc ps-5 tabular-nums">
                      <li v-for="lot in review.result.lots" :key="lot.lot_id">
                        Lot <span class="font-mono">{{ lot.lot_id }}</span> ·
                        {{ lot.shares }} shares
                      </li>
                    </ul>
                    <SaleWashNotices
                      v-if="!openSales.has(leg.leg_id)"
                      :leg="leg"
                      :run="run"
                      kind="conditional"
                    />
                  </section>
                  <p class="m-0 text-sm text-muted-foreground">
                    The proposed date does not confirm a trading session. The frozen quote is not
                    executable. Opening prices may differ.
                    <template v-if="leg.side === 'BUY'"
                      >Opening balances are shown separately and do not verify current funds,
                      settlement or commitments.</template
                    >
                    <template v-else
                      >Remaining shares do not establish that the selected lots are available to
                      sell.</template
                    >
                  </p>
                  <div class="grid gap-1 border-s-2 border-warning ps-3">
                    <h4 class="m-0 text-sm font-semibold">Wash-sale conditions</h4>
                    <p class="m-0 text-sm">Local review does not establish wash-sale clearance.</p>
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
                  </div>
                  <div role="status" class="text-sm text-muted-foreground">
                    <template v-if="preview && !preview.result && !preview.error"
                      >Checking and previewing this order with E*TRADE…</template
                    >
                  </div>
                  <ApiActionError
                    :error="preview?.error ?? null"
                    title="Broker preview unavailable"
                  />
                  <div v-if="!submission(leg.leg_id)">
                    <Button
                      type="button"
                      aria-haspopup="dialog"
                      class="aria-disabled:opacity-50"
                      :aria-disabled="Boolean(preview && !preview.error)"
                      @click="requestPreview($event.currentTarget as HTMLElement)"
                      >Preview with E*TRADE</Button
                    >
                  </div>
                  <OrderPreviewDialog
                    v-if="preview?.result"
                    :preview="preview.result"
                    @dismiss="closePreview(true)"
                    @place="placeOrder"
                  >
                    <SaleWashNotices
                      v-if="leg.side === 'SELL'"
                      :leg="leg"
                      :run="run"
                      kind="conditional"
                    />
                  </OrderPreviewDialog>
                </template>
              </section>
            </div>
          </li>
        </ol>
      </div>
    </template>
  </section>
</template>

<script setup lang="ts">
import { ChevronDown, Search } from '@lucide/vue';
import { computed, onMounted, ref, toRef, useId, watch } from 'vue';
import { Button } from '@/components/ui/button';
import { Checkbox } from '@/components/ui/checkbox';
import { Collapsible, CollapsibleContent, CollapsibleTrigger } from '@/components/ui/collapsible';
import { Input } from '@/components/ui/input';
import { Label } from '@/components/ui/label';
import ApiActionError from '@/components/ApiActionError.vue';
import OrderFunding from '@/components/OrderFunding.vue';
import OrderPreviewDialog from '@/components/OrderPreviewDialog.vue';
import SaleWashNotices from '@/components/SaleWashNotices.vue';
import {
  approximateBasisLotIds,
  approximateBasisNote,
  canonicalLegs,
  compareReportedUsd,
  formatWashHistoryInterval,
  formatWashHistoryMissingIntervals,
  isOpeningCashFundedBuy,
  reportedText,
  washHistoryEvidence,
} from '@/pages/recommendations-state';
import { useOrderReview } from '@/composables/useOrderReview';
import type { OptimizerRecommendationsResponse } from '@/types/api';
import { formatCalendarDate, formatEasternInstant } from '@/utils/date-display';
import { formatSignedUsd, formatUsd, formatUsdDetail } from '@/utils/display-values';
import { sumExactUsd } from '@/utils/exact-usd';

const props = defineProps<{
  run: OptimizerRecommendationsResponse;
  showOrders: boolean;
  enableReminders?: boolean;
  enableOrderReview?: boolean;
}>();
const query = ref('');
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
const ranks = computed(
  () => new Map(props.run.groups.map((group) => [group.group_id, group.rank])),
);
const selectedLegs = computed(() => canonicalLegs(props.run).filter((leg) => leg.selected));
const orders = computed(() =>
  selectedLegs.value.map((leg) => ({
    leg,
    priorities: leg.group_ids.map((id) => ranks.value.get(id)).filter((rank) => rank !== undefined),
    lots: leg.side === 'SELL' ? leg.selected_lots.filter((lot) => lot.selected) : [],
  })),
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
        .filter(
          ({ leg, lots }) =>
            leg.ticker &&
            (leg.side === 'SELL'
              ? lots.length > 0
              : isOpeningCashFundedBuy(props.run, leg, selectedLegs.value) &&
                Array.isArray(leg.details?.depends_on_leg_ids) &&
                leg.details.depends_on_leg_ids.length === 0 &&
                (compareReportedUsd(props.run.cash_before_usd, leg.estimated_notional_usd) ?? -1) >=
                  0),
        )
        .map(({ leg }) => leg)
    : [],
);
const {
  review,
  closeReview,
  toggleReview,
  preview,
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
  watch([() => props.run.run_id, () => props.run.basket_revision], restoreSubmissions, {
    immediate: true,
  });
});
const unresolvedTickers = computed(() =>
  orders.value.filter(({ leg }) => isUnresolved(leg.leg_id)).map(({ leg }) => leg.ticker),
);
const reviewFacts = computed(() => {
  const result = review.value?.result;
  if (!result) return [];
  return [
    ['Account', 'Managed E*TRADE account'],
    ['Shares', result.shares],
    ['Planned terms', 'Market · Regular session · DAY'],
    ['Proposed trade date', formatCalendarDate(result.proposed_trade_date)],
    ['Plan portfolio as of', formatEasternInstant(props.run.as_of)],
    [
      'Frozen quote time / status',
      `${formatEasternInstant(result.quote_as_of, 'second')} · ${result.quote_status ?? 'Not provided'}`,
    ],
    ['Estimated price per share', formatUsdDetail(result.estimated_unit_price_usd)],
    [
      result.side === 'BUY' ? 'Estimated cost before fees' : 'Estimated proceeds before fees',
      formatUsdDetail(result.estimated_notional_usd),
    ],
    ['Fees', 'Unknown'],
    ...(result.side === 'BUY'
      ? [
          ['Funding source', 'Opening settled cash; no sale proceeds needed'],
          ['Opening investable cash', formatUsdDetail(result.cash_usd)],
          ['Opening settled buying power', formatUsdDetail(result.settled_buying_power_usd)],
        ]
      : [['Planned gain / loss', formatUsdDetail(result.estimated_gain_usd, undefined, true)]]),
  ];
});
const reviewWashNotices = computed(() => [
  ...new Map(
    props.run.groups.flatMap((group) =>
      (group.wash_history_reviews ?? [])
        .filter(
          (notice) =>
            notice.side === review.value?.result?.side && notice.leg_id === review.value?.legId,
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

function lotLabel(count: number): string {
  return `${count} SELL ${count === 1 ? 'lot' : 'lots'}`;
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

<style scoped>
.order-grid,
.order-evidence {
  overflow-wrap: anywhere;
}

.order-grid {
  display: grid;
  align-items: center;
  column-gap: 0.5rem;
  font-variant-numeric: tabular-nums;
}

.order-head {
  display: none;
}

.narrow-label {
  display: block;
  color: var(--muted-foreground);
  font-size: 0.75rem;
  font-weight: 400;
}

.lot-table :is(th, td) {
  font-weight: 400;
  text-align: start;
}

.lot-table tbody tr {
  border-top: 1px solid var(--border);
}

@container (width >= 680px) {
  .order-grid {
    grid-template-columns:
      minmax(0, 1fr) minmax(0, 1.1fr) minmax(0, 0.8fr) minmax(0, 1fr) minmax(0, 1fr)
      minmax(0, 1.15fr);
    padding-inline: 0.75rem;
  }

  .order-grid > :nth-child(n + 3),
  .lot-table :is(th, td):nth-child(n + 4) {
    text-align: end;
  }

  .order-head {
    position: sticky;
    z-index: 1;
    top: 0;
    display: grid;
    min-height: 2.25rem;
  }

  .order-row {
    min-height: 2.75rem;
    padding-block: 0.25rem;
  }

  .order-report :deep(:focus-visible) {
    scroll-margin-block: 2.75rem;
  }

  .lot-table :is(th, td) {
    padding: 0.5625rem 0.25rem;
    vertical-align: baseline;
  }

  .order-shares .narrow-label,
  .order-gain .narrow-label,
  .lot-table .narrow-label {
    display: none;
  }
}

@container (width < 680px) {
  .order-row .narrow-label,
  .lot-table tbody th .narrow-label {
    display: inline;
    margin-inline-end: 0.25rem;
  }

  .order-row {
    grid-template-areas: 'side security value' 'shares lots gain';
    grid-template-columns: minmax(0, 1fr) minmax(0, 1fr) minmax(0, 1.25fr);
    padding-block: 0.5rem;
    row-gap: 0.125rem;
  }

  .order-side {
    grid-area: side;
  }
  .order-security {
    grid-area: security;
  }
  .order-lots {
    grid-area: lots;
  }
  .order-shares {
    grid-area: shares;
  }
  .order-value {
    grid-area: value;
    font-weight: 600;
  }
  .order-gain {
    grid-area: gain;
  }

  .order-value,
  .order-gain {
    text-align: end;
  }

  .order-row > [aria-hidden='true'],
  .order-lots > [aria-hidden='true'] {
    display: none;
  }

  .lot-table,
  .lot-table tbody {
    display: block;
  }

  .lot-head {
    position: absolute;
    width: 1px;
    height: 1px;
    overflow: hidden;
    clip-path: inset(50%);
  }

  .lot-table tbody tr {
    display: grid;
    grid-template-columns: repeat(2, minmax(0, 1fr));
    gap: 0.25rem 0.5rem;
    padding-block: 0.5rem;
  }

  .lot-table tbody th {
    grid-column: 1 / -1;
    font-weight: 600;
  }
}
</style>
