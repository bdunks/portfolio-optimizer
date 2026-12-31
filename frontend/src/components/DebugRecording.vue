<script setup lang="ts">
import { onMounted, onUnmounted, ref, watch } from 'vue';
import { Button } from '@/components/ui/button';
import {
  active,
  debugRequest,
  refreshRecorder,
  statusError,
  stopped,
  stopError,
} from '@/services/debug-reads';

const pending = ref(false);
const checkStatus = () => void refreshRecorder();
watch(
  () => Boolean(active.value),
  (recording, _, onCleanup) => {
    if (!recording) return;
    const timer = setInterval(checkStatus, 3000);
    onCleanup(() => clearInterval(timer));
  },
  { immediate: true },
);

onMounted(() => {
  checkStatus();
  window.addEventListener('focus', checkStatus);
});
onUnmounted(() => window.removeEventListener('focus', checkStatus));

async function stop() {
  if (!active.value) return;
  const id = active.value.id;
  pending.value = true;
  stopError.value = false;
  try {
    await debugRequest('/stop/' + id, {});
    await refreshRecorder();
    stopped.value = id;
  } catch {
    stopError.value = true;
    await refreshRecorder();
  } finally {
    pending.value = false;
  }
}
</script>
<template>
  <div
    v-if="active || stopped || statusError || stopError"
    class="sticky top-0 z-10 border-b bg-card px-4 py-2 text-sm wrap-anywhere"
  >
    <p v-if="statusError" role="alert">Recording status unavailable. Check the backend.</p>
    <div v-else-if="active" class="flex flex-wrap items-center justify-between gap-2">
      <span role="status"
        ><strong class="text-warning">● Recording</strong> · {{ active.name }} ·
        {{ active.saved }} saved</span
      >
      <Button variant="outline" :disabled="pending" @click="stop">Stop recording</Button>
    </div>
    <div v-else-if="stopped" role="status">
      Recording stopped ·
      <RouterLink
        class="text-primary underline"
        :to="{ path: '/debug', query: { session: stopped } }"
        @click="stopped = ''"
        >Review session</RouterLink
      >
    </div>
    <p
      v-if="active?.incomplete"
      class="my-2 border-l-2 border-warning pl-3 text-warning"
      role="alert"
    >
      Recording incomplete. An exchange could not be saved in full. Check local storage.
    </p>
    <p v-if="stopError" role="alert">
      Could not confirm stop. Wait for pending requests and retry, or check saved sessions.
    </p>
  </div>
</template>
