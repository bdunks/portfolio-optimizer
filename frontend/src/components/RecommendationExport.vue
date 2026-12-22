<template>
  <div class="grid min-w-0 gap-2">
    <div
      role="group"
      aria-label="Export confirmed plan"
      :aria-busy="store.actionState.exportRun.pending"
      class="flex flex-wrap gap-2"
    >
      <Button variant="outline" size="sm" :disabled="blocked" @click="download('csv')"
        >Export CSV</Button
      >
      <Button variant="outline" size="sm" :disabled="blocked" @click="download('json')"
        >Export JSON</Button
      >
    </div>
    <ApiActionError
      :error="error"
      title="Recommendation export failed"
      :recovery="
        error?.status === 409
          ? 'This revision is no longer available. Reopen the plan from Activity and review the displayed revision before exporting again.'
          : 'Check the local API or reopen the plan from Activity before trying the export again.'
      "
    />
  </div>
</template>

<script setup lang="ts">
import { computed, shallowRef } from 'vue';
import ApiActionError from '@/components/ApiActionError.vue';
import { Button } from '@/components/ui/button';
import { ApiError, type ExportFormat } from '@/services/api';
import { useWorkspaceStore } from '@/stores/workspace-store';

const props = defineProps<{ runId: string; revision: number }>();
const store = useWorkspaceStore();
const error = shallowRef<ApiError | null>(null);
const blocked = computed(
  () =>
    store.actionState.exportRun.pending ||
    !props.runId ||
    !Number.isSafeInteger(props.revision) ||
    props.revision < 1,
);

async function download(format: ExportFormat): Promise<void> {
  if (blocked.value) return;
  const { runId, revision } = props;
  error.value = null;
  try {
    const result = await store.exportRun(runId, revision, format);
    if (
      format === 'json' &&
      (result.json?.run?.run_id !== runId || result.json.run.basket_revision !== revision)
    ) {
      throw new ApiError(
        'export_revision_mismatch',
        'The download did not identify the confirmed revision. No file was saved.',
      );
    }
    const url = URL.createObjectURL(result.blob);
    const anchor = document.createElement('a');
    try {
      anchor.href = url;
      anchor.download = result.filename;
      document.body.append(anchor);
      anchor.click();
    } finally {
      anchor.remove();
      URL.revokeObjectURL(url);
    }
  } catch (cause) {
    error.value =
      cause instanceof ApiError
        ? cause
        : new ApiError('download_failed', 'The browser could not save the export.');
  }
}
</script>
