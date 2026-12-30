import { createSSRApp } from 'vue';
import { renderToString } from '@vue/server-renderer';
import { createMemoryHistory, createRouter } from 'vue-router';
import { expect, it, vi } from 'vitest';
import { ApiError } from '@/services/api';
import { recommendationReviewFixture } from '@/test-utils/recommendation-review-fixture';
import type { CurrentSleeveResponse } from '@/types/api';
import IndexPage from './IndexPage.vue';

const usSleeve: CurrentSleeveResponse = {
  sleeve_key: 'us',
  display_name: 'US equities',
  market_value_usd: '72.34',
  weight_pct: '72.34',
  target_pct: '70',
  target_gap_pp: '2.34',
  lower_pct: '68',
  upper_pct: '72',
  outside_band_usd: '0.34',
};

async function renderOverview() {
  const router = createRouter({
    history: createMemoryHistory(),
    routes: ['/policy', '/lots', '/recommendations'].map((path) => ({
      path,
      component: { render: () => null },
    })),
  });
  const app = createSSRApp(IndexPage);
  app.use(router);
  return renderToString(app);
}

const storeRef = vi.hoisted(() => ({ current: null as Record<string, unknown> | null }));

vi.mock('@/stores/workspace-store', () => ({
  useWorkspaceStore: () => storeRef.current,
}));

it.each([
  'current',
  'saved',
  'stale',
  'pending',
  'unverified',
  'unconfirmed',
  'inconclusive',
  'no-trade',
] as const)(
  'keeps actual allocation separate and only offers edits on a current plan (%s)',
  async (view) => {
    const pending = view === 'pending';
    const { run, portfolio, policy } = recommendationReviewFixture('shared-buy');
    if (view === 'current') run.orders_count = 1;
    const current = { total_portfolio_usd: '100', sleeve_weights_pct: { us: '72.34' } };
    portfolio.allocation = { current, proposed: null, target: null };
    portfolio.current_sleeves = [usSleeve];
    run.portfolio_effects = {
      allocation: {
        current,
        proposed: { ...current, sleeve_weights_pct: { us: '91.23' } },
        target: null,
      },
      us_transition: null,
    };
    run.estimated_realized_st_usd = '987654.32';
    run.estimated_realized_lt_usd = '-0.01';
    run.estimated_tax_benefit_usd = view === 'stale' ? '1/1000' : '-21/2';
    if (view === 'inconclusive') {
      run.optimizer_metrics = { optimizer_status: 'inconclusive' };
      run.constraints_satisfied = false;
    }
    if (view === 'no-trade') {
      run.estimated_realized_st_usd = '0';
      run.estimated_realized_lt_usd = '0';
      run.optimizer_metrics = { optimizer_status: 'no_trade' };
      run.groups = [];
      run.consolidated_legs = [];
      run.orders_count = 0;
      run.lots_sold_count = 0;
      run.estimated_tax_benefit_usd = null;
      run.estimated_tax_benefit_status = 'tax_profile_incomplete';
    }
    storeRef.current = {
      transition: {
        state: { value: null },
        hasCurrentAdvance: () => false,
        evidenceBlockReason: () => null,
      },
      health: { status: 'ok', schema_ready: true },
      portfolio,
      activePolicy: { ...policy, id: run.policy_revision_id },
      currentRunView: view === 'saved' || view === 'stale' ? view : 'current',
      priceRefreshOutcome: view === 'unconfirmed' ? 'unconfirmed' : null,
      optimizerOperationTracked: pending,
      optimizerOperationPending: pending,
      optimizerOperation: pending
        ? { stage: 'validating', status: 'active', kind: 'fresh', mode: 'orders_20' }
        : null,
      optimizerStartsAvailable: true,
      canChangeOptimizerSelection: true,
      proposedRunIsStale: false,
      currentRun: run,
      resourceFreshness: {
        health: { status: 'fresh' },
        portfolio: { status: view === 'unverified' ? 'stale' : 'fresh' },
        policy: { status: 'fresh' },
      },
      workspaceResourceLoadPending: false,
      reviewMutationPending: false,
      overviewLotCountGeneration: portfolio.sync.generation,
      overviewLotCount: 13,
      actionState: {
        syncPortfolio: { pending: false, error: null },
        refreshPrices: { pending: false, error: null },
        runOptimizer: { pending: false, error: null },
        recalculateSelection: { pending: false, error: null },
        openSavedRun: { pending: false, error: null },
      },
    };
    if (view === 'unverified') {
      portfolio.unassigned_tickers = ['MUB'];
      portfolio.positions.push({
        ...portfolio.positions[0]!,
        ticker: 'MUB',
        asset_type: 'ETF',
        sleeve_key: null,
      });
    }
    const html = await renderOverview();
    if (view === 'current') {
      expect(html).toMatch(/1 of 20 orders · \d+ sell lots/);
      const store = storeRef.current;
      store.actionState = { ...(store.actionState as object), syncPortfolio: { pending: true } };
      expect(await renderOverview()).toContain('#adjust-plan');
    }

    expect(html.includes('72.34%')).toBe(view !== 'unverified');
    if (view === 'unverified') {
      expect(html).not.toMatch(/needs an allocation|Check the ETF lists|Unassigned · MUB/);
    }
    expect(html).not.toContain('91.23');
    const verified = ['current', 'saved', 'stale', 'no-trade'].includes(view);
    expect(html.includes('+$987,654.31')).toBe(verified && view !== 'no-trade');
    expect(html.includes('+$10.50')).toBe(view === 'current' || view === 'saved');
    expect(html.includes('−(&lt;$0.01)')).toBe(view === 'stale');
    expect(html.includes('#plan-identity-title')).toBe(verified);
    expect(html.includes('#adjust-plan')).toBe(view === 'current');
    const summary = html.slice(html.indexOf('id="overview-plan-summary"'));
    if (view === 'no-trade') {
      expect(summary).toContain('No proposed orders.');
      expect(summary).toMatch(/Modeled tax change\s*<strong[^>]*>Unavailable/);
    }
    if (view === 'inconclusive') expect(summary).toContain('No confirmed proposal');
    if (view === 'unconfirmed') expect(summary).toContain('Previous confirmed plan · Read-only');
    if (view === 'pending') {
      const stage = html.indexOf('Independently validating the basket');
      expect(stage).toBeGreaterThan(-1);
      expect(stage).toBeLessThan(html.indexOf('>Portfolio value</dt>'));
    }
  },
);

