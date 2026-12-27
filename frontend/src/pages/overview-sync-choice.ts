import type { SyncRequest } from '@/types/api';

export type SyncChoice = NonNullable<SyncRequest['scope']> | 'prices';

export const syncChoices: Record<SyncChoice, string> = {
  all: 'Sync All',
  prices: 'Prices',
  transactions: 'Transactions',
  holdings: 'Holdings',
};

const storageKey = 'portfolio-sync-choice';
let memory: SyncChoice = 'all';
let storageWriteFailed = false;

function isSyncChoice(value: string | null): value is SyncChoice {
  return value !== null && Object.hasOwn(syncChoices, value);
}

export function readSyncChoice(): SyncChoice {
  if (storageWriteFailed) return memory;
  try {
    const saved = globalThis.localStorage.getItem(storageKey);
    memory = isSyncChoice(saved) ? saved : 'all';
    return memory;
  } catch {
    return memory;
  }
}

export function rememberSyncChoice(choice: SyncChoice): void {
  memory = choice;
  try {
    globalThis.localStorage.setItem(storageKey, choice);
    storageWriteFailed = false;
  } catch {
    storageWriteFailed = true;
  }
}
