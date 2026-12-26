import { createPinia } from 'pinia';
import { effectScope, ref } from 'vue';
import { afterEach, expect, it, vi } from 'vitest';
import { createApiClient } from '@/services/api';
import { createWorkspaceStore } from '@/stores/workspace-store';
import type { EtradeAuthStatusResponse } from '@/types/api';
import { useLocalBuyReview } from './useLocalBuyReview';

const midnight = '2026-07-10T04:00:00Z';
let dispose: (() => void) | undefined;

afterEach(() => {
  dispose?.();
  dispose = undefined;
  vi.useRealTimers();
});

async function prepare(idleExpiresAt: string, brokerMode = 'etrade') {
  vi.useFakeTimers();
  vi.setSystemTime(new Date('2026-07-10T03:59:50Z'));
  const status: EtradeAuthStatusResponse = {
    available: true,
    authenticated: true,
    status: 'authenticated',
    message: 'Connected',
    account_id_key: null,
    phase: 3,
    expires_at: midnight,
    idle_expires_at: idleExpiresAt,
  };
  const fetcher = vi.fn<typeof fetch>((path) => {
    if (path === '/health') {
      return Promise.resolve(
        Response.json({
          status: 'ok',
          schema_ready: true,
          broker_mode: brokerMode,
          live_broker_enabled: false,
          order_submission_enabled: false,
        }),
      );
    }
    if (path === '/api/v1/auth/etrade/status') return Promise.resolve(Response.json(status));
    throw new Error(`Unexpected request: ${typeof path === 'string' ? path : 'non-string URL'}`);
  });
  const store = createWorkspaceStore(createApiClient(fetcher))(createPinia());
  const frozenTransition = ref(true);
  const proposedTradeDate = ref('2026-07-09');
  const scope = effectScope();
  dispose = () => {
    scope.stop();
    store.$dispose();
  };
  const review = scope.run(() =>
    useLocalBuyReview(
      store,
      () => frozenTransition.value,
      () => proposedTradeDate.value,
    ),
  )!;
  await store.loadHealth();
  return { ...review, fetcher, store, frozenTransition, proposedTradeDate };
}

it('checks local E*TRADE status on entry and requires a frozen transition and today’s Eastern date', async () => {
  const review = await prepare(midnight);
  await review.store.loadEtradeAuthStatus();
  expect(review.localReviewBlock.value).toContain('Check the managed E*TRADE connection');
  await review.checkConnection();
  expect(review.fetcher.mock.lastCall).toMatchObject([
    '/api/v1/auth/etrade/status',
    { method: 'GET', mode: 'same-origin', redirect: 'error' },
  ]);
  expect(review.localReviewBlock.value).toBeNull();
  review.frozenTransition.value = false;
  expect(review.localReviewBlock.value).toContain('frozen transition budget');
  review.frozenTransition.value = true;
  review.proposedTradeDate.value = '2026-07-10';
  expect(review.localReviewBlock.value).toContain('today’s Eastern date');
});

it('does not query E*TRADE status in a non-E*TRADE workspace', async () => {
  const review = await prepare(midnight, 'unavailable');
  await review.checkConnection();
  expect(review.fetcher).toHaveBeenCalledOnce();
  expect(review.localReviewBlock.value).not.toBeNull();
});

it.each([
  ['idle expiry', '2026-07-10T03:59:55Z', 5_000, 'Check the managed E*TRADE connection'],
  ['Eastern midnight', '2026-07-10T05:00:00Z', 10_000, 'today’s Eastern date'],
] as const)('withdraws local review at %s without polling', async (_, idle, delay, reason) => {
  const review = await prepare(idle);
  await review.checkConnection();
  vi.advanceTimersByTime(delay - 1);
  expect(review.localReviewBlock.value).toBeNull();
  vi.advanceTimersByTime(1);
  expect(review.localReviewBlock.value).toContain(reason);
  expect(review.fetcher).toHaveBeenCalledTimes(2);
});
