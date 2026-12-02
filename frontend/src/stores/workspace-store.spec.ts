import { createPinia } from 'pinia';
import { afterEach, expect, it, vi } from 'vitest';
import { ApiError, createApiClient, type ApiClient, type LotQuery } from '../services/api';
import type {
  EtradeAuthStartResponse,
  EtradeAuthStatusResponse,
  HealthResponse,
  LotPageResponse,
  PolicyDocument,
  PortfolioReadyResponse,
} from '../types/api';
import { createWorkspaceStore } from './workspace-store';

const health = {
  status: 'ok',
  schema_ready: true,
  broker_mode: 'fake',
  live_broker_enabled: false,
  order_submission_enabled: false,
} satisfies HealthResponse;
const defaults = {
  sleeves: [],
  settings: {
    short_term_tax_rate: null,
    long_term_tax_rate: null,
    us_etf_target_pct: '60',
    st_loss_carryforward_usd: '0',
    lt_loss_carryforward_usd: '0',
    ytd_realized_st_usd: '0',
    ytd_realized_lt_usd: '0',
    target_retained_net_loss_usd: '0',
    min_tlh_loss_pct: '0',
    min_tlh_loss_usd: '0',
    gain_budget_usd: null,
    max_incremental_tax_cost_usd: null,
    max_sell_tickers_per_batch: 1,
    max_sell_lots_per_batch: 1,
    max_total_orders_per_batch: 1,
    objective_band_weight: '1',
    objective_allocation_weight: '1',
    objective_tax_weight: '1',
    objective_cleanup_weight: '1',
  },
} satisfies PolicyDocument;
const portfolio = {
  status: 'ready',
  source: 'fake',
  account: { display_name: 'Test', account_type: 'taxable', tax_treatment: null },
  as_of: '2026-01-01T00:00:00Z',
  cash_usd: '0',
  settled_buying_power_usd: '0',
  portfolio_total_usd: '0',
  positions_market_value_usd: '0',
  position_count: 0,
  positions: [],
  unassigned_tickers: [],
  coverage: {},
  sync: {
    complete: true,
    generation: 1,
    started_at: null,
    completed_at: null,
    last_error_code: null,
    last_error_summary: null,
  },
  allocation: { current: null, proposed: null, target: null },
  us_transition: null,
} satisfies PortfolioReadyResponse;

function workspace(overrides: Partial<ApiClient>) {
  const fetch = vi
    .fn<typeof globalThis.fetch>()
    .mockRejectedValue(new Error('Unexpected API request'));
  const store = createWorkspaceStore({ ...createApiClient(fetch), ...overrides })(createPinia());
  return { store, fetch };
}

function lotPage(total: number, source_generation: number): LotPageResponse {
  return { items: [], limit: 1, offset: 0, total, source_generation };
}

afterEach(() => vi.useRealTimers());

it('only publishes the latest lots request and keeps the last matching confirmation on error', async () => {
  const older = Promise.withResolvers<LotPageResponse>();
  const newer = Promise.withResolvers<LotPageResponse>();
  const error = new ApiError('lots_unavailable', 'Could not load lots', {}, 'fixture', 503);
  const getLots = vi
    .fn<ApiClient['getLots']>()
    .mockReturnValueOnce(older.promise)
    .mockReturnValueOnce(newer.promise)
    .mockRejectedValue(error);
  const { store } = workspace({ getLots });
  vi.useFakeTimers();
  const first = store.loadLots({ offset: 0, limit: 1 });
  const filters: LotQuery = { limit: 1, offset: 1 };
  const second = store.loadLots(filters);
  filters.offset = 2;
  expect(getLots).toHaveBeenLastCalledWith({ limit: 1, offset: 1 });
  expect(store.lotFilters.offset).toBe(1);
  expect(store.resourceFreshness.lots.status).toBe('not-loaded');

  const confirmedAt = '2026-01-01T00:00:00.000Z';
  vi.setSystemTime(new Date(confirmedAt));
  const accepted = lotPage(5, 1);
  newer.resolve(accepted);
  await second;
  expect(store.actionState.loadLots.pending).toBe(true);
  vi.setSystemTime(new Date('2026-01-02'));
  older.resolve(lotPage(99, 2));
  await first;
  expect(store.lots).toBe(accepted);
  expect(store.observedSourceGeneration).toBe(1);
  expect(store.actionState.loadLots.pending).toBe(false);
  expect(store.resourceFreshness.lots).toEqual({ status: 'fresh', confirmedAt });

  // Same applied filter, with keys supplied in a different order.
  await expect(store.loadLots({ offset: 1, limit: 1 })).rejects.toBe(error);
  expect(store.actionState.loadLots.error).toBe(error);
  expect(store.lots).toBe(accepted);
  expect(store.resourceFreshness.lots).toEqual({ status: 'stale', confirmedAt });

  await expect(store.loadLots({ offset: 0, limit: 1 })).rejects.toBe(error);
  expect(store.lots).toBeNull();
  expect(store.resourceFreshness.lots).toEqual({ status: 'error', confirmedAt: null });
});