function holdingsReport() {
  const { portfolio, policy } = recommendationReviewFixture('shared-buy');
  portfolio.portfolio_total_usd = '100';
  portfolio.cash_usd = '10';
  portfolio.settled_buying_power_usd = '0';
  portfolio.current_sleeves = [usSleeve];
  storeRef.current = {
    transition: {
      state: { value: null },
      hasCurrentAdvance: () => false,
      evidenceBlockReason: () => null,
    },
    health: { status: 'ok', schema_ready: true },
    portfolio,
    activePolicy: { ...policy, id: 'saved' },
    overviewLotCountGeneration: portfolio.sync.generation,
    overviewLotCount: 13,
    optimizerStartsAvailable: true,
    canStartOptimizer: true,
    optimizerMode: 'orders_20',
    resourceFreshness: {
      health: { status: 'fresh' },
      portfolio: { status: 'fresh' },
      policy: { status: 'fresh' },
    },
    actionState: {
      syncPortfolio: { pending: false },
      runOptimizer: { pending: false },
      openSavedRun: { pending: false },
    },
  };
  return portfolio;
}

it('counts and ranks signed departures even when displayed weights match the inclusive edges', async () => {
  const portfolio = holdingsReport();
  portfolio.current_sleeves = [
    { ...usSleeve, weight_pct: '72.001', target_gap_pp: '2.001', outside_band_usd: '1E-3' },
    {
      ...usSleeve,
      sleeve_key: 'developed',
      display_name: 'Developed markets',
      weight_pct: '18.997',
      target_pct: '21',
      target_gap_pp: '-2.003',
      lower_pct: '19',
      upper_pct: '23',
      outside_band_usd: '-3e-3',
    },
    {
      ...usSleeve,
      sleeve_key: 'emerging',
      display_name: 'Emerging markets',
      weight_pct: '5.999',
      target_pct: '6',
      target_gap_pp: '-0.001',
      lower_pct: '5',
      upper_pct: '7',
      outside_band_usd: '0',
    },
    {
      ...usSleeve,
      sleeve_key: 'cash',
      display_name: 'Cash',
      weight_pct: '3.001',
      target_pct: '3',
      target_gap_pp: '0.001',
      lower_pct: '2',
      upper_pct: '4',
      outside_band_usd: '0',
    },
  ];
  const html = await renderOverview();
  expect(html).not.toContain('id="overview-plan-summary"');
  expect(html).toMatch(/<button(?=[^>]*name="start-optimizer")(?![^>]* disabled(?:[ =]|>))[^>]*>/);
  expect(html).toContain('Two allocations are outside their policy ranges.');
  expect(html).toContain(
    'Developed markets are &lt;$0.01 below range. US equities are &lt;$0.01 above.',
  );
  expect(html).toMatch(/72\.00%.*>Above<.*>Below<.*>Within</s);
  for (const gap of ['+2.00 pp', '−2.00 pp', '−(&lt;0.01 pp)', '+(&lt;0.01 pp)']) {
    expect(html).toContain(`>${gap}</span>`);
  }
});

