<template>
  <code
    class="broker-lot-id inline-block max-w-full wrap-anywhere rounded border bg-muted/50 px-1.5 py-0.5 font-mono text-xs font-semibold tabular-nums"
    :aria-label="`Broker lot ID ${brokerLotId}`"
    >{{ brokerLotId }}</code
  >
</template>

<script setup lang="ts">
defineProps<{ brokerLotId: string }>();
</script>
