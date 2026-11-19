<script setup lang="ts">
import type { HTMLAttributes } from 'vue';
import { cn } from 'cn';

const props = defineProps<{
  class?: HTMLAttributes['class'];
}>();
</script>

<template>
  <span
    data-slot="input-group-text"
    :class="
      cn(
        'tw:text-muted-foreground tw:gap-2 tw:text-sm tw:[&_svg:not([class*=size-])]:size-4 tw:flex tw:items-center tw:[&_svg]:pointer-events-none',
        props.class,
      )
    "
  >
    <slot />
  </span>
</template>