it('keeps published omissions visible during unconfirmed sync and clears them on a complete snapshot', async () => {
  const portfolio = holdingsReport();
  portfolio.current_sleeves = [
    { ...usSleeve, weight_pct: '72', target_gap_pp: '2', outside_band_usd: '0' },
  ];
  portfolio.current_sleeves.push({
    ...usSleeve,
    sleeve_key: 'cash',
    display_name: 'Cash',
    weight_pct: '28',
    target_pct: '30',
    target_gap_pp: '-2',
    lower_pct: '28',
    upper_pct: '32',
    outside_band_usd: '0',
  });
  portfolio.sync.omitted_tickers = ['AAA', 'BBB'];
  const store = storeRef.current!;
  store.syncUnconfirmed = true;
  const actions = store.actionState as object;
  store.actionState = {
    ...actions,
    syncPortfolio: { pending: false, error: new ApiError('network_error', 'Synthetic disconnect') },
  };
  const html = await renderOverview();
  expect(html).toContain('AAA, BBB excluded.');
  expect(html).toContain('Totals and analysis exclude AAA, BBB');
  expect(html).toContain('The comparison excludes holdings omitted from the last sync.');
  expect(html).toContain('Portfolio sync status is unconfirmed.');
  expect(html).toContain('Select Check sync status to look up the previous request');
  expect(html).not.toMatch(
    /Portfolio sync failed|Both allocations are within their policy ranges/i,
  );

  portfolio.sync = {
    ...portfolio.sync,
    generation: portfolio.sync.generation + 1,
    omitted_tickers: [],
  };
  store.overviewLotCountGeneration = portfolio.sync.generation;
  store.syncUnconfirmed = false;
  store.actionState = actions;
  const complete = await renderOverview();
  expect(complete).toContain('Both allocations are within their policy ranges.');
  expect(complete).not.toContain('Totals and analysis exclude');
});

it.each(['all', 'prices', 'transactions', 'holdings'])(
  'labels the active %s sync',
  async (choice) => {
    holdingsReport();
    const store = storeRef.current!;
    const action = choice === 'prices' ? 'refreshPrices' : 'syncPortfolio';
    store.actionState = { ...(store.actionState as object), [action]: { pending: true } };
    store.activeSyncScope = choice === 'prices' ? null : choice;
    vi.stubGlobal('localStorage', { getItem: () => 'prices' });
    try {
      const button = (await renderOverview()).match(
        /<button[^>]*aria-busy="true"[^>]*>.*?<\/button>/,
      )?.[0];
      expect(button).toContain(`Syncing ${choice}…`);
    } finally {
      vi.unstubAllGlobals();
    }
  },
);

it.each(['syncPortfolio', 'refreshPrices'] as const)(
  'allows a new plan while %s is pending when saved inputs are usable',
  async (action) => {
    holdingsReport();
    const store = storeRef.current!;
    store.actionState = { ...(store.actionState as object), [action]: { pending: true } };

    const html = await renderOverview();
    expect(html).toMatch(
      /<button(?=[^>]*name="start-optimizer")(?![^>]* disabled(?:[ =]|>))[^>]*>/,
    );
    expect(html).not.toContain('Wait for the portfolio update to finish.');
  },
);

