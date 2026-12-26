<template>
  <Dialog :open="true" @update:open="(open) => !open && emit('dismiss')">
    <DialogContent
      :show-close-button="false"
      class="max-h-[calc(100dvh_-_2rem)] overflow-y-auto overscroll-contain wrap-anywhere"
      @open-auto-focus="focusHeading"
      @close-auto-focus.prevent
    >
      <DialogHeader>
        <DialogTitle tabindex="-1"
          >Preview only · {{ review.side }} {{ review.ticker }}</DialogTitle
        >
        <DialogDescription
          >Managed E*TRADE account · {{ review.shares }} shares. No order was sent. Placement is
          disabled.</DialogDescription
        >
      </DialogHeader>

      <dl class="m-0 grid gap-3 text-sm tabular-nums sm:grid-cols-2">
        <div v-for="[label, value] in facts" :key="label">
          <dt class="text-xs text-muted-foreground">{{ label }}</dt>
          <dd class="m-0 font-medium">{{ value }}</dd>
        </div>
      </dl>
      <p class="m-0 text-sm">
        <strong>Opening prices may differ.</strong> The last trade can be a prior-session mark and
        is not an executable price. The preview does not confirm settlement, wash-sale clearance, or
        available cash or shares net of holds. It reserves nothing.
      </p>
      <slot />
      <details class="text-sm">
        <summary class="cursor-pointer font-medium">Preflight observations</summary>
        <dl class="mt-2 grid gap-2 tabular-nums sm:grid-cols-2">
          <div v-for="[label, value] in observations" :key="label">
            <dt class="text-xs text-muted-foreground">{{ label }}</dt>
            <dd class="m-0">{{ value }}</dd>
          </div>
        </dl>
        <p v-if="review.side === 'BUY'" class="mt-2 mb-0">
          Holds may already affect either balance. They are not deducted again. Unsettled cash is
          not funding.
        </p>
      </details>
      <p v-if="quoteChanged" class="m-0 text-sm">
        The reported last trade differs from the frozen plan price of
        {{ formatUsdDetail(review.estimated_unit_price_usd) }} per share. The plan and order
        instructions are unchanged.
      </p>
      <p
        v-if="
          executionDate !== 'Date unconfirmed' &&
          broker.execution_date !== review.proposed_trade_date
        "
        class="m-0 text-sm"
      >
        The broker’s date differs from the proposed date ({{
          formatCalendarDate(review.proposed_trade_date)
        }}). Planned gains, holding periods and wash conditions are not confirmed for the broker’s
        date.
      </p>

      <section v-if="review.side === 'SELL'" class="text-sm">
        <h3 class="m-0 font-semibold">Specific-lot allocation</h3>
        <div class="mt-1 grid gap-3 sm:grid-cols-2">
          <div>
            <p class="m-0 text-muted-foreground">Planned lots</p>
            <ul class="m-0 list-disc ps-5 tabular-nums">
              <li v-for="lot in review.lots" :key="lot.lot_id">
                Lot <span class="font-mono">{{ lot.lot_id }}</span> · {{ lot.shares }} shares
              </li>
            </ul>
          </div>
          <div>
            <p class="m-0 text-muted-foreground">Lots reported by E*TRADE</p>
            <ul v-if="broker.echoed_lots?.length" class="m-0 list-disc ps-5 tabular-nums">
              <li v-for="(lot, index) in broker.echoed_lots" :key="index">
                Lot <span class="font-mono">{{ lot.lot_id }}</span> · {{ lot.shares }} shares
              </li>
            </ul>
            <p v-else class="m-0">Not provided</p>
          </div>
        </div>
        <p class="mt-1 mb-0">Even a matching preview does not guarantee final lot attribution.</p>
      </section>

      <Alert
        v-if="lotDiscrepancy || preview.blockers.length || broker.blockers.length"
        variant="destructive"
      >
        <AlertTitle>Placement blockers</AlertTitle>
        <AlertDescription>
          <ul class="m-0 list-disc ps-5">
            <li v-if="lotDiscrepancy">{{ lotDiscrepancy }}</li>
            <li v-for="(blocker, index) in preview.blockers" :key="`app-${index}`">
              App checks: {{ blocker }}
            </li>
            <li v-for="(blocker, index) in broker.blockers" :key="`broker-${index}`">
              Broker evidence: {{ blocker }}
            </li>
          </ul>
        </AlertDescription>
      </Alert>
      <section class="text-sm">
        <h3 class="m-0 font-semibold">Broker messages</h3>
        <ul v-if="broker.messages.length" class="m-0 list-disc ps-5">
          <li v-for="(message, index) in broker.messages" :key="index">{{ message }}</li>
        </ul>
        <p v-else class="m-0">None reported</p>
      </section>
      <section v-if="broker.disclosures.length" class="text-sm">
        <h3 class="m-0 font-semibold">Broker disclosures</h3>
        <ul class="m-0 list-disc ps-5">
          <li v-for="(disclosure, index) in broker.disclosures" :key="index">{{ disclosure }}</li>
        </ul>
      </section>

      <div class="text-sm">
        <p v-if="remainingSeconds !== null && remainingSeconds > 0" class="m-0 tabular-nums">
          Local preview deadline in {{ Math.floor(remainingSeconds / 60) }}:{{
            String(remainingSeconds % 60).padStart(2, '0')
          }}.
        </p>
        <p v-if="remainingSeconds !== null && !brokerTimeVerified" class="m-0">
          Broker preview time is unverified. The local deadline is an upper bound, not a broker
          expiry.
        </p>
        <p role="status" class="m-0">
          <template v-if="remainingSeconds === 0"
            >Local preview deadline reached. Return to the order and request a fresh preview. This
            is not an order expiry.</template
          >
          <template v-else-if="remainingSeconds === null"
            >Preview deadline unconfirmed. This preview cannot be treated as current.</template
          >
        </p>
      </div>
      <DialogFooter>
        <DialogClose as-child>
          <Button type="button" variant="outline">Back to order</Button>
        </DialogClose>
      </DialogFooter>
    </DialogContent>
  </Dialog>
