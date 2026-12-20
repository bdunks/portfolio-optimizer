import type {
  OptimizerRecommendationsResponse,
  OptimizerSelectionInput,
  RecommendationGroupResponse,
  RecommendationLegResponse,
  JSONValue,
} from '@/types/api';
import { isNegativeExactUsd, isZeroExactUsd, sumExactUsd } from '@/utils/exact-usd';

/** Return meaningful API-provided copy without changing its whitespace. */
export function extractNoTradeReason(
  reason: OptimizerRecommendationsResponse['no_trade_reason'] | undefined,
): string | null {
  const message =
    reason && typeof reason === 'object' && !Array.isArray(reason) ? reason.message : reason;
  return typeof message === 'string' && message.trim() ? message : null;
}

/** Report search checks and counts without exposing rejected-candidate details. */
export function optimizerComparisonSummary(
  value: JSONValue | undefined,
  selection: boolean,
): string | null {
  if (!value || typeof value !== 'object' || Array.isArray(value)) return null;
  const choices = {
    no_trade: 'No trade',
    cash_only: selection ? 'Cash-only check' : 'Cash only',
    loss_first: selection ? 'Loss-first check' : 'Loss-first search',
    screening: 'Eligibility screening',
    sale_search: 'Sale search',
    funded_no_gain: 'Funded no-gain',
    additional_harvest_variants: 'Additional harvest choices',
    tax_region_work: 'Tax comparisons',
  };
  const statuses: Record<string, string> = {
    validated: 'validated',
    omitted: 'skipped or incomplete',
    rejected: 'not eligible',
  };
  const descriptions = Object.entries(choices).flatMap(([key, label]) => {
    const status = value[key];
    const description = typeof status === 'string' ? statuses[status] : undefined;
    return description ? [`${label}: ${description}`] : [];
  });
  const variants = Object.entries(value)
    .filter(([key]) => key.startsWith('variant:'))
    .map(([, status]) => status);
  const skipped = variants.filter((status) => status === 'omitted').length;
  const ineligible = variants.filter((status) => status === 'rejected').length;
  if (skipped) descriptions.push(`Basket choices skipped or incomplete: ${skipped}`);
  if (ineligible) descriptions.push(`Basket choices not eligible: ${ineligible}`);
  if (!descriptions.length) return null;
  return (selection ? 'Selected-intent checks — ' : '') + descriptions.join(' · ');
}

/** Explain optimizer terminal outcomes using its detailed metric code when available. */
export function optimizerOutcomeMessage(
  run: Pick<OptimizerRecommendationsResponse, 'status' | 'optimizer_metrics' | 'no_trade_reason'>,
): string | null {
  const metricCode = run.optimizer_metrics?.optimizer_status;
  const code = typeof metricCode === 'string' ? metricCode.toLowerCase() : run.status.toLowerCase();
  const reason = extractNoTradeReason(run.no_trade_reason)?.trim();
  switch (code) {
    case 'no_trade':
      return `No trade was recommended.${reason ? ` ${reason}` : ''}`;
    case 'infeasible':
      return 'The confirmed optimizer run is infeasible.';
    case 'search_incomplete': {
      const evidence = run.optimizer_metrics?.search_evidence;
      if (
        run.status === 'complete' &&
        evidence &&
        typeof evidence === 'object' &&
        'feasibility_proven' in evidence &&
        evidence.feasibility_proven === true
      ) {
        return 'The optimizer search was incomplete. The best validated basket found is shown below.';
      }
      return 'The optimizer search was incomplete; feasibility is not established.';
    }
    case 'failed':
    case 'error':
      return `The confirmed optimizer run failed (${code}).`;
    case 'configuration_required':
      return 'Optimizer configuration is required before recommendations can be generated.';
    default:
      return null;
  }
}

export function dependencySummary(
  leg: RecommendationLegResponse,
  legs: readonly RecommendationLegResponse[],
): string {
  const ids = Array.isArray(leg.dependencies) ? leg.dependencies : [''];
  if (!ids.length) return 'No dependency IDs returned';
  return ids
    .map((id) => {
      const dependency = legs.find((row) => row.leg_id === id);
      return dependency
        ? `#${dependency.sequence} · ${dependency.side} ${dependency.ticker ?? 'Ticker unavailable'}`
        : `Unresolved dependency ID: ${id || 'unavailable ID'}`;
    })
    .join(', ');
}

/** Return each canonical API leg once, ordered by the API execution sequence. */
export function canonicalLegs(run: OptimizerRecommendationsResponse): RecommendationLegResponse[] {
  const unique = new Map<string, RecommendationLegResponse>();
  for (const leg of run.consolidated_legs) {
    if (!unique.has(leg.leg_id)) unique.set(leg.leg_id, leg);
  }
  return [...unique.values()].sort((left, right) => left.sequence - right.sequence);
}

/** Sum only negative realized P/L from API-selected lots on selected canonical SELL legs. */
export function selectedSellGrossLossUsd(
  legs: readonly RecommendationLegResponse[],
): string | null {
  const selectedSellLegs = legs.filter((leg) => leg.side === 'SELL' && leg.selected);
  if (selectedSellLegs.length === 0) return '0.00';

  const negativeLotValues: string[] = [];
  for (const leg of selectedSellLegs) {
    if (!Array.isArray(leg.selected_lots)) return null;
    const selectedLots = leg.selected_lots.filter((lot) => lot.selected);
    if (selectedLots.length === 0) return null;
    for (const lot of selectedLots) {
      const isNegative = isNegativeExactUsd(lot.realized_pl_usd);
      if (isNegative === null) return null;
      if (isNegative) negativeLotValues.push(lot.realized_pl_usd);
    }
  }

  if (negativeLotValues.length === 0) return '0.00';
  const negativeTotal = sumExactUsd(negativeLotValues);
  return negativeTotal?.startsWith('-') ? negativeTotal.slice(1) : negativeTotal;
}

