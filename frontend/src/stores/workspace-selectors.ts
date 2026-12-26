import type {
  HealthResponse,
  LotPageResponse,
  OptimizerRecommendationsResponse,
  PolicyDocument,
} from '../types/api';
import type { PortfolioResponse } from '../services/api';
import type {
  ResourceFreshness,
  WorkspaceResourceFreshness,
  WorkspaceResourceKey,
} from '../types/workspace-resources';
import { formatEasternInstant } from '../utils/date-display';

type RunView = 'current' | 'saved' | 'stale' | null;
type ActivePolicy = PolicyDocument & { id: string };
type ReadinessInput = {
  health: HealthResponse | null;
  portfolio: PortfolioResponse | null;
  activePolicy: ActivePolicy | null;
  resourceFreshness?: Partial<WorkspaceResourceFreshness>;
  syncPending?: boolean;
  runPending?: boolean;
  resourceReadsPending?: boolean;
  openSavedRunPending?: boolean;
};

type RunPresentationInput = {
  run: OptimizerRecommendationsResponse | null;
  view: RunView;
  proposedRunIsStale: boolean;
  health: HealthResponse | null;
  portfolio: PortfolioResponse | null;
  activePolicy: ActivePolicy | null;
  resourceFreshness?: Partial<WorkspaceResourceFreshness>;

  resourceReadsPending?: boolean;
  reviewMutationPending?: boolean;
};

type WorkspaceRunPresentationInput = {
  currentRunView: RunView;
  proposedRunIsStale: boolean;
  health: HealthResponse | null;
  portfolio: PortfolioResponse | null;
  activePolicy: ActivePolicy | null;
  resourceFreshness: Partial<WorkspaceResourceFreshness>;
  workspaceResourceLoadPending: boolean;
  reviewMutationPending: boolean;
};

export function isPortfolioInputConflict(code: string | null | undefined): boolean {
  return code === 'etrade_pricing_inputs_changed' || code === 'etrade_sync_policy_changed';
}

export function selectRequiredPortfolioCoverage(source: string | null) {
  const base = ['positions', 'lots', 'transactions', 'balances'] as const;
  return source?.toUpperCase() === 'ETRADE' ? base : ([...base, 'quotes'] as const);
}

export function selectWorkspaceRunPresentation(
  workspace: WorkspaceRunPresentationInput,
  run: OptimizerRecommendationsResponse | null,
) {
  return selectRunPresentation({
    run,
    view: workspace.currentRunView,
    proposedRunIsStale: workspace.proposedRunIsStale,
    health: workspace.health,
    portfolio: workspace.portfolio,
    activePolicy: workspace.activePolicy,
    resourceFreshness: workspace.resourceFreshness,
    resourceReadsPending: workspace.workspaceResourceLoadPending,
    reviewMutationPending: workspace.reviewMutationPending,
  });
}

function isConfirmed(
  freshness: Partial<WorkspaceResourceFreshness> | undefined,
  key: keyof WorkspaceResourceFreshness,
): boolean {
  const status = freshness?.[key]?.status;
  return status === 'fresh';
}

function allResourcesConfirmed(
  freshness: Partial<WorkspaceResourceFreshness> | undefined,
): boolean {
  return (
    isConfirmed(freshness, 'health') &&
    isConfirmed(freshness, 'portfolio') &&
    isConfirmed(freshness, 'policy')
  );
}

type PortfolioStructureInput = {
  health: HealthResponse | null;
  portfolio: PortfolioResponse | null;
  activePolicy: ActivePolicy | null;
  lots: LotPageResponse | null;
  lotFilters: Readonly<Record<string, unknown>>;
  freshness: Partial<WorkspaceResourceFreshness>;
  pending: boolean;
  lotsPending: boolean;
};

export function selectPortfolioStructureSummary(input: PortfolioStructureInput) {
  const sleeves = [...(input.activePolicy?.sleeves ?? [])]
    .sort((left, right) => left.sort_order - right.sort_order)
    .map((sleeve) => ({
      key: sleeve.sleeve_key,
      name: sleeve.display_name,
    }));
  const portfolio = input.portfolio;
  const ready =
    input.health?.status === 'ok' &&
    input.health.schema_ready &&
    portfolio?.status === 'ready' &&
    portfolio.sync.complete &&
    input.activePolicy !== null &&
    isConfirmed(input.freshness, 'health') &&
    isConfirmed(input.freshness, 'portfolio') &&
    isConfirmed(input.freshness, 'policy') &&
    !input.pending;
  const countsCurrent = ready && portfolio?.status === 'ready';
  const currentWeights = countsCurrent ? portfolio.allocation.current?.sleeve_weights_pct : null;
  const lotsCurrent =
    countsCurrent &&
    input.lots !== null &&
    isConfirmed(input.freshness, 'lots') &&
    !input.lotsPending &&
    Object.keys(input.lotFilters).length === 0 &&
    input.lots.source_generation === portfolio.sync.generation;

  return {
    sleeves,
    configurationAvailable: input.activePolicy !== null,
    configurationFresh:
      isConfirmed(input.freshness, 'policy') && !input.pending && input.activePolicy !== null,
    countsCurrent,
    positionCount: countsCurrent && portfolio?.status === 'ready' ? portfolio.position_count : null,
    directStockPositionCount:
      countsCurrent && portfolio?.status === 'ready'
        ? portfolio.positions.filter((position) => position.asset_type === 'EQUITY').length
        : null,
    allocationWeights: currentWeights ? Object.entries(currentWeights) : null,
    lotsCurrent,
    lotCount: lotsCurrent ? input.lots!.total : null,
    pending: input.pending || input.lotsPending,
  };
}