</template>

<script setup lang="ts">
import { computed, onMounted, onScopeDispose, ref } from 'vue';
import { Alert, AlertDescription, AlertTitle } from '@/components/ui/alert';
import { Button } from '@/components/ui/button';
import {
  Dialog,
  DialogClose,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from '@/components/ui/dialog';
import { sameOrderLots } from '@/composables/useOrderReview';
import { compareReportedUsd } from '@/pages/recommendations-state';
import type { OrderPreviewResponse } from '@/types/api';
import { formatCalendarDate, formatEasternInstant } from '@/utils/date-display';
import { formatUsdDetail } from '@/utils/display-values';

const props = defineProps<{ preview: OrderPreviewResponse }>();
const emit = defineEmits<{ dismiss: [] }>();
const review = computed(() => props.preview.review);
const broker = computed(() => props.preview.broker);
function focusHeading(event: Event) {
  const heading = (event.target as HTMLElement).querySelector<HTMLElement>(
    '[data-slot="dialog-title"]',
  );
  if (heading) {
    event.preventDefault();
    heading.focus();
  }
}
const executionDate = computed(() => {
  const date = formatCalendarDate(broker.value.execution_date);
  return date === 'Unavailable' ? 'Date unconfirmed' : date;
});
const quoteChanged = computed(() => {
  const comparison = compareReportedUsd(
    props.preview.last_trade_usd,
    review.value.estimated_unit_price_usd,
  );
  return comparison !== null && comparison !== 0;
});
const lotDiscrepancy = computed(() => {
  if (review.value.side !== 'SELL') return null;
  if (!broker.value.echoed_lots?.length)
    return 'E*TRADE did not confirm the planned lot selection.';
  if (!sameOrderLots(review.value.lots, broker.value.echoed_lots))
    return 'The broker-reported lots or shares differ from the planned allocation.';
  return null;
});
const brokerTimeVerified = computed(() => {
  const time = broker.value.preview_time;
  return Boolean(
    time &&
    formatEasternInstant(time) !== 'Unavailable' &&
    Date.parse(time) <= Date.parse(props.preview.observed_at),
  );
});
const observations = computed(() => {
  const p = props.preview;
  return [
    ['Orders checked', formatEasternInstant(p.orders_observed_at ?? null, 'second')],
    ['Quote received', formatEasternInstant(p.quote_observed_at ?? null, 'second')],
    ...(review.value.side === 'SELL'
      ? [['Lots checked', formatEasternInstant(p.lots_observed_at ?? null, 'second')]]
      : [
          ['Balances received', formatEasternInstant(p.balance_observed_at ?? null, 'second')],
          ['Broker balance time', formatEasternInstant(p.balance_as_of ?? null, 'second')],
          ['Cash for open orders', formatUsdDetail(p.open_order_cash_usd ?? null)],
          ['Withheld purchase power', formatUsdDetail(p.withheld_purchase_power_usd ?? null)],
          ['Unsettled cash', formatUsdDetail(p.unsettled_cash_usd ?? null)],
          ['Cash call', formatUsdDetail(p.cash_call_usd ?? null)],
        ]),
  ];
});
const facts = computed(() => [
  ['Order type', 'Market'],
  ['Session', 'Regular session'],
  ['Unfilled portion expires', 'At session close (DAY)'],
  ['Broker execution date', executionDate.value],
  [
    'Last trade / quote status',
    `${formatUsdDetail(props.preview.last_trade_usd)} · ${props.preview.quote_status ?? 'Not provided'}`,
  ],
  ['Quote time', formatEasternInstant(props.preview.quote_as_of, 'second')],
  ['Estimated order value', formatUsdDetail(broker.value.estimated_order_value_usd)],
  ['Estimated commission', formatUsdDetail(broker.value.estimated_commission_usd)],
  ['Estimated fees', formatUsdDetail(broker.value.estimated_fees_usd)],
  [
    review.value.side === 'SELL' ? 'Estimated net credit' : 'Estimated net debit',
    formatUsdDetail(broker.value.estimated_net_usd),
  ],
  ...(review.value.side === 'SELL'
    ? [['Planned gain / loss', formatUsdDetail(review.value.estimated_gain_usd, undefined, true)]]
    : [
        ['Observed investable cash', formatUsdDetail(props.preview.investable_cash_usd)],
        ['Observed settled buying power', formatUsdDetail(props.preview.settled_buying_power_usd)],
      ]),
  ['Preview received', formatEasternInstant(props.preview.observed_at, 'second')],
  ['Broker preview time', formatEasternInstant(broker.value.preview_time, 'second')],
  [
    brokerTimeVerified.value ? 'Local preview deadline' : 'Local preview deadline (upper bound)',
    formatEasternInstant(props.preview.expires_at, 'second'),
  ],
]);
const deadline = computed(() => {
  const value = props.preview.expires_at;
  return value && formatEasternInstant(value) !== 'Unavailable' ? Date.parse(value) : null;
});
const startedAt = performance.now();
const initialNow = Math.max(Date.now(), Date.parse(props.preview.observed_at) || 0);
const now = ref(initialNow);
const remainingSeconds = computed(() =>
  deadline.value === null ? null : Math.max(0, Math.ceil((deadline.value - now.value) / 1000)),
);
let timer: ReturnType<typeof setInterval> | undefined;
onMounted(() => {
  if (!remainingSeconds.value) return;
  timer = setInterval(() => {
    now.value = Math.max(now.value, Date.now(), initialNow + performance.now() - startedAt);
    if (remainingSeconds.value === 0) clearInterval(timer);
  }, 1000);
});
onScopeDispose(() => clearInterval(timer));
</script>
