<template>
  <section class="min-w-0 border-t pt-4" aria-labelledby="orders-title">
    <div class="flex flex-wrap items-baseline justify-between gap-x-3 gap-y-1">
      <h2 id="orders-title" class="m-0 text-base font-semibold">
        {{ showOrders ? 'Proposed orders' : 'Order tools' }}
      </h2>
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
    <section
      v-if="checklistActive"
      id="trade-checklist"
      class="my-2 rounded-md border border-border p-2"
      aria-labelledby="trade-checklist-title"
    >
      <h3 id="trade-checklist-title" class="m-0 text-sm font-semibold">
        Temporary trade checklist
      </h3>
      <p class="my-1 text-sm text-muted-foreground">
        Use the reminder boxes beside the orders and expanded SELL lots to keep your place. Checks
        do not record fills, approve trades, select groups or change accounting. They do not affect
        counting the estimate. Checks clear when you end the checklist, leave this review, clear
        Activity history or switch plans or revisions.
      </p>
    </section>
    <div v-if="showOrders" class="xl:flex xl:flex-wrap xl:items-baseline xl:gap-x-4">
      <p class="my-1 text-sm tabular-nums">
        {{ orders.length }} {{ orders.length === 1 ? 'order' : 'orders' }} · {{ sellCount }} SELL ·
        {{ orders.length - sellCount }} BUY · {{ lotCount }} SELL
        {{ lotCount === 1 ? 'lot' : 'lots' }}
      </p>
      <p class="my-1 text-xs text-muted-foreground">
        Order numbers show the plan’s funding sequence. Group priority ranks the opportunity, not
        the order to trade.
      </p>
    </div>
    <div class="my-2 flex flex-wrap items-end gap-2">
      <template v-if="showOrders">
        <div class="grid min-w-0 gap-1 xl:flex xl:items-center xl:gap-2">
          <Label for="order-ticker-search" class="xl:whitespace-nowrap">Find ticker</Label>
          <Input id="order-ticker-search" v-model="query" autocomplete="off" />
        </div>
        <Button type="button" size="sm" variant="outline" :disabled="!query" @click="clearSearch">
          Clear search
        </Button>
        <Button
          type="button"
          size="sm"
          variant="outline"
          :disabled="!visibleSales.length"
          @click="toggleVisibleSales"
        >
          {{ allVisibleOpen ? 'Collapse visible lots' : 'Expand visible lots' }}
        </Button>
      </template>
      <slot name="actions" />
    </div>
    <slot name="before-list" />
    <p v-if="showOrders" role="status" class="my-2 text-sm text-muted-foreground">
      {{ visibleOrders.length }} of {{ orders.length }} orders shown
      <template v-if="!visibleOrders.length && query.trim()">
        · No orders match this ticker. Clear search to see the full plan.</template
      >
    </p>
    <ol v-if="showOrders" class="m-0 list-none divide-y divide-border border-y border-border p-0">
      <li
        v-for="{ leg, lots, priorities } in visibleOrders"
        :key="leg.leg_id"
        class="min-w-0 py-2 text-sm"
      >
        <Collapsible
          :open="openSales.has(leg.leg_id)"
          @update:open="setSaleOpen(leg.leg_id, $event)"
        >
          <div class="grid gap-2 md:grid-cols-[12rem_1fr] md:items-start">
            <div class="min-w-0 [overflow-wrap:anywhere]">
              <span class="font-semibold"
                >#{{ leg.sequence }} · {{ leg.side }} {{ leg.ticker ?? 'Ticker unavailable' }}</span
              >
              <CollapsibleTrigger v-if="leg.side === 'SELL' && lots.length" as-child>
                <Button
                  type="button"
                  size="sm"
                  variant="outline"
                  class="mt-1 block"
                  :aria-label="`${openSales.has(leg.leg_id) ? 'Hide' : 'Show'} ${lotLabel(lots.length)} for ${leg.ticker ?? 'order'} (#${leg.sequence})`"
                  >{{ openSales.has(leg.leg_id) ? 'Hide' : 'Show' }}
                  {{ lotLabel(lots.length) }}</Button
                >
              </CollapsibleTrigger>
              <p v-else-if="leg.side === 'SELL'" class="my-1 text-xs text-muted-foreground">
                SELL lot breakdown unavailable
              </p>
            </div>
            <dl
              class="m-0 grid grid-cols-2 gap-x-3 gap-y-1 tabular-nums sm:grid-cols-3 [overflow-wrap:anywhere]"
            >
              <div>
                <dt class="text-xs text-muted-foreground">Shares</dt>
                <dd class="m-0 sm:text-right">
                  {{ leg.side === 'BUY' ? formatBuyShares(leg.shares) : leg.shares }}
                </dd>
              </div>
              <div>
                <dt class="text-xs text-muted-foreground">Estimated value</dt>
                <dd class="m-0 sm:text-right">{{ formatUsd(leg.estimated_notional_usd) }}</dd>
              </div>
              <div v-if="leg.side === 'SELL'">
                <dt class="text-xs text-muted-foreground">Estimated gain / loss</dt>
                <dd class="m-0 sm:text-right">
                  {{
                    formatSignedUsd(sumExactUsd([leg.net_st_realized_usd, leg.net_lt_realized_usd]))
                  }}
                </dd>
              </div>
              <div v-else>
                <dt class="text-xs text-muted-foreground">Estimated price per share</dt>
                <dd class="m-0 sm:text-right">
                  {{ formatUsdDetail(leg.estimated_unit_price_usd) }}
                </dd>
              </div>
            </dl>
          </div>
          <p
            v-if="run.groups.length > 1 && priorities.length"
            class="my-1 text-xs text-muted-foreground"
          >
            {{ priorities.length > 1 ? 'Shared by group priorities' : 'Group priority' }}:
            {{ priorities.join(', ') }}
          </p>
          <template v-if="leg.side === 'BUY'">
            <p
              v-if="reportedText(leg.details.sleeve_label) || reportedText(leg.details.purpose)"
              class="my-1 [overflow-wrap:anywhere]"
            >
              {{
                [reportedText(leg.details.purpose), reportedText(leg.details.sleeve_label)]
                  .filter(Boolean)
                  .join(' · ')
              }}
            </p>
            <OrderFunding :leg="leg" :run="run" :selected-legs="selectedLegs" />
            <div v-if="checklistActive" class="mt-2 flex items-start gap-2">
              <Checkbox
                :id="reminderKey(leg.leg_id)"
                :aria-label="`Reminder for BUY ${leg.ticker ?? 'ticker unavailable'} · ${formatBuyShares(leg.shares)} shares · order #${leg.sequence}`"
                :model-value="reminders.has(reminderKey(leg.leg_id))"
                @update:model-value="updateReminder(reminderKey(leg.leg_id), $event)"
              />
              <Label :for="reminderKey(leg.leg_id)">Reminder</Label>
            </div>
          </template>
          <SaleWashNotices v-else :leg="leg" :run="run" kind="blocking" />
          <CollapsibleContent
            v-if="leg.side === 'SELL'"
            class="mt-2 rounded-md border border-border p-2 [overflow-wrap:anywhere]"
          >
            <p v-if="reportedText(leg.details.purpose)" class="m-0">{{ leg.details.purpose }}</p>
            <p
              v-if="leg.estimated_unit_price_usd || run.prices_updated_at"
              class="m-0 text-muted-foreground"
            >
              <template v-if="leg.estimated_unit_price_usd"
                >Estimated price: {{ formatUsdDetail(leg.estimated_unit_price_usd) }} per
                share</template
              >
              <template v-if="run.prices_updated_at"
                ><br v-if="leg.estimated_unit_price_usd" />Frozen plan price snapshot:
                {{ formatEasternInstant(run.prices_updated_at) }}</template
              >
            </p>
            <SaleWashNotices :leg="leg" :run="run" kind="conditional" />
            <ul class="m-0 list-none divide-y divide-border p-0">
              <li v-for="lot in lots" :key="lot.broker_lot_id" class="py-2">
                <p class="m-0 font-medium">Broker lot ID: {{ lot.broker_lot_id }}</p>
                <div v-if="checklistActive" class="my-2 flex items-start gap-2">
                  <Checkbox
                    :id="reminderKey(leg.leg_id, lot.broker_lot_id)"
                    :aria-label="`Reminder for SELL ${leg.ticker ?? 'ticker unavailable'} lot ${lot.broker_lot_id} · ${lot.shares} shares · order #${leg.sequence}`"
                    :model-value="reminders.has(reminderKey(leg.leg_id, lot.broker_lot_id))"
                    @update:model-value="
                      updateReminder(reminderKey(leg.leg_id, lot.broker_lot_id), $event)
                    "
                  />
                  <Label :for="reminderKey(leg.leg_id, lot.broker_lot_id)">Reminder</Label>
                </div>
                <dl class="m-0 grid grid-cols-2 gap-x-3 gap-y-1 tabular-nums lg:grid-cols-5">
                  <div>
                    <dt class="text-xs text-muted-foreground">Shares</dt>
                    <dd class="m-0">{{ lot.shares }}</dd>
                  </div>
                  <div>
                    <dt class="text-xs text-muted-foreground">Acquired</dt>
                    <dd class="m-0">{{ formatCalendarDate(lot.acquired_date) }}</dd>
                  </div>
                  <div>
                    <dt class="text-xs text-muted-foreground">Term</dt>
                    <dd class="m-0">
                      {{ lot.st_lt === 'ST' ? 'Short-term (ST)' : 'Long-term (LT)' }}
                    </dd>
                  </div>
                  <div>
                    <dt class="text-xs text-muted-foreground">Adjusted basis per share</dt>
                    <dd class="m-0">
                      {{ formatUsdDetail(lot.adjusted_basis_usd)
                      }}<template v-if="approximateLotIds.includes(lot.broker_lot_id)">
                        · Approximate</template
                      >
                    </dd>
                  </div>
                  <div>
                    <dt class="text-xs text-muted-foreground">Estimated gain / loss</dt>
                    <dd class="m-0">{{ formatUsdDetail(lot.realized_pl_usd, undefined, true) }}</dd>
                  </div>
                </dl>
              </li>
            </ul>
            <p
              v-if="lots.some((lot) => approximateLotIds.includes(lot.broker_lot_id))"
              class="my-1 text-xs text-muted-foreground"
            >
              {{ approximateBasisNote }}
            </p>
          </CollapsibleContent>
        </Collapsible>
      </li>
    </ol>
  </section>
</template>

<script setup lang="ts">
import { computed, ref, useId, watch } from 'vue';
import { Button } from '@/components/ui/button';
import { Checkbox } from '@/components/ui/checkbox';
import { Collapsible, CollapsibleContent, CollapsibleTrigger } from '@/components/ui/collapsible';
import { Input } from '@/components/ui/input';
import { Label } from '@/components/ui/label';
import OrderFunding from '@/components/OrderFunding.vue';
import SaleWashNotices from '@/components/SaleWashNotices.vue';
import {
  approximateBasisLotIds,
  approximateBasisNote,
  canonicalLegs,
  reportedText,
} from '@/pages/recommendations-state';
import type { OptimizerRecommendationsResponse } from '@/types/api';
import { formatCalendarDate, formatEasternInstant } from '@/utils/date-display';
import {
  formatBuyShares,
  formatSignedUsd,
  formatUsd,
  formatUsdDetail,
} from '@/utils/display-values';
import { sumExactUsd } from '@/utils/exact-usd';

const props = defineProps<{
  run: OptimizerRecommendationsResponse;
  showOrders: boolean;
  enableReminders?: boolean;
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
