import { createPinia } from 'pinia';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import { ApiError, createApiClient, type ApiClient, type LotQuery } from '../services/api';
import type {
  EtradeAuthStartResponse,
  EtradeAuthStatusResponse,
  HealthResponse,
  LotPageResponse,
  OptimizerOperationResponse,
  OptimizerRecommendationsResponse,
  PolicyDocument,
  PolicyUpdateInput,
  PortfolioReadyResponse,
  ActivityPageResponse,
  WashSalesResponse,
} from '../types/api';
import { createWorkspaceStore } from './workspace-store';

const health = {
  status: 'ok',
  schema_ready: true,
  broker_mode: 'unavailable',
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
  source: 'ETRADE',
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

function workspace(overrides: Partial<ApiClient>, pinia = createPinia()) {
  const fetch = vi
    .fn<typeof globalThis.fetch>()
    .mockRejectedValue(new Error('Unexpected API request'));
  const store = createWorkspaceStore({ ...createApiClient(fetch), ...overrides })(pinia);
  return { store, fetch, pinia };
}
function lotPage(total: number, source_generation: number): LotPageResponse {
  return { items: [], limit: 1, offset: 0, total, source_generation };
}

function optimizerRun(run_id: string): OptimizerRecommendationsResponse {
  return {
    run_id,
    basket_revision: 1,
    mode: 'orders_20',
    status: 'complete',
    policy_revision_id: 'policy-1',
    source_generation: 1,
    groups: [],
    consolidated_legs: [],
  } as unknown as OptimizerRecommendationsResponse;
}

const activeLookup = () => Promise.resolve({ starts_available: true, operation: null });

function operation(
  id: string,
  status: OptimizerOperationResponse['status'],
  run?: OptimizerRecommendationsResponse,
  kind: OptimizerOperationResponse['kind'] = 'fresh',
): OptimizerOperationResponse {
  return {
    operation_id: id,
    status_url: `/api/v1/optimizer/operations/${id}`,
    kind,
    status,
    stage: status === 'active' ? 'validating' : null,
    mode: 'orders_20',
    proposed_trade_date: '2026-01-01',
    source_run_id: kind === 'selection' ? 'run-1' : null,
    result_run_id: run?.run_id ?? null,
    basket_revision: run?.basket_revision ?? null,
    reason: status === 'cancelled' ? 'user_cancelled' : null,
    outcome: run ? 'validated' : null,
    message: null,
    details: null,
  };
}

function optimizerClient(...runs: OptimizerRecommendationsResponse[]): Partial<ApiClient> {
  const accepted = new Map<string, OptimizerRecommendationsResponse>();
  return {
    getActiveOptimizerOperation: activeLookup,
    createRun: ({ request_id }) => {
      const result = runs.shift();
      if (!result) throw new Error('Unexpected optimizer start');
      accepted.set(request_id, result);
      return Promise.resolve(operation(request_id, 'active'));
    },
    getOptimizerOperation: (id) => Promise.resolve(operation(id, 'completed', accepted.get(id))),
    getRecommendations: (id) => {
      const result = [...accepted.values()].find((run) => run.run_id === id);
      if (!result) throw new Error('Unexpected basket read');
      return Promise.resolve(result);
    },
  };
}

async function confirmFresh(store: ReturnType<ReturnType<typeof createWorkspaceStore>>) {
  await store.runOptimizer();
  await store.observeOptimizer();
}

beforeEach(() => {
  const storage = new Map<string, string>();
  vi.stubGlobal('localStorage', {
    getItem: (key: string) => storage.get(key) ?? null,
    setItem: (key: string, value: string) => storage.set(key, value),
    removeItem: (key: string) => storage.delete(key),
  });
});
afterEach(() => {
  vi.useRealTimers();
  vi.unstubAllGlobals();
});

it('makes a current run stale only after a successful exposure refresh', async () => {
  const { store } = workspace({
    ...optimizerClient(optimizerRun('original')),
    refreshExposureCache: vi
      .fn<ApiClient['refreshExposureCache']>()
      .mockRejectedValueOnce(new Error('Refresh failed'))
      .mockResolvedValueOnce([]),
  });
  await confirmFresh(store);
  await expect(store.refreshExposureCache()).rejects.toThrow('Refresh failed');
  expect(store.currentRunView).toBe('current');
  await store.refreshExposureCache();
  expect(store.currentRunView).toBe('stale');
});

it('refreshes prices without syncing and makes an old run stale in the same generation', async () => {
  const prices_updated_at = '2026-01-02T00:00:00Z';
  const refreshed = { ...portfolio, prices_updated_at, portfolio_total_usd: '120' };
  const getPortfolio = vi.fn<ApiClient['getPortfolio']>();
  getPortfolio.mockResolvedValueOnce(portfolio).mockResolvedValueOnce(refreshed);
  const syncPortfolio = vi.fn<ApiClient['syncPortfolio']>();
  const { store } = workspace({
    getHealth: () => Promise.resolve(health),
    getPortfolio,
    getPolicy: () => Promise.resolve({ policy: defaults, defaults, policyToken: 'policy-1' }),
    refreshPrices: () => Promise.resolve({ prices_updated_at }),
    getLots: () => Promise.resolve(lotPage(1, 1)),
    syncPortfolio,
    ...optimizerClient(optimizerRun('original'), { ...optimizerRun('new'), prices_updated_at }),
  });
  await store.ensureInitialWorkspace();
  await confirmFresh(store);
  expect(store.currentRunView).toBe('current');

  await store.loadLots();
  expect(store.resourceFreshness.lots.status).toBe('fresh');
  await store.refreshPrices();
  expect(syncPortfolio).not.toHaveBeenCalled();
  expect(store.portfolio).toEqual(refreshed);
  expect(store.resourceFreshness.lots.status).toBe('stale');
  expect(store.currentRunView).toBe('stale');

  await confirmFresh(store);
  expect(store.currentRun?.run_id).toBe('new');
  expect(store.currentRunView).toBe('current');
});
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

it('keeps an acknowledged policy when the following workspace refresh fails', async () => {
  const previous = { policy: defaults, defaults, policyToken: 'policy-1' };
  const changed = { ...defaults, settings: { ...defaults.settings, us_etf_target_pct: '61' } };
  const failure = new ApiError('policy_unavailable', 'Policy read failed', {}, 'fixture', 503);
  const getPolicy = vi
    .fn<ApiClient['getPolicy']>()
    .mockResolvedValueOnce(previous)
    .mockResolvedValueOnce(previous)
    .mockRejectedValueOnce(failure);
  const getPortfolio = vi.fn<ApiClient['getPortfolio']>().mockResolvedValue(portfolio);
  const savePolicy = vi.fn<ApiClient['savePolicy']>().mockResolvedValue({
    policy: changed,
    policyToken: 'policy-2',
  });
  const { store } = workspace({
    getHealth: () => Promise.resolve(health),
    getPortfolio,
    getPolicy,
    savePolicy,
    getLots: () => Promise.resolve(lotPage(0, 1)),
    getWashSales: () =>
      Promise.resolve({
        source: 'fake',
        history: [],
        acquisitions: [],
        current_restrictions: [],
        proposed_restrictions: [],
        warnings: [],
      }),
    getActivity: () => Promise.resolve({ items: [], total: 0, offset: 0, limit: 1 }),
  });
  vi.useFakeTimers();
  vi.setSystemTime(new Date('2026-01-01T00:00:00.000Z'));
  await store.ensureInitialWorkspace();
  expect(store.resourceFreshness.policy.status).toBe('fresh');
  expect(store.resourceFreshness.portfolio.status).toBe('fresh');

  const payload: PolicyUpdateInput = { settings: defaults.settings, sleeves: [] };
  vi.setSystemTime(new Date('2026-01-02T00:00:00.000Z'));
  await store.savePolicy(payload);

  expect(savePolicy).toHaveBeenCalledWith(payload);
  expect(getPolicy).toHaveBeenCalledTimes(3);
  expect(getPortfolio).toHaveBeenCalledTimes(1);
  expect(store.policy?.policy?.settings.us_etf_target_pct).toBe('61');
  expect(store.resourceFreshness.policy.status).toBe('stale');
  expect(store.resourceFreshness.portfolio.status).toBe('stale');
  expect(store.actionState.loadPortfolio.error).toBe(failure);
});

it('does not let a late post-save policy read reconfirm freshness after a newer sync read fails', async () => {
  type PolicyData = Awaited<ReturnType<ApiClient['getPolicy']>>;
  const previous: PolicyData = { policy: defaults, defaults, policyToken: 'policy-1' };
  const changed = { ...defaults, settings: { ...defaults.settings, us_etf_target_pct: '61' } };
  const acknowledged: PolicyData = { policy: changed, defaults, policyToken: 'policy-2' };
  const failure = new ApiError('policy_unavailable', 'Policy read failed', {}, 'fixture', 503);
  const latePolicyRead = Promise.withResolvers<PolicyData>();
  const saveReadStarted = Promise.withResolvers<void>();
  const newerReadStarted = Promise.withResolvers<void>();
  const getPolicy = vi
    .fn<ApiClient['getPolicy']>()
    .mockResolvedValueOnce(previous)
    .mockResolvedValueOnce(previous)
    .mockImplementationOnce(() => {
      saveReadStarted.resolve();
      return latePolicyRead.promise;
    })
    .mockResolvedValueOnce(acknowledged)
    .mockImplementationOnce(() => {
      newerReadStarted.resolve();
      return Promise.reject(failure);
    })
    .mockResolvedValueOnce(previous);
  const getPortfolio = vi.fn<ApiClient['getPortfolio']>().mockResolvedValue(portfolio);
  const savePolicy = vi.fn<ApiClient['savePolicy']>().mockResolvedValue({
    policy: changed,
    policyToken: 'policy-2',
  });
  const syncPortfolio = vi
    .fn<ApiClient['syncPortfolio']>()
    .mockResolvedValue({ generation: 2 } as Awaited<ReturnType<ApiClient['syncPortfolio']>>);
  const { store } = workspace({
    getHealth: () => Promise.resolve(health),
    getPortfolio,
    getPolicy,
    savePolicy,
    syncPortfolio,
    getLots: () => Promise.resolve(lotPage(0, 1)),
    getWashSales: () =>
      Promise.resolve({
        source: 'fake',
        history: [],
        acquisitions: [],
        current_restrictions: [],
        proposed_restrictions: [],
        warnings: [],
      }),
    getActivity: () => Promise.resolve({ items: [], total: 0, offset: 0, limit: 1 }),
  });
  await store.ensureInitialWorkspace();

  const payload: PolicyUpdateInput = { settings: defaults.settings, sleeves: [] };
  const saving = store.savePolicy(payload);
  await saveReadStarted.promise;
  const syncing = store.syncPortfolio();
  await newerReadStarted.promise;
  expect(store.actionState.savePolicy.pending).toBe(true);
  expect(store.actionState.syncPortfolio.pending).toBe(true);
  await syncing;
  expect(store.policy?.policy?.settings.us_etf_target_pct).toBe('61');
  expect(store.resourceFreshness.policy.status).toBe('stale');
  expect(store.resourceFreshness.portfolio.status).toBe('stale');

  latePolicyRead.resolve(previous);
  await saving;
  expect(getPolicy).toHaveBeenCalledTimes(6);
  expect(getPortfolio).toHaveBeenCalledTimes(3);
  expect(store.policy?.policy?.settings.us_etf_target_pct).toBe('61');
  expect(store.resourceFreshness.policy.status).toBe('stale');
  expect(store.resourceFreshness.portfolio.status).toBe('stale');
  expect(store.actionState.loadPortfolio.error).toBe(failure);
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

it('retries portfolio initialization when the policy token changes during the request', async () => {
  const changed = { ...defaults, settings: { ...defaults.settings, us_etf_target_pct: '61' } };
  let policyChanged = false;
  const getPolicy = vi.fn<ApiClient['getPolicy']>(() => {
    const document = policyChanged ? changed : defaults;
    return Promise.resolve({
      policy: document,
      defaults,
      policyToken: policyChanged ? 'policy-2' : 'policy-1',
    });
  });
  const firstPortfolio = Promise.withResolvers<PortfolioReadyResponse>();
  const portfolioStarted = Promise.withResolvers<void>();
  const getPortfolio = vi
    .fn<ApiClient['getPortfolio']>()
    .mockImplementationOnce(() => {
      policyChanged = true;
      portfolioStarted.resolve();
      return firstPortfolio.promise;
    })
    .mockResolvedValue(portfolio);
  const { store } = workspace({
    getHealth: () => Promise.resolve(health),
    getPolicy,
    getPortfolio,
  });

  const initializing = store.ensureInitialWorkspace();
  await portfolioStarted.promise;
  expect(store.portfolio).toBeNull();
  firstPortfolio.resolve({ ...portfolio, cash_usd: '9' });
  await initializing;
  expect(store.policy?.policy).toEqual(changed);
  expect(store.portfolio).toBe(portfolio);
  expect(store.resourceFreshness.policy.status).toBe('fresh');
  expect(store.resourceFreshness.portfolio.status).toBe('fresh');
});

it('reconnects by the remembered UUID after a lost start response, without a repost', async () => {
  const run = optimizerRun('run-1');
  let acceptedId: string | undefined;
  const createRun = vi.fn<ApiClient['createRun']>(({ request_id }) => {
    acceptedId = request_id;
    return Promise.reject(new ApiError('network_error', 'Lost start response'));
  });
  const getRecommendations = vi.fn<ApiClient['getRecommendations']>().mockResolvedValue(run);
  const { store } = workspace({ createRun });
  await expect(store.runOptimizer()).rejects.toMatchObject({ code: 'network_error' });
  expect(store.optimizerOperationNotice).toContain('state unknown');
  expect(acceptedId).toBeTruthy();
  expect(store.currentRun).toBeNull();
  store.$dispose();

  const getOptimizerOperation = vi.fn<ApiClient['getOptimizerOperation']>((id) =>
    Promise.resolve(operation(id, 'completed', run)),
  );
  // A reopen should recover the remembered completion before observing a different job.
  const { store: reopened } = workspace({
    createRun,
    getActiveOptimizerOperation: () =>
      Promise.resolve({ starts_available: true, operation: operation('another-id', 'active') }),
    getOptimizerOperation,
    getRecommendations,
  });
  await reopened.observeOptimizer();
  expect(getOptimizerOperation).toHaveBeenCalledExactlyOnceWith(acceptedId);
  expect(getRecommendations).toHaveBeenCalledExactlyOnceWith(run.run_id, run.basket_revision);
  expect(reopened.currentRun).toEqual(run);
  expect(reopened.optimizerOperation?.operation_id).toBe('another-id');
  reopened.$dispose();
  expect(createRun).toHaveBeenCalledOnce();
});

it('keeps a confirmed selection while running, never queues another, and ignores a pre-cancel poll', async () => {
  vi.useFakeTimers();
  const run = optimizerRun('run-1');
  let selectionId: string | undefined;
  const reply = Promise.withResolvers<OptimizerOperationResponse>();
  const initial = optimizerClient(run);
  const recalculateSelection = vi.fn<ApiClient['recalculateSelection']>((_run, input) => {
    selectionId = input.request_id;
    return Promise.resolve(operation(input.request_id, 'active', undefined, 'selection'));
  });
  const getOptimizerOperation = vi.fn<ApiClient['getOptimizerOperation']>((id) =>
    id === selectionId ? reply.promise : initial.getOptimizerOperation!(id),
  );
  const cancelOptimizerOperation = vi.fn<ApiClient['cancelOptimizerOperation']>((id) =>
    Promise.resolve(operation(id, 'cancelled', undefined, 'selection')),
  );
  const { store } = workspace({
    ...initial,
    recalculateSelection,
    getOptimizerOperation,
    cancelOptimizerOperation,
  });
  await confirmFresh(store);
  const selection = { selected_group_ids: [] };
  await store.recalculateSelection(selection);
  expect(recalculateSelection).toHaveBeenCalledExactlyOnceWith(run.run_id, {
    request_id: selectionId,
    basket_revision: run.basket_revision,
    selected_group_ids: [],
  });
  expect(store.currentRun).toBe(run);
  await expect(store.recalculateSelection(selection)).rejects.toMatchObject({
    code: 'optimizer_operation_busy',
  });
  await store.cancelOptimizer();
  expect(cancelOptimizerOperation).toHaveBeenCalledExactlyOnceWith(selectionId);
  reply.resolve(operation(selectionId!, 'active', undefined, 'selection'));
  await Promise.resolve();
  expect(store.optimizerOperation?.status).toBe('cancelled');
  expect(store.currentRun).toBe(run);
  expect(store.optimizerOperationPending).toBe(false);
});

it('marks a rejected stale revision read-only while retaining the last confirmed basket', async () => {
  const run = optimizerRun('run-1');
  const stale = new ApiError('stale_optimizer_basket', 'The revision changed', {}, null, 409);
  const { store } = workspace({
    ...optimizerClient(run),
    recalculateSelection: () => Promise.reject(stale),
  });
  await confirmFresh(store);
  await expect(store.recalculateSelection({ selected_group_ids: [] })).rejects.toBe(stale);
  expect(store.currentRunView).toBe('stale');
  expect(store.currentRun).toBe(run);
});

it('re-observes a lost POST across a true 404 and reload without reposting', async () => {
  const recovered = optimizerRun('late-admission');
  const missing = new ApiError('optimizer_operation_not_found', 'Not found', {}, null, 404);
  const createRun = vi
    .fn<ApiClient['createRun']>()
    .mockRejectedValue(new ApiError('network_error', 'Lost'));
  const getOptimizerOperation = vi
    .fn<ApiClient['getOptimizerOperation']>()
    .mockRejectedValueOnce(missing)
    .mockImplementation((id) => Promise.resolve(operation(id, 'completed', recovered)));
  const overrides = {
    createRun,
    getActiveOptimizerOperation: activeLookup,
    getOptimizerOperation,
    getRecommendations: () => Promise.resolve(recovered),
  };
  const { store } = workspace(overrides);
  await expect(store.runOptimizer()).rejects.toMatchObject({ code: 'network_error' });
  const id = createRun.mock.calls[0]![0].request_id;
  await store.observeOptimizer();
  expect(store.optimizerOperationPending).toBe(false);
  expect(store.optimizerOperationNotice).toContain('status is unknown');

  const reloaded = workspace(overrides).store;
  await reloaded.observeOptimizer();
  expect(getOptimizerOperation.mock.calls).toEqual([[id], [id]]);
  expect(reloaded.currentRun).toBe(recovered);
  expect(reloaded.optimizerOperationTracked).toBe(false);
  expect(createRun).toHaveBeenCalledOnce();
});

it('explicitly stops tracking a never-delivered POST without touching the saved basket or history', async () => {
  const saved = optimizerRun('saved-before-lost-post');
  const missing = new ApiError('optimizer_operation_not_found', 'Not found', {}, null, 404);
  const createRun = vi
    .fn<ApiClient['createRun']>()
    .mockRejectedValueOnce(new ApiError('network_error', 'Never reached the server'))
    .mockImplementation((input) => Promise.resolve(operation(input.request_id, 'cancelled')));
  const getOptimizerOperation = vi
    .fn<ApiClient['getOptimizerOperation']>()
    .mockRejectedValueOnce(missing)
    .mockRejectedValueOnce(missing)
    .mockImplementation((id) => Promise.resolve(operation(id, 'cancelled')));
  const deleteActivity = vi.fn<ApiClient['deleteActivity']>();
  const cancelOptimizerOperation = vi.fn<ApiClient['cancelOptimizerOperation']>();
  const { store } = workspace({
    createRun,
    getActiveOptimizerOperation: activeLookup,
    getOptimizerOperation,
    getRecommendations: () => Promise.resolve(saved),
    getActivity: () => Promise.resolve(activityPage),
    deleteActivity,
    cancelOptimizerOperation,
  });
  await store.openSavedRun(saved.run_id);
  await store.loadActivity();
  await expect(store.runOptimizer()).rejects.toMatchObject({ code: 'network_error' });
  const missingId = createRun.mock.calls[0]![0].request_id;
  expect(store.canStopTrackingOptimizer).toBe(false);
  await store.observeOptimizer();
  await store.observeOptimizer();
  expect(getOptimizerOperation.mock.calls).toEqual([[missingId], [missingId]]);
  expect(store.canStopTrackingOptimizer).toBe(true);
  expect(store.optimizerControlsAvailable).toBe(false);

  store.stopTrackingOptimizer();
  expect(store.currentRun).toBe(saved);
  expect(store.currentRunView).toBe('saved');
  expect(store.activity).toBe(activityPage);
  expect(store.optimizerOperationTracked).toBe(false);
  expect(store.optimizerControlsAvailable).toBe(true);
  expect(store.optimizerOperationNotice).toContain('did not cancel any server work');
  expect(deleteActivity).not.toHaveBeenCalled();
  expect(cancelOptimizerOperation).not.toHaveBeenCalled();
  expect(createRun).toHaveBeenCalledOnce();
  await store.observeOptimizer();
  expect(getOptimizerOperation).toHaveBeenCalledTimes(2);

  await store.runOptimizer();
  expect(createRun.mock.calls[1]![0].request_id).not.toBe(missingId);
});

it('retires a pending acknowledgement and ignores late observation after Stop tracking', async () => {
  const ack = Promise.withResolvers<Awaited<ReturnType<ApiClient['createRun']>>>();
  const reading = Promise.withResolvers<void>();
  const lateStatus = Promise.withResolvers<OptimizerOperationResponse>();
  const createRun = vi.fn<ApiClient['createRun']>().mockReturnValue(ack.promise);
  const getOptimizerOperation = vi
    .fn<ApiClient['getOptimizerOperation']>()
    .mockRejectedValueOnce(
      new ApiError('optimizer_operation_not_found', 'Not found', {}, null, 404),
    )
    .mockImplementation(() => {
      reading.resolve();
      return lateStatus.promise;
    });
  const oldRun = optimizerRun('saved');
  const getRecommendations = vi.fn<ApiClient['getRecommendations']>().mockResolvedValue(oldRun);
  const { store } = workspace({
    createRun,
    getActiveOptimizerOperation: activeLookup,
    getOptimizerOperation,
    getRecommendations,
  });
  const starting = expect(store.runOptimizer()).rejects.toMatchObject({
    code: 'optimizer_tracking_stopped',
  });
  const id = createRun.mock.calls[0]![0].request_id;
  await store.openSavedRun(oldRun.run_id);
  await store.observeOptimizer();
  const observing = store.observeOptimizer();
  await reading.promise;
  store.stopTrackingOptimizer();
  await starting;
  expect(store.actionState.runOptimizer).toMatchObject({ pending: false, error: null });
  expect(store.optimizerOperationObserving).toBe(false);

  ack.resolve(operation(id, 'active'));
  lateStatus.resolve(operation(id, 'completed', optimizerRun('late-run')));
  await observing;
  expect(getOptimizerOperation).toHaveBeenCalledTimes(2);
  expect(getRecommendations).toHaveBeenCalledExactlyOnceWith(oldRun.run_id);
  expect(store.currentRun).toBe(oldRun);
  expect(store.currentRunView).toBe('saved');
  expect(store.optimizerOperationTracked).toBe(false);
  expect(store.optimizerOperation).toBeNull();
  expect(store.optimizerControlsAvailable).toBe(true);
});

it('exposes discovered active work without automatically forgetting the missing request', async () => {
  const remembered = 'portfolio-optimizer-operation-id';
  globalThis.localStorage.setItem(remembered, 'missing-id');
  const active = operation('real-operation', 'active');
  const getOptimizerOperation = vi
    .fn<ApiClient['getOptimizerOperation']>()
    .mockRejectedValue(new ApiError('optimizer_operation_not_found', 'Not found', {}, null, 404));
  const cancelOptimizerOperation = vi
    .fn<ApiClient['cancelOptimizerOperation']>()
    .mockImplementation((id) => Promise.resolve(operation(id, 'cancelled')));
  const { store } = workspace({
    getActiveOptimizerOperation: vi
      .fn<ApiClient['getActiveOptimizerOperation']>()
      .mockResolvedValueOnce({ starts_available: true, operation: active })
      .mockImplementation(activeLookup),
    getOptimizerOperation,
    cancelOptimizerOperation,
  });
  await store.observeOptimizer();
  expect(store.optimizerOperation).toBe(active);
  expect(store.canStopTrackingOptimizer).toBe(false);
  expect(globalThis.localStorage.getItem(remembered)).toBe('missing-id');
  await store.cancelOptimizer();
  expect(cancelOptimizerOperation).toHaveBeenCalledExactlyOnceWith(active.operation_id);
  await store.observeOptimizer();
  expect(getOptimizerOperation.mock.calls).toEqual([['missing-id'], ['missing-id']]);
  expect(store.canStopTrackingOptimizer).toBe(true);
});

it('forgets an unknown operation when Activity is explicitly reset', async () => {
  const ack = Promise.withResolvers<Awaited<ReturnType<ApiClient['createRun']>>>();
  const getOptimizerOperation = vi
    .fn<ApiClient['getOptimizerOperation']>()
    .mockRejectedValue(new ApiError('optimizer_operation_not_found', 'Not found', {}, null, 404));
  const overrides = {
    createRun: () => ack.promise,
    getActiveOptimizerOperation: activeLookup,
    getOptimizerOperation,
    deleteActivity: () => Promise.resolve(),
  };
  const { store } = workspace(overrides);
  const resetStart = expect(store.runOptimizer()).rejects.toMatchObject({
    code: 'optimizer_history_reset',
  });
  await store.observeOptimizer();
  expect(store.optimizerOperationTracked).toBe(true);
  await store.deleteActivity();
  await resetStart;
  expect(store.actionState.runOptimizer.pending).toBe(false);
  expect(store.actionState.runOptimizer.error).toBeNull();
  await workspace(overrides).store.observeOptimizer();
  expect(getOptimizerOperation).toHaveBeenCalledOnce();
});

it('observes a malformed acceptance in the same tab without a false failure', async () => {
  const run = optimizerRun('recovered');
  const createRun = vi
    .fn<ApiClient['createRun']>()
    .mockRejectedValue(new ApiError('invalid_json', 'Truncated acceptance', {}, null, 202));
  const { store } = workspace({
    createRun,
    getActiveOptimizerOperation: activeLookup,
    getOptimizerOperation: (id) => Promise.resolve(operation(id, 'completed', run)),
    getRecommendations: () => Promise.resolve(run),
  });
  await expect(store.runOptimizer()).rejects.toMatchObject({ code: 'invalid_json' });
  expect(store.optimizerOperationPending).toBe(true);
  expect(store.actionState.runOptimizer.error).toBeNull();
  await store.observeOptimizer();
  expect(store.currentRun).toBe(run);
  expect(store.optimizerOperationNotice).toBeNull();
  expect(createRun).toHaveBeenCalledOnce();
});

it.each(['observeOptimizer', 'cancelOptimizer'] as const)(
  '%s can retire a terminal request even while the original acknowledgement is unresolved',
  async (recover) => {
    const ack = Promise.withResolvers<Awaited<ReturnType<ApiClient['createRun']>>>();
    const missing = new ApiError('optimizer_operation_not_found', 'Not found', {}, null, 404);
    const createRun = vi.fn<ApiClient['createRun']>().mockReturnValue(ack.promise);
    const confirmed = optimizerRun('confirmed-before-ack');
    const getOptimizerOperation = vi
      .fn<ApiClient['getOptimizerOperation']>()
      .mockRejectedValueOnce(missing)
      .mockImplementation((id) => Promise.resolve(operation(id, 'completed', confirmed)));
    const cancelOptimizerOperation = vi.fn((id: string) =>
      Promise.resolve(operation(id, 'cancelled')),
    );
    const { store } = workspace({
      createRun,
      getActiveOptimizerOperation: activeLookup,
      getOptimizerOperation,
      cancelOptimizerOperation,
      getRecommendations: () => Promise.resolve(confirmed),
    });
    const starting = store.runOptimizer();
    const id = createRun.mock.calls[0]![0].request_id;
    await store.observeOptimizer();
    expect(store.optimizerOperationPending).toBe(false);
    expect(store.optimizerOperationTracked).toBe(true);

    await store[recover]();
    await expect(starting).resolves.toMatchObject({ operation_id: id });
    expect(store.actionState.runOptimizer.pending).toBe(false);
    expect(store.optimizerControlsAvailable).toBe(true);
    expect(store.optimizerOperation?.status).toBe(
      recover === 'observeOptimizer' ? 'completed' : 'cancelled',
    );

    ack.reject(new ApiError('network_error', 'Late failure'));
    await Promise.resolve();
    expect(store.actionState.runOptimizer.error).toBeNull();
    expect(store.optimizerOperationNotice).toBeNull();
    expect(createRun).toHaveBeenCalledOnce();
  },
);

it('shows the confirmed selection when an Activity reopen fails during recalculation', async () => {
  const run = optimizerRun('run-1');
  const updated = { ...run, basket_revision: 2 };
  const initial = optimizerClient(run);
  const selection = Promise.withResolvers<OptimizerOperationResponse>();
  let selectionId: string | undefined;
  const { store } = workspace({
    ...initial,
    recalculateSelection: (_, input) => {
      selectionId = input.request_id;
      return Promise.resolve(operation(selectionId, 'active', undefined, 'selection'));
    },
    getOptimizerOperation: (id) =>
      id === selectionId ? selection.promise : initial.getOptimizerOperation!(id),
    getRecommendations: (id, revision) => {
      if (id === 'saved') return Promise.reject(new Error('Read failed'));
      return Promise.resolve(revision === 2 ? updated : run);
    },
  });
  await confirmFresh(store);
  await store.recalculateSelection({ selected_group_ids: [] });
  await expect(store.openSavedRun('saved')).rejects.toThrow('Read failed');
  selection.resolve(operation(selectionId!, 'completed', updated, 'selection'));
  await store.observeOptimizer();
  expect(store.currentRun).toBe(updated);
  expect(store.currentRunView).toBe('current');
});

it('does not replace an explicitly opened Activity basket on discovery of an older completion', async () => {
  const saved = optimizerRun('saved');
  const old = optimizerRun('old');
  globalThis.localStorage.setItem('portfolio-optimizer-operation-id', 'remembered');
  const getRecommendations = vi.fn<ApiClient['getRecommendations']>().mockResolvedValue(saved);
  const { store } = workspace({
    getRecommendations,
    getActiveOptimizerOperation: activeLookup,
    getOptimizerOperation: (id) => Promise.resolve(operation(id, 'completed', old)),
  });
  await store.openSavedRun(saved.run_id);
  await store.observeOptimizer();
  expect(store.currentRun).toBe(saved);
  expect(store.currentRunView).toBe('saved');
  expect(getRecommendations).toHaveBeenCalledExactlyOnceWith(saved.run_id);
});

it('keeps a delayed completed basket read-only after exposure is republished', async () => {
  const submitted = optimizerRun('delayed');
  const reading = Promise.withResolvers<void>();
  const result = Promise.withResolvers<OptimizerRecommendationsResponse>();
  const { store } = workspace({
    ...optimizerClient(submitted),
    getRecommendations: () => {
      reading.resolve();
      return result.promise;
    },
    refreshExposureCache: () => Promise.resolve([]),
  });
  await store.runOptimizer();
  const recovery = store.observeOptimizer();
  await reading.promise;
  await store.refreshExposureCache();
  result.resolve(submitted);
  await recovery;
  expect(store.currentRun).toBe(submitted);
  expect(store.currentRunView).toBe('stale');
});

it('keeps policy initialization available when wash-sale data fails', async () => {
  const failure = new ApiError(
    'wash_sales_unavailable',
    'Wash-sale data unavailable',
    {},
    'fixture',
    503,
  );
  const { store } = workspace({
    getHealth: () => Promise.resolve(health),
    getPortfolio: () => Promise.resolve(portfolio),
    getPolicy: () => Promise.resolve({ policy: defaults, defaults, policyToken: 'policy-1' }),
    getWashSales: vi.fn<ApiClient['getWashSales']>().mockRejectedValue(failure),
  });

  await store.ensureInitialWorkspace();
  await expect(store.loadWashSales()).rejects.toBe(failure);

  expect(store.policy?.policy).toEqual(defaults);
  expect(store.resourceFreshness.policy.status).toBe('fresh');
  expect(store.resourceFreshness.washSales.status).toBe('error');
});

const activityPage: ActivityPageResponse = {
  items: [
    {
      id: 'event-1',
      created_at: '2026-01-01T00:00:00Z',
      event_type: 'sync',
      status: 'complete',
      correlation_id: 'correlation-1',
      details: {},
    },
  ],
  total: 1,
  offset: 0,
  limit: 1,
};
const savedWashSales: WashSalesResponse = {
  source: 'fake',
  history: [],
  acquisitions: [],
  current_restrictions: [],
  proposed_restrictions: [
    {
      run_id: 'run-1',
      ticker: 'TEST',
      trigger: 'wash_sale',
      loss_sale_date: '2025-12-15',
      source: 'optimizer_run',
      next_eligible_purchase_date: '2026-01-15',
      validation: 'current',
    },
  ],
  warnings: [],
};

it('clears saved activity and optimizer state only after deletion succeeds', async () => {
  const deletion = Promise.withResolvers<void>();
  const getWashSales = vi
    .fn<ApiClient['getWashSales']>()
    .mockResolvedValueOnce(savedWashSales)
    .mockResolvedValueOnce({ ...savedWashSales, proposed_restrictions: [] });
  const deleteActivity = vi.fn<ApiClient['deleteActivity']>().mockReturnValue(deletion.promise);
  const run = optimizerRun('run-1');
  const { store } = workspace({
    getActivity: vi.fn<ApiClient['getActivity']>().mockResolvedValue(activityPage),
    getWashSales,
    deleteActivity,
    ...optimizerClient(run),
  });

  await store.loadActivity({ offset: 0, limit: 1 });
  await store.loadWashSales();
  await confirmFresh(store);
  const pending = store.deleteActivity();

  expect(store.actionState.deleteActivity.pending).toBe(true);
  expect(store.activity).toBe(activityPage);
  expect(store.currentRun).toBe(run);
  deletion.resolve();
  await pending;

  expect(store.actionState.deleteActivity.pending).toBe(false);
  expect(store.activity).toBeNull();
  expect(store.activityFilters).toEqual({});
  expect(store.currentRun).toBeNull();
  await vi.waitFor(() => {
    expect(getWashSales).toHaveBeenCalledTimes(2);
    expect(store.resourceFreshness.washSales.status).toBe('fresh');
  });
  expect(store.washSales?.proposed_restrictions).toEqual([]);
});

it('does not revive a saved run whose read finishes after activity deletion', async () => {
  const opening = Promise.withResolvers<OptimizerRecommendationsResponse>();
  const deletion = Promise.withResolvers<void>();
  const { store } = workspace({
    getRecommendations: vi.fn<ApiClient['getRecommendations']>().mockReturnValue(opening.promise),
    getWashSales: vi.fn<ApiClient['getWashSales']>().mockResolvedValue(savedWashSales),
    deleteActivity: vi.fn<ApiClient['deleteActivity']>().mockReturnValue(deletion.promise),
  });

  const reopening = store.openSavedRun('run-1');
  const deleting = store.deleteActivity();
  deletion.resolve();
  await deleting;
  opening.resolve(optimizerRun('run-1'));
  await reopening;

  expect(store.currentRun).toBeNull();
  expect(store.currentRunView).toBeNull();
});

it('preserves client state and reports the API error when activity deletion fails', async () => {
  const failure = new ApiError(
    'delete_failed',
    'Activity could not be deleted',
    {},
    'fixture',
    503,
  );
  const getWashSales = vi.fn<ApiClient['getWashSales']>().mockResolvedValue(savedWashSales);
  const { store } = workspace({
    getActivity: vi.fn<ApiClient['getActivity']>().mockResolvedValue(activityPage),
    getWashSales,
    deleteActivity: vi.fn<ApiClient['deleteActivity']>().mockRejectedValue(failure),
    ...optimizerClient(optimizerRun('run-1')),
  });

  await store.loadActivity({ offset: 0, limit: 1 });
  await store.loadWashSales();
  await confirmFresh(store);
  await expect(store.deleteActivity()).rejects.toBe(failure);

  expect(store.actionState.deleteActivity.error).toBe(failure);
  expect(store.activity).toBe(activityPage);
  expect(store.activityFilters).toEqual({ offset: 0, limit: 1 });
  expect(store.currentRun?.run_id).toBe('run-1');
  expect(store.washSales?.proposed_restrictions).toEqual(savedWashSales.proposed_restrictions);
  expect(getWashSales).toHaveBeenCalledOnce();
});
