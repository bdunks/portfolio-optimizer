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
        :disabled="store.busy"
        @click="store.check()"
      >
        {{
          store.pending ? 'Checking…' : store.submissions?.length ? 'Check status' : 'Check orders'
        }}
      </Button>
    </div>
    <OrderSubmissions />
    <div v-if="recording" class="flex flex-wrap items-center gap-2">
      <Button
        type="button"
        size="sm"
        variant="outline"
        :disabled="store.busy"
        @click="store.recordProbe()"
      >
        {{ store.probe === 'fills' ? 'Checking…' : 'Individual fills' }}
      </Button>
      <span class="text-muted-foreground">Debug recording · Account-wide order filter</span>
      <p v-if="store.probeResult?.key === 'fills'" role="status">{{ store.probeResult.status }}</p>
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
      v-for="{ order, seen, presentInLatest, activity, activityError } in observations"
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
        <p v-if="detail.order_number">Order number {{ detail.order_number }}</p>
        <p v-if="detail.placed_at">Placed {{ formatEasternInstant(detail.placed_at) }}</p>
        <p v-if="detail.executed_at">Executed {{ formatEasternInstant(detail.executed_at) }}</p>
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
      <Button
        type="button"
        size="sm"
        variant="outline"
        class="mt-2"
        :disabled="store.busy"
        @click="store.checkActivity(order.order_id)"
      >
        {{ store.checkingActivity === order.order_id ? 'Checking…' : 'Check recent activity' }}
      </Button>
      <ApiActionError v-if="activityError" :error="activityError" title="Activity check failed" />
      <div v-if="activity" class="mt-2 grid gap-1 tabular-nums">
        <p role="status">
          <strong v-if="activityError">Stale results · </strong> Orders checked
          {{ formatEasternInstant(activity.ordersObservedAt) }} · Transactions checked
          {{ formatEasternInstant(activity.observed_at) }}
        </p>
        <p>
          {{ activity.start_date }} through {{ activity.end_date }} ·
          {{ activity.transaction_count }} account transactions ·
          {{ activity.missing_order_numbers }} without a list order number
        </p>
        <p v-if="activity.excluded_before_start">
          <strong>Incomplete coverage.</strong> E*TRADE returned
          {{ activity.excluded_before_start }} earlier transactions. They are excluded. A verified
          link does not establish complete history.
        </p>
        <p v-for="(notice, index) in activity.evidence_notices" :key="index">{{ notice }}</p>
        <p>Individual fills checked {{ formatEasternInstant(activity.fills_observed_at) }}</p>
        <ul v-if="activity.fills.length">
          <li v-for="(fill, index) in activity.fills" :key="index">
            Fill row {{ index + 1 }} · {{ fill.shares }} shares · Average price
            {{ fill.price ?? 'unknown' }} ·
            {{ fill.executed_at ? formatEasternInstant(fill.executed_at) : 'Time unknown' }}
          </li>
        </ul>
        <p v-if="activity.fill_status === 'pending'">Fill reconciliation pending.</p>
        <p v-else-if="activity.fill_status === 'conflict'">
          <strong>Conflicting fill evidence. Verify at E*TRADE.</strong>
        </p>
        <p v-else>Fill quantities agree with the cumulative order quantity.</p>
        <p>
          Order filled: {{ activity.cumulative_shares ?? 'unknown' }} · Fill row total:
          {{ activity.fill_total ?? 'unknown' }} · Verified linked list quantity:
          {{ activity.linked_shares ?? 'pending' }}
        </p>
        <p
          v-if="
            activity.linked_shares &&
            activity.cumulative_shares &&
            activity.linked_shares !== activity.cumulative_shares
          "
        >
          Linked transactions differ from the cumulative fill. Verify at E*TRADE.
        </p>
        <p v-if="!activity.comparisons.length">
          Link pending. Missing or delayed activity does not rule out a fill.
        </p>
        <div
          v-for="row in [...activity.comparisons, ...activity.unlinked_trades]"
          :key="row.transaction_id"
        >
          <strong>{{
            row.comparison === 'verified'
              ? 'Verified order link · Transaction detail order number matches order ID'
              : row.comparison === 'unlinked'
                ? 'Unlinked account activity — not attributed to this order'
                : row.comparison === 'order number'
                  ? 'Exact order number match'
                  : row.comparison === 'order ID only'
                    ? 'Order ID only — link unverified'
                    : 'Ambiguous — verify at E*TRADE'
          }}</strong>
          <p>
            Transaction {{ row.transaction_id }} · Order no. {{ row.order_no ?? 'unavailable' }} ·
            Shares
            {{ row.shares ?? 'unknown' }}
          </p>
          <p>
            {{ row.transaction_type ?? 'Unknown type' }} · {{ row.ticker ?? 'Unknown ticker' }} ·
            Price {{ row.reported_price ?? 'unknown' }} · Cash (USD)
            {{ row.amount_usd ?? 'unknown' }} · Reported fee
            {{ row.reported_fee ?? 'unknown' }}
          </p>
          <p>
            Trade {{ row.trade_date }} · Posted {{ row.post_date ?? 'unknown' }} · Settlement date
            {{ row.settlement_date ?? 'unknown' }}
          </p>
          <template v-if="row.detail">
            <p>
              Detail checked {{ formatEasternInstant(row.detail.observed_at) }} · Order no.
              {{ row.detail.order_no ?? 'pending' }} · Detail shares
              {{ row.detail.shares ?? 'unknown' }}
            </p>
            <p v-if="row.detail.shares && row.shares && row.detail.shares !== row.shares">
              <strong>Quantity discrepancy.</strong> Detail and list shares differ. No per-fill
              attribution.
            </p>
            <p v-if="row.detail.conflicting_fields.length">
              Conflicting detail: {{ row.detail.conflicting_fields.join(', ') }}
            </p>
          </template>
          <p v-else>Transaction detail unverified.</p>
          <template v-if="recording">
            <Button
              type="button"
              size="sm"
              variant="outline"
              :disabled="store.busy"
              @click="
                store.recordProbe({ orderId: order.order_id, transactionId: row.transaction_id })
              "
            >
              {{
                store.probe === `${order.order_id}:${row.transaction_id}`
                  ? 'Checking…'
                  : 'Transaction details'
              }}
            </Button>
            <p
              v-if="store.probeResult?.key === `${order.order_id}:${row.transaction_id}`"
              role="status"
            >
              {{ store.probeResult.status }}
            </p>
          </template>
        </div>
        <p class="text-muted-foreground">
          Unique fill IDs, per-fill fees, lot assignment, adjusted basis and actual settlement
          remain unverified. This check does not update wash history.
        </p>
      </div>
    </details>
    <form
      class="flex flex-wrap items-end gap-2 border-t pt-3"
      @submit.prevent="store.inspect(ticker)"
    >
      <label class="grid gap-1 font-medium">
        Ticker
        <Input v-model="ticker" maxlength="32" required :disabled="store.busy" />
      </label>
      <Button variant="outline" size="sm" type="submit" :disabled="store.busy || !ticker.trim()">
        {{ store.inspecting ? 'Checking…' : 'Check lots & open orders' }}
      </Button>
      <Button
        variant="outline"
        size="sm"
        type="button"
        :disabled="store.busy || !ticker.trim()"
        @click="store.checkFunding()"
      >
        {{ store.checkingFunding ? 'Checking funding…' : 'Check funding' }}
      </Button>
      <p class="basis-full text-muted-foreground">
        Funding checks account-wide orders and quotes this ticker. Only the lot check requires a
        holding.
      </p>
    </form>
    <ApiActionError :error="store.fundingError" title="Funding check failed" />
    <section
      v-if="funding"
      aria-labelledby="funding-evidence"
      class="grid gap-2 border-t pt-3 tabular-nums"
    >
      <h3 id="funding-evidence" class="font-semibold">
        <span role="status">{{ funding.ticker }} funding evidence · Funding not confirmed</span>
      </h3>
      <dl class="flex flex-wrap gap-x-6 gap-y-2">
        <div>
          <dt>Reported investable cash (USD)</dt>
          <dd class="font-medium">{{ funding.investable_cash_usd }}</dd>
        </div>
        <div>
          <dt>Reported settled buying power (USD)</dt>
          <dd class="font-medium">{{ funding.settled_buying_power_usd }}</dd>
        </div>
      </dl>
      <h4 class="font-medium">Other reported balance figures</h4>
      <dl class="flex flex-wrap gap-x-6 gap-y-2">
        <div>
          <dt>Cash for open orders (USD)</dt>
          <dd class="font-medium">{{ funding.open_order_cash_usd ?? 'Unavailable' }}</dd>
        </div>
        <div>
          <dt>Cash withheld from purchase power (USD)</dt>
          <dd class="font-medium">{{ funding.withheld_purchase_power_usd ?? 'Unavailable' }}</dd>
        </div>
        <div>
          <dt>Cash withheld from withdrawals (USD)</dt>
          <dd class="font-medium">{{ funding.withheld_withdrawal_usd ?? 'Unavailable' }}</dd>
        </div>
        <div>
          <dt>Unsettled cash for investment (USD)</dt>
          <dd class="font-medium">{{ funding.unsettled_cash_usd ?? 'Unavailable' }}</dd>
        </div>
        <div>
          <dt>Cash call (USD)</dt>
          <dd class="font-medium">{{ funding.cash_call_usd ?? 'Unavailable' }}</dd>
        </div>
      </dl>
      <p>
        Balance as of {{ fundingTime(funding.balance_as_of) }} · Observed
        {{ fundingTime(funding.balance_observed_at) }}
      </p>
      <p class="text-muted-foreground">
        Withdrawal holds are reported separately from purchase-power holds. It is unknown which
        holds, if any, are already reflected in the reported balances. A reported zero does not rule
        out obligations or confirm settlement.
      </p>
      <p>
        <strong v-if="funding.quote_quality === 'missing'">Quote missing.</strong>
        <strong v-else-if="funding.quote_quality === 'unusable'">Quote unusable.</strong>
        <strong v-if="funding.last_trade_usd !== null">
          Reported last trade (USD): {{ funding.last_trade_usd }}
        </strong>
        <span v-if="funding.last_trade_usd !== null"> · </span>
        Quote as of {{ fundingTime(funding.quote_as_of) }} · Observed
        {{ fundingTime(funding.quote_observed_at) }} · Broker status:
        {{ funding.quote_status ?? 'Unavailable' }}
        <span v-if="funding.quote_status === 'CLOSING'"> · Closing quote, not live.</span>
      </p>
      <p class="text-muted-foreground">
        A last trade may be delayed or from an earlier session, including when the market is closed.
        It does not establish a current executable price.
      </p>
      <h4 class="font-medium">Account-wide orders relevant to funding</h4>
      <p>Orders observed {{ fundingTime(funding.listing.observed_at) }}</p>
      <p v-for="(message, index) in funding.listing.messages" :key="index">{{ message }}</p>
      <p v-if="!obligations.length">
        No relevant orders found in the available observations. This does not confirm that there are
        no holds or obligations.
      </p>
      <ul v-else class="grid gap-2">
        <li v-for="{ order, seen, presentInLatest, details } in obligations" :key="order.order_id">
          <p class="font-medium">
            Order {{ order.order_id }}
            <span v-if="!presentInLatest">
              · Not returned on this check; last seen {{ fundingTime(seen) }}. No outcome inferred.
            </span>
          </p>
          <p v-for="(message, index) in order.messages" :key="index">{{ message }}</p>
          <p v-if="!details.length">Order details unavailable.</p>
          <div v-for="(detail, index) in details" :key="index" class="mt-1">
            <p>
              {{ statusLabel(detail.status) }}
              <span v-if="detail.status === 'EXECUTED'"> · Settlement unverified</span>
              · Reported order value (estimate, USD): {{ detail.order_value ?? 'Unavailable' }}
            </p>
            <p v-if="detail.placed_at || detail.executed_at" class="flex flex-wrap gap-x-4">
              <span v-if="detail.placed_at">Placed {{ fundingTime(detail.placed_at) }}</span>
              <span v-if="detail.executed_at">Executed {{ fundingTime(detail.executed_at) }}</span>
            </p>
            <p v-if="!detail.legs.length">Instruments unavailable.</p>
            <p v-for="(leg, i) in detail.legs" :key="i">
              {{ leg.action }} {{ leg.symbol }}
              <span v-if="leg.security_type !== 'EQ'">({{ leg.security_type }})</span>
              · Filled {{ leg.filled ?? 'Unknown' }} of {{ leg.ordered ?? 'Unknown' }} ordered ·
              {{ leg.progress }}
              <span v-if="leg.average_price !== null">
                · Average fill price: {{ leg.average_price }}</span
              >
              · Estimated commission (USD): {{ leg.estimated_commission ?? 'Unavailable' }} ·
              Estimated fees (USD):
              {{ leg.estimated_fees ?? 'Unavailable' }}
            </p>
            <p v-for="(message, i) in detail.messages" :key="i">{{ message }}</p>
          </div>
        </li>
      </ul>
      <p class="text-muted-foreground">
        Actual BUY costs and fees are unverified. Broker estimates are not actual debits, proceeds
        or holds. SELL orders and fills do not establish spendable proceeds; settlement is
        unverified. No deductions or net funding are calculated.
      </p>
    </section>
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
import { active as recording } from '@/services/debug-reads';
import { computed } from 'vue';
import { storeToRefs } from 'pinia';
import { Input } from '@/components/ui/input';
import ApiActionError from '@/components/ApiActionError.vue';
import OrderSubmissions from '@/components/OrderSubmissions.vue';
import { Button } from '@/components/ui/button';
import { useOrderInspection } from '@/stores/order-inspection';
import type { BrokerOrder } from '@/types/api';
import { formatEasternInstant } from '@/utils/date-display';

const store = useOrderInspection();
const { ticker, funding } = storeToRefs(store);
const fundingTime = (value: string | null | undefined) => formatEasternInstant(value, 'second');
const terminalWithoutExecution = new Set(['CANCELLED', 'EXPIRED', 'REJECTED']);
const obligations = computed(() =>
  store.observations.flatMap((entry) => {
    const { order } = entry;
    const details = order.details.filter(
      ({ status, legs, messages }) =>
        !terminalWithoutExecution.has(status) ||
        !!order.messages.length ||
        !!messages.length ||
        !legs.length ||
        legs.some(({ progress }) => progress !== 'No fills reported'),
    );
    return details.length || !order.details.length ? [{ ...entry, details }] : [];
  }),
);
const observations = computed(() =>
  store.observations.map((entry) => ({
    ...entry,
    activity: store.activities[entry.order.order_id],
    activityError: store.activityErrors[entry.order.order_id],
  })),
);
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
