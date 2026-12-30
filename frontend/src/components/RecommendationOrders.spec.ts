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

it('offers preview regardless of opening funding and dependencies without requesting on render', async () => {
  const { run, leg } = fixture();
  const fetcher = vi.fn();
  vi.stubGlobal('fetch', fetcher);
  const render = (enableOrderReview: boolean) =>
    renderToString(
      createSSRApp(RecommendationOrders, { run, enableOrderReview, showOrders: true }),
    );
  const html = await render(true);
  expect(html.match(/aria-label="Preview with E\*TRADE/g)).toHaveLength(3);
  expect(html).toContain('aria-label="Preview with E*TRADE · BUY QXFU (#3)"');
  expect(html).toContain('aria-label="Preview with E*TRADE · SELL QXAA (#1)"');
  const buyButton = (markup: string) =>
    markup.match(/<button[^>]*aria-label="Preview with E\*TRADE · BUY[^>]*>/)?.[0];
  expect(buyButton(html)).not.toMatch(/\sdisabled(?:[=>]|\s)/);
  expect(buyButton(await render(false))).toMatch(/\sdisabled(?:[=>]|\s)/);
  run.cash_before_usd = '50.049';
  expect(buyButton(await render(true))).not.toMatch(/\sdisabled(?:[=>]|\s)/);
  run.cash_before_usd = '65.00';
  leg.dependencies = [run.consolidated_legs[0]!.leg_id];
  const funded = await render(true);
  expect(funded).toContain('Est. proceeds');
  expect(funded).toContain('Est. cost');
  expect(funded).toContain('Uses planned QXAA proceeds');
  expect(funded).toContain('2 lots · Planned loss −$35.00');
  expect(buyButton(funded)).not.toMatch(/\sdisabled(?:[=>]|\s)/);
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
  const search = { focus: vi.fn() };
  vi.stubGlobal('document', {
    activeElement: trigger,
    getElementById: (id: string) => {
      if (id.startsWith('test-ticket-status-')) return title;
      if (id === 'order-ticker-search') return search;
      return { contains: () => true };
    },
  });
  scope = effectScope();
  const ui = scope.run(() => useOrderReview(current, eligible, 'test-ticket'))!;
  return {
    current,
    eligible,
    request: () => ui.requestPreview(leg, trigger as unknown as HTMLElement),
    refresh: () => ui.requestPreview(leg),
    trigger,
    search,
    ...ui,
  };
}

it.each(['BUY', 'SELL'] as const)(
  'requests one %s preview directly and returns focus to the row on dismissal',
  async (side) => {
    const example = fixture(side);
    const fetcher = vi
      .fn<typeof fetch>()
      .mockResolvedValueOnce(Response.json(example.previewResponse));
    vi.stubGlobal('fetch', fetcher);
    const ui = prepare(example);
    expect(fetcher).not.toHaveBeenCalled();
    await Promise.all([ui.request(), ui.request()]);
    expect(fetcher).toHaveBeenCalledOnce();
    const [path, init] = fetcher.mock.calls[0]!;
    expect(path).toBe(`/api/v1/orders/${example.leg.leg_id}/preview`);
    expect(init).toMatchObject({ method: 'POST', mode: 'same-origin', redirect: 'error' });
    expect(JSON.parse(init?.body as string)).toEqual({
      run_id: example.run.run_id,
      basket_revision: example.run.basket_revision,
    });
    expect(ui.preview.value?.result).toEqual(example.previewResponse);
    const html = await renderToString(
      createSSRApp(OrderPreviewDialog, {
        preview: example.previewResponse,
        leg: example.leg,
        asOf: example.run.as_of,
        onDismiss: () => ui.closePreview(true),
      }),
    );
    if (side === 'BUY') {
      expect(html).toContain('Settled buying power');
      expect(html).not.toContain('Tax lots');
    }
    expect(dialogEvents.updateOpen).toBeTypeOf('function');
    dialogEvents.updateOpen?.(false);
    await nextTick();
    expect(ui.preview.value).toBeNull();
    expect(ui.trigger.focus).toHaveBeenCalledOnce();
    expect(fetcher).toHaveBeenCalledOnce();
  },
);

it.each(['close', 'filter or disconnect', 'material terms', 'revision', 'navigation'] as const)(
  'discards a late preview after %s invalidates the ticket',
  async (by) => {
    const example = fixture();
    const pending = Promise.withResolvers<Response>();
    const fetcher = vi.fn<typeof fetch>().mockImplementationOnce(() => pending.promise);
    vi.stubGlobal('fetch', fetcher);
    const ui = prepare(example);
    const requested = ui.request();
    if (by === 'close') ui.closePreview(true);
    if (by === 'filter or disconnect') ui.eligible.value = [];
    if (by === 'material terms') ui.eligible.value = [{ ...example.leg, shares: '1.002' }];
    if (by === 'revision') ui.current.value = { ...example.run, basket_revision: 2 };
    if (by === 'navigation') scope?.stop();
    expect(fetcher.mock.calls[0]?.[1]?.signal?.aborted).toBe(true);
    pending.resolve(Response.json(example.previewResponse));
    await requested;
    if (by === 'filter or disconnect') expect(ui.search.focus).toHaveBeenCalledOnce();
    expect(ui.preview.value).toBeNull();
    expect(fetcher).toHaveBeenCalledOnce();
  },
);

it('does not offer approval when the saved instruction in a SELL preview differs from the plan', async () => {
  const example = fixture('SELL');
  example.previewResponse.review.lots[0]!.lot_id = 'OTHER';
  vi.stubGlobal(
    'fetch',
    vi.fn<typeof fetch>().mockResolvedValueOnce(Response.json(example.previewResponse)),
  );
  const ui = prepare(example);
  await ui.request();
  expect(ui.preview.value?.error?.code).toBe('order_preview_mismatch');
  expect(ui.preview.value?.result).toBeNull();
});

it.each(['mismatch', 'gain mismatch', 'broker error', 'unexpected success envelope'] as const)(
  'shows a row error on preview %s',
  async (failure) => {
    const example = fixture(failure === 'gain mismatch' ? 'SELL' : 'BUY');
    const fetcher = vi.fn<typeof fetch>().mockResolvedValueOnce(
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
    await ui.request();
    expect(ui.preview.value?.error?.code).toBe(
      failure === 'broker error' ? 'etrade_preview_rejected' : 'order_preview_mismatch',
    );
    expect(ui.preview.value?.result).toBeNull();
    expect(fetcher).toHaveBeenCalledOnce();
  },
);

it.each([
  'receipt',
  'order_preview_expired',
  'order_placement_rejected',
  'run_not_found',
  'stale_optimizer_basket',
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
      .mockResolvedValueOnce(Response.json(example.previewResponse))
      .mockResolvedValueOnce(
        outcome === 'receipt'
          ? Response.json({ broker_order_id: '456' })
          : Response.json(
              {
                code: outcome,
                message: 'Request a new preview.',
                details: {},
                correlation_id: 'offline',
              },
              {
                status: outcome === 'run_not_found' ? 404 : 409,
              },
            ),
      ),
  );
  const ui = prepare(example);
  await ui.request();
  await ui.placeOrder();
  if (outcome !== 'receipt' && outcome !== 'order_already_submitted') {
    expect(ui.placementErrors.get(ui.ticketKey(id))?.code).toBe(outcome);
    expect(ui.submission(id)).toBeUndefined();
  } else {
    expect(ui.submission(id)?.text).toContain(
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
  expect(ui.submission(saved.leg_id)?.text).toContain('Do not resubmit');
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
    .mockResolvedValueOnce(Response.json(example.previewResponse))
    .mockRejectedValueOnce(new TypeError('connection lost'));
  vi.stubGlobal('fetch', fetcher);
  const ui = prepare(example);
  await ui.request();
  const html = await renderToString(
    createSSRApp(OrderPreviewDialog, {
      preview: example.previewResponse,
      leg: example.leg,
      asOf: example.run.as_of,
    }),
  );
  expect(html).toContain(`Place BUY 1.001 ${example.leg.ticker}`);
  await Promise.all([ui.placeOrder(), ui.placeOrder()]);
  await ui.request();
  expect(fetcher).toHaveBeenCalledTimes(2);
  const [url, init] = fetcher.mock.calls[1]!;
  expect(url).toBe(`/api/v1/orders/${example.leg.leg_id}/submit`);
  expect(JSON.parse(init!.body as string)).toEqual({
    approval_token: example.previewResponse.approval_token,
    confirm: true,
    request_id: expect.any(String),
  });
  expect(ui.submission(example.leg.leg_id)?.text).toContain(
    'May have been placed. Do not resubmit.',
  );
});
it('shows all frozen lots in website order, separate proceeds, and routine details behind folds', async () => {
  const { leg, run, previewResponse: preview } = fixture('SELL');
  const sold = leg.selected_lots[0]!;
  leg.plan_lots = [
    {
      broker_lot_id: sold.broker_lot_id,
      acquired_date: '2026-03-12',
      cost_per_share_usd: '50.123456',
      available_shares: '20',
      st_lt: 'ST',
    },
    {
      broker_lot_id: 'UNSELECTED',
      acquired_date: '2026-03-12',
      cost_per_share_usd: '48.125000',
      available_shares: '2',
      st_lt: 'ST',
    },
  ];
  preview.broker.estimated_total_usd = '-50.06';
  preview.broker.disclosures = ['Broker disclosure.'];
  preview.broker.blockers = ['Broker requires attention.'];
  preview.expires_at = '2020-01-01T00:00:00Z';
  const html = await renderToString(
    createSSRApp(OrderPreviewDialog, { preview, leg, asOf: run.as_of }),
  );
  expect(html).toContain('03/12/2026');
  expect(html).toContain('48.125000');
  expect(html.indexOf('48.125000')).toBeLessThan(html.indexOf('50.123456'));
  expect(html).toContain('Verify final lot assignment at E*TRADE after the fill');
  expect(html).toMatch(/Est\. proceeds<\/dt><dd[^>]*>\$50\.06/);
  expect(html).toContain('Plan gain / loss');
  expect(html.indexOf('Broker requires attention.')).toBeLessThan(html.indexOf('<details'));
  expect(html).toMatch(
    /<details[^>]*>.*E\*TRADE details.*Next-session review.*Broker disclosure.*<\/details>/s,
  );
  expect(html).toContain('Refresh preview');
  expect(html).not.toContain('Place SELL');
});

it.each(['BUY', 'SELL'] as const)(
  'refreshes an expired %s in place, then submits only the newly approved ticket',
  async (side) => {
    const example = fixture(side);
    const expired = {
      ...example.previewResponse,
      approval_token: 'expired',
      expires_at: '2020-01-01T00:00:00Z',
    };
    const fresh = {
      ...expired,
      approval_token: 'fresh',
      expires_at: new Date(Date.now() + 120000).toISOString(),
    };
    const fetcher = vi
      .fn<typeof fetch>()
      .mockResolvedValueOnce(Response.json(expired))
      .mockRejectedValueOnce(new TypeError('offline'))
      .mockResolvedValueOnce(Response.json(fresh))
      .mockResolvedValueOnce(Response.json({ broker_order_id: '123' }));
    vi.stubGlobal('fetch', fetcher);
    const ui = prepare(example);
    await ui.request();
    await ui.placeOrder();
    expect(fetcher).toHaveBeenCalledOnce();
    await ui.refresh();
    expect(ui.preview.value?.error).toBeTruthy();
    expect(ui.preview.value?.result).toEqual(expired);
    await Promise.all([ui.refresh(), ui.refresh()]);
    expect(ui.preview.value?.result).toEqual(fresh);
    expect(fetcher.mock.calls.map(([url]) => url)).toEqual(
      Array(3).fill(`/api/v1/orders/${example.leg.leg_id}/preview`),
    );
    await ui.placeOrder();
    expect(JSON.parse(fetcher.mock.calls[3]![1]!.body as string).approval_token).toBe('fresh');
  },
);

it('checks status explicitly and retains fills and backend notices through missing or failed checks', async () => {
  const example = fixture();
  const conflict = 'Incomplete or contradictory order evidence. Check status at E*TRADE.';
  const record = {
    ...example.response,
    broker_order_id: '234',
    status: 'Submitted · pending',
    notices: [conflict],
  };
  const fetcher = vi
    .fn<typeof fetch>()
    .mockResolvedValueOnce(Response.json([record]))
    .mockResolvedValueOnce(Response.json({ orders: [{ order_id: '234' }] }))
    .mockResolvedValueOnce(
      Response.json([{ ...record, status: 'Partially filled', filled: '0.5' }]),
    )
    .mockResolvedValueOnce(Response.json({ orders: [] }))
    .mockResolvedValueOnce(
      Response.json([{ ...record, status: 'Partially filled', filled: '0.5' }]),
    )
    .mockRejectedValueOnce(new TypeError('offline'))
    .mockResolvedValueOnce(Response.json({ orders: [{ order_id: '234' }] }))
    .mockRejectedValueOnce(new TypeError('submissions unavailable'));
  vi.stubGlobal('fetch', fetcher);
  const ui = prepare(example);
  await ui.restoreSubmissions();
  const id = example.leg.leg_id;
  await ui.checkStatus(id);
  expect(fetcher.mock.calls[1]?.[0]).toBe('/api/v1/orders/check');
  expect(ui.submission(id)?.text).toContain('Partially filled · Order 234 · 0.5 of 1.001 filled');
  expect(ui.submission(id)?.notice).toBe(conflict);

  await ui.checkStatus(id);
  expect(ui.submission(id)?.notice).toContain('Not in the latest check.');
  expect(ui.submission(id)?.notice).toContain(conflict);

  await ui.checkStatus(id);
  expect(ui.submission(id)?.text).toContain('0.5 of 1.001 filled');
  expect(ui.submission(id)?.notice).toContain('Status check failed');
  expect(ui.submission(id)?.notice).toContain(conflict);

  await ui.checkStatus(id);
  expect(ui.statusError.value).toBe(true);
  expect(ui.submission(id)?.notice).toContain('Status check failed');
  expect(ui.submission(id)?.notice).toContain(conflict);
  expect(ui.submission(id)?.notice?.match(/Status check failed/g)).toHaveLength(1);
});

it('restores a failed placement without blocking a fresh preview', async () => {
  const example = fixture();
  const failed = {
    ...example.response,
    broker_order_id: null,
    rejection_message: 'Broker declined this order.',
    status: 'Failed',
    notices: ['Broker declined this order.', 'Reservation released.'],
  };
  const fetcher = vi
    .fn<typeof fetch>()
    .mockResolvedValueOnce(Response.json([failed]))
    .mockResolvedValueOnce(Response.json(example.previewResponse));
  vi.stubGlobal('fetch', fetcher);
  const ui = prepare(example);
  await ui.restoreSubmissions();
  expect(ui.placementErrors.get(ui.ticketKey(failed.leg_id))?.message).toContain(
    'Broker declined this order.',
  );
  expect(ui.submission(failed.leg_id)).toBeUndefined();
  await ui.request();
  expect(ui.preview.value?.result).toBeTruthy();
});
