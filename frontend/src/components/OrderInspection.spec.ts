import { createPinia } from 'pinia';
import { createSSRApp } from 'vue';
import { renderToString } from '@vue/server-renderer';
import { expect, it, vi } from 'vitest';
import { api, ApiError } from '@/services/api';
import { useOrderInspection } from '@/stores/order-inspection';
import OrderInspection from './OrderInspection.vue';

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
