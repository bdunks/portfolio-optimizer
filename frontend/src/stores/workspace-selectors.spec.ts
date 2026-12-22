import { describe, expect, it } from 'vitest';
import type {
  FrozenRunDisplayContextResponse,
  HealthResponse,
  OptimizerRecommendationsResponse,
  PolicyDocument,
} from '../types/api';
import type { PortfolioReadyResponse } from '../types/api';
import type { WorkspaceResourceFreshness } from '../types/workspace-resources';
import {
  selectPortfolioStructureSummary,
  selectResourceFreshnessNotices,
  selectRequiredPortfolioCoverage,
  selectRunPresentation,
  selectWorkspaceReadiness,
  selectWorkspaceRunPresentation,
} from './workspace-selectors';

const health = {
  status: 'ok',
  schema_ready: true,
  broker_mode: 'unavailable',
  live_broker_enabled: false,
  order_submission_enabled: false,
} satisfies HealthResponse;
const portfolio = {
  status: 'ready',

  sync: { generation: 3, complete: true },
} as unknown as PortfolioReadyResponse;
const activePolicy = {
  id: 'policy-1',
} as unknown as PolicyDocument & { id: string };
const currentRun = {
  run_id: 'run-1',
  source_generation: 3,
  policy_revision_id: 'policy-1',
  portfolio_effects: null,
} as unknown as OptimizerRecommendationsResponse;
const freshResources = {
  health: { status: 'fresh', confirmedAt: '2026-01-01T00:00:00Z' },
  portfolio: { status: 'fresh', confirmedAt: '2026-01-01T00:00:00Z' },
  policy: { status: 'fresh', confirmedAt: '2026-01-01T00:00:00Z' },
  lots: { status: 'not-loaded', confirmedAt: null },
  washSales: { status: 'not-loaded', confirmedAt: null },
  activity: { status: 'not-loaded', confirmedAt: null },
} satisfies WorkspaceResourceFreshness;

function presentation(overrides: Partial<Parameters<typeof selectRunPresentation>[0]> = {}) {
  return selectRunPresentation({
    run: currentRun,

    view: 'current',
    proposedRunIsStale: false,
    health,
    portfolio,
    activePolicy,
    resourceFreshness: freshResources,
    ...overrides,
  });
}