it.each(['unsaved policy', 'updating'] as const)(
  'shows assignment guidance only for verified saved data during %s',
  async (state) => {
    const portfolio = holdingsReport();
    portfolio.positions = [
      { ...portfolio.positions[0]!, ticker: 'SYN', asset_type: 'ETF', sleeve_key: null },
    ];
    portfolio.unassigned_tickers = ['SYN'];
    const store = storeRef.current!;
    if (state === 'unsaved policy') {
      store.activePolicy = null;
      portfolio.current_sleeves = null;
    } else {
      store.actionState = {
        ...(store.actionState as object),
        refreshPrices: { pending: true },
      };
    }

    const html = await renderOverview();
    if (state === 'unsaved policy') {
      expect(html).toContain('Policy range comparison is unavailable.');
      expect(html).not.toMatch(/needs an allocation|Check the ETF lists|Unassigned · SYN/);
      expect(html).not.toContain('Current weights compared with policy targets and ranges');
    } else {
      expect(html).toContain('Check the ETF lists');
      expect(html).toContain('for SYN');
    }
    expect(html).toMatch(
      /<button(?=[^>]*name="start-optimizer")(?=[^>]* disabled(?:[ =]|>))[^>]*>/,
    );
    expect(html).toContain(
      state === 'unsaved policy'
        ? 'Planning needs a verified portfolio and saved policy.'
        : 'Resolve the holding issues above before planning.',
    );
  },
);

it('keeps known cash, lots and assignment guidance when missing prices prevent comparison', async () => {
  const portfolio = holdingsReport();
  const position = portfolio.positions[0]!;
  portfolio.positions = [
    { ...position, ticker: 'GAP', last_price_usd: null, market_value_usd: null },
    { ...position, ticker: 'MUB', asset_type: 'ETF', sleeve_key: null },
  ];
  portfolio.portfolio_total_usd = null;
  portfolio.current_sleeves = null;
  portfolio.unpriced_tickers = ['GAP'];
  portfolio.unrefreshed_tickers = ['MUB'];
  portfolio.unassigned_tickers = ['MUB'];
  const html = (await renderOverview()).replaceAll(/<!--.*?-->/g, '');
  expect(html).toContain('Portfolio value is unavailable.');
  expect(html).toContain('GAP has no usable price.');
  expect(html).toContain('No held prices updated.');
  expect(html).toContain('Missing held quote: GAP');
  expect(html).toMatch(/Investable cash<\/dt><dd[^>]*>\$10\.00/);
  expect(html).toMatch(/Settled buying power<\/dt><dd[^>]*>\$0\.00/);
  expect(html).toMatch(/Individual stocks<\/dt><dd[^>]*>Unavailable/);
  expect(html).toMatch(/href="\/lots"[^>]*>[^<]*13 tax lots/);
  expect(html).toMatch(/Allocation Policy<\/a> for MUB/);
  expect(html).not.toContain('Current weights compared with policy targets and ranges');
  expect(html).toContain('New plans need usable prices. Choose Prices from the sync menu.');
  expect(html).toMatch(/<button(?=[^>]*name="start-optimizer")(?=[^>]* disabled(?:[ =]|>))[^>]*>/);
});

it('warns about carried-forward prices without blocking new plans', async () => {
  const portfolio = holdingsReport();
  const position = portfolio.positions[0]!;
  portfolio.positions = [
    { ...position, ticker: 'AAA' },
    { ...position, ticker: 'BBB' },
  ];
  portfolio.unrefreshed_tickers = ['BBB'];
  const html = await renderOverview();
  expect(html).toContain('role="status"');
  expect(html).toContain('1 of 2 held prices updated.');
  expect(html).toContain('Previous quotes are still in use for BBB.');
  expect(html).toContain('Portfolio totals and weights include carried-forward prices.');
  expect(html).toMatch(/Portfolio value<\/dt><dd[^>]*>\$100\.00/);
  expect(html).toMatch(/<button(?=[^>]*name="start-optimizer")(?![^>]* disabled(?:[ =]|>))[^>]*>/);

  portfolio.unrefreshed_tickers = ['AAA', 'BBB'];
  const noneUpdated = await renderOverview();
  expect(noneUpdated).toContain('No held prices updated.');
  expect(noneUpdated).toContain('Previous quotes are still in use for AAA, BBB.');

  portfolio.unpriced_tickers = ['AAA'];
  portfolio.portfolio_total_usd = null;
  const mixed = await renderOverview();
  expect(mixed).toContain('Previous quotes are still in use for BBB.');
  expect(mixed).not.toContain('Portfolio totals and weights include carried-forward prices.');
});
it('reports normal policy ranges on a complete cash-only E*TRADE portfolio without quotes', async () => {
  const portfolio = holdingsReport();
  portfolio.source = 'ETRADE';
  portfolio.positions = [];
  portfolio.position_count = 0;
  portfolio.cash_usd = '100';
  portfolio.positions_market_value_usd = '0';
  portfolio.coverage.quotes = false;
  portfolio.current_sleeves = [
    {
      ...usSleeve,
      sleeve_key: 'cash',
      display_name: 'Cash',
      market_value_usd: '100',
      weight_pct: '100',
      target_pct: '100',
      target_gap_pp: '0',
      lower_pct: '100',
      upper_pct: '100',
      outside_band_usd: '0',
    },
  ];
  const html = await renderOverview();
  expect(html).toContain('The allocation is within its policy range.');
  expect(html).not.toContain('The full policy range comparison is unconfirmed.');
  expect(html).toContain('Balances available · No holdings to price');
  expect(html).not.toMatch(
    /Missing held quote|(?:Balances and held quotes|Held quotes|Quotes) available/i,
  );
});

