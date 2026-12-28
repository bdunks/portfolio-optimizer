import { renderToString } from '@vue/server-renderer';
import type * as reka from 'reka-ui';
import { createSSRApp, effectScope, nextTick, shallowRef, type FunctionalComponent } from 'vue';
import { afterEach, expect, it, vi } from 'vitest';
import { useOrderReview } from '@/composables/useOrderReview';
import { recommendationReviewFixture } from '@/test-utils/recommendation-review-fixture';
import type { OrderPreviewResponse, OrderReviewResponse } from '@/types/api';
import { sumExactUsd } from '@/utils/exact-usd';
import RecommendationOrders from './RecommendationOrders.vue';
import OrderPreviewDialog from './OrderPreviewDialog.vue';

const dialogEvents = vi.hoisted(() => ({
  updateOpen: undefined as ((open: boolean) => void) | undefined,
}));

// Render actual dialog content in Node, replacing the portal and observing the dismissal event boundary.
vi.mock('reka-ui', async (importOriginal) => {
  const original = await importOriginal<typeof reka>();
  const { h } = await import('vue');
  return {
    ...original,
    DialogPortal: ((_, { slots }) => slots.default?.()) satisfies FunctionalComponent,
    DialogRoot: ((props, { attrs, slots }) => {
      dialogEvents.updateOpen = attrs['onUpdate:open'] as typeof dialogEvents.updateOpen;
      return h(original.DialogRoot, props, slots);
    }) satisfies FunctionalComponent,
  };
});

function fixture(side: 'BUY' | 'SELL' = 'BUY') {
  const { run } = recommendationReviewFixture('shared-buy');
  const leg = run.consolidated_legs.find((leg) => leg.side === side)!;
  if (side === 'BUY') {
    leg.dependencies = [];
    leg.details.depends_on_leg_ids = [];
    leg.shares = '1.001';
    leg.estimated_notional_usd = '50.05';
  }
  run.cash_before_usd = '65.00';
  run.optimizer_metrics!.allocation_review = { settled_buying_power_usd: '60.00' };
  const response: OrderReviewResponse = {
    side,
    lots: leg.selected_lots.map((lot) => ({ lot_id: lot.broker_lot_id, shares: lot.shares })),
    estimated_gain_usd:
      side === 'SELL' ? sumExactUsd([leg.net_st_realized_usd, leg.net_lt_realized_usd])! : null,
    run_id: run.run_id,
    basket_revision: run.basket_revision,
    leg_id: leg.leg_id,
    ticker: leg.ticker!,
    shares: leg.shares,
    estimated_unit_price_usd: leg.estimated_unit_price_usd,
    estimated_notional_usd: leg.estimated_notional_usd,
    quote_as_of: '2026-07-09T20:00:00Z',
    quote_status: 'CLOSING',
    proposed_trade_date: run.proposed_trade_date!,
    cash_usd: '65.00',
    settled_buying_power_usd: '60.00',
  };
  const previewResponse: OrderPreviewResponse = {
    review: response,
    broker: {
      preview_time: '2026-07-10T22:00:00Z',
      market_session: 'REGULAR',
      execution_date: null,
      estimated_order_value_usd: '50.05',
      estimated_commission_usd: '0',
      estimated_fees_usd: '0.01',
      estimated_total_usd: '50.06',
      estimated_net_usd: null,
      echoed_lots: null,
      messages: ['Next-session review'],
      disclosures: [],
      blockers: [],
    },
    observed_at: '2026-07-10T22:00:01Z',
    expires_at: '2026-07-10T22:02:50Z',
    blockers: [],
  };
  return { run, leg, response, previewResponse };
}

