import type {
  OptimizerRecommendationsResponse,
  OptimizerSelectionInput,
  RecommendationGroupResponse,
  RecommendationLegResponse,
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
    case 'search_incomplete':
      return 'The optimizer search was incomplete; feasibility is not established.';
    case 'deadline_exceeded':
    case 'timeout':
      return 'The optimizer exceeded its time limit.';
    case 'failed':
    case 'error':
      return `The confirmed optimizer run failed (${code}).`;
    case 'configuration_required':
      return 'Optimizer configuration is required before recommendations can be generated.';
    default:
      return null;
  }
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

export function groupSellLotIds(
  run: OptimizerRecommendationsResponse,
  group: RecommendationGroupResponse,
): string[] {
  return [
    ...new Set(
      groupLegs(run, group)
        .filter((leg) => leg.side === 'SELL')
        .flatMap((leg) => leg.selected_lots.map((lot) => lot.broker_lot_id)),
    ),
  ];
}

export function selectedSellLotIds(
  run: OptimizerRecommendationsResponse,
  group: RecommendationGroupResponse,
): string[] {
  return [
    ...new Set(
      groupLegs(run, group)
        .filter((leg) => leg.side === 'SELL')
        .flatMap((leg) =>
          leg.selected_lots.filter((lot) => lot.selected).map((lot) => lot.broker_lot_id),
        ),
    ),
  ];
}

/** Serialize only known, selected groups and their exact broker lot IDs. */
export function buildSelectionPayload(
  run: OptimizerRecommendationsResponse,
  selectedGroupIds: Iterable<string>,
  selectedLotsByGroup: Record<string, readonly string[]> = {},
): OptimizerSelectionInput {
  const requested = new Set(selectedGroupIds);
  const selected_group_ids: string[] = [];
  const selected_sell_lots: Record<string, string[]> = {};

  for (const group of run.groups) {
    if (!requested.has(group.group_id)) continue;
    const knownLotIds = groupSellLotIds(run, group);
    const requestedLotIds = Object.prototype.hasOwnProperty.call(
      selectedLotsByGroup,
      group.group_id,
    )
      ? (selectedLotsByGroup[group.group_id] ?? [])
      : knownLotIds;
    const known = new Set(knownLotIds);
    const lotIds = [...new Set(requestedLotIds)].filter((lotId) => known.has(lotId));
    // A group with no selected sell lot must be deselected, not sent as an empty group.
    if (lotIds.length === 0) continue;
    selected_group_ids.push(group.group_id);
    selected_sell_lots[group.group_id] = lotIds;
  }

  return { selected_group_ids, selected_sell_lots };
}

export function selectionFromRun(run: OptimizerRecommendationsResponse): OptimizerSelectionInput {
  return buildSelectionPayload(
    run,
    run.groups.filter((group) => group.selected).map((group) => group.group_id),
    Object.fromEntries(run.groups.map((group) => [group.group_id, selectedSellLotIds(run, group)])),
  );
}

export function requestGroupSelection(
  run: OptimizerRecommendationsResponse,
  groupId: string,
  selected: boolean,
): OptimizerSelectionInput {
  const current = selectionFromRun(run);
  const selectedGroups = new Set(current.selected_group_ids ?? []);
  const selectedLots = { ...(current.selected_sell_lots ?? {}) };
  const group = run.groups.find((item) => item.group_id === groupId);
  if (!group) return current;
  if (selected && !group.selected)
    return { selected_group_ids: [...selectedGroups, groupId], selected_sell_lots: selectedLots };

  if (selected) {
    selectedGroups.add(groupId);
    const allKnownLotIds = groupSellLotIds(run, group);
    if (allKnownLotIds.length === 0) return current;
    selectedLots[groupId] = allKnownLotIds;
  } else {
    selectedGroups.delete(groupId);
    delete selectedLots[groupId];
  }
  return buildSelectionPayload(run, selectedGroups, selectedLots);
}

export function requestAllGroupSelection(
  run: OptimizerRecommendationsResponse,
): OptimizerSelectionInput {
  const selectedLots = Object.fromEntries(
    run.groups
      .filter((group) => group.selected)
      .map((group) => [group.group_id, groupSellLotIds(run, group)] as const)
      .filter(([, ids]) => ids.length > 0),
  );
  return {
    selected_group_ids: run.groups.map((group) => group.group_id),
    selected_sell_lots: selectedLots,
  };
}
export function requestLotSelection(
  run: OptimizerRecommendationsResponse,
  groupId: string,
  brokerLotId: string,
  selected: boolean,
): OptimizerSelectionInput {
  const current = selectionFromRun(run);
  const selectedGroups = new Set(current.selected_group_ids ?? []);
  const selectedLots = { ...(current.selected_sell_lots ?? {}) };
  const group = run.groups.find((item) => item.group_id === groupId);
  if (!group || !groupSellLotIds(run, group).includes(brokerLotId)) return current;

  const lotIds = new Set(selectedLots[groupId] ?? []);
  if (selected) {
    lotIds.add(brokerLotId);
    selectedLots[groupId] = [...lotIds];
    selectedGroups.add(groupId);
  } else {
    lotIds.delete(brokerLotId);
    if (lotIds.size === 0) {
      selectedGroups.delete(groupId);
      delete selectedLots[groupId];
    } else {
      selectedLots[groupId] = [...lotIds];
    }
  }
  return buildSelectionPayload(run, selectedGroups, selectedLots);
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