it('dedupes initialization and publishes only the readable policy when saved ETags are missing', async () => {
  const calls: string[] = [];
  const latest = { ...defaults, settings: { ...defaults.settings, us_etf_target_pct: '61' } };
  const { store, fetch } = workspace({
    getHealth: () => Promise.resolve(health),
    getPortfolio: () => {
      calls.push('portfolio');
      return Promise.resolve(portfolio);
    },
    getPolicy: () => {
      calls.push('policy');
      return Promise.resolve({
        policy: calls.length === 6 ? latest : defaults,
        defaults,
        policyToken: null,
      });
    },
  });
  const first = store.ensureInitialWorkspace();
  const second = store.ensureInitialWorkspace();
  expect(store.initialWorkspacePending).toBe(true);
  await Promise.all([first, second]);
  expect(calls).toEqual(['policy', 'portfolio', 'policy', 'policy', 'portfolio', 'policy']);
  expect(fetch).not.toHaveBeenCalled();
  expect(store.initialWorkspacePending).toBe(false);
  expect(store.policy?.policy).toBe(latest);
  expect(store.resourceFreshness.policy.status).toBe('fresh');
  expect(store.activePolicy).toBeNull();
  expect(store.portfolio).toBeNull();
  expect(store.resourceFreshness.portfolio).toEqual({ status: 'error', confirmedAt: null });
  expect(store.actionState.loadPortfolio.error?.message).toContain('policy changed');
  expect(store.observedSourceGeneration).toBeNull();
});

it('re-publishes the cached policy, but not the portfolio, if the opening policy read fails', async () => {
  const saved = { policy: defaults, defaults, policyToken: 'policy-1' };
  const failure = new ApiError('policy_unavailable', 'Policy read failed', {}, 'fixture', 503);
  const getPolicy = vi
    .fn<ApiClient['getPolicy']>()
    .mockResolvedValueOnce(saved)
    .mockResolvedValueOnce(saved)
    .mockRejectedValueOnce(failure);
  const getPortfolio = vi.fn<ApiClient['getPortfolio']>().mockResolvedValue(portfolio);
  const { store } = workspace({
    getHealth: () => Promise.resolve(health),
    getPortfolio,
    getPolicy,
    getLots: () => Promise.resolve(lotPage(0, 1)),
    getActivity: () => Promise.resolve({ items: [], total: 0, offset: 0, limit: 1 }),
    getWashSales: () =>
      Promise.resolve({
        source: 'fake',
        history: [],
        acquisitions: [],
        current_restrictions: [],
        proposed_restrictions: [],
        warnings: [],
      }),
  });
  vi.useFakeTimers();
  const initiallyConfirmedAt = '2026-01-01T00:00:00.000Z';
  vi.setSystemTime(new Date(initiallyConfirmedAt));
  await store.ensureInitialWorkspace();
  expect(store.resourceFreshness.policy).toEqual({
    status: 'fresh',
    confirmedAt: initiallyConfirmedAt,
  });
  expect(store.resourceFreshness.portfolio).toEqual({
    status: 'fresh',
    confirmedAt: initiallyConfirmedAt,
  });

  const refreshTime = '2026-01-02T00:00:00.000Z';
  vi.setSystemTime(new Date(refreshTime));
  await store.refreshWorkspace();
  expect(getPolicy).toHaveBeenCalledTimes(3);
  expect(getPortfolio).toHaveBeenCalledTimes(1);
  expect(store.policy).toEqual(saved);
  expect(store.portfolio).toEqual(portfolio);
  expect(store.resourceFreshness.policy).toEqual({ status: 'stale', confirmedAt: refreshTime });
  expect(store.resourceFreshness.portfolio).toEqual({
    status: 'stale',
    confirmedAt: initiallyConfirmedAt,
  });
  expect(store.actionState.loadPortfolio.error).toBe(failure);
});

