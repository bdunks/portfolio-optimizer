import type { OptimizerRecommendationsResponse as Plan } from '@/types/api';
import { formatSignedUsd, formatUsd } from '@/utils/display-values';
import { exactUsdRatio } from '@/utils/exact-usd';
import { confirmedPlanScopeLabel } from '@/utils/optimizer-mode';
import {
  canonicalLegs,
  compareReportedUsd,
  reportedRecord,
  reportedText,
  selectedSellGainUsd,
} from './recommendations-state';

// Only compare reported identity. Omitted projection fields are not proof of a change.
function conflicts(left: unknown, right: unknown): boolean {
  if (left === undefined || right === undefined || left === right) return false;
  if (Array.isArray(left) || Array.isArray(right)) {
    return (
      !Array.isArray(left) ||
      !Array.isArray(right) ||
      left.length !== right.length ||
      left.some((value, index) => conflicts(value, right[index]))
    );
  }
  if (left && right && typeof left === 'object' && typeof right === 'object') {
    const other = right as Record<string, unknown>;
    return Object.entries(left).some(([key, value]) => conflicts(value, other[key]));
  }
  return true;
}

export function frozenPlanComparison(reference: Plan, compared: Plan) {
  const a = reference.frozen_display_context;
  const b = compared.frozen_display_context;
  const aReview = reportedRecord(reference.optimizer_metrics?.allocation_review);
  const bReview = reportedRecord(compared.optimizer_metrics?.allocation_review);
  const fields: [string, unknown, unknown][] = [
    ['portfolio generation', reference.source_generation, compared.source_generation],
    ['portfolio snapshot time', reportedText(reference.as_of), reportedText(compared.as_of)],
    [
      'price publication time',
      reportedText(reference.prices_updated_at),
      reportedText(compared.prices_updated_at),
    ],
    [
      'proposed trade date',
      reportedText(reference.proposed_trade_date),
      reportedText(compared.proposed_trade_date),
    ],
    [
      'policy revision',
      reportedText(reference.policy_revision_id),
      reportedText(compared.policy_revision_id),
    ],
    [
      'IVV holdings date',
      reportedText(aReview?.ivv_as_of_date),
      reportedText(bReview?.ivv_as_of_date),
    ],
    [
      'optimizer version',
      reportVersion(reference.solver_version),
      reportVersion(compared.solver_version),
    ],
  ];
  if (a?.available && b?.available) {
    fields.push(
      [
        'frozen policy',
        [
          a.policy_revision_id,
          a.revision_number ?? undefined,
          a.settings ?? undefined,
          a.sleeves ?? undefined,
          a.allowed_securities ?? undefined,
        ],
        [
          b.policy_revision_id,
          b.revision_number ?? undefined,
          b.settings ?? undefined,
          b.sleeves ?? undefined,
          b.allowed_securities ?? undefined,
        ],
      ],
      [
        'transition context',
        [a.transition_revision, a.provisional_transition],
        [b.transition_revision, b.provisional_transition],
      ],
    );
  }
  const differences = fields
    .filter(([, left, right]) => conflicts(left, right))
    .map(([label]) => label);
  const openingAmounts = [
    [
      'opening direct-stock total',
      reportedRecord(aReview?.no_trade)?.direct_usd ??
        reference.portfolio_effects?.us_transition?.stock_exit?.opening_usd,
      reportedRecord(bReview?.no_trade)?.direct_usd ??
        compared.portfolio_effects?.us_transition?.stock_exit?.opening_usd,
    ],
    ['opening cash', reference.cash_before_usd, compared.cash_before_usd],
    ['settled buying power', aReview?.settled_buying_power_usd, bReview?.settled_buying_power_usd],
  ] as const;
  for (const [label, left, right] of openingAmounts) {
    const order = compareReportedUsd(left, right);
    if (order === -1 || order === 1) differences.push(label);
  }
  const leftSource = reportedText(reference.source_checksum);
  const rightSource = reportedText(compared.source_checksum);
  const matched = !!leftSource && leftSource === rightSource;
  const adjusted = reference.basket_revision > 1 || compared.basket_revision > 1;
  const revisionReason = adjusted
    ? ' At least one revision was adjusted for a fixed selection of SELL lots, not planned fresh for its scope.'
    : '';
  const visible = differences.length ? ` Reported differences: ${differences.join('; ')}.` : '';
  if (matched && differences.length) {
    return {
      status: 'Unknown',
      reason: `The reported frozen inputs contradict the matching source identity.${visible}${revisionReason}`,
      scopeOnly: false,
    };
  }
  if ((leftSource && rightSource && !matched) || differences.length) {
    return {
      status: 'Different',
      reason: `${leftSource && rightSource ? 'The frozen source identities differ.' : 'The reported frozen inputs differ.'}${visible}${revisionReason}`,
      scopeOnly: false,
    };
  }
  if (adjusted) {
    return {
      status: 'Adjusted',
      reason: `${matched ? 'Frozen source identity matches.' : 'Matching frozen source identity could not be established.'}${revisionReason}`,
      scopeOnly: false,
    };
  }
  if (!matched) {
    return {
      status: 'Unknown',
      reason:
        'A verified frozen source identity is missing for one or both plans. Matching dates, totals or run fingerprints do not establish matching inputs.',
      scopeOnly: false,
    };
  }
  const scopeOnly =
    reference.run_id !== compared.run_id &&
    ((reference.mode === 'orders_20' && compared.mode === 'full_portfolio') ||
      (reference.mode === 'full_portfolio' && compared.mode === 'orders_20'));
  return {
    status: 'Matching',
    reason: scopeOnly
      ? 'Both fresh revisions use the same verified frozen source across the two scopes.'
      : 'Frozen inputs match, but these are not two distinct results from different scopes.',
    scopeOnly,
  };
}

