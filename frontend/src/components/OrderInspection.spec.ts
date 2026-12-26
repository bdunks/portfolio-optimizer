import { createPinia } from 'pinia';
import { createSSRApp } from 'vue';
import { renderToString } from '@vue/server-renderer';
import { expect, it, vi } from 'vitest';
import { api, ApiError } from '@/services/api';
import { useOrderInspection } from '@/stores/order-inspection';
import { active as recording } from '@/services/debug-reads';
import OrderInspection from './OrderInspection.vue';

it('keeps targeted lots separate from order status and never promises availability', async () => {
  const pinia = createPinia();
  const store = useOrderInspection(pinia);
  const observed = '2026-01-02T12:00:00Z';
  const inspect = vi
    .spyOn(api, 'checkPosition')
    .mockResolvedValueOnce({
      ticker: 'AAA',
      position_id: '101',
      position_quantity: '0.125',
      position_as_of: observed,
      lots_observed_at: observed,
      lots: [{ lot_id: '001', acquired_date: '2025-01-01', remaining: '0.125' }],
      open_orders: {
        observed_at: observed,
        messages: [],
        orders: [
          {
            order_id: '1',
            order_type: 'EQ',
            messages: [],
            details: [
              {
                status: 'OPEN',
                messages: [],
                legs: [
                  {
                    symbol: 'AAA',
                    security_type: 'EQ',
                    action: 'SELL',
                    ordered: '0.125',
                    filled: '0.025',
                    progress: 'Partially filled',
                    average_price: '12.34',
                  },
                ],
              },
            ],
          },
        ],
      },
    })
    .mockRejectedValue(new ApiError('offline', 'Check connection'));
  await Promise.all([store.inspect('AAA'), store.inspect('AAA')]);
  expect(inspect).toHaveBeenCalledTimes(1);
  expect(store.latest).toBeNull();
  const html = await renderToString(createSSRApp(OrderInspection).use(pinia));
  expect(html).toContain('Lot 001');
  expect(html).toContain('0.125 remaining');
  expect(html).toContain('Lot holds and executable shares are unknown');
  expect(html).toContain('Average price: 12.34');
  expect(html).toContain('Partially filled');
  const status = html.match(/<p role="status">(.*?)<\/p>/s)?.[1];
  expect(status).toContain('Position 101');
  expect(status).not.toContain('Lot 001');
  await store.inspect(' aaa ');
  const stale = await renderToString(createSSRApp(OrderInspection).use(pinia));
  expect(stale).toContain('Stale results');
  expect(stale).toContain('Check connection');
  expect(stale).toContain('Lot 001');
  await store.inspect('BBB');
  expect(store.position).toBeNull();
});
it('keeps an execution visible when requested transactions have not posted', async () => {
  const pinia = createPinia();
  const store = useOrderInspection(pinia);
  const observed_at = '2026-01-02T12:00:00Z';
  const activity = vi.spyOn(api, 'checkOrderActivity').mockResolvedValueOnce({
    order_id: '12',
    observed_at,
    start_date: '2026-01-02',
    end_date: '2026-01-02',
    transaction_count: 0,
    evidence_notices: [],
    fills_observed_at: observed_at,
    fills: [],
    fill_total: null,
    fill_status: 'pending' as const,
    cumulative_shares: '1',
    linked_shares: null,
    excluded_before_start: 0,
    unlinked_trades: [],
    missing_order_numbers: 0,
    comparisons: [],
    listing: {
      observed_at,
      messages: [],
      orders: [
        {
          order_id: '12',
          order_type: 'EQ',
          messages: [],
          details: [
            {
              status: 'EXECUTED',
              messages: [],
              legs: [
                {
                  action: 'BUY',
                  symbol: 'XYZ',
                  security_type: 'EQ',
                  ordered: '1',
                  filled: '1',
                  average_price: '10',
                  progress: 'Filled',
                },
              ],
            },
          ],
        },
      ],
    },
  });
  await Promise.all([store.checkActivity('12'), store.checkActivity('12')]);
  expect(activity).toHaveBeenCalledTimes(1);
  const html = await renderToString(createSSRApp(OrderInspection).use(pinia));
  expect(html).toContain('Executed');
  expect(html).toContain('Link pending');
  expect(html).toContain('does not rule out a fill');
});

