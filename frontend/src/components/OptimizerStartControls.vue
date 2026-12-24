<script setup lang="ts">
import { computed, onMounted, useId } from 'vue';
import { LoaderCircle, Play } from '@lucide/vue';
import { ToggleGroupItem, ToggleGroupRoot } from 'reka-ui';
import PortfolioDataTimes from '@/components/PortfolioDataTimes.vue';
import { Button } from '@/components/ui/button';
import { useWorkspaceStore } from '@/stores/workspace-store';
import { optimizerModeLabel } from '@/utils/optimizer-mode';

const props = defineProps<{ ready: boolean; overview?: boolean }>();
const emit = defineEmits<{ started: [] }>();
const store = useWorkspaceStore();
const descriptionId = useId();
const transition = store.transition;
const verifiedTransition = computed(() =>
  !props.overview ||
  (transition.state.ready && !transition.state.loading && !transition.state.writing)
    ? transition.state.value
    : null,
);
const active = computed(() => verifiedTransition.value?.status === 'active');
const advanced = computed(transition.hasCurrentAdvance);
const evidenceBlock = computed(transition.evidenceBlockReason);
const canStart = computed(() => props.ready && store.canStartOptimizer);
onMounted(() => {
  if (!props.overview) void store.loadTransition();
});
const pending = computed(() => store.actionState.runOptimizer.pending);

function chooseMode(value: unknown): void {
  if (value === 'orders_20' || value === 'full_portfolio') store.optimizerMode = value;
}

async function runOptimizer(): Promise<void> {
  if (!canStart.value) return;
  try {
    const request = active.value
      ? store.planNextBatch()
      : store.runOptimizer({ mode: store.optimizerMode });
    emit('started');
    await request;
  } catch {
    // The workspace shows the structured request error.
  }
}
</script>

<template>
  <div class="grid min-w-0 gap-1" :class="{ 'overview-start-controls': overview }">
    <div class="optimizer-start-row flex flex-wrap items-center gap-2">
      <ToggleGroupRoot
        type="single"
        :model-value="store.optimizerMode"
        :disabled="store.optimizerOperationTracked"
        aria-label="New plan scope"
        :aria-describedby="descriptionId"
        class="optimizer-scope flex flex-wrap gap-1"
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
        :size="overview ? 'default' : 'sm'"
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
        <Play v-else-if="!overview" aria-hidden="true" data-icon="inline-start" />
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
    <p :id="descriptionId" class="optimizer-hint m-0 max-w-2xl text-xs text-muted-foreground">
      {{
        overview
          ? store.optimizerMode === 'full_portfolio'
            ? 'No order or lot limit. The same sale permissions and financial limits apply.'
            : 'Up to 20 consolidated buy and sell orders combined. One sale can include several lots.'
          : store.optimizerMode === 'full_portfolio'
            ? 'No order or lot count limit. Stock-sale permissions and financial limits still apply.'
            : 'At most 20 consolidated BUY and SELL orders total. One SELL may include multiple lots.'
      }}
      <template v-if="!overview">
        Plans use local holdings and prices; other account activity may be missing. No sync or price
        refresh is started.
      </template>
    </p>
    <p v-if="overview" class="optimizer-hint text-xs text-muted-foreground">
      Uses local holdings and prices. Activity since the last sync may be missing. No orders are
      placed.
    </p>
    <PortfolioDataTimes
      v-if="store.portfolio?.status === 'ready' && (!overview || active)"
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
    <p v-if="verifiedTransition?.planning_block_reason" role="status" class="m-0 text-sm">
      {{
        verifiedTransition.planning_block_reason === 'paused'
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

<style scoped>
.overview-start-controls .optimizer-start-row {
  margin: 12px 0 4px;
}
.overview-start-controls [name='start-optimizer'] {
  margin-inline-start: 4px;
  min-height: 36px;
  padding-inline: 12px;
  border-radius: 6px;
}
.overview-start-controls .optimizer-scope {
  gap: 8px;
}
.overview-start-controls .optimizer-scope button {
  min-height: 36px;
  font-weight: 550;
}
.overview-start-controls .optimizer-scope button[data-state='on'] {
  color: var(--primary);
  border-color: var(--primary);
  background: var(--accent);
  box-shadow: inset 0 0 0 1px var(--primary);
}
.overview-start-controls .optimizer-scope button:disabled {
  opacity: 0.5;
}
.overview-start-controls .optimizer-hint {
  max-width: 75ch;
  font-size: 0.8125rem;
  line-height: 1.385;
}
.overview-start-controls .optimizer-hint + .optimizer-hint {
  margin-top: 4px;
}
@container (width < 680px) {
  .overview-start-controls .optimizer-scope {
    flex-basis: 100%;
  }
  .overview-start-controls .optimizer-scope button {
    min-height: 44px;
    padding-inline: 10px;
  }
  .overview-start-controls [name='start-optimizer'] {
    min-height: 44px;
    margin-inline-start: 0;
  }
}
</style>
