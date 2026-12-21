import { ApiError } from '../../services/api';
import type { OperationAccepted } from '../../types/api';

export function checkOperation(id: string, response: OperationAccepted): void {
  if (response.operation_id !== id) {
    throw new ApiError('operation_id_mismatch', 'The API returned a different operation');
  }
}

export function startRejected(error: unknown): error is ApiError {
  return (
    error instanceof ApiError &&
    (([400, 403, 404, 409, 422].includes(error.status ?? 0) &&
      error.code !== 'http_error' &&
      error.code !== 'invalid_json') ||
      ['optimizer_starts_unavailable', 'broker_unavailable', 'sync_unavailable'].includes(
        error.code,
      ))
  );
}

// Remember only the request ID. A refresh can recover even a lost POST response.
export function createOperationTracker(key: string) {
  let memory: string | null = null;
  let timer: ReturnType<typeof setTimeout> | undefined;
  let wake: (() => void) | undefined;

  function rememberedOperation() {
    try {
      return globalThis.localStorage.getItem(key) ?? memory;
    } catch {
      return memory;
    }
  }

  function remember(id: string) {
    memory = id;
    try {
      globalThis.localStorage.setItem(key, id);
    } catch {
      // Active work is also discoverable without browser storage.
    }
  }

  function forget(id: string) {
    if (memory === id) memory = null;
    try {
      if (globalThis.localStorage.getItem(key) === id) globalThis.localStorage.removeItem(key);
    } catch {
      // Storage is optional.
    }
  }

  function schedule(read: () => void) {
    clearTimeout(timer);
    timer = setTimeout(read, 650);
  }

  function stop() {
    clearTimeout(timer);
    wake?.();
    wake = undefined;
  }

  function nextPoll() {
    return new Promise<void>((resolve) => {
      wake = resolve;
      schedule(resolve);
    });
  }

  return { rememberedOperation, remember, forget, schedule, nextPoll, stop };
}
