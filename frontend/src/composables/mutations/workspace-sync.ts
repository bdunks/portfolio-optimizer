import { onScopeDispose, ref } from 'vue';
import { ApiError, type ApiClient } from '../../services/api';
import type { SyncOperationResponse } from '../../types/api';
import { checkOperation, createOperationTracker, startRejected } from './operation-tracker';

export function createWorkspaceSync(client: ApiClient) {
  const tracker = createOperationTracker('portfolio-sync-operation-id');
  const syncStage = ref<string | null>(null);
  const syncUnconfirmed = ref(false);
  let disposed = false;
  onScopeDispose(() => {
    disposed = true;
    tracker.stop();
  });

  async function run(start: boolean) {
    let id = tracker.rememberedOperation();
    let operation: SyncOperationResponse | null = null;
    try {
      if (start && !id) {
        id = globalThis.crypto.randomUUID();
        tracker.remember(id);
        syncStage.value = 'Starting portfolio sync';
        try {
          checkOperation(id, await client.syncPortfolio(id));
        } catch (error) {
          if (startRejected(error)) {
            tracker.forget(id);
            if (error.code !== 'sync_operation_busy') throw error;
            id = null;
          } else if (!(error instanceof ApiError) || error.code === 'operation_id_mismatch') {
            throw error;
          }
          // A lost response doesn't mean the POST failed. Read by ID, never replay it.
        }
      }
      if (!id) {
        operation = (await client.getActiveSyncOperation()).operation;
        if (!operation || disposed) return null;
        id = operation.operation_id;
        tracker.remember(id);
      }
      while (!disposed) {
        operation ??= await client.getSyncOperation(id);
        if (disposed) return null;
        checkOperation(id, operation);
        if (operation.status !== 'active') {
          tracker.forget(id);
          if (operation.status === 'completed' && operation.result) return operation.result;
          const error = operation.error;
          if (error)
            throw new ApiError(error.code, error.message, error.details, error.correlation_id);
          throw new ApiError('sync_failed', 'Could not confirm portfolio sync. Check Activity.');
        }
        syncStage.value = operation.stage ?? 'Syncing portfolio';
        operation = null;
        await tracker.nextPoll();
      }
      return null;
    } catch (error) {
      if (id && error instanceof ApiError && error.code === 'sync_operation_not_found') {
        tracker.forget(id);
      }
      throw error;
    } finally {
      syncStage.value = null;
      syncUnconfirmed.value = tracker.rememberedOperation() !== null;
    }
  }

  return { run, syncStage, syncUnconfirmed };
}
