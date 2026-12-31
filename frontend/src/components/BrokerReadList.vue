<script setup lang="ts">
import type { BrokerRead } from '@/services/debug-reads';
import { formatEasternInstant } from '@/utils/date-display';

defineProps<{ reads: BrokerRead[] }>();

function label(read: BrokerRead) {
  if (read.operation !== 'orders') return read.operation;
  const filter = new URLSearchParams(read.request.split('?')[1]).get('status');
  return filter ? `orders · ${filter}` : read.operation;
}
</script>

<template>
  <details v-for="read in reads" :key="read.number" class="border-t open:[&>summary]:bg-accent">
    <summary class="cursor-pointer p-3">
      <strong>#{{ read.number }} · {{ label(read) }}</strong> · {{ read.outcome }} ·
      {{ formatEasternInstant(read.at) }}
    </summary>
    <code class="my-3 block">{{ read.request }}</code>
    <strong>Response</strong><span v-if="read.content_type"> · {{ read.content_type }}</span>
    <pre
      class="my-3 max-h-96 overflow-auto rounded-md bg-background p-4 text-[13px] whitespace-pre-wrap"
      >{{ read.body || (read.outcome.startsWith('HTTP') ? 'Empty body' : 'No response') }}</pre>
  </details>
</template>
