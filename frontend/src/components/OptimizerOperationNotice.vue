<script setup lang="ts">
import { computed } from 'vue';
import { Alert, AlertDescription } from '@/components/ui/alert';
import { Button } from '@/components/ui/button';
import { useWorkspaceStore } from '@/stores/workspace-store';
import type { OptimizerOperationResponse } from '@/types/api';
import { optimizerModeLabel } from '@/utils/optimizer-mode';
import { optimizerComparisonSummary } from '@/pages/recommendations-state';

const store = useWorkspaceStore();
const operation = computed(() => store.optimizerOperation);
const resultMatches = computed(() => {
  const result = operation.value;
  const run = store.currentRun;
  return (
    store.currentRunView === 'current' &&
    result?.result_run_id != null &&
    run?.run_id === result.result_run_id &&
    run.basket_revision === result.basket_revision
  );
});
const terminalComparisons = computed(() => {
  const result = operation.value;
  const details = result?.details;
  return result?.status === 'completed' &&
    !store.optimizerOperationTracked &&
    (result.result_run_id === null || resultMatches.value) &&
    details &&
    typeof details === 'object' &&
    !Array.isArray(details)
    ? optimizerComparisonSummary(details.comparisons, result.kind === 'selection')
    : null;
});
const stages: Record<NonNullable<OptimizerOperationResponse['stage']>, string> = {
  preparing: 'Preparing frozen inputs',
  comparing: 'Comparing baskets',
  sizing: 'Sizing and repairing trades',
  validating: 'Independently validating the basket',
  publishing: 'Publishing the confirmed result',
  stopping: 'Stopping and cleaning up optimizer work',
};
const outcomes: Record<NonNullable<OptimizerOperationResponse['outcome']>, string> = {
  validated: 'Confirmed basket ready',
  validated_with_omissions: 'Confirmed best-found basket ready; some comparisons were incomplete',
  no_beneficial_trades: 'No beneficial trades found in completed comparisons',
  inconclusive: 'No eligible validated result; the search was inconclusive',
  infeasible: 'No feasible result within the requested scope',
};
const operationMessage = computed(() => {
  const result = operation.value;
  if (result?.stage) return stages[result.stage];
  if (result?.status === 'completed' && result.result_run_id !== null) {
    if (store.optimizerOperationTracked) return 'Reading the confirmed basket revision';
    if (!resultMatches.value) return null;
  }
  if (result?.outcome) return outcomes[result.outcome];
  if (result?.message) return result.message;
  if (result?.status === 'stale') return 'Optimizer inputs changed; no basket was applied.';
  if (result?.status === 'superseded') return 'The optimizer request was superseded.';
  return null;
});
const message = computed(() => {
  if (store.optimizerOperationNotice) return store.optimizerOperationNotice;
  if (operationMessage.value) return operationMessage.value;
  if (store.optimizerOperationPending) return 'Preparing optimizer operation';
  if (store.optimizerStartsAvailable === false) {
    return 'Optimizer starts and selection changes are unavailable. Saved baskets can still be opened and exported.';
  }
  return store.optimizerStartsAvailable === null ? 'Checking optimizer availability' : null;
});
</script>

<template>
  <Alert v-if="message" class="mt-3" variant="info">
    <AlertDescription>
      <p role="status">{{ message }}</p>
      <p v-if="operation && (operationMessage || terminalComparisons)">
        Optimizer request:
        {{ operation.kind === 'selection' ? 'Selection re-solve' : 'New plan' }} ·
        {{ optimizerModeLabel[operation.mode] }}
      </p>
      <p v-if="terminalComparisons">{{ terminalComparisons }}</p>
      <p
        v-if="
          store.currentRun &&
          store.optimizerOperation?.kind === 'selection' &&
          !store.optimizerOperationTracked &&
          !store.optimizerOperation.result_run_id
        "
      >
        The last confirmed basket was not replaced.
      </p>
      <p v-if="store.canStopTrackingOptimizer">
        Stop tracking only forgets this request in this browser. It does not cancel server work if
        the request arrives later.
      </p>
      <div class="flex flex-wrap gap-2">
        <Button
          v-if="
            store.optimizerOperationTracked &&
            (!store.optimizerOperation || store.optimizerOperation.status === 'active')
          "
          type="button"
          variant="outline"
          size="sm"
          @click="store.cancelOptimizer()"
        >
          Cancel optimizer operation
        </Button>
        <Button
          v-if="
            store.optimizerOperationNotice ||
            (store.optimizerOperationPending && !store.optimizerOperation)
          "
          type="button"
          variant="outline"
          size="sm"
          :disabled="store.optimizerOperationObserving"
          @click="store.observeOptimizer()"
        >
          Observe optimizer operation
        </Button>
        <Button
          v-if="store.canStopTrackingOptimizer"
          type="button"
          variant="outline"
          size="sm"
          @click="store.stopTrackingOptimizer()"
        >
          Stop tracking
        </Button>
      </div>
    </AlertDescription>
  </Alert>
</template>
