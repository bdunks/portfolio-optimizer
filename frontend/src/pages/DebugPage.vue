<script setup lang="ts">
import { computed, nextTick, onMounted, onUnmounted, ref, watch } from 'vue';
import { useRoute } from 'vue-router';
import BrokerReadList from '@/components/BrokerReadList.vue';
import DebugRecording from '@/components/DebugRecording.vue';
import OrderInspection from '@/components/OrderInspection.vue';
import { Button } from '@/components/ui/button';
import { Input } from '@/components/ui/input';
import {
  active,
  debugRequest,
  refreshRecorder,
  stopped,
  stopError,
  type BrokerRead,
  type Session,
} from '@/services/debug-reads';
import { useOrderInspection } from '@/stores/order-inspection';
import { formatEasternInstant } from '@/utils/date-display';

const route = useRoute();
const orders = useOrderInspection();
onMounted(() => void orders.loadSubmissions());
onUnmounted(orders.clearInspection);
const transactions = computed(() => {
  const activity = orders.recentActivity;
  const rows = activity ? [...activity.comparisons, ...activity.unlinked_trades] : [];
  return [...new Map(rows.map((row) => [row.transaction_id, row])).values()];
});
const name = ref('');
const sessions = ref<Session[]>([]);
const selected = ref<Session>();
const reads = ref<BrokerRead[]>([]);
const error = ref('');
const busy = ref(false);

async function start() {
  busy.value = true;
  error.value = '';
  stopError.value = false;
  try {
    await debugRequest('/start', { name: name.value.trim() });
    name.value = '';
  } catch {
    error.value = 'Could not start recording. Check the session name and local storage.';
  } finally {
    await refreshRecorder();
    busy.value = false;
  }
}

watch(
  [() => active.value?.id, () => route.query.session, stopped],
  async (_, _previous, onCleanup) => {
    let stale = false;
    onCleanup(() => {
      stale = true;
    });
    selected.value = undefined;
    reads.value = [];
    error.value = '';
    const id = stopped.value || route.query.session;
    try {
      const list = await debugRequest<Session[]>('/sessions');
      if (stale) return;
      sessions.value = list;
      const session = list.find((item) => item.id === id);
      if (!session) return;
      const entries = await debugRequest<BrokerRead[]>('/sessions/' + session.id);
      if (stale) return;
      selected.value = session;
      reads.value = entries;
      if (route.hash === '#reads') {
        await nextTick();
        if (stale) return;
        const target = document.getElementById('reads');
        target?.focus({ preventScroll: true });
        target?.scrollIntoView();
      }
    } catch {
      if (!stale) error.value = 'Could not read saved evidence. Check local files and permissions.';
    }
  },
  { immediate: true },
);
</script>