it('separates unsupported classifications from policy assignments in a mixed portfolio', async () => {
  const portfolio = holdingsReport();
  const position = portfolio.positions[0]!;
  const mub = {
    ...position,
    ticker: 'MUB',
    asset_type: 'ETF',
    sleeve_key: null,
    market_value_usd: '15',
  } as const;
  portfolio.unassigned_tickers = ['MUB'];
  portfolio.positions = [mub];
  const unassigned = await renderOverview();
  expect(unassigned).toContain('One holding needs an allocation.');
  expect(unassigned).toMatch(
    /Unassigned · MUB<\/th><td[^>]*>\$15\.00<\/td>.*>Weight<\/span>15\.00%/s,
  );
  expect(unassigned).toContain('Resolve the holding issues above before planning.');
  expect(unassigned).toMatch(
    /<button(?=[^>]*name="start-optimizer")(?=[^>]* disabled(?:[ =]|>))[^>]*>/,
  );

  portfolio.unassigned_tickers.push('SYN');
  portfolio.positions.push({
    ...position,
    ticker: 'SYN',
    asset_type: 'UNCLASSIFIED',
    sleeve_key: null,
    market_value_usd: '10',
  });
  const html = await renderOverview();
  expect(html).toContain('Some holdings cannot be allocated.');
  expect(html).toContain('SYN is included in portfolio value but cannot be assigned to a sleeve.');
  expect(html).toContain('Check the broker security classification for SYN');
  expect(html.replaceAll(/<!--.*?-->/g, '')).toMatch(
    /href="\/policy"[^>]*>Allocation Policy<\/a> for MUB/,
  );
  expect(html).toContain('$100.00');
  expect(html).not.toContain('within its policy range');

  storeRef.current!.activePolicy = null;
  portfolio.current_sleeves = null;
  const withoutPolicy = await renderOverview();
  expect(withoutPolicy).toContain('One holding has an unsupported security type.');
  expect(withoutPolicy).toContain('Check the broker security classification for SYN');
  expect(withoutPolicy).not.toContain('Check the ETF lists');
});

it('uses the oldest actual held trade by instant, not source-offset text or a position estimate', async () => {
  const portfolio = holdingsReport();
  portfolio.source = 'ETRADE';
  const position = { ...portfolio.positions[0]!, quote_source: 'ETRADE' };
  portfolio.positions = [
    { ...position, quote_as_of: '2026-04-01T10:00:00Z', quote_status: 'REALTIME' },
    { ...position, quote_as_of: '2026-04-01T11:00:00+02:00', quote_status: 'DELAYED' },
    { ...position, quote_as_of: '2026-03-01T00:00:00Z', quote_source: 'synthetic' },
  ];
  const html = await renderOverview();
  expect(html).toMatch(
    /Oldest held quote\s*<time datetime="2026-04-01T11:00:00\+02:00"[^>]*>Apr 1, 2026, 5:00 AM ET/,
  );
  expect(html).toContain('Reported as real-time, delayed');
  expect(html).toContain('Last trades are not executable prices.');
});

