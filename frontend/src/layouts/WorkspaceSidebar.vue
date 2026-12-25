<script setup lang="ts">
import { computed } from 'vue';
import { useRoute, RouterLink } from 'vue-router';
import { cn } from 'cn';
import { Badge } from '@/components/ui/badge';
import { Separator } from '@/components/ui/separator';
import {
  Sidebar,
  SidebarContent,
  SidebarFooter,
  SidebarGroup,
  SidebarGroupContent,
  SidebarGroupLabel,
  SidebarHeader,
  SidebarMenu,
  SidebarMenuButton,
  SidebarMenuItem,
  useSidebar,
} from '@/components/ui/sidebar';
import { workspaceLinks } from '@/navigation/workspace-navigation';
import { BugIcon } from '@lucide/vue';
import { enabled } from '@/services/debug-reads';
import { useWorkspaceStore } from '@/stores/workspace-store';
import { selectPortfolioStructureSummary } from '@/stores/workspace-selectors';

const links = computed(() =>
  enabled.value
    ? [
        ...workspaceLinks,
        { label: 'Debug Tools', caption: 'Recorded E*TRADE reads', to: '/debug', icon: BugIcon },
      ]
    : workspaceLinks,
);

const route = useRoute();
const { isMobile, setOpenMobile, mobileCloseFocusTarget } = useSidebar();
const store = useWorkspaceStore();
const portfolioStructure = computed(() =>
  selectPortfolioStructureSummary({
    health: store.health,
    portfolio: store.portfolio,
    activePolicy: store.activePolicy,
    lots: store.lots,
    lotFilters: store.lotFilters,
    freshness: store.resourceFreshness,
    pending:
      store.initialWorkspacePending ||
      store.workspaceResourceLoadPending ||
      store.actionState.syncPortfolio.pending,
    lotsPending: store.actionState.loadLots.pending,
  }),
);

function closeOnMobileNavigation(): void {
  if (!isMobile.value) return;
  mobileCloseFocusTarget.value = document.getElementById('main-content');
  setOpenMobile(false);
}
</script>

<template>
  <Sidebar collapsible="icon">
    <SidebarHeader>
      <div class="workspace-brand flex items-center gap-3 px-2 py-3">
        <Badge
          variant="secondary"
          class="size-9 shrink-0 justify-center bg-sidebar-primary p-0 text-sm text-sidebar-primary-foreground"
        >
          PO
        </Badge>
        <div class="min-w-0 flex-1 leading-tight">
          <p class="m-0! truncate text-sm font-semibold">Portfolio Optimizer</p>
          <p class="m-0! truncate text-xs text-sidebar-foreground/70">Local decision support</p>
        </div>
      </div>
    </SidebarHeader>

    <SidebarContent>
      <nav class="workspace-sidebar" aria-label="Primary navigation">
        <SidebarGroup>
          <SidebarGroupLabel>Workspace</SidebarGroupLabel>
          <SidebarGroupContent>
            <SidebarMenu class="m-0 list-none p-0">
              <SidebarMenuItem v-for="link in links" :key="link.to">
                <SidebarMenuButton
                  as-child
                  size="lg"
                  class="h-14"
                  :is-active="route.path === link.to"
                  :tooltip="link.label"
                >
                  <RouterLink
                    class="text-sidebar-foreground no-underline"
                    :to="link.to"
                    :aria-current="route.path === link.to ? 'page' : undefined"
                    @click="closeOnMobileNavigation"
                  >
                    <component :is="link.icon" aria-hidden="true" />
                    <span class="min-w-0 flex-1 flex flex-col gap-0.5">
                      <span class="truncate font-medium">{{ link.label }}</span>
                      <span
                        :class="
                          cn(
                            'truncate text-xs text-sidebar-foreground/70 group-hover/menu-button:text-sidebar-accent-foreground group-active/menu-button:text-sidebar-accent-foreground',
                            route.path === link.to && 'text-sidebar-accent-foreground',
                          )
                        "
                      >
                        {{ link.caption }}
                      </span>
                    </span>
                  </RouterLink>
                </SidebarMenuButton>
              </SidebarMenuItem>
            </SidebarMenu>
          </SidebarGroupContent>
        </SidebarGroup>
      </nav>
      <section
        v-if="route.name !== 'overview'"
        class="mx-2 mb-3 rounded-md border border-sidebar-border p-3 text-xs"
        aria-label="Portfolio structure context"
      >
        <h2 class="m-0! text-xs font-semibold">Portfolio context</h2>
        <p class="mb-1 mt-2 font-medium">Configured sleeves</p>
        <p
          v-if="!portfolioStructure.configurationAvailable"
          class="m-0! text-sidebar-foreground/70"
        >
          Active configuration unavailable.
        </p>
        <template v-else>
          <p class="m-0! text-sidebar-foreground/70">
            {{
              portfolioStructure.configurationFresh
                ? 'Active configuration'
                : 'Last confirmed configuration'
            }}
            · not holdings coverage
          </p>
          <ul class="mb-0 mt-1 list-none space-y-0.5 p-0">
            <li v-for="sleeve in portfolioStructure.sleeves" :key="sleeve.key">
              {{ sleeve.name }}
            </li>
          </ul>
        </template>
        <Separator class="my-2" />
        <p class="m-0! font-medium">Current holdings</p>
        <template v-if="portfolioStructure.countsCurrent">
          <p class="mb-0 mt-1">
            {{ portfolioStructure.positionCount }} account positions ·
            {{ portfolioStructure.directStockPositionCount }} direct-stock positions
          </p>
          <ul
            v-if="portfolioStructure.allocationWeights?.length"
            class="mb-0 mt-1 list-none space-y-0.5 p-0"
          >
            <li v-for="[key, weight] in portfolioStructure.allocationWeights" :key="key">
              {{ key }}: {{ weight }}% of portfolio (reported)
            </li>
          </ul>
          <p v-else class="mb-0 mt-1 text-sidebar-foreground/70">
            Current holdings allocation unavailable.
          </p>
        </template>
        <p v-else class="mb-0 mt-1 text-sidebar-foreground/70">
          Current position counts and holdings allocation unavailable{{
            portfolioStructure.pending
              ? ' while data is pending'
              : ' while data is stale or unverified'
          }}.
        </p>
        <p class="mb-0 mt-1">
          <template v-if="portfolioStructure.lotsCurrent"
            >{{ portfolioStructure.lotCount }} account tax lots</template
          >
          <template v-else>Account-wide tax-lot count unavailable</template>
        </p>
      </section>
    </SidebarContent>

    <SidebarFooter>
      <Separator />
      <div class="workspace-sidebar-footer flex flex-col gap-2 px-2 pb-2">
        <p class="m-0! text-xs text-sidebar-foreground/70">No order submission</p>
      </div>
    </SidebarFooter>
  </Sidebar>
</template>
