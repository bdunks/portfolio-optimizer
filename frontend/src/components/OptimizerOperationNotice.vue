<script setup lang="ts">
import { computed } from 'vue';
import { Alert, AlertDescription } from '@/components/ui/alert';
import { Button } from '@/components/ui/button';
import { useWorkspaceStore } from '@/stores/workspace-store';
import type { OptimizerOperationResponse } from '@/types/api';

const store = useWorkspaceStore();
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
const message = computed(() => {
  if (store.optimizerOperationNotice) return store.optimizerOperationNotice;
  const operation = store.optimizerOperation;
  if (operation?.stage) return stages[operation.stage];
  if (operation?.outcome) return outcomes[operation.outcome];
  if (operation?.message) return operation.message;
  if (store.optimizerOperationPending) return 'Preparing optimizer operation';
  if (store.optimizerStartsAvailable === false) {
    return 'Optimizer starts and selection changes are unavailable pending coordinated planning-control activation. Saved baskets can still be opened and exported.';
  }
  return store.optimizerStartsAvailable === null ? 'Checking optimizer availability' : null;
});
</script>

<template>
  <Alert v-if="message" class="mt-3" variant="info">
    <AlertDescription>
      <p role="status">{{ message }}</p>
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
