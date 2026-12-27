import type { OptimizerRecommendationsResponse as Plan } from '@/types/api';
import {
  formatPercent,
  formatPercentagePoints,
  formatSignedUsd,
  formatUsd,
} from '@/utils/display-values';
import { exactUsdRatio, fractionToPercentString, sumExactUsd } from '@/utils/exact-usd';
import { confirmedPlanScopeLabel } from '@/utils/optimizer-mode';
import {
  canonicalLegs,
  compareReportedUsd,
  reportedRecord,
  reportedText,
  selectedSellGainUsd,
  selectedSellGrossLossUsd,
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

function review(plan: Plan | null) {
  return reportedRecord(plan?.optimizer_metrics?.allocation_review);
}

function openingEvidence(plan: Plan) {
  return [
    ['portfolio generation', plan.source_generation],
    ['portfolio snapshot time', reportedText(plan.as_of)],
    ['price publication time', reportedText(plan.prices_updated_at)],
  ] as const;
}

function openingAmounts(plan: Plan) {
  const allocation = review(plan);
  return [
    [
      'opening direct-stock total',
      reportedRecord(allocation?.no_trade)?.direct_usd ??
        plan.portfolio_effects?.us_transition?.stock_exit?.opening_usd,
    ],
    ['opening cash', plan.cash_before_usd],
    ['settled buying power', allocation?.settled_buying_power_usd],
    ['opening portfolio value', plan.portfolio_effects?.allocation.current?.total_portfolio_usd],
  ] as const;
}
export function frozenPlanComparison(
  reference: Plan,
  compared: Plan,
  leftSleeves = sleeveEvidence(reference),
  rightSleeves = sleeveEvidence(compared),
  savedAdjustment = false,
) {
  const a = reference.frozen_display_context;
  const b = compared.frozen_display_context;
  const aReview = review(reference);
  const bReview = review(compared);
  const opening = openingEvidence(reference).map(
    ([label, left], i) => [label, left, openingEvidence(compared)[i]?.[1]] as const,
  );
  const fields: (readonly [string, unknown, unknown])[] = [
    ...opening,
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
          a.allowed_securities ?? undefined,
        ],
        [
          b.policy_revision_id,
          b.revision_number ?? undefined,
          b.settings ?? undefined,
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
  const amounts = openingAmounts(reference).map(
    ([label, left], i) =>
      [label, compareReportedUsd(left, openingAmounts(compared)[i]?.[1])] as const,
  );
  const differentOpening =
    opening.some(([, left, right]) => conflicts(left, right)) ||
    amounts.some(([, order]) => order === -1 || order === 1);
  for (const [label, order] of amounts) {
    if (order === -1 || order === 1) differences.push(label);
  }
  const leftSource = reportedText(reference.source_checksum);
  const rightSource = reportedText(compared.source_checksum);
  const matched = !!leftSource && leftSource === rightSource;
  const conflictingTargets = new Set<string>();
  let differentTargets = false;
  let differentSleeves = false;
  for (const key of new Set([...leftSleeves.keys(), ...rightSleeves.keys()])) {
    const left = leftSleeves.get(key);
    const right = rightSleeves.get(key);
    const order = compareReportedUsd(left?.target, right?.target);
    const different = order === -1 || order === 1;
    differentTargets ||= different;
    differentSleeves ||= conflicts(left?.policy, right?.policy);
    if (left?.conflicting || right?.conflicting || (matched && different)) {
      conflictingTargets.add(key);
    }
  }
  if (differentSleeves) differences.push('frozen sleeves');
  if (differentTargets) differences.push('saved sleeve targets');
  // This identifies a usable opening baseline, not equality of all frozen inputs.
  const compatible =
    !conflictingTargets.size &&
    (matched
      ? differences.length === 0
      : !!leftSource &&
        !!rightSource &&
        !differentOpening &&
        opening.every(([, left, right]) => left !== undefined && left === right) &&
        amounts.slice(0, 3).every(([, order]) => order === 0));
  const differenceLimit = conflictingTargets.size
    ? 'Conflicting saved targets prevent a reliable comparison. Outcome differences are withheld.'
    : compatible
      ? null
      : differentOpening
        ? 'The opening snapshots differ. Outcome differences are withheld.'
        : 'There is not enough consistent evidence to show outcome differences.';
  const compatibility = {
    compatible,
    differenceLimit,
    matched: matched && compatible,
    conflictingTargets,
  };
  const adjusted = savedAdjustment || reference.basket_revision > 1 || compared.basket_revision > 1;
  const revisionReason = adjusted
    ? ' At least one revision was adjusted for a fixed selection of SELL lots, not planned fresh for its scope.'
    : '';
  const visible = differences.length ? ` Reported differences: ${differences.join('; ')}.` : '';
  if (matched && (differences.length || conflictingTargets.size)) {
    return {
      status: 'Unknown',
      reason: `The reported frozen inputs contradict the matching source identity.${visible}${revisionReason}`,
      scopeOnly: false,
      ...compatibility,
    };
  }
  if ((leftSource && rightSource && !matched) || differences.length) {
    return {
      status: 'Different',
      reason: `${leftSource && rightSource ? 'The frozen source identities differ.' : 'The reported frozen inputs differ.'}${visible}${revisionReason}`,
      scopeOnly: false,
      ...compatibility,
    };
  }
  if (adjusted) {
    return {
      status: 'Adjusted',
      reason: `${matched ? 'Frozen source identity matches.' : 'Matching frozen source identity could not be established.'}${revisionReason}`,
      scopeOnly: false,
      ...compatibility,
    };
  }
  if (!matched) {
    return {
      status: 'Unknown',
      reason:
        'A verified frozen source identity is missing for one or both plans. Matching dates, totals or run fingerprints do not establish matching inputs.',
      scopeOnly: false,
      ...compatibility,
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
    ...compatibility,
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

function comparisonValues(plan: Plan | null) {
  const allocation = review(plan);
  const proposed = reportedRecord(allocation?.proposed);
  const stock = plan?.portfolio_effects?.us_transition?.stock_exit;
  const legs = plan ? canonicalLegs(plan).filter((leg) => leg.selected) : [];
  const sells = legs.filter((leg) => leg.side === 'SELL');
  const buys = legs.filter((leg) => leg.side === 'BUY');
  const confirmed = plan?.constraints_satisfied === true;
  const orders = confirmed ? count(plan.orders_count) : null;
  const lots = confirmed ? count(plan.lots_sold_count) : null;
  const exits = confirmed ? count(plan.positions_exited_count) : null;
  const sidesKnown = orders === sells.length + buys.length;
  const exactLots =
    sidesKnown &&
    lots !== null &&
    sells.every((leg) => leg.selected_lots?.some((lot) => lot.selected)) &&
    lots ===
      sells.reduce(
        (total, leg) => total + leg.selected_lots.filter((lot) => lot.selected).length,
        0,
      ) &&
    !plan?.warnings.includes('nonterminating_lot_realized_pl_reported_to_12_decimal_places');
  const tickers = (side: typeof legs) =>
    sidesKnown && side.every((leg) => reportedText(leg.ticker))
      ? [...new Set(side.map((leg) => leg.ticker!))].sort()
      : null;
  const sellTickers = tickers(sells);
  const st = confirmed ? plan.estimated_realized_st_usd : null;
  const lt = confirmed ? plan.estimated_realized_lt_usd : null;
  const gross =
    reportedText(proposed?.gross_gain_usd) ?? (exactLots ? selectedSellGainUsd(sells) : null);
  const grossCap = setting(plan, 'gain_budget_usd');
  const budget = plan?.frozen_display_context?.provisional_transition;
  return {
    orders,
    lots,
    exits,
    sellTickers,
    buyTickers: tickers(buys),
    sells: sidesKnown ? sells.length : null,
    buys: sidesKnown ? buys.length : null,
    trims:
      sellTickers && exits !== null && exits <= sellTickers.length
        ? sellTickers.length - exits
        : null,
    retired: stock?.retired_usd ?? reportedText(proposed?.retired_usd) ?? null,
    remaining: stock?.remaining_usd ?? reportedText(proposed?.direct_usd) ?? null,
    gross,
    losses: exactLots ? delta(selectedSellGrossLossUsd(sells), '0') : null,
    offset: reportedText(allocation?.gains_matched_by_basket_losses_usd),
    st,
    lt,
    net: sumExactUsd([st, lt]),
    tax:
      plan?.estimated_tax_benefit_status === 'available'
        ? delta(plan.estimated_tax_benefit_usd, '0')
        : null,
    perPlanGainRoom: grossCap === null ? 'Uncapped' : delta(gross, reportedText(grossCap) ?? null),
    transitionGainRoom: budget
      ? (budget.remaining_gain_budget_usd ??
        (budget.effective_gain_cap_usd === null ? 'Uncapped' : null))
      : budget === null
        ? '—'
        : null,
    transitionTaxRoom: budget
      ? (budget.remaining_cumulative_tax_usd ??
        (budget.effective_cumulative_tax_cap_usd === null ? 'Uncapped' : null))
      : budget === null
        ? '—'
        : null,
    proceeds: reportedText(allocation?.sale_proceeds_usd),
    purchases: reportedText(allocation?.buy_cost_usd),
    cash: plan?.cash_after_usd,
    bandGap: reportedText(proposed?.band_gap_usd),
    cashNeeded: reportedText(proposed?.cash_needed_usd),
    unknownSector: reportedText(proposed?.unclassified_usd),
  };
}

const formatCount = (value: number | null) => value?.toLocaleString('en-US') ?? 'Unavailable';
const countDelta = (reference: number | null, compared: number | null) =>
  reference === null || compared === null ? null : compared - reference;

function effort(difference: number | null, singular: string, plural: string) {
  if (difference === null) return null;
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

export type ComparisonRow = {
  label: string;
  values: [string, string, string];
  detail?: [string[], string[]];
};
type Amount = string | null | undefined;
const signOf = (value: Amount) => compareReportedUsd(value, '0');

function money(
  label: string,
  left: Amount,
  right: Amount,
  compatible: boolean,
  signed = false,
): ComparisonRow {
  const display = signed ? formatSignedUsd : formatUsd;
  const amount = (value: Amount) =>
    value === 'Uncapped' || value === '—' ? value : display(value);
  return {
    label,
    values: [
      amount(left),
      amount(right),
      compatible ? formatSignedUsd(delta(left ?? null, right ?? null)) : '—',
    ],
  };
}

function setting(plan: Plan | null, key: string) {
  const context = plan?.frozen_display_context;
  return context?.available ? context.settings?.[key] : undefined;
}

const assumptionFields = [
  ['gain_budget_usd', 'Gross gain limit'],
  ['max_incremental_tax_cost_usd', 'Maximum added tax'],
  ['stock_exit', 'Stock-sale permission'],
  ['short_term_tax_rate', 'Short-term tax rate'],
  ['long_term_tax_rate', 'Long-term tax rate'],
  ['ytd_realized_st_usd', 'Year-to-date short-term gain / loss'],
  ['ytd_realized_lt_usd', 'Year-to-date long-term gain / loss'],
  ['st_loss_carryforward_usd', 'Short-term loss carryforward'],
  ['lt_loss_carryforward_usd', 'Long-term loss carryforward'],
  ['ordinary_deduction_usd', 'Ordinary loss deduction limit'],
  ['target_retained_net_loss_usd', 'Retained-loss credit cap'],
  ['retained_loss_discount', 'Retained-loss credit discount'],
  ['min_tlh_loss_usd', 'Minimum loss per lot'],
  ['min_tlh_loss_pct', 'Minimum loss per lot (%)'],
] as const;

function numericAssumption(
  label: string,
  a: Amount,
  b: Amount,
  format: (v: string) => string,
  change: (v: Amount) => string,
  uncapped = false,
) {
  const valid = (v: Amount) => (v === null ? uncapped : !!v && exactUsdRatio(v) !== null);
  const display = (v: Amount) =>
    v == null || !valid(v) ? (v === null && uncapped ? 'Uncapped' : 'Not provided') : format(v);
  const both = valid(a) && valid(b);
  const changed = both && (a === null || b === null ? a !== b : compareReportedUsd(a, b) !== 0);
  const row: ComparisonRow = {
    label,
    values: [
      display(a),
      display(b),
      both && a !== null && b !== null ? change(delta(a ?? null, b ?? null)) : '—',
    ],
  };
  return { row, changed, supplied: valid(a) || valid(b) };
}

const conflictingTargetLabel = 'Conflicting saved targets';

function sleeveEvidence(plan: Plan | null) {
  const context = plan?.frozen_display_context;
  const allocation = plan?.portfolio_effects?.allocation;
  const policies = new Map(
    (context?.available ? (context.sleeves ?? []) : []).map(
      ({ sleeve_key, target_pct, ...policy }) => [sleeve_key, { target_pct, policy }],
    ),
  );
  const targets = new Map(Object.entries(allocation?.target?.sleeve_weights_pct ?? {}));
  const weights = new Map(Object.entries(allocation?.proposed?.sleeve_weights_pct ?? {}));
  const keys = new Set([...policies.keys(), ...targets.keys(), ...weights.keys()]);
  return new Map(
    [...keys].map((key) => {
      const frozen = policies.get(key);
      const projected = targets.get(key);
      const order = compareReportedUsd(frozen?.target_pct, projected);
      const conflicting = order === -1 || order === 1;
      return [
        key,
        {
          policy: frozen?.policy,
          target: conflicting ? undefined : (frozen?.target_pct ?? projected),
          weight: weights.get(key),
          conflicting,
        },
      ];
    }),
  );
}

export function savedPlanMeasures(
  reference: Plan | null,
  compared: Plan | null,
  savedAdjustment = false,
) {
  const leftSleeves = sleeveEvidence(reference);
  const rightSleeves = sleeveEvidence(compared);
  const inputs =
    reference && compared
      ? frozenPlanComparison(reference, compared, leftSleeves, rightSleeves, savedAdjustment)
      : null;
  const compatible = inputs?.compatible === true;
  const a = comparisonValues(reference);
  const b = comparisonValues(compared);
  const dollars = (
    label: string,
    left: Amount,
    right: Amount,
    signed = false,
    comparable = compatible,
  ) => money(label, left, right, comparable, signed);
  const counts = (label: string, left: number | null, right: number | null): ComparisonRow => {
    const change = compatible ? countDelta(left, right) : null;
    const sign = change === null || change === 0 ? '' : change > 0 ? '+' : '−';
    return {
      label,
      values: [
        formatCount(left),
        formatCount(right),
        compatible ? `${sign}${formatCount(change === null ? null : Math.abs(change))}` : '—',
      ],
    };
  };
  const reduction = compatible ? delta(a.retired, b.retired) : null;
  const direction = signOf(reduction);
  const taxChange = compatible ? delta(a.tax, b.tax) : null;
  const taxDirection = signOf(taxChange);
  const orderChange = compatible ? effort(countDelta(a.orders, b.orders), 'order', 'orders') : null;
  const stockChange =
    direction === null
      ? null
      : direction === 0
        ? 'the same individual stock sales'
        : `${formatUsd(reduction?.replace(/^-/, ''))} ${direction > 0 ? 'more' : 'less'} in individual stock sales`;
  const modeledTaxChange =
    taxDirection === null
      ? null
      : taxDirection === 0
        ? 'the same modeled tax change'
        : `${formatUsd(taxChange?.replace(/^-/, ''))} ${taxDirection > 0 ? 'higher' : 'lower'} modeled tax`;
  const findings = [stockChange, modeledTaxChange, orderChange].filter(Boolean);
  const summary = findings.length
    ? `Plan B vs A: ${findings.join(' · ')}.`
    : 'Saved proposal outcomes';
  const leftName = reference && confirmedPlanScopeLabel[reference.mode];
  const rightName = compared && confirmedPlanScopeLabel[compared.mode];
  const ratio =
    inputs?.scopeOnly && direction
      ? reductionShare(direction > 0 ? a.retired : b.retired, direction > 0 ? b.retired : a.retired)
      : null;
  const share = ratio
    ? `${direction === 1 ? leftName : rightName} proposes ${ratio} of ${direction === 1 ? rightName : leftName}’s stock reduction, not of account value.`
    : null;

  const changedSettings: ComparisonRow[] = [];
  const savedSettings: ComparisonRow[] = [];
  const addSetting = ({ row, changed, supplied }: ReturnType<typeof numericAssumption>) => {
    if (supplied) (changed ? changedSettings : savedSettings).push(row);
  };
  for (const [key, label] of assumptionFields) {
    const left = setting(reference, key);
    const right = setting(compared, key);
    if (key === 'stock_exit') {
      const permission = (value: unknown) =>
        value === 'full' ? 'Full exit enabled' : value === 'hold' ? 'Hold individual stocks' : null;
      const x = permission(left);
      const y = permission(right);
      addSetting({
        row: { label, values: [x ?? 'Not provided', y ?? 'Not provided', '—'] },
        changed: !!x && !!y && x !== y,
        supplied: !!x || !!y,
      });
    } else {
      const value = (raw: typeof left) => (raw === null ? null : reportedText(raw));
      const isUsd = key.endsWith('_usd');
      const isRate = key.endsWith('_rate') || key === 'retained_loss_discount';
      const convert = (raw: typeof left) =>
        isRate ? fractionToPercentString(value(raw)) : value(raw);
      addSetting(
        numericAssumption(
          label,
          convert(left),
          convert(right),
          isUsd ? formatUsd : formatPercent,
          isUsd ? formatSignedUsd : (amount) => formatPercentagePoints(amount, true),
          key === 'gain_budget_usd' || key === 'max_incremental_tax_cost_usd',
        ),
      );
    }
  }

  const aBudget = reference?.frozen_display_context?.provisional_transition;
  const bBudget = compared?.frozen_display_context?.provisional_transition;
  for (const [key, label] of [
    ['effective_gain_cap_usd', 'Effective transition gross gain ceiling'],
    ['effective_cumulative_tax_cap_usd', 'Effective transition modeled tax ceiling'],
  ] as const) {
    addSetting(
      numericAssumption(label, aBudget?.[key], bBudget?.[key], formatUsd, formatSignedUsd, true),
    );
  }
  const sleeveKeys = new Set([...leftSleeves.keys(), ...rightSleeves.keys()]);
  let sameBands = sleeveKeys.size > 0;
  const sleeves = [...sleeveKeys].map((key): ComparisonRow => {
    const leftEvidence = leftSleeves.get(key);
    const rightEvidence = rightSleeves.get(key);
    const left = leftEvidence?.policy;
    const right = rightEvidence?.policy;
    const label =
      left && right && left.display_name !== right.display_name
        ? `${left.display_name} / ${right.display_name}`
        : (left?.display_name ?? right?.display_name ?? key);
    const leftWeight = leftEvidence?.weight;
    const rightWeight = rightEvidence?.weight;
    const leftTarget = leftEvidence?.target;
    const rightTarget = rightEvidence?.target;
    const leftBand = left?.drift_band_pp;
    const rightBand = right?.drift_band_pp;
    sameBands &&=
      compareReportedUsd(leftTarget, rightTarget) === 0 &&
      compareReportedUsd(leftBand, rightBand) === 0;
    const targetSetting = numericAssumption(
      `${label} target`,
      leftTarget,
      rightTarget,
      formatPercent,
      (amount) => formatPercentagePoints(amount, true),
    );
    if (inputs?.conflictingTargets.has(key)) {
      targetSetting.changed = false;
      targetSetting.row.values[2] = '—';
    }
    if (leftEvidence?.conflicting) targetSetting.row.values[0] = conflictingTargetLabel;
    if (rightEvidence?.conflicting) targetSetting.row.values[1] = conflictingTargetLabel;
    targetSetting.supplied ||= !!leftEvidence?.conflicting || !!rightEvidence?.conflicting;
    addSetting(targetSetting);
    addSetting(
      numericAssumption(
        `${label} band`,
        leftBand,
        rightBand,
        (amount) => `±${formatPercentagePoints(amount)}`,
        (amount) => formatPercentagePoints(amount, true),
      ),
    );
    const rankedFunds = (plan: Plan | null) => {
      const context = plan?.frozen_display_context;
      if (!context?.available || context.allowed_securities == null) return null;
      return context.allowed_securities
        .filter((fund) => fund.sleeve_key === key)
        .sort((a, b) => a.priority - b.priority)
        .map((fund) => fund.ticker)
        .join(', ');
    };
    if (!left?.is_cash_sleeve && !right?.is_cash_sleeve) {
      const x = left ? rankedFunds(reference) : null;
      const y = right ? rankedFunds(compared) : null;
      addSetting({
        row: {
          label: `${label} ETF preference`,
          values: [
            x === null ? 'Not provided' : x || 'None',
            y === null ? 'Not provided' : y || 'None',
            '—',
          ],
        },
        changed: x !== null && y !== null && x !== y,
        supplied: x !== null || y !== null,
      });
    }
    const detail = (plan: Plan | null, evidence: typeof leftEvidence) => {
      if (!plan || !evidence) return [];
      if (evidence.conflicting) return [conflictingTargetLabel];
      const { weight, target } = evidence;
      const band = evidence.policy?.drift_band_pp;
      const gap = delta(target ?? null, weight ?? null);
      const reported = reportedRecord(reportedRecord(review(plan)?.sleeves)?.[key]);
      const outside = reportedText(reported?.outside_band_usd);
      const gapToBand = compareReportedUsd(gap?.replace(/^-/, ''), band);
      const bandStatus =
        signOf(outside) ??
        (gapToBand === null || gapToBand <= 0 ? (gapToBand === null ? null : 0) : signOf(gap));
      return [
        `Target ${formatPercent(target)} · gap ${formatPercentagePoints(gap, true)}`,
        bandStatus === null
          ? 'Band status unavailable'
          : bandStatus === 0
            ? 'Within band'
            : bandStatus > 0
              ? 'Above band'
              : 'Below band',
        ...(outside == null ? [] : [`Outside band: ${formatSignedUsd(outside)}`]),
        ...(reportedText(reported?.drift_usd) == null
          ? []
          : [`Gap to target: ${formatSignedUsd(reportedText(reported?.drift_usd))}`]),
      ];
    };
    return {
      label,
      values: [
        formatPercent(leftWeight),
        formatPercent(rightWeight),
        compatible && leftWeight != null && rightWeight != null
          ? formatPercentagePoints(delta(leftWeight, rightWeight), true)
          : '—',
      ],
      detail: [detail(reference, leftEvidence), detail(compared, rightEvidence)],
    };
  });
  const comparableBands = compatible && sameBands;
  const leftBandGapUnavailable = [...leftSleeves.values()].some(({ conflicting }) => conflicting);
  const rightBandGapUnavailable = [...rightSleeves.values()].some(({ conflicting }) => conflicting);
  const onlyTickers = (left: string[] | null, right: string[] | null) =>
    left && right
      ? left.filter((ticker) => !right.includes(ticker)).join(', ') || 'None'
      : 'Unavailable';
  return {
    inputs,
    summary,
    share,
    changedSettings,
    savedSettings,
    sleeves,
    rows: [
      dollars('Proposed individual stock reduction', a.retired, b.retired),
      dollars('Modeled tax change', a.tax, b.tax, true),
      dollars('Net realized gain / loss', a.net, b.net, true),
      dollars('Gross gains', a.gross, b.gross),
      dollars('Individual stocks remaining', a.remaining, b.remaining),
      counts('Positions fully exited', a.exits, b.exits),
      counts('Orders', a.orders, b.orders),
      counts('SELL lots', a.lots, b.lots),
    ],
    tax: [
      dollars('Net short-term gain / loss', a.st, b.st, true),
      dollars('Net long-term gain / loss', a.lt, b.lt, true),
      dollars('Gross losses', a.losses, b.losses, true),
      dollars('Gains offset by losses in this basket', a.offset, b.offset),
      dollars('Unused per-plan gross gain limit', a.perPlanGainRoom, b.perPlanGainRoom, true),
      ...(a.transitionGainRoom === '—' && b.transitionGainRoom === '—'
        ? []
        : [
            dollars(
              'Transition gross gain room at planning time',
              a.transitionGainRoom,
              b.transitionGainRoom,
              true,
              false,
            ),
            dollars(
              'Transition modeled tax room at planning time',
              a.transitionTaxRoom,
              b.transitionTaxRoom,
              true,
              false,
            ),
          ]),
    ],
    trading: [
      counts('SELL orders', a.sells, b.sells),
      counts('BUY orders', a.buys, b.buys),
      counts('Positions trimmed', a.trims, b.trims),
      dollars('Sale proceeds', a.proceeds, b.proceeds),
      dollars('Purchases', a.purchases, b.purchases),
      dollars('Cash after', a.cash, b.cash),
      {
        label: 'SELL tickers only in this plan',
        values: [
          onlyTickers(a.sellTickers, b.sellTickers),
          onlyTickers(b.sellTickers, a.sellTickers),
          '—',
        ],
      } satisfies ComparisonRow,
      {
        label: 'BUY tickers only in this plan',
        values: [
          onlyTickers(a.buyTickers, b.buyTickers),
          onlyTickers(b.buyTickers, a.buyTickers),
          '—',
        ],
      } satisfies ComparisonRow,
    ],
    allocation: [
      dollars(
        'Total dollars outside allocation bands',
        leftBandGapUnavailable ? null : a.bandGap,
        rightBandGapUnavailable ? null : b.bandGap,
        false,
        comparableBands,
      ),
      dollars(
        'Cash needed to reach lower bands',
        leftBandGapUnavailable ? null : a.cashNeeded,
        rightBandGapUnavailable ? null : b.cashNeeded,
        false,
        comparableBands,
      ),
    ],
    ivv: dollars(
      'Remaining stock with unknown sector',
      a.unknownSector,
      b.unknownSector,
      false,
      inputs?.matched === true,
    ),
    opening:
      reference || compared
        ? openingAmounts((reference ?? compared)!).map(([label], i) =>
            dollars(
              label[0]!.toUpperCase() + label.slice(1),
              reference ? reportedText(openingAmounts(reference)[i]?.[1]) : null,
              compared ? reportedText(openingAmounts(compared)[i]?.[1]) : null,
            ),
          )
        : [],
  };
}
