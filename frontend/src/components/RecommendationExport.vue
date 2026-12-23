<template>
  <div class="contents">
    <DropdownMenu :open="open && !blocked" @update:open="open = $event && !blocked">
      <DropdownMenuTrigger as-child>
        <Button
          type="button"
          :aria-disabled="blocked || undefined"
          :aria-busy="store.actionState.exportRun.pending"
          class="aria-disabled:opacity-50"
        >
          Export
          <LoaderCircle
            v-if="store.actionState.exportRun.pending"
            aria-hidden="true"
            data-icon="inline-end"
            class="animate-spin"
          />
          <ChevronDown v-else aria-hidden="true" data-icon="inline-end" />
        </Button>
      </DropdownMenuTrigger>
      <DropdownMenuContent align="end">
        <DropdownMenuGroup>
          <DropdownMenuItem :disabled="blocked" @select="download('csv')">
            Export CSV
          </DropdownMenuItem>
          <DropdownMenuItem :disabled="blocked" @select="download('json')">
            Export JSON
          </DropdownMenuItem>
        </DropdownMenuGroup>
      </DropdownMenuContent>
    </DropdownMenu>
    <ApiActionError
      class="basis-full"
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
import { computed, ref, shallowRef } from 'vue';
import { ChevronDown, LoaderCircle } from '@lucide/vue';
import ApiActionError from '@/components/ApiActionError.vue';
import { Button } from '@/components/ui/button';
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuGroup,
  DropdownMenuItem,
  DropdownMenuTrigger,
} from '@/components/ui/dropdown-menu';
import { ApiError, type ExportFormat } from '@/services/api';
import { useWorkspaceStore } from '@/stores/workspace-store';
const props = defineProps<{ runId: string; revision: number }>();
const store = useWorkspaceStore();
// Keep the trigger focusable when a selection closes the menu and starts a download.
const open = ref(false);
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
