import { renderToString } from '@vue/server-renderer';
import { createSSRApp } from 'vue';
import { expect, it } from 'vitest';
import {
  recommendationComparisonFixtures,
  recommendationPolicyComparisonPlans,
  recommendationReviewFixture,
} from '@/test-utils/recommendation-review-fixture';
import { estimatePreview } from '@/test-utils/transition-fixture';
import type { OptimizerRecommendationsResponse } from '@/types/api';
import SavedPlanComparison from './SavedPlanComparison.vue';
import { frozenPlanComparison, savedPlanMeasures } from './saved-plan-comparison';

function allocationReview(run: OptimizerRecommendationsResponse) {
  return run.optimizer_metrics!.allocation_review as {
    no_trade: { direct_usd: string | null };
    proposed: { retired_usd: string | null; direct_usd: string };
    settled_buying_power_usd: string | null;
  };
}

function comparisonPair(smaller?: string | null, larger?: string | null) {
  return recommendationComparisonFixtures().map(({ run }, i) => {
    const amount = i === 0 ? smaller : larger;
    if (amount !== undefined) allocationReview(run).proposed.retired_usd = amount;
    return run;
  }) as [OptimizerRecommendationsResponse, OptimizerRecommendationsResponse];
}

it('compares the two proposals without scoring them, using either scope as reference', () => {
  const [smaller, larger] = comparisonPair('7810', '10000');
  const forward = savedPlanMeasures(smaller, larger);
  const reverse = savedPlanMeasures(larger, smaller);
  expect(reverse.share).toBe(forward.share);
  expect(forward.share).toContain('78.1%');
  expect(forward.rows.find((row) => row.label === 'SELL lots')?.values).toEqual([
    '92',
    '155',
    '+63',
  ]);
  expect(reverse.rows.find((row) => row.label === 'SELL lots')?.values[2]).toBe('−63');
});

it('computes dollar differences before rounding, with exact decimal and rational inputs', () => {
  const [reference, compared] = comparisonPair('9007199254740992.003', '9007199254740992014/1000');
  compared.estimated_tax_benefit_usd = '-0.021';
  const { rows } = savedPlanMeasures(reference, compared);
  expect(rows.find((row) => row.label === 'Proposed individual stock reduction')?.values[2]).toBe(
    '≈ +$0.01',
  );
  expect(rows.find((row) => row.label.startsWith('Modeled tax change'))?.values).toEqual([
    '$0.00',
    '≈ +$0.02',
    '≈ +$0.02',
  ]);
});

it('does not substitute zero for missing inputs or show a ratio with a zero denominator', () => {
  const [reference, compared] = comparisonPair(null, '10000');
  reference.estimated_tax_benefit_usd = null;
  const missing = savedPlanMeasures(reference, compared);
  expect(missing.share).toBeNull();
  expect(
    missing.rows.find((row) => row.label === 'Proposed individual stock reduction')?.values,
  ).toEqual(['Unavailable', '$10,000.00', 'Unavailable']);
  expect(missing.rows.find((row) => row.label.startsWith('Modeled tax change'))?.values).toEqual([
    'Unavailable',
    '$0.00',
    'Unavailable',
  ]);
  expect(savedPlanMeasures(...comparisonPair('0', '0')).share).toBeNull();
});

it('uses only frozen source evidence, not scope fingerprints or post-trade exposure outcomes', () => {
  const [a, b] = comparisonPair();
  b.warnings.push(
    'IVV comparison is partial. Stocks with unknown sectors still count in the total.',
  );
  expect(frozenPlanComparison(a, b)).toMatchObject({ status: 'Matching', scopeOnly: true });
  const check = (change: Partial<OptimizerRecommendationsResponse>, status: string) =>
    expect(frozenPlanComparison(a, { ...b, ...change })).toMatchObject({
      status,
      scopeOnly: false,
    });
  check({ mode: a.mode }, 'Matching');
  check({ source_checksum: 'other' }, 'Different');
  check({ source_checksum: null, input_fingerprint: a.input_fingerprint }, 'Unknown');
  check({ basket_revision: 2 }, 'Adjusted');
  check({ source_checksum: null, policy_revision_id: 'other' }, 'Different');
  check({ proposed_trade_date: '2026-04-07' }, 'Unknown');
  check({ source_generation: 2, source_checksum: 'other' }, 'Different');
  check(
    { frozen_display_context: { ...b.frozen_display_context, transition_revision: 2 } },
    'Unknown',
  );
});