it('offers review regardless of opening funding and dependencies without requesting on render', async () => {
  const { run, leg } = fixture();
  const fetcher = vi.fn();
  vi.stubGlobal('fetch', fetcher);
  const render = (enableOrderReview: boolean) =>
    renderToString(
      createSSRApp(RecommendationOrders, { run, enableOrderReview, showOrders: true }),
    );
  const html = await render(true);
  expect(html.match(/aria-label="Review order/g)).toHaveLength(3);
  expect(html).toContain('aria-label="Review order · BUY QXFU (#3)" aria-expanded="false"');
  expect(html).toContain('aria-label="Review order · SELL QXAA (#1)" aria-expanded="false"');
  const buyButton = (markup: string) =>
    markup.match(/<button[^>]*aria-label="Review order · BUY[^>]*>/)?.[0];
  expect(buyButton(html)).not.toMatch(/\sdisabled(?:[=>]|\s)/);
  expect(buyButton(await render(false))).toMatch(/\sdisabled(?:[=>]|\s)/);
  run.cash_before_usd = '50.049';
  expect(buyButton(await render(true))).not.toMatch(/\sdisabled(?:[=>]|\s)/);
  run.cash_before_usd = '65.00';
  leg.dependencies = [run.consolidated_legs[0]!.leg_id];
  expect(buyButton(await render(true))).not.toMatch(/\sdisabled(?:[=>]|\s)/);
  expect(fetcher).not.toHaveBeenCalled();
});

let scope: ReturnType<typeof effectScope> | undefined;
afterEach(() => {
  scope?.stop();
  scope = undefined;
  vi.unstubAllGlobals();
});

function prepare({ run, leg }: ReturnType<typeof fixture>) {
  const current = shallowRef(run);
  const eligible = shallowRef([leg]);
  const title = { focus: vi.fn() };
  const trigger = { focus: vi.fn(), isConnected: true };
  const previewTrigger = { focus: vi.fn(), isConnected: true };
  const search = { focus: vi.fn() };
  vi.stubGlobal('document', {
    activeElement: title,
    getElementById: (id: string) => {
      if (id === 'test-ticket-title' || id.startsWith('test-ticket-status-')) return title;
      if (id === 'order-ticker-search') return search;
      return { contains: () => true };
    },
  });
  scope = effectScope();
  const ui = scope.run(() => useOrderReview(current, eligible, 'test-ticket'))!;
  return {
    current,
    eligible,
    open: () => ui.toggleReview(leg, trigger as unknown as HTMLElement),
    request: () => ui.requestPreview(previewTrigger as unknown as HTMLElement),
    title,
    trigger,
    previewTrigger,
    search,
    ...ui,
  };
}

it.each(['BUY', 'SELL'] as const)(
  'reviews one frozen %s locally, then previews only on explicit request',
  async (side) => {
    const example = fixture(side);
    const fetcher = vi
      .fn<typeof fetch>()
      .mockResolvedValueOnce(Response.json(example.response))
      .mockResolvedValueOnce(Response.json(example.previewResponse));
    vi.stubGlobal('fetch', fetcher);
    const ui = prepare(example);
    expect(fetcher).not.toHaveBeenCalled();
    await ui.open();
    expect(fetcher).toHaveBeenCalledOnce();
    expect(ui.review.value?.result).toEqual(example.response);
    expect(ui.title.focus).toHaveBeenCalledOnce();
    const previewing = ui.request();
    await ui.request();
    await previewing;
    expect(fetcher).toHaveBeenCalledTimes(2);
    for (const [index, action] of ['review', 'preview'].entries()) {
      const [path, init] = fetcher.mock.calls[index]!;
      expect(path).toBe(`/api/v1/orders/${example.leg.leg_id}/${action}`);
      expect(init).toMatchObject({ method: 'POST', mode: 'same-origin', redirect: 'error' });
      expect(JSON.parse(init?.body as string)).toEqual({
        run_id: example.run.run_id,
        basket_revision: example.run.basket_revision,
      });
    }
    expect(ui.preview.value?.result).toEqual(example.previewResponse);
    await renderToString(
      createSSRApp(OrderPreviewDialog, {
        preview: example.previewResponse,
        onDismiss: () => ui.closePreview(true),
      }),
    );
    // Reka emits this update both on Escape and on activating DialogClose.
    expect(dialogEvents.updateOpen).toBeTypeOf('function');
    dialogEvents.updateOpen?.(false);
    await nextTick();
    expect(ui.previewTrigger.focus).toHaveBeenCalledOnce();
    expect(ui.preview.value).toBeNull();
    expect(ui.review.value?.result).toEqual(example.response);
    expect(fetcher).toHaveBeenCalledTimes(2);
    ui.closeReview(true);
    await nextTick();
    expect(ui.trigger.focus).toHaveBeenCalledOnce();
  },
);

it.each(['close', 'filter or disconnect', 'material terms', 'revision', 'navigation'] as const)(
  'discards a late preview after %s invalidates the ticket',
  async (by) => {
    const example = fixture();
    const pending = Promise.withResolvers<Response>();
    const fetcher = vi
      .fn<typeof fetch>()
      .mockResolvedValueOnce(Response.json(example.response))
      .mockImplementationOnce(() => pending.promise);
    vi.stubGlobal('fetch', fetcher);
    const ui = prepare(example);
    await ui.open();
    const requested = ui.request();
    if (by === 'close') ui.closeReview(true);
    if (by === 'filter or disconnect') ui.eligible.value = [];
    if (by === 'material terms') ui.eligible.value = [{ ...example.leg, shares: '1.002' }];
    if (by === 'revision') ui.current.value = { ...example.run, basket_revision: 2 };
    if (by === 'navigation') scope?.stop();
    expect(fetcher.mock.calls[1]?.[1]?.signal?.aborted).toBe(true);
    pending.resolve(Response.json(example.previewResponse));
    await requested;
    if (by === 'filter or disconnect') expect(ui.search.focus).toHaveBeenCalledOnce();
    expect(ui.preview.value).toBeNull();
    expect(ui.review.value).toBeNull();
    expect(fetcher).toHaveBeenCalledTimes(2);
  },
);

it('withholds the preview action when the local SELL allocation differs from the plan', async () => {
  const { response, ...example } = fixture('SELL');
  const fetcher = vi.fn<typeof fetch>().mockResolvedValueOnce(
    Response.json({
      ...response,
      lots: response.lots.map((lot, index) => ({
        ...lot,
        lot_id: index ? lot.lot_id : 'SYNTHETIC-OTHER-LOT',
      })),
    }),
  );
  vi.stubGlobal('fetch', fetcher);
  const ui = prepare({ response, ...example });
  await ui.open();
  await ui.request();
  expect(ui.review.value?.error?.code).toBe('order_review_mismatch');
  expect(ui.review.value?.result).toBeNull();
  expect(fetcher).toHaveBeenCalledOnce();
});

it.each(['mismatch', 'gain mismatch', 'broker error', 'unexpected success envelope'] as const)(
  'keeps the ticket open on preview %s',
  async (failure) => {
    const example = fixture(failure === 'gain mismatch' ? 'SELL' : 'BUY');
    const fetcher = vi
      .fn<typeof fetch>()
      .mockResolvedValueOnce(Response.json(example.response))
      .mockResolvedValueOnce(
        failure === 'mismatch'
          ? Response.json({
              ...example.previewResponse,
              review: { ...example.response, shares: '1.002' },
            })
          : failure === 'gain mismatch'
            ? Response.json({
                ...example.previewResponse,
                review: { ...example.response, estimated_gain_usd: '999.00' },
              })
            : Response.json(
                {
                  code: 'etrade_preview_rejected',
                  message: 'Broker rejected the preview.',
                  details: {},
                  correlation_id: 'offline-test',
                },
                { status: failure === 'broker error' ? 502 : 200 },
              ),
      );
    vi.stubGlobal('fetch', fetcher);
    const ui = prepare(example);
    await ui.open();
    await ui.request();
    expect(ui.preview.value?.error?.code).toBe(
      failure === 'broker error' ? 'etrade_preview_rejected' : 'order_preview_mismatch',
    );
    expect(ui.preview.value?.result).toBeNull();
    expect(ui.review.value?.result).toEqual(example.response);
    expect(fetcher).toHaveBeenCalledTimes(2);
  },
);

it.each(['order_session_changed', 'etrade_preview_session'])(
  'requires fresh local review after preview session error %s',
  async (code) => {
    const example = fixture();
    const fetcher = vi
      .fn<typeof fetch>()
      .mockResolvedValueOnce(Response.json(example.response))
      .mockResolvedValueOnce(
        Response.json(
          {
            code,
            message: 'E*TRADE session changed. Review again.',
            details: {},
            correlation_id: 'offline-test',
          },
          { status: 409 },
        ),
      );
    vi.stubGlobal('fetch', fetcher);
    const ui = prepare(example);
    await ui.open();
    await ui.request();
    expect(ui.review.value?.result).toBeNull();
    expect(ui.review.value?.error?.code).toBe(code);
    await ui.request();
    expect(fetcher).toHaveBeenCalledTimes(2);
  },
);

it.each([
  'receipt',
  'order_preview_expired',
  'run_not_found',
  'stale_optimizer_basket',
  'order_workflow_unavailable',
  'order_already_submitted',
] as const)('keeps the correct ticket state for %s', async (outcome) => {
  const example = fixture();
  const id = example.leg.leg_id;
  example.previewResponse.approval_token = 'a'.repeat(64);
  example.previewResponse.expires_at = new Date(Date.now() + 120000).toISOString();
  vi.stubGlobal(
    'fetch',
    vi
      .fn<typeof fetch>()
      .mockResolvedValueOnce(Response.json(example.response))
      .mockResolvedValueOnce(Response.json(example.previewResponse))
      .mockResolvedValueOnce(
        outcome === 'receipt'
          ? Response.json({ broker_order_id: '456' })
          : Response.json(
              { code: outcome, message: 'Review again.', details: {}, correlation_id: 'offline' },
              {
                status:
                  outcome === 'order_workflow_unavailable'
                    ? 503
                    : outcome === 'run_not_found'
                      ? 404
                      : 409,
              },
            ),
      ),
  );
  const ui = prepare(example);
  await ui.open();
  await ui.request();
  await ui.placeOrder();
  if (outcome !== 'receipt' && outcome !== 'order_already_submitted') {
    expect(ui.review.value?.error?.code).toBe(outcome);
    expect(ui.submission(id)).toBeUndefined();
  } else {
    ui.closeReview();
    expect(ui.submission(id)).toContain(
      outcome === 'receipt' ? 'pending · Order 456' : 'Do not resubmit',
    );
  }
});

it('reports unavailable submission history until it can be restored', async () => {
  vi.stubGlobal(
    'fetch',
    vi
      .fn<typeof fetch>()
      .mockRejectedValueOnce(new Error('offline'))
      .mockResolvedValueOnce(Response.json([])),
  );
  const ui = prepare(fixture());
  await ui.restoreSubmissions();
  expect(ui.statusError.value).toBe(true);
  await ui.restoreSubmissions();
  expect(ui.statusError.value).toBe(false);
});

it('restores only matching revision status without a broker request', async () => {
  const example = fixture();
  const saved = {
    ...example.response,
    broker_order_id: null,
    status: 'May have been placed. Do not resubmit.',
  };
  const fetcher = vi.fn<typeof fetch>().mockResolvedValueOnce(Response.json([saved]));
  vi.stubGlobal('fetch', fetcher);
  const ui = prepare(example);
  await ui.restoreSubmissions();
  expect(ui.isUnresolved(saved.leg_id)).toBe(true);
  expect(ui.submission(saved.leg_id)).toContain('Do not resubmit');
  ui.current.value = { ...example.run, basket_revision: saved.basket_revision + 1 };
  expect(ui.submission(saved.leg_id)).toBeUndefined();
  expect(fetcher).toHaveBeenCalledWith(
    '/api/v1/orders/submissions',
    expect.objectContaining({ method: 'GET' }),
  );
});
it('submits only the approved preview once and keeps a lost response visible', async () => {
  const example = fixture();
  example.previewResponse.approval_token = 'a'.repeat(64);
  example.previewResponse.expires_at = new Date(Date.now() + 120000).toISOString();
  const fetcher = vi
    .fn<typeof fetch>()
    .mockResolvedValueOnce(Response.json(example.response))
    .mockResolvedValueOnce(Response.json(example.previewResponse))
    .mockRejectedValueOnce(new TypeError('connection lost'));
  vi.stubGlobal('fetch', fetcher);
  const ui = prepare(example);
  await ui.open();
  await ui.request();
  const html = await renderToString(
    createSSRApp(OrderPreviewDialog, { preview: example.previewResponse }),
  );
  expect(html).toContain(`Place BUY 1.001 ${example.leg.ticker}`);
  await Promise.all([ui.placeOrder(), ui.placeOrder()]);
  await ui.request();
  expect(fetcher).toHaveBeenCalledTimes(3);
  const [url, init] = fetcher.mock.calls[2]!;
  expect(url).toBe(`/api/v1/orders/${example.leg.leg_id}/submit`);
  expect(JSON.parse(init!.body as string)).toEqual({
    approval_token: example.previewResponse.approval_token,
    confirm: true,
    request_id: expect.any(String),
  });
  expect(ui.submission(example.leg.leg_id)).toContain('May have been placed. Do not resubmit.');
});
it('shows broker warnings and placement blockers on an expired SELL preview without a Place action', async () => {
  const { previewResponse: preview } = fixture('SELL');
  preview.broker.blockers = ['7086 · Substitution possible.'];
  preview.broker.disclosures = ['Broker disclosure.'];
  preview.broker.echoed_lots = [{ lot_id: 'SYNTHETIC-OTHER-LOT', shares: preview.review.shares }];
  vi.useFakeTimers({ now: new Date('2026-07-10T22:02:00Z') });
  try {
    const render = () => renderToString(createSSRApp(OrderPreviewDialog, { preview }));
    expect(await render()).toContain('Local preview deadline in 0:50');
    vi.setSystemTime(new Date('2026-07-10T22:02:51Z'));
    const html = await render();
    const titleId = html.match(/aria-labelledby="([^"]+)"/)?.[1];
    expect(titleId).toBeTruthy();
    expect(html).toContain(`id="${titleId}"`);
    expect(html).toContain('Preview only · SELL QXAA');
    expect(html).not.toContain('Lots checked');
    expect(html).toContain('Date unconfirmed');
    expect(html).toContain('The app does not recheck');
    expect(html).toContain('Placement blockers');
    expect(html).toContain('SYNTHETIC-OTHER-LOT');
    expect(html).toContain('Estimated total');
    expect(html).toContain('7086 · Substitution possible.');
    expect(html).toContain('Broker disclosure.');
    expect(html).toContain('Local preview deadline reached.');
    expect(html).toContain('Back to order');
    expect(html).not.toContain('Place SELL');
  } finally {
    vi.useRealTimers();
  }
});
