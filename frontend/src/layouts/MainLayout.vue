<template>
  <div class="min-h-svh bg-background text-foreground">
    <a class="skip-link px-3 py-2" href="#main-content" @click.prevent="focusMainContent">
      Skip to main content
    </a>

    <SidebarProvider v-model:open="ui.sidebarOpen">
      <WorkspaceSidebar />
      <SidebarInset class="min-w-0 bg-background">
        <header class="flex h-14 shrink-0 items-center gap-3 border-b border-border bg-card px-4">
          <SidebarTrigger />
          <Separator orientation="vertical" class="h-5" />
          <div class="flex min-w-0 flex-col gap-0.5 md:flex-row md:items-baseline md:gap-2">
            <span class="truncate text-sm font-semibold">Portfolio Optimizer</span>
            <span class="truncate text-sm text-muted-foreground"> Single-account workspace </span>
          </div>
        </header>
        <div
          v-if="workspace.health?.worktree_snapshot"
          role="status"
          class="border-b bg-muted px-4 py-1 text-sm"
        >
          Worktree snapshot · Live order placement disabled
        </div>
        <DebugRecording v-if="$route.name !== 'debug'" />

        <div id="main-content" tabindex="-1">
          <router-view />
        </div>
      </SidebarInset>
    </SidebarProvider>
  </div>
</template>

<script setup lang="ts">
import DebugRecording from '@/components/DebugRecording.vue';
import { Separator } from '@/components/ui/separator';
import { SidebarInset, SidebarProvider, SidebarTrigger } from '@/components/ui/sidebar';
import { useUiStore } from '@/stores/ui-store';
import { useWorkspaceStore } from '@/stores/workspace-store';
import { onMounted } from 'vue';
import WorkspaceSidebar from './WorkspaceSidebar.vue';

const ui = useUiStore();
const workspace = useWorkspaceStore();
onMounted(() => {
  if (!workspace.health && !workspace.actionState.loadHealth.pending) {
    void workspace.loadHealth().catch(() => undefined);
  }
});

function focusMainContent(): void {
  document.getElementById('main-content')?.focus();
}
</script>

<style scoped>
.skip-link {
  position: fixed;
  z-index: 10000;
  top: 0.5rem;
  left: 0.5rem;
  transform: translateY(calc(-100% - 0.5rem));
  border-radius: var(--radius);
  background: var(--background);
  color: var(--foreground);
  font-weight: 600;
}

.skip-link:focus-visible {
  transform: translateY(0);
  outline: 2px solid var(--ring);
  outline-offset: 2px;
}
</style>
