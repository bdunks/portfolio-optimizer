<template>
  <header
    class="page-header workspace-foundation flex items-start justify-between gap-4"
    data-workspace-foundation
  >
    <div class="page-heading min-w-0 flex-[1_1_auto]">
      <p class="eyebrow mx-0 mt-0 mb-1 text-primary uppercase">{{ eyebrow }}</p>
      <h1
        class="m-0 text-foreground text-[clamp(1.7rem,3vw,2rem)] tracking-[-0.04em]"
        :id="titleId"
      >
        {{ title }}
      </h1>
      <p class="page-subtitle mx-0 mt-2 mb-0 max-w-[52rem] text-muted-foreground">
        {{ subtitle }}
      </p>
    </div>
    <div
      v-if="$slots.actions"
      class="page-actions flex items-center justify-end gap-2"
      aria-label="Page actions"
    >
      <slot name="actions" />
    </div>
  </header>
</template>

<script setup lang="ts">
defineProps<{
  eyebrow: string;
  title: string;
  titleId: string;
  subtitle: string;
}>();
</script>

<style scoped>
@media (max-width: 760px) {
  .page-header {
    flex-direction: column;
    align-items: stretch;
  }

  .page-actions {
    justify-content: flex-start;
    flex-wrap: wrap;
  }
}
</style>
