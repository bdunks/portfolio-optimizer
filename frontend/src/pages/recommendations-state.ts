import type {
  OptimizerRecommendationsResponse,
  RecommendationGroupResponse,
  RecommendationLegResponse,
  JSONValue,
  WashHistoryReviewResponse,
} from '@/types/api';
import { exactUsdRatio, isNegativeExactUsd, isZeroExactUsd, sumExactUsd } from '@/utils/exact-usd';
import { formatUsdDetail } from '@/utils/display-values';

export function reportedRecord(value: JSONValue | undefined): Record<string, JSONValue> | null {
  return value && typeof value === 'object' && !Array.isArray(value) ? value : null;
}

export function reportedText(value: JSONValue | undefined): string | undefined {
  return typeof value === 'string' && value.trim() ? value : undefined;
}

export function compareReportedUsd(left: JSONValue | undefined, right: JSONValue | undefined) {
  const a = typeof left === 'string' ? exactUsdRatio(left) : null;
  const b = typeof right === 'string' ? exactUsdRatio(right) : null;
  if (!a || !b) return null;
  const difference = a.numerator * b.denominator - b.numerator * a.denominator;
  return difference < 0n ? -1 : difference > 0n ? 1 : 0;
}

export const approximateBasisNote =
  'Reported unit basis is approximate; broker total cost is authoritative.';

export function approximateBasisLotIds(run: OptimizerRecommendationsResponse | null) {
  const ids = run?.optimizer_metrics?.approximate_unit_basis_lot_ids;
  return Array.isArray(ids) ? ids : [];
}

export function formatWashHistoryInterval([start, end]: readonly [string, string]): string {
  return start === end ? start : `${start} through ${end}`;
}

export function formatWashHistoryMissingIntervals(
  intervals: WashHistoryReviewResponse['missing_intervals'],
): string {
  return [...new Set(intervals.map(formatWashHistoryInterval))].sort().join('; ');
}

export function washHistoryEvidence(review: WashHistoryReviewResponse) {
  return [
    review.leg_id,
    review.ticker,
    review.side,
    review.reason,
    review.proposed_trade_date,
    review.verified_interval,
    [...new Set(review.missing_intervals.map((range) => JSON.stringify(range)))].sort(),
    review.verification_instruction,
  ];
}
export function formatUsEquityFlow(value: JSONValue | undefined): string {
  const direction = compareReportedUsd(value, '0');
  if (direction === null) return 'Net US equity movement: Unavailable';
  if (direction === 0) return 'No net movement into or out of US equities';
  const magnitude = formatUsdDetail(reportedText(value)?.replace(/^-/, ''));
  return direction < 0
    ? `Net inflow to US equities: ${magnitude}`
    : `Net outflow from US equities: ${magnitude}`;
}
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

const coverageWarnings = new Set([
  'scheduled_comparisons_incomplete',
  'etf_harvest_variants_truncated',
  'tax_region_search_incomplete_solver',
  'share_quantity_grid_search_incomplete_continuous_relaxation_repaired',
  'search_incomplete_no_feasibility_claim',
]);

