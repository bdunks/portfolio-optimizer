<script setup lang="ts">
import type { HTMLAttributes } from 'vue';
import { cn } from 'cn';
const props = defineProps<{ class?: HTMLAttributes['class'] }>();
</script>
<template>
  <div
    data-slot="dialog-footer"
    :class="
      cn('tw:flex tw:flex-col-reverse tw:gap-2 tw:sm:flex-row tw:sm:justify-end', props.class)
    "
  >
    <slot />
  </div>
</template>
