import { afterEach, expect, it, vi } from 'vitest';
import { readSyncChoice, rememberSyncChoice } from './overview-sync-choice';

afterEach(() => vi.unstubAllGlobals());

it('defaults to Sync All for missing or invalid browser preferences and saves the chosen action', () => {
  const storage = new Map<string, string>();
  vi.stubGlobal('localStorage', {
    getItem: (key: string) => storage.get(key) ?? null,
    setItem: (key: string, value: string) => storage.set(key, value),
  });

  expect(readSyncChoice()).toBe('all');
  storage.set('portfolio-sync-choice', 'constructor');
  expect(readSyncChoice()).toBe('all');
  rememberSyncChoice('transactions');
  expect(storage.get('portfolio-sync-choice')).toBe('transactions');
  expect(readSyncChoice()).toBe('transactions');
});

it('remembers the action in memory when a browser write fails', () => {
  vi.stubGlobal('localStorage', {
    getItem: () => 'all',
    setItem: () => {
      throw new Error('Storage unavailable');
    },
  });

  rememberSyncChoice('holdings');
  expect(readSyncChoice()).toBe('holdings');
});