export const recommendationCopy = {
  no_beneficial_trades:
    'No trades were recommended. The completed search found no improvement over holding.',
  inconclusive:
    'The search was inconclusive. It did not validate a plan or rule one out. Review the search details before trying again.',
  infeasible:
    'No feasible plan met the constraints. Review the saved policy before planning again.',
  unavailable:
    'The inputs needed to plan were unavailable. Check the saved policy and local data before starting again.',
  failed:
    'The optimizer request failed. Review Technical details and check the local inputs before trying again.',
};
export function recommendationResult(
  run: OptimizerRecommendationsResponse,
  operationOutcome?: string | null,
) {
  const code = (reportedText(run.optimizer_metrics?.optimizer_status) ?? run.status).toLowerCase();
  const search = reportedRecord(run.optimizer_metrics?.search_evidence);
  const incomplete =
    code === 'search_incomplete' ||
    code === 'inconclusive' ||
    operationOutcome === 'validated_with_omissions' ||
    run.warnings?.some((warning) => coverageWarnings.has(warning));
  const validated = run.status === 'complete' && run.constraints_satisfied === true;
  if (code === 'infeasible' || operationOutcome === 'infeasible')
    return { message: recommendationCopy.infeasible, noPlan: true };
  if (code === 'no_trade' || operationOutcome === 'no_beneficial_trades') {
    const reason = extractNoTradeReason(run.no_trade_reason)?.trim();
    return {
      message: reason?.startsWith('No SELL lots or BUY candidates')
        ? 'No trades were recommended. No eligible sales or purchases remained under the frozen inputs.'
        : recommendationCopy.no_beneficial_trades,
      noPlan: false,
    };
  }
  if (code === 'configuration_required' || code === 'unavailable')
    return { message: recommendationCopy.unavailable, noPlan: true };
  if (code === 'failed' || code === 'error')
    return { message: recommendationCopy.failed, noPlan: true };
  if (incomplete) {
    if (
      validated &&
      code !== 'inconclusive' &&
      search?.feasibility_proven !== false &&
      !run.warnings?.includes('search_incomplete_no_feasibility_claim')
    )
      return {
        message:
          'This plan passed validation. Some alternatives weren’t tested or fully evaluated, so a better plan may exist.',
        noPlan: false,
      };
    return { message: recommendationCopy.inconclusive, noPlan: true };
  }
  return null;
}

const ivvUnavailable = 'IVV comparison unavailable. Refresh ETF look-through.';
const warningCopy: ReadonlyMap<string, string> = new Map([
  [
    'Individual stocks are on hold. Full exit has not been enabled in Policy.',
    'Individual stocks are on hold. Full exit has not been enabled in Policy.',
  ],
  [
    'IVV holdings are stale. Refresh ETF look-through.',
    'IVV holdings in this plan were stale. Refresh ETF look-through in Overview for future plans.',
  ],
  [
    'IVV comparison is partial. Stocks with unknown sectors still count in the total.',
    'The IVV comparison is partial. Stocks with unknown sectors still count in the total.',
  ],
  [
    'tax_profile_incomplete_estimated_benefit_null',
    'Tax rates are incomplete; modeled tax benefit is unavailable.',
  ],
  [
    'tax_regions_not_enumerated_incomplete_rates',
    'Some tax comparisons could not be run with incomplete rates.',
  ],
  [
    'nonterminating_lot_realized_pl_reported_to_12_decimal_places',
    'Some exact lot gains or losses have nonterminating decimals. The reported values are approximate.',
  ],
]);

export function recommendationWarnings(
  run: OptimizerRecommendationsResponse,
  { includeFutureSteps = true } = {},
): string[] {
  const warnings = new Set<string>();
  const raw = run.warnings ?? [];
  const review = reportedRecord(run.optimizer_metrics?.allocation_review);
  const stock = run.portfolio_effects?.us_transition?.stock_exit;
  const remaining = stock?.remaining_usd ?? reportedRecord(review?.proposed)?.direct_usd;
  if (
    !stock?.already_exited &&
    compareReportedUsd(remaining, '0') !== 0 &&
    (raw.includes(ivvUnavailable) ||
      (review?.stock_exit === 'full' && !reportedText(review.ivv_as_of_date)))
  ) {
    warnings.add(
      includeFutureSteps
        ? 'IVV comparison unavailable. Refresh ETF look-through in Overview for future plans.'
        : 'IVV comparison unavailable.',
    );
  }
  for (const warning of raw) {
    if (
      warning === ivvUnavailable ||
      coverageWarnings.has(warning) ||
      warning.startsWith('gain_candidate_not_selected:')
    )
      continue;
    // Lot/candidate diagnostics belong to group review or technical details, not basket-wide warnings.
    if (
      /^(?:incomplete_acquisition_history|incomplete_executed_loss_history|[a-z_]+_wash_sale_ineligible)(?::|$)/.test(
        warning,
      )
    )
      continue;
    warnings.add(
      !includeFutureSteps && warning === 'IVV holdings are stale. Refresh ETF look-through.'
        ? 'The frozen IVV holdings were stale.'
        : (warningCopy.get(warning) ??
            (/^IVV (?:ticker|sector) gap widened above /.test(warning)
              ? warning
              : 'The optimizer returned an additional warning. Open Technical details to read it before relying on this plan.')),
    );
  }
  return [...warnings];
}
export function settlementCheckNeeded(run: OptimizerRecommendationsResponse): boolean {
  const review = reportedRecord(run.optimizer_metrics?.allocation_review);
  return (
    (compareReportedUsd(review?.buy_cost_usd, '0') === 1 &&
      compareReportedUsd(review?.sale_proceeds_usd, '0') === 1) ||
    canonicalLegs(run).some(
      (leg) => leg.selected && leg.side === 'BUY' && leg.dependencies.length > 0,
    )
  );
}

