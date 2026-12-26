<script setup lang="ts">
import { nextTick, ref, watch } from 'vue';
import { useRoute } from 'vue-router';
import DebugRecording from '@/components/DebugRecording.vue';
import { Button } from '@/components/ui/button';
import { Input } from '@/components/ui/input';
import {
  active,
  debugRequest,
  enabled,
  refreshRecorder,
  stopped,
  stopError,
  type Session,
} from '@/services/debug-reads';
import { formatEasternInstant } from '@/utils/date-display';

interface Read {
  number: number;
  at: string;
  operation: string;
  request: string;
  outcome: string;
  body: string;
}

const route = useRoute();
const name = ref('');
const sessions = ref<Session[]>([]);
const selected = ref<Session>();
const reads = ref<Read[]>([]);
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
      const entries = await debugRequest<Read[]>('/sessions/' + session.id);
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
    v-if="enabled"
    class="mx-auto max-w-[1200px] bg-card p-4 text-sm tabular-nums wrap-anywhere md:my-4 md:rounded-lg md:p-6"
  >
    <h1 class="border-b pb-4 text-xl font-semibold md:text-2xl">Debug Tools</h1>
    <DebugRecording class="px-0" />
    <p v-if="active" class="mt-4">
      Use the app normally. E*TRADE reads and individual previews from all tabs are being saved
      locally.
      <RouterLink class="text-primary underline" to="/activity">Go to Activity →</RouterLink>
    </p>
    <template v-else>
      <p class="mt-4"><strong>Not recording</strong> · E*TRADE reads and previews</p>
      <form class="mt-4 flex flex-wrap items-end gap-3" @submit.prevent="start">
        <label class="min-w-0 grow font-medium"
          >Session name<Input v-model="name" class="mt-1" maxlength="80" required pattern=".*\S.*"
        /></label>
        <Button :disabled="busy" type="submit">{{ busy ? 'Starting…' : 'Start recording' }}</Button>
      </form>
      <p class="mt-1 text-[13px] text-muted-foreground">
        Responses may contain private account data. Saved locally until you remove the files. Keep
        identifiers out of the name.
      </p>
    </template>
    <p v-if="error" role="alert" class="mt-4 text-destructive">{{ error }}</p>
    <h2 class="my-4 mt-6 text-lg font-semibold">Saved sessions · {{ sessions.length }}</h2>
    <p v-if="!sessions.length && !error">Stop a recording to review its reads here.</p>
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
      <h2 class="text-lg font-semibold">{{ selected.name }} · Saved reads</h2>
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
      <p v-if="!reads.length">No saved reads in this session.</p>
      <details v-for="read in reads" :key="read.number" class="border-t open:[&>summary]:bg-accent">
        <summary class="cursor-pointer p-3">
          <strong>#{{ read.number }} · {{ read.operation }}</strong> · {{ read.outcome }} ·
          {{ formatEasternInstant(read.at) }}
        </summary>
        <code class="my-3 block">{{ read.request }}</code>
        <strong>Response</strong>
        <pre class="my-3 rounded-md bg-background p-4 text-[13px] whitespace-pre-wrap">{{
          read.body || (read.outcome.startsWith('HTTP') ? 'Empty body' : 'No response')
        }}</pre>
      </details>
    </section>
  </section>
</template>
