<template>
  <section
    aria-labelledby="broker-orders"
    class="my-3 grid min-w-0 gap-2 rounded-md border p-3 text-sm wrap-anywhere"
  >
    <div class="flex flex-wrap items-center justify-between gap-2">
      <div>
        <h2 id="broker-orders" class="font-semibold">E*TRADE orders</h2>
        <p class="text-muted-foreground">
          Read only · Checking orders does not refresh your portfolio.
        </p>
      </div>
      <Button
        type="button"
        variant="outline"
        size="sm"
        :disabled="store.pending"
        @click="store.check()"
      >
        {{ store.pending ? 'Checking…' : 'Check orders' }}
      </Button>
    </div>
    <ApiActionError :error="store.error" title="Order check failed" />
    <div v-if="store.latest" role="status">
      <strong v-if="store.error">Stale results · </strong>Last successful check:
      {{ formatEasternInstant(store.latest.observed_at) }}
      <p v-if="!store.latest.orders.length">
        No orders returned. This does not confirm a fill or cancellation.
      </p>
      <p v-else>Acceptance is not a fill. Lot assignment and settlement are separate.</p>
      <p v-for="(message, index) in store.latest.messages" :key="index">{{ message }}</p>
    </div>
    <details
      v-for="{ order, seen, presentInLatest } in store.observations"
      :key="order.order_id"
      class="border-t pt-2"
    >
      <summary class="cursor-pointer font-medium">
        {{ instrumentPrefix(order) }}
        {{ order.order_type }} · Order {{ order.order_id }}
        <span v-if="order.details.length === 1 && order.details[0]">
          · {{ statusLabel(order.details[0].status) }}
        </span>
        <span v-else> · {{ order.details.length }} details</span>
        <span v-for="notice in summaryNotices(order)" :key="notice"> · {{ notice }}</span>
        <span v-if="!presentInLatest">
          — Not returned on last check · {{ formatEasternInstant(seen) }}</span
        >
      </summary>
      <p v-for="(message, index) in order.messages" :key="index" class="mt-2">{{ message }}</p>
      <div v-for="(detail, index) in order.details" :key="index" class="mt-2 grid gap-1">
        <strong v-if="order.details.length > 1">{{ statusLabel(detail.status) }}</strong>
        <div
          v-for="(leg, legIndex) in detail.legs"
          :key="legIndex"
          class="flex flex-wrap gap-x-4 tabular-nums"
        >
          <span v-if="order.details.length > 1 || detail.legs.length > 1"
            >{{ leg.action }} {{ leg.symbol }} ({{ leg.security_type }})</span
          >
          <span
            v-if="(order.details.length > 1 || detail.legs.length > 1) && leg.progress !== 'Filled'"
            >{{ leg.progress }}</span
          >
          <span
            >Filled: {{ leg.filled ?? 'Unknown' }} of {{ leg.ordered ?? 'Unknown' }} ordered</span
          >
          <span v-if="leg.average_price">Average price: {{ leg.average_price }}</span>
        </div>
        <p v-for="(message, messageIndex) in detail.messages" :key="messageIndex">{{ message }}</p>
      </div>
    </details>
    <form
      class="flex flex-wrap items-end gap-2 border-t pt-3"
      @submit.prevent="store.inspect(ticker)"
    >
      <label class="grid gap-1 font-medium">
        Held ticker
        <Input v-model="ticker" maxlength="32" required :disabled="store.inspecting" />
      </label>
      <Button
        variant="outline"
        size="sm"
        type="submit"
        :disabled="store.inspecting || !ticker.trim()"
      >
        {{ store.inspecting ? 'Checking…' : 'Check lots & open orders' }}
      </Button>
    </form>
    <ApiActionError :error="store.positionError" title="Position check failed" />
    <div v-if="store.position" class="grid gap-2 tabular-nums">
      <p role="status">
        <strong v-if="store.positionError">Stale results · </strong>
        <strong>{{ store.position.ticker }} · Position {{ store.position.position_id }}</strong> ·
        {{ store.position.position_quantity }} shares as of
        {{ formatEasternInstant(store.position.position_as_of) }}
      </p>
      <p>Lots checked {{ formatEasternInstant(store.position.lots_observed_at) }}</p>
      <ul>
        <li v-for="lot in store.position.lots" :key="lot.lot_id">
          Lot {{ lot.lot_id }} · Acquired {{ lot.acquired_date }} · {{ lot.remaining }} remaining
        </li>
      </ul>
      <p>
        Open or unresolved orders checked
        {{ formatEasternInstant(store.position.open_orders.observed_at) }}
      </p>
      <p v-for="(message, index) in store.position.open_orders.messages" :key="index">
        {{ message }}
      </p>
      <p v-if="!store.position.open_orders.orders.length">None returned for this ticker.</p>
      <div v-for="order in store.position.open_orders.orders" :key="order.order_id">
        <p v-for="(message, index) in order.messages" :key="index">{{ message }}</p>
        <div v-for="(detail, index) in order.details" :key="index">
          <p v-for="(leg, i) in detail.legs" :key="i">
            Order {{ order.order_id }} · {{ statusLabel(detail.status) }} · {{ leg.action }}
            {{ leg.symbol }} · Filled {{ leg.filled ?? 'Unknown' }} of
            {{ leg.ordered ?? 'Unknown' }} ordered · {{ leg.progress }}
            <span v-if="leg.average_price !== null"> · Average price: {{ leg.average_price }}</span>
          </p>
          <p v-for="(message, i) in detail.messages" :key="i">{{ message }}</p>
        </div>
      </div>
      <p class="text-muted-foreground">
        Lot holds and executable shares are unknown. Remaining shares are not clearance to sell.
        Verify allocations at E*TRADE.
      </p>
    </div>
  </section>
