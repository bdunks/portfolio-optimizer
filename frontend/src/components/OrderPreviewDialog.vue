<template>
  <Dialog :open="true" @update:open="(open) => !open && emit('dismiss')">
    <DialogContent
      :show-close-button="false"
      class="max-w-4xl grid-cols-1 overscroll-contain wrap-anywhere p-4 sm:p-6"
      @open-auto-focus="focusHeading"
      @close-auto-focus.prevent
    >
      <DialogHeader class="text-start">
        <div class="flex flex-wrap items-center justify-between gap-2">
          <DialogTitle tabindex="-1"
            >E*TRADE preview · {{ review.side }} {{ review.shares }}
            {{ review.ticker }}</DialogTitle
          >
          <span
            v-if="remainingSeconds"
            class="flex items-center gap-1.5 text-xs text-muted-foreground tabular-nums"
          >
            <Clock aria-hidden="true" class="size-4" /> Preview expires in
            {{ Math.floor(remainingSeconds / 60) }}:{{
              String(remainingSeconds % 60).padStart(2, '0')
            }}
          </span>
        </div>
        <DialogDescription
          >Managed E*TRADE account · Market · Regular session · Good for day</DialogDescription
        >
      </DialogHeader>

      <Alert v-if="!remainingSeconds" class="sticky top-0 z-10">
        <AlertTitle
          >{{ remainingSeconds === 0 ? 'Preview expired' : 'Preview deadline unconfirmed' }} · No
          order sent</AlertTitle
        >
        <AlertDescription>
          <div class="flex w-full flex-wrap items-center justify-between gap-2">
            <span
              >Refresh the estimate for the same {{ sell ? 'shares and lots' : 'shares' }}.</span
            >
            <Button type="button" :disabled="pending" @click="emit('refresh')">
              <RefreshCw
                aria-hidden="true"
                data-icon="inline-start"
                :class="{ 'motion-safe:animate-spin': pending }"
              />
              {{ pending ? 'Refreshing…' : 'Refresh preview' }}
            </Button>
          </div>
        </AlertDescription>
      </Alert>
      <ApiActionError :error="error ?? null" title="Could not refresh preview" />
      <Alert v-if="blockers.length" variant="destructive">
        <AlertTitle>Placement blockers</AlertTitle>
        <AlertDescription>
          <ul class="m-0 list-disc ps-5">
            <li v-for="(blocker, index) in blockers" :key="index">{{ blocker }}</li>
          </ul>
        </AlertDescription>
      </Alert>

      <dl
        class="m-0 grid grid-cols-2 gap-3 rounded-md bg-muted/60 p-3 text-sm tabular-nums"
        :class="sell ? 'sm:grid-cols-4' : 'sm:grid-cols-3'"
      >
        <div>
          <dt class="text-xs text-muted-foreground">{{ sell ? 'Est. proceeds' : 'Est. cost' }}</dt>
          <dd class="m-0 text-lg font-semibold">{{ formatUsd(estimate, 'Not reported') }}</dd>
        </div>
        <div v-if="sell">
          <dt class="text-xs text-muted-foreground">Plan gain / loss</dt>
          <dd
            class="m-0 text-lg font-semibold"
            :class="{ 'text-negative': isNegativeExactUsd(review.estimated_gain_usd) === true }"
          >
            {{ formatSignedUsd(review.estimated_gain_usd) }}
          </dd>
        </div>
        <div>
          <dt class="text-xs text-muted-foreground">Commission</dt>
          <dd class="m-0 font-medium">
            {{ formatUsd(broker.estimated_commission_usd, 'Not reported') }}
          </dd>
        </div>
        <div>
          <dt class="text-xs text-muted-foreground">Other fees</dt>
          <dd class="m-0 font-medium">
            {{ formatUsd(broker.estimated_fees_usd, 'Not reported') }}
          </dd>
        </div>
      </dl>

      <OrderLotTable v-if="sell" :leg="leg">
        <template #context>
          <p class="m-0 text-xs text-muted-foreground">
            Requested lots from the saved plan.
            {{
              broker.echoed_lots?.length
                ? 'Final lot assignment is not verified.'
                : 'E*TRADE did not return lot details in this preview.'
            }}
          </p>
        </template>
      </OrderLotTable>
      <section v-else class="grid gap-2">
        <h3 class="m-0 text-sm font-semibold">Funding at plan</h3>
        <dl class="m-0 grid grid-cols-2 gap-3 text-sm tabular-nums">
          <div>
            <dt class="text-xs text-muted-foreground">Investable cash</dt>
            <dd class="m-0 font-medium">{{ formatUsd(review.cash_usd) }}</dd>
          </div>
          <div>
            <dt class="text-xs text-muted-foreground">Settled buying power</dt>
            <dd class="m-0 font-medium">{{ formatUsd(review.settled_buying_power_usd) }}</dd>
          </div>
        </dl>
        <slot name="funding" />
        <p class="m-0 text-sm">
          Check current buying power at E*TRADE. A submitted sale is not a fill.
        </p>
      </section>

      <div class="divide-y border-y text-sm">
        <details class="py-2">
          <summary class="cursor-pointer font-medium">
            {{ sell ? 'Plan & tax details' : 'Plan details' }} ·
            {{ formatCalendarDate(review.proposed_trade_date) }}
          </summary>
          <div class="mt-2 grid gap-2 text-xs text-muted-foreground">
            <p class="m-0">
              Plan estimate: {{ formatUsdDetail(review.estimated_notional_usd) }} at
              {{ formatUsdDetail(review.estimated_unit_price_usd) }}/share before fees. Portfolio as
              of {{ formatEasternInstant(asOf) }}. Quote:
              {{ formatEasternInstant(review.quote_as_of, 'second') }} ·
              {{ review.quote_status ?? 'Not provided' }}.
            </p>
            <p class="m-0">
              Check current funds, holdings, open orders and tax or wash-sale effects yourself. The
              app does not recheck them.
            </p>
            <slot />
            <ul v-if="sell" class="m-0 list-disc ps-5">
              <li v-for="lot in review.lots" :key="lot.lot_id">
                Broker lot {{ lot.lot_id }} · {{ lot.shares }} shares
              </li>
            </ul>
          </div>
        </details>
        <details class="py-2">
          <summary class="cursor-pointer font-medium">
            E*TRADE details · Messages ({{ broker.messages.length }}) · Disclosures ({{
              broker.disclosures.length
            }})
          </summary>
          <dl class="my-2 grid gap-2 text-xs tabular-nums sm:grid-cols-2">
            <div v-for="[label, value] in facts" :key="label">
              <dt class="text-muted-foreground">{{ label }}</dt>
              <dd class="m-0">{{ value }}</dd>
            </div>
          </dl>
          <p v-if="sell" class="text-xs">
            Negative broker estimates indicate a credit, not a loss.
          </p>
          <ul
            v-if="broker.messages.length || broker.disclosures.length"
            class="my-1 list-disc ps-5 text-xs"
          >
            <li
              v-for="(message, index) in [...broker.messages, ...broker.disclosures]"
              :key="index"
            >
              {{ message }}
            </li>
          </ul>
        </details>
      </div>
      <DialogFooter class="items-center">
        <p class="m-0 me-auto text-xs text-muted-foreground" role="status">
          {{
            canPlace
              ? 'Market prices may change, including at the open. Only Place sends this order to E*TRADE.'
              : 'No order sent.'
          }}
        </p>
        <DialogClose as-child
          ><Button type="button" variant="outline">Back to orders</Button></DialogClose
        >
        <Button v-if="canPlace" type="button" @click="emit('place')"
          >Place {{ review.side }} {{ review.shares }} {{ review.ticker }}</Button
        >
      </DialogFooter>
    </DialogContent>
  </Dialog>
