import { createSSRApp } from 'vue';
import { renderToString } from '@vue/server-renderer';
import { expect, it, vi } from 'vitest';
import OverviewStatusAlert from './OverviewStatusAlert.vue';

const storeRef = vi.hoisted(() => ({ current: null as Record<string, unknown> | null }));

vi.mock('@/stores/workspace-store', () => ({
  useWorkspaceStore: () => storeRef.current,
}));
vi.mock('@/stores/workspace-selectors', () => ({
  selectRequiredPortfolioCoverage: () => [],
  selectResourceFreshnessNotices: () => [],
}));

async function renderAlert(): Promise<string> {
  return renderToString(createSSRApp(OverviewStatusAlert, { dataReady: true }));
}

it('warns for all holdings omitted by sync and clears after a clean sync', async () => {
  storeRef.current = {
    portfolio: { sync: { complete: true, omitted_tickers: ['AAA', 'BBB'] } },
    actionState: {},
    resourceFreshness: {},
  };
  const warning = await renderAlert();
  expect(warning).toContain(
    'E*TRADE did not return tax lots for AAA, BBB; totals and analysis exclude the holdings.',
  );

  storeRef.current.portfolio = { sync: { complete: true, omitted_tickers: ['XYZ'] } };
  expect(await renderAlert()).toContain(
    'E*TRADE did not return tax lots for XYZ; totals and analysis exclude the holding.',
  );

  storeRef.current.portfolio = { sync: { complete: true, omitted_tickers: [] } };
  expect(await renderAlert()).not.toContain('did not return tax lots');
});
