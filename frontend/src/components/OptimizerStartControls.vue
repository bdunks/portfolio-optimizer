<script setup lang="ts">
import { computed, onMounted, useId } from 'vue';
import { LoaderCircle, Play } from '@lucide/vue';
import { ToggleGroupItem, ToggleGroupRoot } from 'reka-ui';
import PortfolioDataTimes from '@/components/PortfolioDataTimes.vue';
import { Button } from '@/components/ui/button';
import { useWorkspaceStore } from '@/stores/workspace-store';
import { optimizerModeLabel } from '@/utils/optimizer-mode';

const props = defineProps<{ ready: boolean }>();
const store = useWorkspaceStore();
const descriptionId = useId();
const transition = store.transition;
const active = computed(() => transition.state.value?.status === 'active');
const advanced = computed(transition.hasCurrentAdvance);
const evidenceBlock = computed(transition.evidenceBlockReason);
const canStart = computed(() => props.ready && store.canStartOptimizer);
onMounted(() => void store.loadTransition());
const pending = computed(() => store.actionState.runOptimizer.pending);

function chooseMode(value: unknown): void {
  if (value === 'orders_20' || value === 'full_portfolio') store.optimizerMode = value;
}

async function runOptimizer(): Promise<void> {
  if (!canStart.value) return;
  try {
    if (active.value) await store.planNextBatch();
    else await store.runOptimizer({ mode: store.optimizerMode });
  } catch {
    // The workspace shows the structured request error.
  }
}
</script>

<template>
  <div class="grid min-w-0 gap-1">
    <div class="flex flex-wrap items-center gap-2">
      <ToggleGroupRoot
        type="single"
        :model-value="store.optimizerMode"
        :disabled="store.optimizerOperationTracked"
        aria-label="New plan scope"
        :aria-describedby="descriptionId"
        class="flex flex-wrap gap-1"
        @update:model-value="chooseMode"
      >
        <ToggleGroupItem
          v-for="(label, mode) in optimizerModeLabel"
          :key="mode"
          :value="mode"
          class="rounded-md border border-input px-3 py-1.5 text-sm data-[state=on]:bg-primary data-[state=on]:text-primary-foreground"
        >
          {{ label }}
        </ToggleGroupItem>
      </ToggleGroupRoot>
      <Button
        type="button"
        name="start-optimizer"
        size="sm"
        :disabled="!canStart"
        :aria-busy="pending"
        @click="runOptimizer"
      >
        <LoaderCircle
          v-if="pending"
          aria-hidden="true"
          data-icon="inline-start"
          class="animate-spin"
        />
        <Play v-else aria-hidden="true" data-icon="inline-start" />
        {{
          pending
            ? 'Starting optimizer…'
            : advanced
              ? 'Plan Next Batch'
              : active
                ? 'Replan Locally'
                : 'Run Optimizer'
        }}
      </Button>
    </div>
    <p :id="descriptionId" class="m-0 max-w-2xl text-xs text-muted-foreground">
      {{
        store.optimizerMode === 'full_portfolio'
          ? 'No order or lot count limit. Stock-sale permissions and financial limits still apply.'
          : 'At most 20 consolidated BUY and SELL orders total. One SELL may include multiple lots.'
      }}
      Plans use local holdings and prices; other account activity may be missing. No sync or price
      refresh is started.
    </p>
    <PortfolioDataTimes
      v-if="store.portfolio?.status === 'ready'"
      class="text-xs text-muted-foreground"
      source="local"
      :snapshot-at="store.portfolio.as_of"
      :prices-updated-at="store.portfolio.prices_updated_at"
    />
    <p v-if="active && store.transitionPlanningAvailable" class="m-0 text-xs text-muted-foreground">
      Replanning uses current local inputs and the transition's latest counted estimates. Without
      changes the same plan may return. After external trades, sync before planning again to refresh
      holdings, lots, and cash. Sync is recommended, not required.
    </p>
    <p v-if="transition.state.value?.planning_block_reason" role="status" class="m-0 text-sm">
      {{
        transition.state.value.planning_block_reason === 'paused'
          ? 'Resume the transition in Policy to plan again.'
          : 'Finish the transition and review actual YTD and tax assumptions in Policy before starting again.'
      }}
    </p>
    <p v-if="evidenceBlock" role="status" class="m-0 text-sm">{{ evidenceBlock }}</p>
    <Button
      v-if="evidenceBlock"
      type="button"
      variant="outline"
      size="sm"
      class="justify-self-start"
      :disabled="
        transition.state.loading ||
        transition.state.writing ||
        store.actionState.loadPortfolio.pending ||
        store.actionState.syncPortfolio.pending ||
        store.actionState.savePolicy.pending
      "
      @click="store.refreshTransitionEvidence"
      >Refresh local evidence</Button
    >
  </div>
</template>