it('accepts numerically equal opening amounts and does not treat missing evidence as zero', () => {
  const [a, b] = comparisonPair();
  const opening = allocationReview(a).no_trade.direct_usd;
  allocationReview(b).no_trade.direct_usd = `${opening}.000`;
  b.cash_before_usd = '0.00';
  allocationReview(b).settled_buying_power_usd = '0.000';
  expect(frozenPlanComparison(a, b)).toMatchObject({ status: 'Matching', scopeOnly: true });
  allocationReview(a).no_trade.direct_usd = null;
  allocationReview(b).no_trade.direct_usd = '1';
  expect(frozenPlanComparison(a, b)).toMatchObject({ status: 'Matching', scopeOnly: true });
});

it.each(['opening direct-stock total', 'opening cash', 'settled buying power'])(
  'withholds scope differences and ratios when %s contradicts matching source identity',
  (field) => {
    const [a, b] = comparisonPair();
    if (field === 'opening direct-stock total') allocationReview(b).no_trade.direct_usd = '1785';
    else if (field === 'opening cash') b.cash_before_usd = '0.00001';
    else allocationReview(b).settled_buying_power_usd = '0.00001';
    const result = savedPlanMeasures(a, b);
    expect(result.inputs).toMatchObject({
      compatible: false,
      reason: expect.stringContaining(field),
    });
    expect(result.share).toBeNull();
    expect(result.rows.find(({ label }) => label === 'Orders')?.values).toEqual(['19', '46', '—']);
  },
);

it.each(['superseded', 'deleted'])(
  'shows only the verified plan if its peer is %s',
  async (status) => {
    const [plan, other] = comparisonPair();
    const pair = [
      {
        status: 'confirmed',
        plan,
        expectedRevision: plan.basket_revision,
        candidate: { runId: plan.run_id },
      },
      { status, expectedRevision: other.basket_revision, candidate: { runId: other.run_id } },
    ];
    const html = await renderToString(createSSRApp(SavedPlanComparison, { pair }));
    expect(html).toContain('20-order maximum');
    expect(html).not.toContain('Full portfolio');
    expect(html).not.toContain('Swap reference');
  },
);

it('shows the different-policy Full portfolio trade-off and reverses the reported amounts', () => {
  const [a, b] = recommendationPolicyComparisonPlans();
  const forward = savedPlanMeasures(a!, b!);
  const reverse = savedPlanMeasures(b!, a!);
  expect(forward.share).toBeNull();
  expect(forward.rows.find(({ label }) => label === 'Modeled tax change')?.values).toEqual([
    '+$150.00',
    '+$525.00',
    '+$375.00',
  ]);
  expect(reverse.rows.find(({ label }) => label === 'Modeled tax change')?.values[2]).toBe(
    '−$375.00',
  );
  expect(forward.changedSettings.map(({ label, values }) => [label, values])).toEqual([
    ['Gross gain limit', ['$4,500.00', '$8,000.00', '+$3,500.00']],
  ]);
  expect(forward.tax.find(({ label }) => label === 'Gross losses')?.values).toEqual([
    '−$3,200.00',
    '−$4,000.00',
    '−$800.00',
  ]);
  expect(
    forward.tax.find(({ label }) => label === 'Unused per-plan gross gain limit')?.values,
  ).toEqual(['+$300.00', '+$500.00', '+$200.00']);
  expect(forward.sleeves.find(({ label }) => label === 'US equities')).toMatchObject({
    values: ['63.60%', '60.00%', '−3.60 pp'],
    detail: [
      expect.arrayContaining(['Target 60.00% · gap +3.60 pp', 'Above band']),
      expect.arrayContaining(['Within band']),
    ],
  });
});

it('uses each saved sleeve target and does not subtract dollar gaps defined by different targets', () => {
  const [a, b] = recommendationPolicyComparisonPlans();
  b!.frozen_display_context.sleeves!.find((sleeve) => sleeve.sleeve_key === 'us')!.target_pct =
    '59';
  b!.portfolio_effects!.allocation.target!.sleeve_weights_pct.us = '59';
  const result = savedPlanMeasures(a!, b!);
  expect(
    result.changedSettings.find(({ label }) => label === 'US equities target')?.values,
  ).toEqual(['60.00%', '59.00%', '−1.00 pp']);
  expect(result.sleeves.find(({ label }) => label === 'US equities')?.detail?.[1]).toContain(
    'Target 59.00% · gap +1.00 pp',
  );
  expect(result.allocation[0]?.values).toEqual(['$16,000.00', '$0.00', '—']);
});

