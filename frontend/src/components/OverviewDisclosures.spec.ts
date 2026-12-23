import { renderToString } from '@vue/server-renderer';
import { createSSRApp, h } from 'vue';
import { expect, it } from 'vitest';
import type { ExposureCacheTickerResponse } from '@/types/api';
import OverviewDisclosures from './OverviewDisclosures.vue';

it('describes how much IVV equity value maps to tickers and names the remaining holding', async () => {
  const ivv: ExposureCacheTickerResponse = {
    ticker: 'IVV',
    freshness: 'current',
    configured_provider: 'ishares',
    provider: 'ishares',
    as_of_date: '2026-12-21',
    cached_at: null,
    last_attempted_at: null,
    last_attempt_provider: null,
    last_attempt_status: 'success',
    last_error_code: null,
    last_error_summary: null,
    publication_revision: 1,
    dimensions: [
      {
        dimension: 'security',
        covered_weight: '0.99999999997894',
        complete: false,
        observed_item_count: 1,
        scope_item_count: 2,
        provider_universe_verified: false,
      },
    ],
    unmatched_holdings: [{ ticker: 'SKYD/WS US', name: 'SKYDANCE WARRANTS' }],
  };
  const html = await renderToString(
    createSSRApp({
      render: () =>
        h(OverviewDisclosures, {
          portfolio: null,
          comparisonAvailable: false,
          policy: null,
          transition: null,
          budget: null,
          exposureCache: [ivv],
          exposurePending: false,
          exposureError: null,
          exposureLoadError: null,
        }),
    }),
  );
  expect(html).toMatch(/Equity value mapped:\s+by\s+ticker\s+&gt;99\.99%/);
  expect(html).toContain('Not mapped by ticker:');
  expect(html.replace(/<!--.*?-->/g, '')).toMatch(/SKYD\/WS US\s+— SKYDANCE WARRANTS/);
});