</template>

<script setup lang="ts">
import { Clock, RefreshCw } from '@lucide/vue';
import { computed, onMounted, ref, watch } from 'vue';
import ApiActionError from '@/components/ApiActionError.vue';
import OrderLotTable from '@/components/OrderLotTable.vue';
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
import type { ApiError } from '@/services/api';
import type { OrderPreviewResponse, RecommendationLegResponse } from '@/types/api';
import { formatCalendarDate, formatEasternInstant } from '@/utils/date-display';
import { formatSignedUsd, formatUsd, formatUsdDetail } from '@/utils/display-values';
import { isNegativeExactUsd } from '@/utils/exact-usd';

const props = defineProps<{
  preview: OrderPreviewResponse;
  leg: RecommendationLegResponse;
  asOf: string;
  pending?: boolean;
  error?: ApiError | null;
}>();
const emit = defineEmits<{ dismiss: []; place: []; refresh: [] }>();
const review = computed(() => props.preview.review);
const broker = computed(() => props.preview.broker);
const sell = computed(() => review.value.side === 'SELL');
const estimate = computed(() => {
  const value = broker.value.estimated_total_usd ?? broker.value.estimated_order_value_usd;
  return sell.value ? value?.replace(/^-/, '') : value;
});
const blockers = computed(() => [...props.preview.blockers, ...broker.value.blockers]);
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
  ['Broker execution date', executionDate.value],
  ['Estimated order value', formatUsdDetail(broker.value.estimated_order_value_usd)],
  ['Estimated total', formatUsdDetail(broker.value.estimated_total_usd)],
  ['Preview received', formatEasternInstant(props.preview.observed_at, 'second')],
  ['Broker preview time', formatEasternInstant(broker.value.preview_time, 'second')],
  ['Submit by', formatEasternInstant(props.preview.expires_at, 'second')],
]);
const deadline = computed(() => {
  const value = props.preview.expires_at;
  return value && formatEasternInstant(value) !== 'Unavailable' ? Date.parse(value) : null;
});
const now = ref(Math.max(Date.now(), Date.parse(props.preview.observed_at) || 0));
const remainingSeconds = computed(() =>
  deadline.value === null ? null : Math.max(0, Math.ceil((deadline.value - now.value) / 1000)),
);
const canPlace = computed(
  () =>
    props.preview.approval_token &&
    remainingSeconds.value &&
    !props.pending &&
    !props.error &&
    !blockers.value.length,
);
onMounted(() => {
  watch(
    () => props.preview,
    (preview, _, onCleanup) => {
      const startedAt = performance.now();
      const initialNow = Math.max(Date.now(), Date.parse(preview.observed_at) || 0);
      now.value = initialNow;
      if (!remainingSeconds.value) return;
      const timer = setInterval(() => {
        now.value = Math.max(now.value, Date.now(), initialNow + performance.now() - startedAt);
        if (remainingSeconds.value === 0) clearInterval(timer);
      }, 1000);
      onCleanup(() => clearInterval(timer));
    },
    { immediate: true },
  );
});
</script>