function reportVersion(version: string) {
  return version === 'unknown' ? undefined : reportedText(version);
}

function delta(reference: string | null, compared: string | null) {
  const left = reference === null ? null : exactUsdRatio(reference);
  const right = compared === null ? null : exactUsdRatio(compared);
  return left && right
    ? `${right.numerator * left.denominator - left.numerator * right.denominator}/${right.denominator * left.denominator}`
    : null;
}

function count(value: number) {
  return Number.isSafeInteger(value) && value >= 0 ? value : null;
}

function comparisonValues(plan: Plan) {
  const review = reportedRecord(plan.optimizer_metrics?.allocation_review);
  const proposed = reportedRecord(review?.proposed);
  const legs = canonicalLegs(plan).filter((leg) => leg.selected);
  const sells = legs.filter((leg) => leg.side === 'SELL');
  const buys = legs.filter((leg) => leg.side === 'BUY');
  const confirmed = plan.constraints_satisfied === true;
  const orders = confirmed ? count(plan.orders_count) : null;
  const lots = confirmed ? count(plan.lots_sold_count) : null;
  const sidesKnown = orders === sells.length + buys.length;
  const exactTaxBenefit = plan.estimated_tax_benefit_usd;
  const tax = exactTaxBenefit === null ? null : delta(exactTaxBenefit, '0');
  const exactLots =
    sidesKnown &&
    lots ===
      sells.reduce(
        (total, leg) => total + (leg.selected_lots?.filter((lot) => lot.selected).length ?? 0),
        0,
      ) &&
    !plan.warnings.includes('nonterminating_lot_realized_pl_reported_to_12_decimal_places');
  return {
    orders,
    lots,
    sells: sidesKnown ? sells.length : null,
    buys: sidesKnown ? buys.length : null,
    exits: confirmed ? count(plan.positions_exited_count) : null,
    retired:
      plan.portfolio_effects?.us_transition?.stock_exit?.retired_usd ??
      reportedText(proposed?.retired_usd) ??
      null,
    gross:
      reportedText(proposed?.gross_gain_usd) ?? (exactLots ? selectedSellGainUsd(sells) : null),
    tax,
    cash: plan.cash_after_usd,
    bandGap: reportedText(proposed?.band_gap_usd) ?? null,
    cashNeeded: reportedText(proposed?.cash_needed_usd) ?? null,
    unknownSector: reportedText(proposed?.unclassified_usd) ?? null,
  };
}