/** Sum only positive realized P/L from selected lots on selected canonical SELL legs. */
export function selectedSellGainUsd(legs: readonly RecommendationLegResponse[]): string | null {
  const selectedSellLegs = legs.filter((leg) => leg.side === 'SELL' && leg.selected);
  if (selectedSellLegs.length === 0) return '0.00';

  const positiveLotValues: string[] = [];
  for (const leg of selectedSellLegs) {
    if (!Array.isArray(leg.selected_lots)) return null;
    const selectedLots = leg.selected_lots.filter((lot) => lot.selected);
    if (selectedLots.length === 0) return null;
    for (const lot of selectedLots) {
      const isNegative = isNegativeExactUsd(lot.realized_pl_usd);
      if (isNegative === null) return null;
      if (!isNegative && !isZeroExactUsd(lot.realized_pl_usd))
        positiveLotValues.push(lot.realized_pl_usd);
    }
  }

  return positiveLotValues.length ? sumExactUsd(positiveLotValues) : '0.00';
}

/** Exact post-trade net capital loss in optimizer tax assessment, or unavailable. */
export function postTradeNetLossUsd(optimizerMetrics: unknown): string | null {
  if (
    typeof optimizerMetrics !== 'object' ||
    optimizerMetrics === null ||
    Array.isArray(optimizerMetrics)
  ) {
    return null;
  }
  const assessment = (optimizerMetrics as Record<string, unknown>).tax_assessment;
  if (typeof assessment !== 'object' || assessment === null || Array.isArray(assessment))
    return null;
  const values = assessment as Record<string, unknown>;
  const shortTerm = values.post_trade_st_net_usd;
  const longTerm = values.post_trade_lt_net_usd;
  if (typeof shortTerm !== 'string' || typeof longTerm !== 'string') return null;
  if (isNegativeExactUsd(shortTerm) === null || isNegativeExactUsd(longTerm) === null) return null;
  const total = sumExactUsd([shortTerm, longTerm]);
  if (total === null) return null;
  const isNegative = isNegativeExactUsd(total);
  if (isNegative === null || !isNegative) return '0.00';
  return total.slice(1);
}
export function groupLegs(
  run: OptimizerRecommendationsResponse,
  group: RecommendationGroupResponse,
): RecommendationLegResponse[] {
  const legsById = new Map(canonicalLegs(run).map((leg) => [leg.leg_id, leg]));
  const seen = new Set<string>();
  return group.leg_ids.flatMap((legId) => {
    if (seen.has(legId)) return [];
    seen.add(legId);
    const leg = legsById.get(legId);
    return leg ? [leg] : [];
  });
}

export function selectionFromRun(
  run: OptimizerRecommendationsResponse,
): Pick<OptimizerSelectionInput, 'selected_group_ids'> {
  return {
    selected_group_ids: run.groups.filter((group) => group.selected).map((group) => group.group_id),
  };
}

/** A cleared SELL group is restorable; an automatic BUY is never a selection input. */
export function selectableSellGroups(
  run: OptimizerRecommendationsResponse,
): RecommendationGroupResponse[] {
  const sellIds = new Set(
    run.consolidated_legs.filter((leg) => leg.side === 'SELL').map((leg) => leg.leg_id),
  );
  return run.groups.filter(
    (group) =>
      (!group.selected && !group.leg_ids.length) || group.leg_ids.some((id) => sellIds.has(id)),
  );
}
export function requestGroupSelection(
  run: OptimizerRecommendationsResponse,
  groupId: string,
  selected: boolean,
): Pick<OptimizerSelectionInput, 'selected_group_ids'> {
  return {
    selected_group_ids: selectableSellGroups(run)
      .filter((group) => (group.group_id === groupId ? selected : group.selected))
      .map((group) => group.group_id),
  };
}

export function requestAllGroupSelection(
  run: OptimizerRecommendationsResponse,
): Pick<OptimizerSelectionInput, 'selected_group_ids'> {
  return { selected_group_ids: selectableSellGroups(run).map((group) => group.group_id) };
}

export function unlinkedLegs(run: OptimizerRecommendationsResponse): RecommendationLegResponse[] {
  const groupIds = new Set(run.groups.map((group) => group.group_id));
  return canonicalLegs(run).filter((leg) => {
    const linkedGroupIds = new Set(leg.group_ids);
    const referencingGroups = run.groups.filter((group) => group.leg_ids.includes(leg.leg_id));
    if (
      leg.group_ids.length === 0 ||
      leg.group_ids.some((id) => !groupIds.has(id)) ||
      referencingGroups.some((group) => !linkedGroupIds.has(group.group_id))
    ) {
      return true;
    }
    return leg.group_ids.some((groupId) => {
      const group = run.groups.find((item) => item.group_id === groupId);
      return !group?.leg_ids.includes(leg.leg_id);
    });
  });
}

/** Withhold runs with missing canonical references or non-bidirectional links. */
export function hasValidRunLinkage(run: OptimizerRecommendationsResponse): boolean {
  try {
    const canonicalIds = new Set(canonicalLegs(run).map((leg) => leg.leg_id));
    return (
      unlinkedLegs(run).length === 0 &&
      run.groups.every((group) => group.leg_ids.every((id) => canonicalIds.has(id)))
    );
  } catch {
    return false;
  }
}
