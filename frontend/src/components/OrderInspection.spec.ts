import { createPinia } from 'pinia';
import { createSSRApp } from 'vue';
import { renderToString } from '@vue/server-renderer';
import { createMemoryHistory, createRouter } from 'vue-router';
import DebugPage from '@/pages/DebugPage.vue';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import { api, ApiError } from '@/services/api';
import { useOrderInspection } from '@/stores/order-inspection';
import { debugOrders } from '@/services/debug-reads';
import type { BrokerOrder, FundingCheckResponse, OrderSubmission } from '@/types/api';
import BrokerReadList from './BrokerReadList.vue';
import OrderInspection from './OrderInspection.vue';

vi.mock('@/components/DebugRecording.vue', () => ({ default: { render: () => null } }));
beforeEach(() => {
  vi.spyOn(api, 'getOrderSubmissions').mockResolvedValue([]);
});
afterEach(() => vi.mocked(api.getOrderSubmissions).mockRestore());

it('keeps targeted lots separate from order status and never promises availability', async () => {
  const pinia = createPinia();
  const store = useOrderInspection(pinia);
  const observed = '2026-01-02T12:00:00Z';
  const inspect = vi
    .spyOn(debugOrders, 'checkPosition')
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
  const activity = vi.spyOn(debugOrders, 'checkOrderActivity').mockResolvedValueOnce({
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
  expect(api.getOrderSubmissions).toHaveBeenCalledOnce();
  const html = await renderToString(createSSRApp(OrderInspection).use(pinia));
  expect(html).toContain('Executed');
  expect(html).toContain('Link pending');
  expect(html).toContain('does not rule out a fill');
});

it('shows the response type and displays broker markup as literal text', async () => {
  const read = {
    number: 1,
    at: '2026-01-02T12:00:00Z',
    operation: 'orders',
    request: 'GET /v1/accounts/[account]/orders?count=100&status=EXECUTED',
    outcome: 'HTTP 400',
    content_type: 'text/html',
    body: '<b>Bad request</b>',
  };
  const html = await renderToString(createSSRApp(BrokerReadList, { reads: [read] }));
  expect(html).toContain('orders · EXECUTED');
  expect(html).toContain('text/html');
  expect(html).toContain('&lt;b&gt;Bad request&lt;/b&gt;');
  expect(html).not.toContain(read.body);
});

it('inspects one probe at a time without a recording, and clears temporary reads', async () => {
  const store = useOrderInspection(createPinia());
  const reads = [
    {
      number: 1,
      at: '2026-01-02T12:00:00Z',
      operation: 'transaction-detail',
      request: 'GET /v1/accounts/[account]/transactions/101',
      outcome: 'HTTP 200',
      body: '{"status":"observed"}',
    },
  ];
  const request = vi
    .fn<typeof fetch>()
    .mockResolvedValueOnce(Response.json({ result: 'Detail received', reads }))
    .mockRejectedValueOnce(new Error());
  vi.stubGlobal('fetch', request);
  try {
    expect(request).not.toHaveBeenCalled();
    await Promise.all([
      store.inspectProbe('transaction', '101'),
      store.inspectProbe('fills'),
      store.check(),
    ]);
    expect(request).toHaveBeenCalledExactlyOnceWith(
      '/api/v1/debug/inspect/transaction?value=101',
      expect.objectContaining({ method: 'POST', cache: 'no-store' }),
    );
    expect(store.probeResult).toBe('Detail received');
    expect(store.inspection).toEqual(reads);
    store.clearInspection();
    expect(store.inspection).toBeNull();
    await store.inspectProbe('compare');
    expect(request).toHaveBeenLastCalledWith(
      '/api/v1/debug/inspect/compare',
      expect.objectContaining({ method: 'POST' }),
    );
    expect(store.probeResult).toContain('probe failed');
  } finally {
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
  vi.spyOn(debugOrders, 'checkOrderActivity')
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
  const router = createRouter({
    history: createMemoryHistory(),
    routes: [{ path: '/debug', component: DebugPage }],
  });
  await router.push('/debug');
  const renderDebug = () => renderToString(createSSRApp(DebugPage).use(router).use(pinia));
  const request = vi
    .fn<typeof fetch>()
    .mockImplementation(() => Promise.resolve(Response.json([])));
  vi.stubGlobal('fetch', request);
  let html: string;
  try {
    const beforeCheck = await renderDebug();
    expect(beforeCheck).toContain('App order submissions');
    expect(beforeCheck).toContain('Check lots &amp; open orders');
    expect(beforeCheck).toContain('Compare executed orders &amp; fills');
    expect(beforeCheck).toMatch(/Individual fills\s*(?:<!--.*?-->)?<\/button>/);
    expect(beforeCheck).not.toContain('Transaction details for a');

    await store.checkActivity('1');
    await store.checkActivity('2');
    await store.checkActivity('2');
    html = await renderToString(createSSRApp(OrderInspection).use(pinia));

    const debug = await renderDebug();
    expect(debug).toContain('aria-label="Transaction details for a"');
    expect(debug).toContain('aria-label="Transaction details for b"');
    expect(request.mock.calls.map(([path]) => path)).toEqual([
      '/api/v1/debug/sessions',
      '/api/v1/debug/sessions',
    ]);
  } finally {
    vi.unstubAllGlobals();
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
    .spyOn(debugOrders, 'checkOrders')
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

it('offers a matching receipt only after an order check and links the exact confirmed attempt', async () => {
  const pinia = createPinia();
  const store = useOrderInspection(pinia);
  const identity = {
    run_id: 'plan',
    basket_revision: 2,
    leg_id: 'leg',
    claimed_at: '2026-01-02T12:00:00.123456Z',
  };
  const attempt: OrderSubmission = {
    ...identity,
    ticker: 'AAA',
    side: 'SELL',
    shares: '2',
    broker_order_id: null,
    receipt_at: null,
    observed_at: null,
    filled: null,
    status: 'Unverified',
    notices: [],
    can_delete_reservation: true,
  };
  const placed = '2026-01-02T12:00:00.540Z';
  const link = vi.spyOn(api, 'linkOrderReceipt').mockResolvedValue();
  vi.mocked(api.getOrderSubmissions)
    .mockResolvedValueOnce([attempt])
    .mockResolvedValueOnce([{ ...attempt, broker_order_id: '123', can_delete_reservation: false }]);
  const render = () => renderToString(createSSRApp(OrderInspection).use(pinia));
  try {
    await store.loadSubmissions();
    expect(await render()).not.toContain('Link receipt');
    store.latest = {
      observed_at: placed,
      messages: [],
      orders: ['AAA', 'BBB'].map((symbol, index) => ({
        order_id: String(123 + index),
        order_type: 'EQ',
        messages: [],
        details: [
          {
            placed_at: placed,
            status: 'EXECUTED',
            messages: [],
            legs: [
              {
                symbol,
                security_type: 'EQ',
                action: 'SELL',
                ordered: '2',
                filled: '2',
                average_price: '5',
                progress: 'Filled',
              },
            ],
          },
        ],
      })),
    };
    const html = await render();
    expect(html).toContain('Link receipt · Order 123');
    expect(html).not.toContain('Link receipt · Order 124');
    expect(link).not.toHaveBeenCalled();
    await store.linkReceipt(attempt, '123', placed);
    expect(link).toHaveBeenCalledExactlyOnceWith({
      ...identity,
      broker_order_id: '123',
      placed_at: placed,
      confirmed_placement: true,
    });
    expect(await render()).not.toContain('Delete reservation');
  } finally {
    link.mockRestore();
  }
});

it('offers deletion only for an eligible attempt and refreshes the local list after confirmation', async () => {
  const pinia = createPinia();
  const store = useOrderInspection(pinia);
  const identity = {
    run_id: 'plan',
    basket_revision: 1,
    leg_id: 'sale',
    claimed_at: '2026-01-02T12:00:00.123456Z',
  };
  const attempt: OrderSubmission = {
    ...identity,
    ticker: 'AAA',
    side: 'SELL',
    shares: '0.125',
    broker_order_id: null,
    receipt_at: null,
    observed_at: null,
    filled: null,
    status: 'May have been placed.',
    notices: [],
    can_delete_reservation: true,
  };
  const other = { ...attempt, leg_id: 'other', ticker: 'BBB', can_delete_reservation: false };
  vi.mocked(api.getOrderSubmissions)
    .mockResolvedValueOnce([attempt, other])
    .mockResolvedValueOnce([other]);
  const remove = vi.spyOn(api, 'deleteOrderReservation').mockResolvedValue();
  try {
    await store.loadSubmissions();
    const html = await renderToString(createSSRApp(OrderInspection).use(pinia));
    expect(html.match(/Delete reservation/g)).toHaveLength(1);
    expect(remove).not.toHaveBeenCalled();
    await store.deleteReservation(attempt);
    expect(remove).toHaveBeenCalledExactlyOnceWith({ ...identity, confirmed_not_placed: true });
    expect(store.submissions).toEqual([other]);
  } finally {
    remove.mockRestore();
  }
});

it('re-reads durable submission evidence on Check status and keeps its dated partial fill on refresh failure', async () => {
  const pinia = createPinia();
  const store = useOrderInspection(pinia);
  const time = '2026-01-02T12:00:00Z';
  const pending: OrderSubmission = {
    run_id: 'synthetic-plan',
    basket_revision: 1,
    leg_id: 'synthetic-order',
    side: 'SELL',
    ticker: 'QXAA',
    shares: '1.125',
    claimed_at: time,
    broker_order_id: 'TEST-ORDER',
    receipt_at: time,
    status: 'Submitted · pending',
    filled: null,
    observed_at: null,
    notices: [],
    sale_accounting: {
      accounted_shares: '0',
      verified_gross_gain_usd: '0',
      verified_net_gain_usd: '0',
      outstanding_gain_hold_usd: '12.34',
    },
  };
  const cancelled: OrderSubmission = {
    ...pending,
    status: 'Cancelled',
    filled: '0.125',
    observed_at: '2026-01-02T13:00:00Z',
    notices: ['Linked transaction observed. Attribution, fees and settlement remain unverified.'],
  };
  const load = vi
    .mocked(api.getOrderSubmissions)
    .mockResolvedValueOnce([pending])
    .mockResolvedValueOnce([cancelled])
    .mockRejectedValueOnce(new ApiError('offline', 'Could not load saved observations.'));
  const check = vi
    .spyOn(debugOrders, 'checkOrders')
    .mockResolvedValueOnce({ observed_at: time, messages: [], orders: [] });
  await store.loadSubmissions();
  expect(check).not.toHaveBeenCalled();
  await store.check();
  expect(check).toHaveBeenCalledOnce();
  expect(load).toHaveBeenCalledTimes(2);
  await store.loadSubmissions();
  const html = await renderToString(createSSRApp(OrderInspection).use(pinia));
  expect(html).toContain('Local submission records could not be refreshed');
  expect(html).toContain('Cancelled');
  expect(html).toContain('0.125 of 1.125 shares');
  expect(html).toContain('Verified sale shares counted in budget');
  expect(html).toContain('Outstanding estimated gain hold');
  expect(html).toContain('$12.34');
  expect(html).toContain('Jan 2, 2026, 8:00:00 AM ET');
  expect(html).toContain('Attribution, fees and settlement remain unverified.');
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
  vi.spyOn(debugOrders, 'checkOrders').mockResolvedValueOnce({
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

const fundingEvidence = {
  ticker: 'AAA',
  listing: {
    observed_at: '2026-01-03T17:02:01Z',
    messages: ['Check order history for earlier activity.'],
    orders: [],
  },
  investable_cash_usd: '1024.0125',
  settled_buying_power_usd: '500.0001',
  open_order_cash_usd: '10.0035',
  withheld_purchase_power_usd: '2.0001',
  withheld_withdrawal_usd: '3.0002',
  unsettled_cash_usd: '8.0017',
  cash_call_usd: '0.00',
  balance_as_of: '2026-01-03T17:02:02Z',
  balance_observed_at: '2026-01-03T17:02:03Z',
  quote_as_of: '2026-01-02T21:00:00Z',
  quote_observed_at: '2026-01-03T17:02:04Z',
  quote_status: 'CLOSING',
  last_trade_usd: '4.00125',
  quote_quality: 'good',
} satisfies FundingCheckResponse;

it('shows distinct dated funding facts and account obligations, without treating either as clearance', async () => {
  const pinia = createPinia();
  const store = useOrderInspection(pinia);
  const openOrder = (order_id: string, action: string, symbol: string): BrokerOrder => ({
    order_id,
    order_type: 'EQ',
    messages: [],
    details: [
      {
        status: 'OPEN',
        messages: [],
        legs: [
          {
            symbol,
            action,
            security_type: 'EQ',
            ordered: '2.000',
            filled: '0.125',
            average_price: null,
            progress: 'Partially filled',
          },
        ],
      },
    ],
  });
  vi.spyOn(debugOrders, 'checkOrders').mockResolvedValueOnce({
    observed_at: '2026-01-03T16:45:00Z',
    messages: [],
    orders: [openOrder('1', 'SELL', 'CCC')],
  });
  await store.check();
  const check = vi.spyOn(debugOrders, 'checkFunding').mockResolvedValueOnce({
    ...fundingEvidence,
    listing: { ...fundingEvidence.listing, orders: [openOrder('2', 'BUY', 'BBB')] },
  });
  const render = () => renderToString(createSSRApp(OrderInspection).use(pinia));
  expect(await render()).toContain('Check funding');
  expect(check).not.toHaveBeenCalled();
  store.ticker = 'AAA';
  await store.checkFunding();
  const html = await render();
  const funding = html.split('id="funding-evidence"')[1];
  for (const fact of [
    'AAA funding evidence · Funding not confirmed',
    'Reported investable cash (USD)',
    '1024.0125',
    'Reported settled buying power (USD)',
    '500.0001',
    'Balance as of Jan 3, 2026, 12:02:02 PM ET',
    'Jan 3, 2026, 12:02:03 PM ET',
    'Quote as of Jan 2, 2026, 4:00:00 PM ET',
    'Jan 3, 2026, 12:02:04 PM ET',
    'Reported last trade (USD): 4.00125',
    'Broker status: CLOSING',
    'Closing quote, not live.',
    'Withdrawal holds are reported separately from purchase-power holds.',
    'holds, if any, are already reflected in the reported balances.',
    'A reported zero does not rule out obligations or confirm settlement.',
    'from an earlier session',
    'Orders observed Jan 3, 2026, 12:02:01 PM ET',
    'Check order history for earlier activity.',
    'BUY BBB',
    'Filled 0.125 of 2.000 ordered',
    'SELL CCC',
    'Not returned on this check; last seen Jan 3, 2026, 11:45:00 AM ET',
    'Actual BUY costs and fees are unverified',
    'settlement is unverified',
    'No deductions or net funding are calculated',
  ])
    expect(funding).toContain(fact);
  for (const [label, amount] of [
    ['Cash for open orders', '10.0035'],
    ['Cash withheld from purchase power', '2.0001'],
    ['Cash withheld from withdrawals', '3.0002'],
    ['Unsettled cash for investment', '8.0017'],
    ['Cash call', '0.00'],
  ])
    expect(funding).toContain(`<dt>${label} (USD)</dt><dd class="font-medium">${amount}</dd>`);
  store.ticker = 'BBB';
  expect(await render()).not.toContain('id="funding-evidence"');
});

it('keeps exact obligation estimates separate from partial, conflicting and executed fill evidence', async () => {
  const pinia = createPinia();
  const store = useOrderInspection(pinia);
  const leg = {
    action: 'SELL',
    symbol: 'BBB',
    security_type: 'EQ',
    ordered: '1',
    filled: '0',
    average_price: null,
    progress: 'No fills reported',
  };
  const order: BrokerOrder = {
    order_id: '1',
    order_type: 'EQ',
    messages: ['WARNING 1: Review order'],
    details: [
      {
        status: 'OPEN',
        order_value: '10.12345',
        messages: ['WARNING 2: Review instrument'],
        legs: [
          { ...leg, estimated_commission: '0.00', estimated_fees: '0.00345' },
          { ...leg, symbol: 'CCC', security_type: 'OPT', estimated_commission: null },
        ],
      },
    ],
  };
  const otherOrders: BrokerOrder[] = [
    { status: 'CANCELLED', filled: '0.125', progress: 'Partially filled' },
    { status: 'REJECTED', filled: null, progress: 'Conflicting evidence — verify at E*TRADE' },
    { status: 'EXECUTED', filled: '1', progress: 'Filled' },
  ].map(({ status, ...evidence }, index) => ({
    order_id: String(index + 2),
    order_type: 'EQ',
    messages: [],
    details: [
      {
        status,
        messages: [],
        placed_at: '2026-01-02T20:05:06Z',
        executed_at: status === 'EXECUTED' ? '2026-01-02T20:05:07Z' : null,
        legs: [{ ...leg, ...evidence, average_price: status === 'EXECUTED' ? '10.1240' : null }],
      },
    ],
  }));
  vi.spyOn(debugOrders, 'checkFunding').mockResolvedValueOnce({
    ...fundingEvidence,
    listing: { ...fundingEvidence.listing, orders: [order, ...otherOrders] },
  });
  store.ticker = 'AAA';
  await store.checkFunding();
  const html = await renderToString(createSSRApp(OrderInspection).use(pinia));
  const funding = html.split('id="funding-evidence"')[1];
  expect(funding?.match(/10\.12345/g)).toHaveLength(1);
  expect(funding).toContain('Reported order value (estimate, USD): 10.12345');
  expect(funding).toContain('Estimated commission (USD): 0.00 · Estimated fees (USD): 0.00345');
  expect(funding).toContain(
    'Estimated commission (USD): Unavailable · Estimated fees (USD): Unavailable',
  );
  expect(funding).toContain('WARNING 1: Review order');
  expect(funding).toContain('WARNING 2: Review instrument');
  expect(funding).toContain('Filled 0.125 of 1 ordered · Partially filled');
  expect(funding).toContain('Conflicting evidence — verify at E*TRADE');
  expect(funding).toContain('Executed <span> · Settlement unverified');
  expect(funding).toContain('Placed Jan 2, 2026, 3:05:06 PM ET');
  expect(funding).toContain('Executed Jan 2, 2026, 3:05:07 PM ET');
  expect(funding).toContain('Average fill price: 10.1240');
  expect(funding).toMatch(/SELL CCC\s*<span>\(OPT\)<\/span>/);
});

it.each(['missing', 'unusable'] as const)(
  'retains the ticker across remount and failure and reports %s quote evidence without price clearance',
  async (quote_quality) => {
    const pinia = createPinia();
    const store = useOrderInspection(pinia);
    const render = () => renderToString(createSSRApp(OrderInspection).use(pinia));
    const reply = Promise.withResolvers<Response>();
    const request = vi
      .fn()
      .mockReturnValueOnce(reply.promise)
      .mockRejectedValueOnce(new Error('offline'));
    const cleanOrders: BrokerOrder[] = ['CANCELLED', 'EXPIRED', 'REJECTED'].map((status) => ({
      order_id: status,
      order_type: 'EQ',
      messages: [],
      details: [
        {
          status,
          messages: [],
          legs: [
            {
              action: 'BUY',
              symbol: 'CLEAN',
              security_type: 'EQ',
              ordered: '1',
              filled: '0',
              average_price: null,
              progress: 'No fills reported',
            },
          ],
        },
      ],
    }));
    vi.stubGlobal('fetch', request);
    try {
      store.ticker = ' aaa ';
      const first = Promise.all([
        store.checkFunding(),
        store.checkFunding(),
        store.check(),
        store.inspect('AAA'),
        store.checkActivity('1'),
      ]);
      const pending = await render();
      expect(pending).toContain('value=" aaa "');
      expect(pending).toContain('Checking funding…');
      expect(request).toHaveBeenCalledTimes(1);
      expect(request).toHaveBeenCalledWith(
        '/api/v1/debug/inspect/funding?value=aaa',
        expect.objectContaining({ method: 'POST' }),
      );
      reply.resolve(
        Response.json({
          reads: [],
          result: {
            ...fundingEvidence,
            listing: {
              ...fundingEvidence.listing,
              orders: quote_quality === 'missing' ? [] : cleanOrders,
            },
            open_order_cash_usd: null,
            cash_call_usd: null,
            balance_as_of: null,
            quote_quality,
            quote_as_of: null,
            quote_status: null,
            last_trade_usd: quote_quality === 'unusable' ? '4.00125' : null,
          } satisfies FundingCheckResponse,
        }),
      );
      await first;
      const funding = (await render()).split('id="funding-evidence"')[1];
      expect(funding).toContain('AAA funding evidence');
      expect(funding).toContain(`Quote ${quote_quality}.`);
      expect(funding).toContain('Balance as of Unavailable');
      expect(funding).toContain('<dt>Cash call (USD)</dt><dd class="font-medium">Unavailable</dd>');
      expect(funding).toContain(
        '<dt>Cash for open orders (USD)</dt><dd class="font-medium">Unavailable</dd>',
      );
      expect(funding).toContain('No relevant orders found');
      expect(funding).not.toContain('CLEAN');
      if (quote_quality === 'unusable') {
        expect(funding).toContain('Reported last trade (USD): 4.00125');
        expect(funding).toContain('It does not establish a current executable price.');
      } else {
        expect(funding).not.toContain('Reported last trade (USD)');
      }
      const next = store.checkFunding();
      expect(store.funding).toBeNull();
      await next;
      const failed = await render();
      expect(failed).toContain('value=" aaa "');
      expect(failed).toContain('Funding check failed');
      expect(failed).toContain('Unable to check E*TRADE funding evidence.');
      expect(failed).not.toContain('1024.0125');
      expect(store.latest?.observed_at).toBe(fundingEvidence.listing.observed_at);
      store.ticker = 'BBB';
      expect(await render()).not.toContain('Funding check failed');
    } finally {
      vi.unstubAllGlobals();
    }
  },
);
