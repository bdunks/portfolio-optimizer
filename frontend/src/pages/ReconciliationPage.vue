<script setup lang="ts">
import { onMounted, ref, shallowRef } from 'vue';
import ApiActionError from '@/components/ApiActionError.vue';
import OrderSubmissions from '@/components/OrderSubmissions.vue';
import { Button } from '@/components/ui/button';
import { api, ApiError } from '@/services/api';
import { useWorkspaceStore } from '@/stores/workspace-store';
import { useOrderInspection } from '@/stores/order-inspection';
import type { GainReview } from '@/types/api';
import { transitionUsd } from '@/utils/transition-display';
import { formatEasternInstant } from '@/utils/date-display';

const workspace = useWorkspaceStore();
const orders = useOrderInspection();
const upload = ref<HTMLInputElement>();
const review = shallowRef<GainReview>();
const selected = ref<string[]>([]);
const busy = ref(false);
const error = ref('');
const message = ref('');
let report = '';
onMounted(() => {
  void orders.loadSubmissions();
  void workspace.loadTransition();
});

function shareChange(value: string, total: boolean) {
  if (value === '0.000') return total ? value : '—';
  return value.startsWith('-') ? '−' + value.slice(1) : '+' + value;
}

function signed(value: string | null) {
  return transitionUsd(value, 'Unavailable', true);
}

async function compare(accept = false, file?: File) {
  busy.value = true;
  error.value = '';
  message.value = '';
  try {
    if (file) {
      review.value = undefined;
      selected.value = [];
      report = await file.text();
    }
    const result = await api.reconcileGains({
      report,
      selected: selected.value,
      expected_revision: review.value?.revision ?? null,
      accept,
    });
    review.value = result;
    if (accept) {
      message.value = 'Accepted ' + selected.value.length + ' · Transition budget updated';
      selected.value = [];
      await workspace.loadTransition();
    }
  } catch (cause) {
    error.value =
      cause instanceof ApiError
        ? cause.message
        : 'Could not verify the report. Upload again to check the current budget.';
    review.value = undefined;
    selected.value = [];
  } finally {
    busy.value = false;
  }
}
function readFile() {
  const file = upload.value?.files?.[0];
  if (file && upload.value) {
    upload.value.value = '';
    void compare(false, file);
  }
}
async function check() {
  await orders.check('reconciliation');
  if (review.value && workspace.transition.state.value?.revision !== review.value.revision) {
    review.value = undefined;
    selected.value = [];
    await compare();
  }
}
</script>