it('keeps probes explicit, serial and scoped to the current recording', async () => {
  const store = useOrderInspection(createPinia());
  const request = vi
    .fn()
    .mockResolvedValueOnce(Response.json('Detail received'))
    .mockRejectedValueOnce(new Error());
  vi.stubGlobal('fetch', request);
  try {
    await store.recordProbe();
    expect(request).not.toHaveBeenCalled();
    recording.value = {
      id: 'session',
      name: 'test',
      at: '2026-01-02T12:00:00Z',
      saved: 0,
      incomplete: false,
    };
    await Promise.all([
      store.recordProbe({ orderId: '1', transactionId: '101' }),
      store.recordProbe(),
      store.check(),
    ]);
    expect(request).toHaveBeenCalledTimes(1);
    expect(request).toHaveBeenCalledWith(
      '/api/v1/debug/transaction-details/session?transaction_id=101',
      expect.objectContaining({ method: 'POST' }),
    );
    expect(store.probeResult).toMatchObject({ key: '1:101', status: 'Detail received' });
    recording.value.id = 'next';
    expect(store.probeResult).toBeNull();
    await store.recordProbe();
    expect(store.probeResult?.status).toContain('Individual fills check failed');
  } finally {
    recording.value = null;
    vi.unstubAllGlobals();
  }
});

it('retains dated comparisons and marks only the failed order stale', async () => {
  const pinia = createPinia();
  const store = useOrderInspection(pinia);
  const observed_at = '2026-01-02T12:00:00Z';
  const orders = ['1', '2'].map((order_id) => ({
    order_id,
    order_type: 'EQ',
    messages: [],
    details: [
      {
        status: 'EXECUTED',
        order_number: order_id,
        placed_at: observed_at,
        executed_at: observed_at,
        messages: [],
        legs: [
          {
            action: 'BUY',
            symbol: 'XYZ',
            security_type: 'EQ',
            ordered: '1',
            filled: '1',
            average_price: '10',
            progress: 'Filled',
          },
        ],
      },
    ],
  }));
  const result = {
    listing: { orders, observed_at, messages: [] },
    observed_at,
    start_date: '2026-01-02',
    end_date: '2026-01-02',
    transaction_count: 1,
    evidence_notices: [],
    fills_observed_at: observed_at,
    fills: [],
    fill_total: null,
    fill_status: 'pending' as const,
    cumulative_shares: '1',
    linked_shares: null,
    excluded_before_start: 0,
    unlinked_trades: [],
    missing_order_numbers: 0,
  };
  const row = {
    transaction_id: 'a',
    order_no: '1',
    trade_date: '2026-01-02',
    post_date: null,
    settlement_date: null,
    shares: '1',
    transaction_type: 'bought',
    ticker: 'XYZ',
    amount_usd: '-10',
    reported_price: '10',
    detail: null,
    reported_fee: '0',
  };
  vi.spyOn(api, 'checkOrderActivity')
    .mockResolvedValueOnce({
      ...result,
      order_id: '1',
      fills: [{ shares: '1', price: '10', executed_at: observed_at }],
      fill_total: '1',
      fill_status: 'consistent',
      linked_shares: '1',
      comparisons: [
        {
          ...row,
          comparison: 'verified',
          detail: { order_no: '1', observed_at, shares: '0', conflicting_fields: [] },
        },
      ],
    })
    .mockResolvedValueOnce({
      ...result,
      order_id: '2',
      excluded_before_start: 1,
      transaction_count: 2,
      missing_order_numbers: 1,
      unlinked_trades: [{ ...row, transaction_id: 'b', order_no: null, comparison: 'unlinked' }],
      comparisons: [{ ...row, comparison: 'ambiguous' }],
    })
    .mockRejectedValueOnce(new ApiError('offline', 'Check connection'));
  await store.checkActivity('1');
  await store.checkActivity('2');
  await store.checkActivity('2');
  const html = await renderToString(createSSRApp(OrderInspection).use(pinia));
  expect(html).not.toContain('Transaction details');
  expect(html).not.toMatch(/Individual fills\s*(?:<!--.*?-->)?<\/button>/);
  recording.value = { id: 'test', name: 'test', at: observed_at, saved: 0, incomplete: false };
  try {
    const debug = await renderToString(createSSRApp(OrderInspection).use(pinia));
    expect(debug).toContain('Transaction details');
    expect(debug).toMatch(/Individual fills\s*(?:<!--.*?-->)?<\/button>/);
  } finally {
    recording.value = null;
  }
  const [first, second] = html.split('</details>');
  expect(first).toContain('Verified order link');
  expect(first).toContain('Order number 1');
  expect(first).toContain('Quantity discrepancy');
  expect(first).toContain('Fill quantities agree');
  expect(first).toContain('Placed');
  expect(first).toContain('Reported fee 0');
  expect(first).not.toContain('Stale results');
  expect(second).toContain('Stale results');
  expect(second).toContain('Ambiguous');
  expect(second).toContain('Incomplete coverage');
  expect(second).toContain('Unlinked account activity');
  expect(second).toContain('Check connection');
  expect(html.match(/<p role="status">.*?<\/p>/s)?.[0]).not.toContain('Transaction a');
});

