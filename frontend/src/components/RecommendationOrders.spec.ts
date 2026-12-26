import { renderToString } from '@vue/server-renderer';
import { createSSRApp, effectScope, nextTick, shallowRef } from 'vue';
import { afterEach, expect, it, vi } from 'vitest';
import { useBuyOrderReview } from '@/composables/useBuyOrderReview';
import { recommendationReviewFixture } from '@/test-utils/recommendation-review-fixture';
import type { BuyOrderReviewResponse } from '@/types/api';
import RecommendationOrders from './RecommendationOrders.vue';

function fixture() {
  const { run } = recommendationReviewFixture('shared-buy');
  const buy = run.consolidated_legs.find((leg) => leg.side === 'BUY')!;
  buy.dependencies = [];
  buy.details.depends_on_leg_ids = [];
  buy.shares = '1.001';
  buy.estimated_notional_usd = '50.05';
  run.cash_before_usd = '65.00';
  run.optimizer_metrics!.allocation_review = { settled_buying_power_usd: '60.00' };
  const response: BuyOrderReviewResponse = {
    run_id: run.run_id,
    basket_revision: run.basket_revision,
    leg_id: buy.leg_id,
    ticker: buy.ticker!,
    shares: buy.shares,
    estimated_unit_price_usd: buy.estimated_unit_price_usd,
    estimated_notional_usd: buy.estimated_notional_usd,
    quote_as_of: '2026-07-09T20:00:00Z',
    quote_status: 'CLOSING',
    proposed_trade_date: run.proposed_trade_date!,
    cash_usd: '65.00',
    settled_buying_power_usd: '60.00',
  };
  return { run, buy, response };
}

it('offers review only on an eligible independent BUY, without requesting it on render', async () => {
  const { run, buy } = fixture();
  const fetcher = vi.fn();
  vi.stubGlobal('fetch', fetcher);
  const render = (enableBuyReview: boolean) =>
    renderToString(createSSRApp(RecommendationOrders, { run, enableBuyReview, showOrders: true }));
  const html = await render(true);
  expect(html.match(/aria-label="Review order/g)).toHaveLength(1);
  expect(html).toContain('aria-label="Review order · BUY QXFU (#3)" aria-expanded="false"');
  expect(await render(false)).not.toContain('Review order');
  run.cash_before_usd = '50.049';
  expect(await render(true)).not.toContain('Review order');
  run.cash_before_usd = '65.00';
  buy.dependencies = [run.consolidated_legs[0]!.leg_id];
  expect(await render(true)).not.toContain('Review order');
  expect(fetcher).not.toHaveBeenCalled();
});

let scope: ReturnType<typeof effectScope> | undefined;
afterEach(() => {
  scope?.stop();
  scope = undefined;
  vi.unstubAllGlobals();
});

function prepare({ run, buy }: ReturnType<typeof fixture>) {
  const current = shallowRef(run);
  const eligible = shallowRef([buy]);
  const title = { focus: vi.fn() };
  const focusTrigger = vi.fn();
  const trigger = { focus: focusTrigger, isConnected: true } as unknown as HTMLElement;
  vi.stubGlobal('document', {
    activeElement: title,
    getElementById: (id: string) => (id === 'test-ticket-title' ? title : { contains: () => true }),
  });
  scope = effectScope();
  const review = scope.run(() => useBuyOrderReview(current, eligible, 'test-ticket'))!;
  return {
    current,
    eligible,
    open: () => review.toggleBuyReview(buy, trigger),
    title,
    focusTrigger,
    ...review,
  };
}

it('requests only the local frozen BUY identity, moves focus and restores it on dismissal', async () => {
  const example = fixture();
  const fetcher = vi.fn<typeof fetch>(() => Promise.resolve(Response.json(example.response)));
  vi.stubGlobal('fetch', fetcher);
  const ui = prepare(example);
  expect(fetcher).not.toHaveBeenCalled();
  await ui.open();
  expect(fetcher).toHaveBeenCalledOnce();
  const [path, init] = fetcher.mock.calls[0]!;
  expect(path).toBe(`/api/v1/orders/${example.buy.leg_id}/review`);
  expect(init).toMatchObject({ method: 'POST', mode: 'same-origin', redirect: 'error' });
  expect(init?.body).toBe(
    JSON.stringify({
      run_id: example.run.run_id,
      basket_revision: example.run.basket_revision,
    }),
  );
  expect(ui.buyReview.value?.result).toEqual(example.response);
  expect(ui.title.focus).toHaveBeenCalledOnce();
  ui.closeBuyReview(true);
  await nextTick();
  expect(ui.focusTrigger).toHaveBeenCalledOnce();
  expect(ui.buyReview.value).toBeNull();
});

it.each(['close', 'filter or disconnect', 'revision', 'navigation'] as const)(
  'discards a late review after %s invalidates the ticket',
  async (by) => {
    const example = fixture();
    const pending = Promise.withResolvers<Response>();
    const fetcher = vi.fn<typeof fetch>(() => pending.promise);
    vi.stubGlobal('fetch', fetcher);
    const ui = prepare(example);
    const opened = ui.open();
    if (by === 'close') ui.closeBuyReview(true);
    if (by === 'filter or disconnect') ui.eligible.value = [];
    if (by === 'revision') ui.current.value = { ...example.run, basket_revision: 2 };
    if (by === 'navigation') scope?.stop();
    expect(fetcher.mock.calls[0]?.[1]?.signal?.aborted).toBe(true);
    pending.resolve(Response.json(example.response));
    await opened;
    expect(ui.buyReview.value).toBeNull();
    expect(fetcher).toHaveBeenCalledOnce();
  },
);

it.each(['mismatch', 'conflict'] as const)('withholds ticket facts on %s', async (failure) => {
  const example = fixture();
  const fetcher = vi.fn<typeof fetch>(() =>
    Promise.resolve(
      failure === 'mismatch'
        ? Response.json({ ...example.response, shares: '1.002' })
        : Response.json(
            {
              code: 'stale_order_plan',
              message: 'Open the latest plan.',
              details: {},
              correlation_id: 'offline-test',
            },
            { status: 409 },
          ),
    ),
  );
  vi.stubGlobal('fetch', fetcher);
  const ui = prepare(example);
  await ui.open();
  expect(ui.buyReview.value?.error?.code).toBe(
    failure === 'mismatch' ? 'order_review_mismatch' : 'stale_order_plan',
  );
  expect(ui.buyReview.value?.result).toBeNull();
});