</template>

<script setup lang="ts">
import { ref } from 'vue';
import { Input } from '@/components/ui/input';
import ApiActionError from '@/components/ApiActionError.vue';
import { Button } from '@/components/ui/button';
import { useOrderInspection } from '@/stores/order-inspection';
import type { BrokerOrder } from '@/types/api';
import { formatEasternInstant } from '@/utils/date-display';

const ticker = ref('');
const store = useOrderInspection();
const statuses = new Map([
  ['ACCEPTED', 'Accepted'],
  ['OPEN', 'Open'],
  ['CANCEL_REQUESTED', 'Cancellation requested — not confirmed'],
  ['EXECUTED', 'Executed'],
  ['CANCELLED', 'Cancelled'],
  ['EXPIRED', 'Expired'],
  ['REJECTED', 'Rejected'],
  ['INDIVIDUAL_FILLS', 'Individual fills — final status unknown'],
]);

function instrumentPrefix(order: BrokerOrder) {
  const legs = order.details[0]?.legs;
  const leg = legs?.[0];
  if (order.details.length !== 1 || legs?.length !== 1 || !leg) return '';
  const type = leg.security_type === order.order_type ? '' : ` (${leg.security_type})`;
  return `${leg.action} ${leg.symbol}${type} · `;
}

function summaryNotices(order: BrokerOrder) {
  const notices = new Set<string>();
  const messages = [...order.messages];
  for (const detail of order.details) {
    messages.push(...detail.messages);
    for (const leg of detail.legs) {
      if (leg.progress !== 'Filled' && leg.progress !== 'No fills reported')
        notices.add(leg.progress);
    }
  }
  if (messages.some((message) => message.startsWith('ERROR '))) notices.add('Broker error');
  else if (messages.some((message) => message.startsWith('WARNING ')))
    notices.add('Broker warning');
  else if (messages.length) notices.add('Broker message');
  return notices;
}

function statusLabel(status: string) {
  return statuses.get(status) ?? `Unknown status (${status})`;
}
</script>