<template>
  <div
    class="mx-auto grid w-full max-w-[1200px] gap-6 bg-card p-4 text-sm tabular-nums md:rounded-lg md:border md:p-7"
  >
    <header class="flex flex-wrap items-center justify-between gap-2 border-b pb-4">
      <h1 class="text-2xl font-semibold">Reconciliation</h1>
      <Button variant="outline" :disabled="orders.busy || busy" @click="check">{{
        orders.pending ? 'Checking…' : 'Check order status'
      }}</Button>
    </header>
    <div class="grid min-w-0 gap-2">
      <p v-if="orders.latest" class="text-muted-foreground">
        Last successful check · {{ formatEasternInstant(orders.latest.observed_at) }}
      </p>
      <ApiActionError :error="orders.error" title="Order check failed" />
      <p v-for="notice in orders.latest?.messages" :key="notice">{{ notice }}</p>
      <OrderSubmissions />
    </div>
    <section class="grid min-w-0 gap-3 border-t pt-5">
      <div class="flex flex-wrap items-center justify-between gap-2">
        <h2 class="text-lg font-semibold">Realized gains &amp; losses</h2>
        <input ref="upload" type="file" accept=".csv" hidden @change="readFile" />
        <Button
          variant="outline"
          :disabled="busy || orders.busy || workspace.transition.state.value?.status !== 'active'"
          @click="upload?.click()"
          >Upload expanded CSV</Button
        >
      </div>
      <p v-if="workspace.transition.state.value?.status !== 'active'">
        Requires an active Direct Index transition.
      </p>
      <p v-else-if="!review" class="text-muted-foreground">
        E*TRADE · Gains &amp; Losses · Year to date · All securities · Lots expanded
      </p>
      <p v-if="error" role="alert" class="text-negative">{{ error }}</p>
      <p role="status">{{ busy ? 'Checking report…' : message }}</p>
      <template v-if="review">
        <p class="text-muted-foreground">
          Account ending {{ review.account_suffix }} · {{ review.start }} to {{ review.through }} ·
          {{ review.matched }} matched · {{ review.differences.length }} differences
        </p>
        <p v-if="review.has_estimates" class="border-l-2 border-warning pl-3 text-warning">
          Plan estimates are already counted. Exclude any sales covered by those estimates.
        </p>
        <p
          v-if="review.differences.some((d) => d.sold === review?.start)"
          class="border-l-2 border-warning pl-3 text-warning"
        >
          Start date included. Exclude sales already in opening YTD.
        </p>
        <dl
          v-if="selected.length"
          class="grid grid-cols-2 gap-3 border-y py-3 md:grid-cols-4"
          aria-label="Selected changes"
        >
          <div
            v-for="(value, label) in {
              'Gross gain change': review.gross_delta,
              'Short-term change': review.short_delta,
              'Long-term change': review.long_delta,
              'Modeled tax change': review.tax_delta,
            }"
            :key="label"
          >
            <dt class="text-xs text-muted-foreground">{{ label }}</dt>
            <dd class="m-0 text-lg font-semibold">{{ signed(value) }}</dd>
          </div>
        </dl>
        <div class="divide-y">
          <details v-for="d in review.differences" :key="d.key" class="py-2 open:bg-accent/50">
            <summary class="cursor-pointer py-1">
              <span
                class="inline-grid w-[94%] grid-cols-2 items-center gap-2 align-top md:grid-cols-5"
              >
                <b
                  >{{ d.ticker }}<small class="block font-normal">{{ d.sold }}</small></b
                >
                <span class="text-right"
                  ><small class="block">Counted</small
                  >{{ d.counted === null ? 'Not counted' : signed(d.counted) }}</span
                >
                <span class="text-right"
                  ><small class="block">Broker</small>{{ signed(d.reported) }}</span
                >
                <span class="text-right"
                  ><small class="block">Gross gain change</small>{{ signed(d.gross_delta) }}</span
                >
                <label class="flex min-h-9 items-center justify-end gap-2"
                  ><input
                    v-model="selected"
                    type="checkbox"
                    :disabled="busy || orders.busy"
                    :value="d.key"
                    :aria-label="'Select ' + d.key"
                    @change="compare()"
                  />Select</label
                >
              </span>
            </summary>
            <p class="p-2">
              Short-term change {{ signed(d.short_delta) }} · Long-term change
              {{ signed(d.long_delta) }}
            </p>
            <div
              v-if="d.comparison.length"
              class="overflow-x-auto p-2"
              role="region"
              :aria-label="d.ticker + ' lot comparison'"
              tabindex="0"
            >
              <table class="w-full whitespace-nowrap text-right">
                <caption class="pb-2 text-left font-semibold">
                  Original app lots vs. E*TRADE ·
                  {{
                    d.ticker
                  }}
                </caption>
                <thead class="text-xs text-muted-foreground">
                  <tr>
                    <th class="py-2 text-left">Acquisition date</th>
                    <th class="pl-4">Cost/share</th>
                    <th class="pl-4">App shares</th>
                    <th class="pl-4">E*TRADE shares</th>
                    <th class="pl-4">Difference</th>
                  </tr>
                </thead>
                <tbody>
                  <tr
                    v-for="(row, i) in d.comparison"
                    :key="i"
                    class="border-t"
                    :class="{ 'font-semibold': !row.acquired }"
                  >
                    <th scope="row" class="py-2 text-left font-normal">
                      {{ row.acquired ?? 'Total' }}
                    </th>
                    <td class="pl-4">
                      {{ row.cost_per_share === null ? '' : transitionUsd(row.cost_per_share) }}
                    </td>
                    <td class="pl-4">{{ row.app_shares }}</td>
                    <td class="pl-4">{{ row.broker_shares }}</td>
                    <td class="pl-4" :class="{ 'font-semibold': row.difference !== '0.000' }">
                      {{ shareChange(row.difference, !row.acquired) }}
                    </td>
                  </tr>
                </tbody>
              </table>
              <p class="mt-2 text-xs text-muted-foreground">
                Grouped by date and cost, not broker lot ID. Accepting changes the budget only, not
                E*TRADE’s lot assignment.
              </p>
            </div>
            <details :open="!d.comparison.length">
              <summary class="cursor-pointer p-2 font-medium">
                E*TRADE lot details · {{ d.lots.length }}
              </summary>
              <div
                v-for="(lot, index) in d.lots"
                :key="index"
                class="flex flex-wrap justify-between gap-2 border-t p-2"
              >
                <span>Acquired {{ lot.acquired }} · {{ lot.term }}</span>
                <span class="wrap-anywhere"
                  >{{ lot.shares }} {{ lot.shares === '1' ? 'share' : 'shares' }} ·
                  {{ transitionUsd(lot.cost_per_share) }} / share</span
                >
                <b>{{ signed(lot.gain) }}</b>
              </div>
            </details>
          </details>
        </div>
        <div class="flex flex-wrap items-end justify-between gap-3 border-t pt-3">
          <div>
            <b>{{ selected.length ? 'After selection' : 'Remaining budget' }}</b>
            <p>
              Gains {{ transitionUsd(review.projected.remaining_gain_budget_usd, 'Uncapped') }} ·
              Tax
              {{
                review.projected.effective_cumulative_tax_cap_usd === null
                  ? 'Uncapped'
                  : transitionUsd(review.projected.remaining_cumulative_tax_usd)
              }}
            </p>
          </div>
          <Button v-if="selected.length" :disabled="busy || orders.busy" @click="compare(true)"
            >Accept selected ({{ selected.length }})</Button
          >
        </div>
        <p v-if="selected.length" class="text-muted-foreground">
          Confirm the account and all selected symbol/day totals. Updates the transition only, not
          saved YTD or order holds.
        </p>
      </template>
    </section>
  </div>
</template>
