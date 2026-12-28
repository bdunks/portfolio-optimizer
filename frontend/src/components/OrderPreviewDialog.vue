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
          >{{ preview.approval_token ? 'Review order' : 'Preview only' }} · {{ review.side }}
          {{ review.ticker }}</DialogTitle
        >
        <DialogDescription
          >Managed E*TRADE account · {{ review.shares }} shares.
          {{
            preview.approval_token
              ? 'Place sends this order to E*TRADE.'
              : 'No order was sent. Placement is disabled.'
          }}</DialogDescription
        >
      </DialogHeader>

      <dl class="m-0 grid gap-3 text-sm tabular-nums sm:grid-cols-2">
        <div v-for="[label, value] in facts" :key="label">
          <dt class="text-xs text-muted-foreground">{{ label }}</dt>
          <dd class="m-0 font-medium">{{ value }}</dd>
        </div>
      </dl>
      <p class="m-0 text-sm text-muted-foreground">
        Market prices can change. Check current funds, holdings, open orders and tax or wash-sale
        effects yourself. The app does not recheck them.
        <template v-if="review.side === 'SELL'">
          Negative order estimates indicate a credit, not a loss.
        </template>
      </p>
      <slot />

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
            <p v-else class="m-0">{{ broker.echoed_lots ? 'No lots selected' : 'Not provided' }}</p>
          </div>
        </div>
      </section>

      <Alert v-if="preview.blockers.length || broker.blockers.length" variant="destructive">
        <AlertTitle>Placement blockers</AlertTitle>
        <AlertDescription>
          <ul class="m-0 list-disc ps-5">
            <li v-for="(blocker, index) in [...preview.blockers, ...broker.blockers]" :key="index">
              {{ blocker }}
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
        <Button
          v-if="
            preview.approval_token &&
            remainingSeconds &&
            remainingSeconds > 0 &&
            !preview.blockers.length &&
            !broker.blockers.length
          "
          type="button"
          @click="emit('place')"
          >Place {{ review.side }} {{ review.shares }} {{ review.ticker }}</Button
        >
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
import type { OrderPreviewResponse } from '@/types/api';
import { formatCalendarDate, formatEasternInstant } from '@/utils/date-display';
import { formatUsdDetail } from '@/utils/display-values';

const props = defineProps<{ preview: OrderPreviewResponse }>();
const emit = defineEmits<{ dismiss: []; place: [] }>();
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
const facts = computed(() => [
  ['Order type', 'Market'],
  ['Session', 'Regular session'],
  ['Unfilled portion expires', 'At session close (DAY)'],
  ['Broker execution date', executionDate.value],
  ['Plan date', formatCalendarDate(review.value.proposed_trade_date)],
  ['Estimated order value', formatUsdDetail(broker.value.estimated_order_value_usd)],
  ['Estimated commission', formatUsdDetail(broker.value.estimated_commission_usd)],
  ['Estimated fees', formatUsdDetail(broker.value.estimated_fees_usd)],
  ['Estimated total', formatUsdDetail(broker.value.estimated_total_usd ?? null)],
  ...(review.value.side === 'SELL'
    ? [['Planned gain / loss', formatUsdDetail(review.value.estimated_gain_usd, undefined, true)]]
    : []),
  ['Preview received', formatEasternInstant(props.preview.observed_at, 'second')],
  ['Broker preview time', formatEasternInstant(broker.value.preview_time, 'second')],
  ['Local preview deadline', formatEasternInstant(props.preview.expires_at, 'second')],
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