it('publishes the Overview count only for matching, still-demanded generation without applying filters or observing lots', async () => {
  const abandoned = Promise.withResolvers<LotPageResponse>();
  const getLots = vi
    .fn<ApiClient['getLots']>()
    .mockReturnValueOnce(abandoned.promise)
    .mockResolvedValueOnce(lotPage(4, 2))
    .mockResolvedValueOnce(lotPage(3, 1));
  const { store } = workspace({
    getHealth: () => Promise.resolve(health),
    getPortfolio: () => Promise.resolve(portfolio),
    getPolicy: () => Promise.resolve({ policy: defaults, defaults, policyToken: 'policy-1' }),
    getLots,
  });
  const demand = new AbortController();
  await store.loadOverviewLotCount(1, demand.signal);
  expect(getLots).not.toHaveBeenCalled();
  await store.ensureInitialWorkspace();
  expect(getLots).not.toHaveBeenCalled();
  const first = store.loadOverviewLotCount(1, demand.signal);
  demand.abort();
  abandoned.resolve(lotPage(5, 1));
  await first;
  expect(store.overviewLotCount).toBeNull();
  const current = new AbortController();
  await store.loadOverviewLotCount(1, current.signal);
  expect(store.overviewLotCount).toBeNull();
  await store.loadOverviewLotCount(1, current.signal);
  expect(store.overviewLotCount).toBe(3);
  expect(getLots.mock.calls).toEqual(Array(3).fill([{ limit: 1, offset: 0 }]));
  expect(store.lotFilters).toEqual({});
  expect(store.lots).toBeNull();
  expect(store.observedSourceGeneration).toBe(1);
});

it('routes E*TRADE OAuth through store actions without syncing the portfolio', async () => {
  const unauthenticated: EtradeAuthStatusResponse = {
    status: 'unauthenticated',
    available: true,
    authenticated: false,
    account_id_key: null,
    phase: 3,
    message: 'Authorization required.',
  };
  const authenticated: EtradeAuthStatusResponse = {
    ...unauthenticated,
    status: 'authenticated',
    authenticated: true,
    message: 'Connected.',
  };
  const authorization: EtradeAuthStartResponse = {
    authorize_url: 'https://us.etrade.com/e/t/etws/authorize?oauth_token=temporary',
  };
  const getEtradeAuthStatus = vi
    .fn<ApiClient['getEtradeAuthStatus']>()
    .mockResolvedValue(unauthenticated);
  const startEtradeAuth = vi.fn<ApiClient['startEtradeAuth']>().mockResolvedValue(authorization);
  const verifyEtradeAuth = vi.fn<ApiClient['verifyEtradeAuth']>().mockResolvedValue(authenticated);
  const syncPortfolio = vi.fn<ApiClient['syncPortfolio']>();
  const { store } = workspace({
    getEtradeAuthStatus,
    startEtradeAuth,
    verifyEtradeAuth,
    syncPortfolio,
  });

  expect(store.etradeAuthStatus).toBeNull();
  await store.loadEtradeAuthStatus();
  expect(store.etradeAuthStatus).toEqual(unauthenticated);
  await expect(store.startEtradeAuth()).resolves.toEqual(authorization);
  await expect(store.verifyEtradeAuth('12345')).resolves.toEqual(authenticated);

  expect(getEtradeAuthStatus).toHaveBeenCalledOnce();
  expect(startEtradeAuth).toHaveBeenCalledOnce();
  expect(verifyEtradeAuth).toHaveBeenCalledWith('12345');
  expect(store.etradeAuthStatus).toEqual(authenticated);
  expect(syncPortfolio).not.toHaveBeenCalled();
});

it('keeps the last E*TRADE status and records verifier exchange failures', async () => {
  const unauthenticated: EtradeAuthStatusResponse = {
    status: 'unauthenticated',
    available: true,
    authenticated: false,
    account_id_key: null,
    phase: 3,
    message: 'Authorization required.',
  };
  const failure = new ApiError(
    'oauth_exchange_failed',
    'Verifier exchange failed',
    {},
    'fixture',
    502,
  );
  const verifyEtradeAuth = vi.fn<ApiClient['verifyEtradeAuth']>().mockRejectedValue(failure);
  const { store } = workspace({
    getEtradeAuthStatus: () => Promise.resolve(unauthenticated),
    verifyEtradeAuth,
  });
  await store.loadEtradeAuthStatus();

  await expect(store.verifyEtradeAuth('12345')).rejects.toBe(failure);
  expect(store.etradeAuthStatus).toEqual(unauthenticated);
  expect(store.actionState.verifyEtradeAuth.error).toBe(failure);
});
