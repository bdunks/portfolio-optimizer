<template>
  <div
    class="workspace-table-frame workspace-foundation min-w-0 max-w-full overflow-x-auto overscroll-x-contain outline-none focus-visible:ring-2 focus-visible:ring-ring focus-visible:ring-offset-2"
    data-workspace-foundation
    role="region"
    :aria-label="label"
    tabindex="0"
  >
    <slot />
  </div>
</template>

<style scoped>
.workspace-table-frame :deep([data-slot='table-container']) {
  overflow-x: visible;
}
</style>

<script setup lang="ts">
defineProps<{ label: string }>();
</script>