/** Return each canonical API leg once, ordered by the API execution sequence. */
export function canonicalLegs(run: OptimizerRecommendationsResponse): RecommendationLegResponse[] {
  const unique = new Map<string, RecommendationLegResponse>();
  for (const leg of run.consolidated_legs) {
    if (!unique.has(leg.leg_id)) unique.set(leg.leg_id, leg);
  }
  return [...unique.values()].sort((left, right) => left.sequence - right.sequence);
}

export type OrderSort = 'plan' | 'ticker' | 'amount' | 'gain' | 'lots';

export function proposedOrderRows(
  selectedLegs: readonly RecommendationLegResponse[],
  groups: readonly RecommendationGroupResponse[],
  sortBy: OrderSort,
  descending: boolean,
) {
  const ranks = new Map(groups.map((group) => [group.group_id, group.rank]));
  const rows = selectedLegs.map((leg) => ({
    leg,
    priorities: leg.group_ids.map((id) => ranks.get(id)).filter((rank) => rank !== undefined),
    lots: leg.side === 'SELL' ? leg.selected_lots.filter((lot) => lot.selected) : [],
    gainLoss:
      leg.side === 'SELL' ? sumExactUsd([leg.net_st_realized_usd, leg.net_lt_realized_usd]) : null,
  }));
  if (sortBy === 'plan') return rows;

  // Sort only the display rows. Ties retain the plan's funding sequence.
  const direction = descending ? -1 : 1;
  const value = (row: (typeof rows)[number]) => {
    if (sortBy === 'ticker') return row.leg.ticker;
    return sortBy === 'gain' ? row.gainLoss : row.leg.estimated_notional_usd;
  };
  return rows.sort((a, b) => {
    if (a.leg.side !== b.leg.side) return a.leg.side === 'SELL' ? -1 : 1;
    if (sortBy === 'lots') return direction * (a.lots.length - b.lots.length);
    const left = value(a);
    const right = value(b);
    if (left == null || right == null) return Number(left == null) - Number(right == null);
    return (
      direction *
      (sortBy === 'ticker' ? left.localeCompare(right) : (compareReportedUsd(left, right) ?? 0))
    );
  });
}

export function isOpeningCashFundedBuy(
  run: OptimizerRecommendationsResponse,
  leg: RecommendationLegResponse,
  selectedLegs: readonly RecommendationLegResponse[],
): boolean {
  if (!run.constraints_satisfied || leg.side !== 'BUY' || leg.dependencies?.length !== 0)
    return false;
  // An empty dependency list alone does not prove settled funding in a saved payload.
  const explicit = leg.details?.depends_on_leg_ids;
  const review = reportedRecord(run.optimizer_metrics?.allocation_review);
  const noSales =
    !selectedLegs.some((leg) => leg.side === 'SELL') &&
    compareReportedUsd(review?.sale_proceeds_usd, '0') === 0;
  if (!(Array.isArray(explicit) ? explicit.length === 0 : explicit === undefined && noSales))
    return false;
  const cashBuyCost = sumExactUsd(
    selectedLegs
      .filter((leg) => leg.side === 'BUY' && leg.dependencies?.length === 0)
      .map((leg) => leg.estimated_notional_usd),
  );
  return (
    compareReportedUsd(cashBuyCost ?? undefined, '0') === 1 &&
    (compareReportedUsd(review?.settled_buying_power_usd, cashBuyCost ?? undefined) ?? -1) >= 0
  );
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