it('keeps confirmed outcomes but withholds unsupported targets and gaps when a plan contradicts itself', () => {
  const [a, b] = recommendationPolicyComparisonPlans();
  a!.portfolio_effects!.allocation.target!.sleeve_weights_pct.us = '59';
  const forward = savedPlanMeasures(a!, b!);
  expect(forward.inputs?.compatible).toBe(false);
  expect(forward.changedSettings.some(({ label }) => label === 'US equities target')).toBe(false);
  expect(forward.rows[0]?.values).toEqual(['$32,000.00', '$50,000.00', '—']);
  expect(forward.sleeves.find(({ label }) => label === 'US equities')?.values).toEqual([
    '63.60%',
    '60.00%',
    '—',
  ]);
  expect(forward.allocation[0]?.values).toEqual(['Unavailable', '$0.00', '—']);
});

it('does not treat conflicting target-only sleeve keys as changed policy when the source matches', () => {
  const [a, b] = comparisonPair();
  b.portfolio_effects = {
    allocation: { current: null, proposed: null, target: { sleeve_weights_pct: { extra: '1' } } },
    us_transition: null,
  };
  const missing = savedPlanMeasures(a, b);
  expect(missing.inputs).toMatchObject({ scopeOnly: true, compatible: true });
  expect(missing.savedSettings.find(({ label }) => label === 'extra target')?.values).toEqual([
    'Not provided',
    '1.00%',
    '—',
  ]);
  a.portfolio_effects = {
    allocation: { current: null, proposed: null, target: { sleeve_weights_pct: { extra: '2' } } },
    us_transition: null,
  };
  const result = savedPlanMeasures(a, b);
  expect(result.inputs).toMatchObject({ status: 'Unknown', scopeOnly: false, compatible: false });
  expect(result.share).toBeNull();
  expect(result.changedSettings).toEqual([]);
  expect(result.savedSettings.find(({ label }) => label === 'extra target')?.values).toEqual([
    '2.00%',
    '1.00%',
    '—',
  ]);
});

it('matches equivalent targets by sleeve key across frozen policy and allocation', () => {
  const [a, b] = comparisonPair();
  b.frozen_display_context.sleeves = b.frozen_display_context.sleeves!.toReversed();
  b.frozen_display_context.sleeves.find(({ sleeve_key }) => sleeve_key === 'us')!.target_pct =
    '60.00';
  b.portfolio_effects = {
    allocation: { current: null, proposed: null, target: { sleeve_weights_pct: { us: '60.0' } } },
    us_transition: null,
  };
  const result = savedPlanMeasures(a, b);
  expect(result.inputs).toMatchObject({ status: 'Matching', scopeOnly: true, compatible: true });
  expect(result.changedSettings).toEqual([]);
  expect(result.share).not.toBeNull();
});
it('withholds unsupported differences without inventing settings or hiding a shared BUY count', () => {
  const a = recommendationReviewFixture('shared-buy').run;
  const b = { ...a, run_id: 'different', basket_revision: 2, policy_revision_id: 'other' };
  const result = savedPlanMeasures(a, b);
  expect(result.changedSettings).toEqual([]);
  expect(result.share).toBeNull();
  expect(result.trading.find(({ label }) => label === 'BUY orders')?.values).toEqual([
    '1',
    '1',
    '—',
  ]);
});

it('distinguishes unavailable frozen tax room from an uncapped transition', () => {
  const [a, b] = comparisonPair();
  a.frozen_display_context.provisional_transition = estimatePreview.before;
  b.frozen_display_context.provisional_transition = {
    ...estimatePreview.before,
    effective_cumulative_tax_cap_usd: null,
  };
  b.source_checksum = 'other-transition-assumptions';
  const result = savedPlanMeasures(a, b);
  expect(
    result.changedSettings.find(({ label }) => label === 'Effective transition modeled tax ceiling')
      ?.values,
  ).toEqual(['$0.00', 'Uncapped', '—']);
  expect(
    result.tax.find(({ label }) => label === 'Transition modeled tax room at planning time')
      ?.values,
  ).toEqual(['Unavailable', 'Uncapped', '—']);
});
