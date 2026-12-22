import { createSSRApp } from 'vue';
import { renderToString } from '@vue/server-renderer';
import { expect, it, vi } from 'vitest';
import OverviewSyncStatus from './OverviewSyncStatus.vue';

const storeRef = vi.hoisted(() => ({ current: {} }));
vi.mock('@/stores/workspace-store', () => ({ useWorkspaceStore: () => storeRef.current }));

it.each([
  { held: true, label: 'Attention needed', quoteLabel: 'Held quotes unavailable' },
  { held: false, label: 'Portfolio data current', quoteLabel: 'No holdings to price' },
])(
  'distinguishes missing held prices from no holdings ($held)',
  async ({ held, label, quoteLabel }) => {
    storeRef.current = {
      resourceFreshness: { portfolio: { status: 'fresh' } },
      portfolio: {
        status: 'ready',
        source: 'ETRADE',
        as_of: '2026-01-01T00:00:00Z',
        positions: held ? [{ ticker: 'AAA', quote_as_of: null }] : [],
        unpriced_tickers: held ? ['AAA'] : [],
        coverage: {
          positions: true,
          lots: true,
          transactions: true,
          balances: true,
          quotes: false,
        },
        sync: { complete: true },
      },
    };
    const html = await renderToString(createSSRApp(OverviewSyncStatus));
    expect(html).toContain(label);
    expect(html).toContain('Portfolio as of Dec 31, 2025, 7:00 PM ET');
    expect(html).toContain(quoteLabel);
  },
);