const formatCount = (value: number | null) => value?.toLocaleString('en-US') ?? 'Unavailable';
const countDelta = (reference: number | null, compared: number | null) =>
  reference === null || compared === null ? null : compared - reference;

function effort(difference: number | null, singular: string, plural: string) {
  if (difference === null) return `an unavailable ${singular} difference`;
  const size = Math.abs(difference);
  return difference === 0
    ? `the same number of ${plural}`
    : `${formatCount(size)} ${difference > 0 ? 'more' : 'fewer'} ${size === 1 ? singular : plural}`;
}

function reductionShare(smaller: string | null, larger: string | null) {
  const left = smaller === null ? null : exactUsdRatio(smaller);
  const right = larger === null ? null : exactUsdRatio(larger);
  if (!left || !right || left.numerator < 0n || right.numerator <= 0n) return null;
  const numerator = 1000n * left.numerator * right.denominator;
  const denominator = right.numerator * left.denominator;
  const tenths = (2n * numerator + denominator) / (2n * denominator);
  return `${tenths / 10n}.${tenths % 10n}%`;
}

export function savedPlanMeasures(reference: Plan, compared: Plan) {
  const a = comparisonValues(reference);
  const b = comparisonValues(compared);
  const money = (label: string, left: string | null, right: string | null, signed = false) => {
    const display = signed ? formatSignedUsd : formatUsd;
    return { label, values: [display(left), display(right), formatSignedUsd(delta(left, right))] };
  };
  const counts = (label: string, left: number | null, right: number | null) => {
    const change = countDelta(left, right);
    const sign = change === null || change === 0 ? '' : change > 0 ? '+' : '−';
    return {
      label,
      values: [
        formatCount(left),
        formatCount(right),
        `${sign}${formatCount(change === null ? null : Math.abs(change))}`,
      ],
    };
  };
  const reduction = delta(a.retired, b.retired);
  const direction = compareReportedUsd(reduction ?? undefined, '0');
  const stockChange =
    direction === null
      ? 'cannot be compared on proposed individual stock reduction'
      : direction === 0
        ? 'proposes the same individual stock reduction as the reference'
        : `proposes ${formatUsd(reduction?.replace(/^-/, ''))} ${direction > 0 ? 'more' : 'less'} in individual stock reduction than the reference`;
  const leftName = confirmedPlanScopeLabel[reference.mode];
  const rightName = confirmedPlanScopeLabel[compared.mode];
  const smallerFirst = direction === 1;
  const ratio = direction
    ? reductionShare(smallerFirst ? a.retired : b.retired, smallerFirst ? b.retired : a.retired)
    : null;
  return {
    summary: `${rightName} ${stockChange} (${leftName}), with ${effort(countDelta(a.orders, b.orders), 'order', 'orders')} and ${effort(countDelta(a.lots, b.lots), 'SELL lot', 'SELL lots')}.`,
    share: ratio
      ? `The ${smallerFirst ? leftName : rightName} plan proposes ${ratio} of the larger plan’s proposed stock reduction (${smallerFirst ? rightName : leftName}), not of the portfolio.`
      : null,
    rows: [
      money('Proposed individual stock reduction', a.retired, b.retired),
      counts('Positions fully exited', a.exits, b.exits),
      counts('Orders', a.orders, b.orders),
      counts('SELL orders', a.sells, b.sells),
      counts('BUY orders', a.buys, b.buys),
      counts('SELL lots', a.lots, b.lots),
      money('Gross gains', a.gross, b.gross),
      money('Modeled tax change (positive = added tax)', a.tax, b.tax, true),
      money('Cash after', a.cash, b.cash),
      money('Total outside allocation bands', a.bandGap, b.bandGap),
      money('Cash needed to reach lower bands', a.cashNeeded, b.cashNeeded),
      ...(a.unknownSector !== null || b.unknownSector !== null
        ? [money('Remaining stock with unknown sector', a.unknownSector, b.unknownSector)]
        : []),
    ],
  };
}
