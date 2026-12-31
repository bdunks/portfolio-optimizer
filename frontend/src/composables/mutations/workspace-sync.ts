import { onScopeDispose, ref } from 'vue';
import { ApiError, type ApiClient } from '../../services/api';
import type { SyncOperationResponse, SyncRequest } from '../../types/api';
import { checkOperation, createOperationTracker, startRejected } from './operation-tracker';

export function createWorkspaceSync(client: ApiClient) {
  const tracker = createOperationTracker('portfolio-sync-operation-id');
  const syncScope = ref<SyncOperationResponse['scope'] | null>(null);
  const syncStage = ref<string | null>(null);
  const syncUnconfirmed = ref(false);
  let disposed = false;
  onScopeDispose(() => {
    disposed = true;
    tracker.stop();
  });

  async function run(start: boolean, scope?: SyncRequest['scope']) {
    let id = tracker.rememberedOperation();
    syncScope.value = null;
    let operation: SyncOperationResponse | null = null;
    try {
      if (start && !id) {
        id = globalThis.crypto.randomUUID();
        tracker.remember(id);
        syncScope.value = scope ?? 'all';
        syncStage.value = 'Starting request';
        try {
          checkOperation(id, await client.syncPortfolio(id, scope));
        } catch (error) {
          if (startRejected(error)) {
            tracker.forget(id);
            if (error.code !== 'sync_operation_busy') throw error;
            syncScope.value = null;
            syncStage.value = null;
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
        syncScope.value = operation.scope;
        if (operation.status !== 'active') {
          tracker.forget(id);
          if (operation.status === 'completed' && operation.result) return operation.result;
          const error = operation.error;
          if (error)
            throw new ApiError(error.code, error.message, error.details, error.correlation_id);
          throw new ApiError('sync_failed', 'Could not confirm portfolio sync. Check Activity.');
        }
        syncStage.value = operation.stage ?? 'In progress';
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

  return { run, syncStage, syncScope, syncUnconfirmed };
}