<template>
  <section
    class="mx-auto max-w-[1200px] bg-card p-4 text-sm tabular-nums wrap-anywhere md:my-4 md:rounded-lg md:p-6"
  >
    <h1 class="border-b pb-4 text-xl font-semibold md:text-2xl">Debug Tools</h1>
    <DebugRecording class="px-0" />
    <p v-if="active" class="mt-4">
      Saving E*TRADE reads, previews and order placement attempts from all tabs on this device.
    </p>
    <template v-else>
      <p class="mt-4"><strong>Not recording</strong> · Inspect requests without saving them</p>
      <form class="mt-4 flex flex-wrap items-end gap-3" @submit.prevent="start">
        <label class="min-w-0 grow font-medium"
          >Session name<Input v-model="name" class="mt-1" maxlength="80" required pattern=".*\S.*"
        /></label>
        <Button :disabled="busy" type="submit">{{ busy ? 'Starting…' : 'Start recording' }}</Button>
      </form>
      <p class="mt-1 text-[13px] text-muted-foreground">
        Recordings include reads, previews and order placement attempts from all tabs. They can
        contain private account data and stay on this device until you remove them. Keep identifiers
        out of the session name.
      </p>
    </template>
    <p v-if="error" role="alert" class="mt-4 text-destructive">{{ error }}</p>
    <OrderInspection />
    <section aria-labelledby="broker-probes" class="mt-4 grid gap-2 rounded-md border p-3">
      <h2 id="broker-probes" class="font-semibold">Broker probes</h2>
      <p class="text-muted-foreground">
        Compare EXECUTED and INDIVIDUAL_FILLS for the same account. No transaction history,
        transaction details or changes to local orders.
      </p>
      <div class="flex flex-wrap items-center gap-2">
        <Button
          type="button"
          size="sm"
          :disabled="orders.busy"
          @click="orders.inspectProbe('compare')"
        >
          {{ orders.probe === 'compare' ? 'Comparing…' : 'Compare executed orders & fills' }}
        </Button>
        <Button
          type="button"
          size="sm"
          variant="outline"
          :disabled="orders.busy"
          @click="orders.inspectProbe('fills')"
        >
          {{ orders.probe === 'fills' ? 'Checking…' : 'Individual fills' }}
        </Button>
      </div>
      <p v-if="orders.probeResult" role="status">{{ orders.probeResult }}</p>
      <details v-if="transactions.length">
        <summary class="cursor-pointer font-medium">Transaction details (optional)</summary>
        <ul class="grid gap-2">
          <li
            v-for="row in transactions"
            :key="row.transaction_id"
            class="flex flex-wrap items-center gap-2"
          >
            <span
              >Transaction {{ row.transaction_id }} · {{ row.ticker ?? 'Unknown ticker' }} ·
              {{ row.trade_date }}</span
            >
            <Button
              type="button"
              size="sm"
              variant="outline"
              :aria-label="`Transaction details for ${row.transaction_id}`"
              :disabled="orders.busy"
              @click="orders.inspectProbe('transaction', row.transaction_id)"
            >
              {{
                orders.probe === `transaction:${row.transaction_id}`
                  ? 'Checking…'
                  : 'Transaction details'
              }}
            </Button>
          </li>
        </ul>
      </details>
    </section>
    <section
      v-if="orders.inspection"
      id="latest-exchange"
      aria-labelledby="latest-exchange-title"
      class="mt-4 grid gap-2 rounded-md border p-3"
    >
      <div class="flex flex-wrap items-center justify-between gap-2">
        <h2 id="latest-exchange-title" class="font-semibold">Latest E*TRADE exchange</h2>
        <Button size="sm" variant="outline" @click="orders.clearInspection()">Clear</Button>
      </div>
      <p class="text-muted-foreground">
        This view is temporary. Only active recordings keep a copy.
      </p>
      <p v-if="!orders.inspection.length">No broker requests were captured for this check.</p>
      <BrokerReadList v-else :reads="orders.inspection" />
    </section>
    <h2 class="my-4 mt-6 text-lg font-semibold">Saved sessions · {{ sessions.length }}</h2>
    <p v-if="!sessions.length && !error">
      Stop a recording to review its requests and responses here.
    </p>
    <div
      v-for="session in sessions"
      :key="session.id"
      class="flex flex-wrap items-center justify-between gap-2 border-t py-3"
    >
      <div>
        <RouterLink
          class="font-medium text-primary underline"
          :to="{ query: { session: session.id }, hash: '#reads' }"
          @click="stopped = ''"
          >{{ session.name }}</RouterLink
        >
        <p class="text-[13px] text-muted-foreground">{{ formatEasternInstant(session.at) }}</p>
      </div>
      <span :class="{ 'text-warning': session.incomplete }"
        >{{ session.interrupted ? 'Interrupted' : session.incomplete ? 'Incomplete' : 'Stopped' }} ·
        {{ session.saved }} saved {{ selected?.id === session.id ? '· Selected' : '' }}</span
      >
    </div>
    <section v-if="selected" id="reads" class="mt-6 scroll-mt-24" tabindex="-1">
      <h2 class="text-lg font-semibold">{{ selected.name }} · Saved exchanges</h2>
      <p class="mb-3 text-muted-foreground">
        Offline review · {{ formatEasternInstant(selected.at) }}
      </p>
      <p
        v-if="selected.incomplete || reads.length !== selected.saved"
        class="my-3 border-l-2 border-warning pl-3 text-warning"
      >
        Incomplete evidence.
        {{
          selected.interrupted
            ? 'Recording was interrupted and did not resume.'
            : 'Some data could not be saved or recovered.'
        }}
      </p>
      <p v-if="!reads.length">No saved exchanges in this session.</p>
      <BrokerReadList :reads="reads" />
    </section>
  </section>
</template>
