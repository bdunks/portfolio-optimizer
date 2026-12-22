<script setup lang="ts">
import { formatEasternInstant } from '@/utils/date-display';

defineProps<{
  source: 'local' | 'frozen';
  snapshotAt: string | null | undefined;
  pricesUpdatedAt: string | null | undefined;
}>();
</script>

<template>
  <div>
    <p class="m-0">
      {{ source === 'local' ? 'Local synced snapshot' : 'Frozen portfolio snapshot' }}:
      {{ formatEasternInstant(snapshotAt) }} ·
      {{ source === 'local' ? 'Local prices updated' : 'Frozen prices updated' }}:
      {{ formatEasternInstant(pricesUpdatedAt) }}
    </p>
    <details v-if="snapshotAt?.trim() || pricesUpdatedAt?.trim()">
      <summary class="cursor-pointer">
        {{ source === 'local' ? 'Local' : 'Frozen' }} source timestamps
      </summary>
      <p class="m-0 break-words">
        Snapshot: {{ snapshotAt?.trim() ? snapshotAt : 'Unavailable' }} · Prices:
        {{ pricesUpdatedAt?.trim() ? pricesUpdatedAt : 'Unavailable' }}
      </p>
    </details>
  </div>
</template>