it('only checks on request and keeps dated evidence after failed or empty checks', async () => {
  const pinia = createPinia();
  const store = useOrderInspection(pinia);
  const render = () => renderToString(createSSRApp(OrderInspection).use(pinia));
  const check = vi
    .spyOn(api, 'checkOrders')
    .mockResolvedValueOnce({
      observed_at: '2026-01-02T12:00:00Z',
      messages: [],
      orders: [
        {
          order_id: '12',
          order_type: 'EQ',
          messages: [],
          details: [
            {
              status: 'CANCELLED',
              messages: ['WARNING 1: Review'],
              legs: [
                {
                  symbol: 'AAA',
                  security_type: 'EQ',
                  action: 'SELL',
                  ordered: '2',
                  filled: '0.001',
                  average_price: null,
                  progress: 'Partially filled',
                },
              ],
            },
          ],
        },
      ],
    })
    .mockRejectedValueOnce(new ApiError('offline', 'Check connection'))
    .mockResolvedValueOnce({ observed_at: '2026-01-02T12:00:00Z', messages: [], orders: [] });
  expect(await render()).toContain('Check orders');
  expect(check).not.toHaveBeenCalled();
  await Promise.all([store.check(), store.check()]);
  expect(check).toHaveBeenCalledTimes(1);
  await store.check();
  const stale = await render();
  const summary = stale.match(/<summary[^>]*>([\s\S]*?)<\/summary>/)?.[1];
  expect(summary).toContain('Partially filled');
  expect(summary).toContain('Broker warning');
  expect(stale.match(/Cancelled/g)).toHaveLength(1);
  expect(stale.match(/SELL AAA/g)).toHaveLength(1);
  for (const fact of [
    'Stale results',
    'Check connection',
    'Cancelled',
    'Filled: 0.001 of 2 ordered',
    'WARNING 1: Review',
    'ET',
  ])
    expect(stale).toContain(fact);
  await store.check();
  const missing = await render();
  expect(missing).toContain('No orders returned');
  expect(missing).toContain('Not returned on last check');
  expect(missing).not.toContain('Check connection');
});

it('shows conflicting and unknown fills in the summary and each order message once', async () => {
  const pinia = createPinia();
  const store = useOrderInspection(pinia);
  const leg = {
    symbol: 'AAA',
    security_type: 'EQ',
    action: 'BUY',
    ordered: '1',
    filled: null,
    average_price: null,
    progress: 'Fill unknown',
  };
  vi.spyOn(api, 'checkOrders').mockResolvedValueOnce({
    observed_at: '2026-01-02T12:00:00Z',
    messages: [],
    orders: [
      {
        order_id: '1',
        order_type: 'ONE_CANCELS_ALL',
        messages: ['ERROR 1: Review order'],
        details: [
          {
            status: 'EXECUTED',
            messages: [],
            legs: [
              {
                ...leg,
                filled: '1',
                average_price: '0',
                progress: 'Conflicting evidence — verify at E*TRADE',
              },
            ],
          },
          { status: 'CANCELLED', messages: [], legs: [leg] },
        ],
      },
    ],
  });
  await store.check();
  const html = await renderToString(createSSRApp(OrderInspection).use(pinia));
  const summary = html.match(/<summary[^>]*>([\s\S]*?)<\/summary>/)?.[1];
  expect(summary).toContain('Conflicting evidence');
  expect(summary).toContain('Fill unknown');
  expect(summary).toContain('Broker error');
  expect(html.match(/Review order/g)).toHaveLength(1);
  expect(html).toContain('Average price: 0');
  expect(html).toContain('Cancelled');
});