describe('shared workspace lifecycle selectors', () => {
  it('requires confirmed portfolio and active policy metadata for readiness', () => {
    expect(
      selectWorkspaceReadiness({
        health,
        portfolio,
        activePolicy,
        resourceFreshness: freshResources,
      }).canRunOptimizer,
    ).toBe(true);
    const unclassifiedPortfolio = {
      ...portfolio,
      positions: [{ ticker: 'SYNTHETIC', asset_type: 'UNCLASSIFIED' }],
    } as unknown as typeof portfolio;
    expect(
      selectWorkspaceReadiness({
        health,
        portfolio: unclassifiedPortfolio,
        activePolicy,
        resourceFreshness: freshResources,
      }),
    ).toMatchObject({ dataReady: true, unclassifiedHoldings: true, canRunOptimizer: false });
    expect(
      selectWorkspaceReadiness({
        health,
        portfolio,
        activePolicy,
        resourceFreshness: {
          ...freshResources,
          policy: { status: 'not-loaded', confirmedAt: null },
        },
      }).canRunOptimizer,
    ).toBe(false);
    expect(
      selectWorkspaceReadiness({
        health,
        portfolio,
        activePolicy,
        resourceFreshness: { ...freshResources, policy: { status: 'stale', confirmedAt: null } },
      }).canRunOptimizer,
    ).toBe(false);
    expect(
      selectWorkspaceReadiness({
        health,
        portfolio,
        activePolicy,
        resourceFreshness: freshResources,
        syncPending: true,

        resourceReadsPending: true,
      }),
    ).toMatchObject({ dataReady: true, pending: true, canRunOptimizer: false });
  });

  it('uses the explicitly presented run, including its frozen context or explicit absence', () => {
    const frozenContext = {
      available: true,
      source: 'frozen_input_bundle',
      policy_revision_id: activePolicy.id,
      revision_number: 1,
      created_at: null,
      activated_at: null,
      sleeves: [],
      settings: {},
      allowed_securities: [],
      unavailable_reason: null,
    } satisfies FrozenRunDisplayContextResponse;
    const explicitRun = { ...currentRun, frozen_display_context: frozenContext };
    const workspace = {
      currentRun: {
        ...currentRun,
        run_id: 'different-store-run',
        source_generation: 1,
        frozen_display_context: { ...frozenContext, revision_number: 2 },
      },
      currentRunView: 'current' as const,
      proposedRunIsStale: false,
      health,
      portfolio,
      activePolicy,
      resourceFreshness: freshResources,
      workspaceResourceLoadPending: false,
      reviewMutationPending: false,
    };

    expect(selectWorkspaceRunPresentation(workspace, explicitRun)).toMatchObject({
      state: 'current',
      displayContext: frozenContext,
    });
    expect(selectWorkspaceRunPresentation(workspace, null)).toMatchObject({
      state: 'none',
      displayContext: null,
    });
    const otherGeneration = { ...portfolio, sync: { ...portfolio.sync, generation: 4 } };
    for (const overrides of [
      { portfolio: otherGeneration },
      { activePolicy: { ...activePolicy, id: 'different-policy' } },
    ]) {
      expect(
        selectWorkspaceRunPresentation({ ...workspace, ...overrides }, explicitRun),
      ).toMatchObject({
        state: 'stale',
        displayContext: frozenContext,
      });
    }
    expect(
      selectWorkspaceRunPresentation(
        {
          ...workspace,
          resourceFreshness: { ...freshResources, policy: { status: 'stale', confirmedAt: null } },
        },
        explicitRun,
      ).state,
    ).toBe('unverified');
    expect(
      selectWorkspaceRunPresentation(
        { ...workspace, workspaceResourceLoadPending: true },
        explicitRun,
      ).state,
    ).toBe('unverified');
    expect(
      selectWorkspaceRunPresentation({ ...workspace, reviewMutationPending: true }, explicitRun)
        .state,
    ).toBe('pending');
  });

  it('centralizes current, saved, stale and unverified run provenance/effects gates', () => {
    expect(presentation()).toMatchObject({
      state: 'current',
      currentRunMatches: true,
      effectsAvailable: true,
      provenanceLabel: 'Current run · API context',
    });
    expect(
      presentation({ portfolio: { ...portfolio, sync: { ...portfolio.sync, generation: 4 } } }),
    ).toMatchObject({ state: 'stale', currentRunMatches: false, effectsAvailable: false });

    expect(presentation({ run: { ...currentRun, policy_revision_id: 'policy-2' } })).toMatchObject({
      state: 'stale',
      currentRunMatches: false,
      effectsAvailable: false,
    });
    expect(
      presentation({
        resourceFreshness: { ...freshResources, policy: { status: 'stale', confirmedAt: null } },
      }),
    ).toMatchObject({ state: 'unverified', effectsAvailable: false });
    expect(presentation({ resourceReadsPending: true })).toMatchObject({
      state: 'unverified',
      currentRunMatches: false,
      effectsAvailable: false,
    });
    expect(
      presentation({
        resourceFreshness: {
          ...freshResources,
          policy: { status: 'not-loaded', confirmedAt: null },
        },
      }),
    ).toMatchObject({ state: 'unverified', effectsAvailable: false });
    expect(presentation({ reviewMutationPending: true })).toMatchObject({
      state: 'pending',
      currentRunMatches: false,
      effectsAvailable: false,
      reviewMutationPending: true,
      provenanceLabel: 'Review update pending · prior run withheld',
    });
    expect(
      presentation({
        view: 'saved',
        portfolio: null,
        activePolicy: null,
        resourceFreshness: { ...freshResources, portfolio: { status: 'error', confirmedAt: null } },
      }),
    ).toMatchObject({ state: 'saved', effectsAvailable: true, currentRunMatches: false });
    expect(presentation({ view: 'stale' })).toMatchObject({
      state: 'stale',
      effectsAvailable: false,
    });
  });

  it('labels cached and unavailable data honestly after failed resource reads', () => {
    expect(
      selectResourceFreshnessNotices({
        ...freshResources,
        portfolio: { status: 'stale', confirmedAt: '2026-01-01T00:00:00Z' },
        policy: { status: 'error', confirmedAt: null },
      }),
    ).toEqual([
      'The latest portfolio request failed; cached data is being shown. Last confirmed Dec 31, 2025, 7:00 PM ET.',
      'active policy data is unavailable because the latest request failed.',
    ]);
  });
  it('reports configured sleeves separately and withholds unavailable or stale counts', () => {
    const summary = selectPortfolioStructureSummary({
      health: null,
      portfolio: null,
      activePolicy: null,
      lots: null,
      lotFilters: {},
      freshness: {},
      pending: false,
      lotsPending: false,
    });
    expect(summary).toMatchObject({
      configurationAvailable: false,
      countsCurrent: false,
      positionCount: null,
      directStockPositionCount: null,
      allocationWeights: null,
      lotsCurrent: false,
      lotCount: null,
    });

    const configured = {
      ...activePolicy,
      sleeves: [
        { sleeve_key: 'custom', display_name: 'Custom sleeve', sort_order: 2 },
        { sleeve_key: 'closed', display_name: 'Closed sleeve', sort_order: 1 },
      ],
    } as unknown as PolicyDocument & { id: string };
    const staleSummary = selectPortfolioStructureSummary({
      health,
      portfolio,
      activePolicy: configured,
      lots: null,
      lotFilters: {},
      freshness: { ...freshResources, portfolio: { status: 'stale', confirmedAt: null } },
      pending: false,
      lotsPending: false,
    });
    expect(staleSummary.sleeves).toEqual([
      { key: 'closed', name: 'Closed sleeve' },
      { key: 'custom', name: 'Custom sleeve' },
    ]);
    expect(staleSummary.configurationAvailable).toBe(true);

    expect(
      selectPortfolioStructureSummary({
        health,
        portfolio,
        activePolicy: null,
        lots: null,
        lotFilters: {},
        freshness: freshResources,
        pending: false,
        lotsPending: false,
      }).configurationFresh,
    ).toBe(false);
    expect(staleSummary.configurationFresh).toBe(true);
    expect(staleSummary.positionCount).toBeNull();
  });

  it('distinguishes account positions, equity positions, reported allocation and valid unfiltered lot totals', () => {
    const currentPortfolio = {
      ...portfolio,
      positions: [
        { ticker: 'ONE', asset_type: 'EQUITY' },
        { ticker: 'TWO', asset_type: 'ETF' },
        { ticker: 'THREE', asset_type: 'EQUITY' },
      ],
      position_count: 3,
      allocation: { current: { sleeve_weights_pct: { custom: '64.5', cash: '35.5' } } },
    } as unknown as typeof portfolio;
    const lots = { items: [], total: 12, offset: 0, limit: 100, source_generation: 3 };
    const input = {
      health,
      portfolio: currentPortfolio,
      activePolicy,
      lots,
      lotFilters: {},
      freshness: {
        ...freshResources,
        lots: { status: 'fresh', confirmedAt: 'now' },
      } satisfies WorkspaceResourceFreshness,
      pending: false,
      lotsPending: false,
    };
    expect(selectPortfolioStructureSummary(input)).toMatchObject({
      countsCurrent: true,
      positionCount: 3,
      directStockPositionCount: 2,
      allocationWeights: [
        ['custom', '64.5'],
        ['cash', '35.5'],
      ],
      lotsCurrent: true,
      lotCount: 12,
    });
    expect(
      selectPortfolioStructureSummary({ ...input, lotFilters: { ticker: 'ONE' } }),
    ).toMatchObject({
      lotsCurrent: false,
      lotCount: null,
    });
    expect(
      selectPortfolioStructureSummary({ ...input, lots: { ...lots, source_generation: 2 } }),
    ).toMatchObject({
      lotsCurrent: false,
      lotCount: null,
    });
    expect(selectPortfolioStructureSummary({ ...input, lotsPending: true })).toMatchObject({
      lotsCurrent: false,
      lotCount: null,
    });
    expect(selectPortfolioStructureSummary({ ...input, pending: true })).toMatchObject({
      countsCurrent: false,
      positionCount: null,
      allocationWeights: null,
      lotsCurrent: false,
    });
  });
  it('does not require quote coverage for E*TRADE portfolios', () => {
    expect(selectRequiredPortfolioCoverage('ETRADE')).toEqual([
      'positions',
      'lots',
      'transactions',
      'balances',
    ]);
    expect(selectRequiredPortfolioCoverage('synthetic')).toEqual([
      'positions',
      'lots',
      'transactions',
      'balances',
      'quotes',
    ]);
  });
});
