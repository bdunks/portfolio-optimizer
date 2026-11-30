<template>
  <main
    class="flex min-h-svh flex-col items-center justify-center gap-4 bg-background px-4 py-10 text-center text-foreground"
  >
    <h1 class="m-0 text-6xl font-semibold tracking-tight">404</h1>
    <h2 class="m-0 text-xl font-medium text-muted-foreground">Oops. Nothing here...</h2>
    <Button as-child>
      <RouterLink to="/">Go Home</RouterLink>
    </Button>
  </main>
</template>

<script setup lang="ts">
import { Button } from '@/components/ui/button';
import { RouterLink } from 'vue-router';
</script>