export function selectWorkspaceReadiness(input: ReadinessInput) {
  const { health, portfolio, activePolicy } = input;
  const dataReady =
    health?.status === 'ok' &&
    health.schema_ready &&
    portfolio?.status === 'ready' &&
    portfolio.sync.complete &&
    activePolicy !== null &&
    allResourcesConfirmed(input.resourceFreshness);
  const unclassifiedHoldings =
    portfolio?.status === 'ready' &&
    (portfolio.positions ?? []).some((position) => position.asset_type === 'UNCLASSIFIED');
  const unrefreshedTickers =
    portfolio?.status === 'ready' ? (portfolio.unrefreshed_tickers ?? []) : [];
  const unpricedTickers = portfolio?.status === 'ready' ? (portfolio.unpriced_tickers ?? []) : [];
  const pending = Boolean(
    input.syncPending ||
    input.runPending ||
    input.openSavedRunPending ||
    input.resourceReadsPending,
  );
  return {
    dataReady,
    pending,
    unclassifiedHoldings,
    unrefreshedTickers,
    unpricedTickers,
    canRunOptimizer: dataReady && !pending && !unclassifiedHoldings,
    activePolicyRevisionId: activePolicy?.id ?? null,
    sourceGeneration: portfolio?.status === 'ready' ? portfolio.sync.generation : null,
  };
}

export function selectRunPresentation(input: RunPresentationInput) {
  const { run, view } = input;
  const displayContext = run?.frozen_display_context ?? null;
  let state: 'none' | 'current' | 'saved' | 'stale' | 'unverified' | 'pending' = 'none';

  if (run && input.reviewMutationPending) {
    state = 'pending';
  } else if (run && view === 'saved') {
    state = 'saved';
  } else if (run && (view === 'stale' || input.proposedRunIsStale)) {
    state = 'stale';
  } else if (run && view === 'current') {
    const portfolio = input.portfolio;
    const activePolicy = input.activePolicy;
    const resourcesConfirmed =
      isConfirmed(input.resourceFreshness, 'health') &&
      isConfirmed(input.resourceFreshness, 'portfolio') &&
      isConfirmed(input.resourceFreshness, 'policy');
    if (
      !resourcesConfirmed ||
      input.resourceReadsPending ||
      input.health?.status !== 'ok' ||
      !input.health.schema_ready ||
      portfolio?.status !== 'ready' ||
      !portfolio.sync.complete ||
      !activePolicy
    ) {
      state = 'unverified';
    } else if (
      run.source_generation !== portfolio.sync.generation ||
      (run.prices_updated_at ?? null) !== (portfolio.prices_updated_at ?? null) ||
      run.policy_revision_id !== activePolicy.id
    ) {
      state = 'stale';
    } else {
      state = 'current';
    }
  }

  const currentRunMatches = state === 'current';
  const effectsAvailable = state === 'current' || state === 'saved';
  const provenanceLabel =
    state === 'pending'
      ? 'Review update pending · prior run withheld'
      : state === 'saved'
        ? 'Saved run · frozen API context · read-only'
        : state === 'stale' || state === 'unverified'
          ? 'Stale/unverified run · read-only'
          : state === 'current'
            ? 'Current run · API context'
            : '';
  const effectsDescription =
    state === 'pending'
      ? 'A review update is awaiting API confirmation; prior run metrics and basket effects are withheld.'
      : state === 'saved'
        ? 'Frozen run effects and labels from this saved run; no current portfolio values or active-policy labels are overlaid.'
        : state === 'current'
          ? 'Effects and frozen labels returned by the current selected-basket API response. Missing values remain unavailable.'
          : 'Current portfolio API values with active-policy labels are shown. Stale or unverified run effects are not overlaid.';

  return {
    state,
    currentRunMatches,
    effectsAvailable,
    provenanceLabel,
    reviewMutationPending: Boolean(input.reviewMutationPending),
    effectsDescription,
    displayContext,
  };
}

export function selectResourceFreshnessNotices(
  freshness: Partial<WorkspaceResourceFreshness>,
  resources?: readonly WorkspaceResourceKey[],
): string[] {
  const labels: Array<[WorkspaceResourceKey, string]> = [
    ['health', 'API health'],
    ['portfolio', 'portfolio'],
    ['policy', 'active policy'],
    ['lots', 'tax lots'],
    ['washSales', 'wash-sale data'],
    ['activity', 'activity'],
  ];
  return labels.flatMap(([key, label]) => {
    if (resources && !resources.includes(key)) return [];
    const state: ResourceFreshness | undefined = freshness[key];
    if (!state || (state.status !== 'stale' && state.status !== 'error')) return [];
    if (state.status === 'stale') {
      const confirmed = state.confirmedAt
        ? ` Last confirmed ${formatEasternInstant(state.confirmedAt)}.`
        : '';
      return [`The latest ${label} request failed; cached data is being shown.${confirmed}`];
    }
    return [`${label} data is unavailable because the latest request failed.`];
  });
}