it.each([
  ['rejected', 'etrade_quote_read_failed', 'Prices could not be refreshed.'],
  ['rejected', 'etrade_sync_quote_unavailable', 'Prices could not be refreshed.'],
  ['unconfirmed', 'network_error', 'Price refresh status is unconfirmed.'],
  ['published', 'network_error', 'The saved portfolio could not be loaded.'],
])('explains the %s price refresh outcome before the figures', async (outcome, code, headline) => {
  const portfolio = holdingsReport();
  const published = outcome === 'published';
  const missingQuote = code === 'etrade_sync_quote_unavailable';
  const error = new ApiError(
    code,
    'Synthetic failure',
    missingQuote ? { tickers: ['AAA'] } : null,
    'request-reference',
  );
  const store = storeRef.current!;
  store.priceRefreshOutcome = outcome;
  store.actionState = {
    ...(store.actionState as object),
    refreshPrices: { error },
    loadPortfolio: { error: published ? error : null },
  };
  store.resourceFreshness = {
    ...(store.resourceFreshness as object),
    portfolio: { status: published ? 'stale' : 'fresh' },
  };
  portfolio.current_sleeves = [{ ...usSleeve, outside_band_usd: '0' }];
  const html = await renderOverview();
  expect(html.indexOf(headline)).toBeGreaterThan(-1);
  expect(html.indexOf(headline)).toBeLessThan(html.indexOf('>Portfolio value</dt>'));
  expect(html.includes('The broker price refresh completed.')).toBe(published);
  expect(html.includes('Previous prices are still in use.')).toBe(outcome === 'rejected');
  expect(html.includes('E*TRADE did not return usable prices for AAA.')).toBe(missingQuote);
  if (missingQuote) expect(html).not.toContain('Choose Prices from the sync menu to retry.');
  expect(html.includes('Reload the page to check saved prices without refreshing again.')).toBe(
    outcome === 'unconfirmed',
  );
  expect(html).toContain('Request technical details');
  expect(html).toContain('request-reference');
  expect(html).not.toContain('within its policy range');
});

it('shows transaction details from the last failed sync and unavailable buy prices', async () => {
  const portfolio = holdingsReport();
  portfolio.sync.last_error_code = 'incomplete_transaction_history';
  portfolio.sync.last_error_summary =
    "Unsupported transaction 'Assignment' on 2026-11-10, AAA, quantity 3";
  portfolio.unpriced_candidates = ['ITOT'];
  const html = await renderOverview();
  expect(html).toContain('2026-11-10, AAA, quantity 3');
  expect(html).toContain('Missing BUY prices: ITOT');
});

it('distinguishes verified input conflicts from a newer transient sync failure', async () => {
  const portfolio = holdingsReport();
  portfolio.sync.last_error_code = 'etrade_sync_policy_changed';
  const store = storeRef.current!;
  store.priceRefreshOutcome = 'conflict';
  const verified = await renderOverview();
  expect(verified).toContain('The last portfolio sync failed.');
  expect(verified).toContain('The saved allocation policy changed');
  expect(verified).toContain('This sync did not replace the changed data.');
  expect(verified).toMatch(/This refresh did not replace the\s+changed data\./);
  expect(verified).not.toMatch(
    /still in use|Showing the last portfolio|retry the sync|Choose Prices from the sync menu to retry/i,
  );

  store.actionState = {
    ...(store.actionState as object),
    syncPortfolio: {
      pending: false,
      error: new ApiError('etrade_pricing_inputs_changed', 'Conflict'),
    },
  };
  store.resourceFreshness = {
    ...(store.resourceFreshness as object),
    portfolio: { status: 'stale' },
  };
  store.priceRefreshOutcome = null;
  const unverified = await renderOverview();
  expect(unverified).toContain('Portfolio sync failed.');
  expect(unverified).toContain('The saved portfolio or prices changed');
  expect(unverified).not.toMatch(
    /The last portfolio sync failed|saved allocation policy changed|still in use/,
  );
  expect(unverified).toContain('Showing the last portfolio this page could read.');
  expect(unverified).toContain('Reload the page to check the saved data.');
});
it('separates actual stock dollars and completion funds under both composition denominators', async () => {
  const portfolio = holdingsReport();
  portfolio.us_transition = {
    sleeve_key: 'us',
    label: 'US equities',
    direct_equity_count: 1,
    completion_etf_tickers: ['VXF'],
    current: {
      us_sleeve_value_usd: '50',
      us_sleeve_whole_portfolio_pct: '50',
      etf_value_usd: '30',
      etf_pct: '60',
      direct_index_value_usd: '20',
      direct_index_pct: '40',
      completion_etf_value_usd: '5',
    },
    target: { us_sleeve_whole_portfolio_pct: '50' },
    proposed_basket: null,
    stock_exit: {
      opening_usd: '15',
      remaining_usd: '15',
      retired_usd: '0',
      retired_pct: '0',
      already_exited: false,
      exited_tickers: [],
    },
  };
  const html = await renderOverview();
  expect(html).toMatch(/1 individual stock<\/dt><dd[^>]*>\$15\.00/);
  expect(html).toContain(
    '60.00% approved ETFs · 30.00% individual stocks · 10.00% completion funds',
  );
  expect(html).toMatch(/Completion funds · VXF.*>\$5.00<.*>10\.00%<.*>5\.00%</s);
});
