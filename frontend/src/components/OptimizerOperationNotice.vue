<script setup lang="ts">
import { computed } from 'vue';
import { Alert, AlertDescription } from '@/components/ui/alert';
import { Button } from '@/components/ui/button';
import { useWorkspaceStore } from '@/stores/workspace-store';
import type { OptimizerOperationResponse } from '@/types/api';
import { optimizerModeLabel } from '@/utils/optimizer-mode';
import { optimizerComparisonSummary, recommendationCopy } from '@/pages/recommendations-state';

const props = defineProps<{ resultPresented?: boolean }>();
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
const operationMessage = computed(() => {
  const result = operation.value;
  if (result?.stage) return stages[result.stage];
  if (result?.status === 'completed' && result.result_run_id !== null) {
    if (store.optimizerOperationTracked) return 'Reading the confirmed basket revision';
    if (!resultMatches.value) return null;
    if (props.resultPresented) return null;
  }
  if (!result) return null;
  if (result.status === 'cancelled')
    return 'The optimizer request was cancelled. No plan was applied by this request.';
  if (result.status === 'stale')
    return 'Inputs changed while planning. No plan was applied by this request. Review the local planning inputs before trying again.';
  if (result.status === 'superseded')
    return 'This optimizer request was superseded. Review the current plan or observe the active request.';
  if (result.status === 'failed')
    return result.reason === 'optimizer_configuration_required'
      ? recommendationCopy.unavailable
      : recommendationCopy.failed;
  const outcome = result.outcome;
  if (outcome === 'validated' || outcome === 'validated_with_omissions')
    return 'The request finished. Its plan could not be verified for review.';
  return outcome ? recommendationCopy[outcome] : result.message;
});
const message = computed(() => {
  if (store.optimizerOperationNotice) return store.optimizerOperationNotice;
  if (operationMessage.value) return operationMessage.value;
  if (store.optimizerOperationPending) return 'Preparing optimizer operation';
  if (store.optimizerStartsAvailable === false) {
    return 'Optimizer starts and plan adjustments are unavailable. Saved plans can still be opened and exported.';
  }
  return store.optimizerStartsAvailable === null ? 'Checking optimizer availability' : null;
});
</script>

<template>
  <Alert v-if="message" class="mt-3" variant="info">
    <AlertDescription>
      <p :role="operation?.status === 'failed' ? 'alert' : 'status'">
        {{ message }}
      </p>
      <p v-if="operation && (operationMessage || terminalComparisons)">
        Optimizer request:
        {{ operation.kind === 'selection' ? 'Selection re-solve' : 'New plan' }} ·
        {{ optimizerModeLabel[operation.mode] }}
      </p>
      <details v-if="operation && operationMessage && !store.optimizerOperationTracked">
        <summary class="cursor-pointer font-medium">Technical details for this request</summary>
        <dl class="my-1">
          <div>
            <dt class="inline font-medium">Operation ID:</dt>
            <dd class="inline">{{ operation.operation_id }}</dd>
          </div>
          <div>
            <dt class="inline font-medium">Status code:</dt>
            <dd class="inline">{{ operation.status }}</dd>
          </div>
          <div v-if="operation.outcome">
            <dt class="inline font-medium">Outcome code:</dt>
            <dd class="inline">{{ operation.outcome }}</dd>
          </div>
          <div v-if="operation.reason">
            <dt class="inline font-medium">Reason code:</dt>
            <dd class="inline">{{ operation.reason }}</dd>
          </div>
          <div v-if="operation.message">
            <dt class="inline font-medium">API message:</dt>
            <dd class="inline">{{ operation.message }}</dd>
          </div>
        </dl>
        <p v-if="terminalComparisons">{{ terminalComparisons }}</p>
        <pre v-if="operation.details != null" class="m-0 whitespace-pre-wrap break-words">{{
          JSON.stringify(operation.details, null, 2)
        }}</pre>
      </details>
      <p
        v-if="
          store.currentRun &&
          store.optimizerOperation?.kind === 'selection' &&
          !store.optimizerOperationTracked &&
          !store.optimizerOperation.result_run_id
        "
      >
        The last confirmed plan was not replaced.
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
