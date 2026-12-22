import { renderToString } from '@vue/server-renderer';
import { createSSRApp, effectScope } from 'vue';
import { expect, it } from 'vitest';
import { createSavedPlanReads, useSavedPlans } from '@/composables/useSavedPlans';
import { ApiError } from '@/services/api';
import {
  recommendationComparisonFixtures,
  recommendationPolicyComparisonPlans,
  recommendationReviewFixture,
} from '@/test-utils/recommendation-review-fixture';
import { estimatePreview } from '@/test-utils/transition-fixture';
import type { ActivityEventResponse, OptimizerRecommendationsResponse } from '@/types/api';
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

it('labels the saved-plan subtraction direction and repeats it on narrow measure rows', async () => {
  const pair = comparisonPair().map((plan) => ({
    status: 'confirmed',
    plan,
    expectedRevision: plan.basket_revision,
    candidate: { runId: plan.run_id, createdAt: '2026-04-06T14:48:00Z' },
  }));
  const html = (await renderToString(createSSRApp(SavedPlanComparison, { pair }))).replaceAll(
    /<!--[^>]*-->/g,
    '',
  );
  expect(html).toContain('B − A means B minus the reference, A.');
  expect(html).toContain('A · Reference · 20-order maximum');
  expect(html).toContain('B · Full portfolio');
  const orders = html.match(/>Orders<\/th>.*?<\/tr>/)?.[0];
  expect(orders).toMatch(/A · Reference<\/span>\s*19/);
  expect(orders).toMatch(/B<\/span>\s*46/);
  expect(orders).toMatch(/B − A<\/span>\s*\+27/);
});

it('compares the two proposals without scoring them, using either scope as reference', () => {
  const [smaller, larger] = comparisonPair('7810', '10000');
  const forward = savedPlanMeasures(smaller, larger);
  const reverse = savedPlanMeasures(larger, smaller);
  expect(forward.summary).toContain('$2,190.00 more in individual stock sales');
  expect(forward.summary).toContain('27 more orders');
  expect(reverse.summary).toContain('$2,190.00 less in individual stock sales');
  expect(reverse.summary).toContain('27 fewer orders');
  expect(reverse.share).toBe(forward.share);
  expect(forward.share).toContain(
    '78.1% of Full portfolio’s stock reduction, not of account value',
  );
  for (const [label, lower, upper, plus, minus] of [
    ['Positions fully exited', '7', '15', '+8', '−8'],
    ['Orders', '19', '46', '+27', '−27'],
    ['SELL lots', '92', '155', '+63', '−63'],
    ['SELL orders', '17', '44', '+27', '−27'],
    ['BUY orders', '2', '2', '0', '0'],
  ]) {
    expect(forward.rows.concat(forward.trading).find((row) => row.label === label)?.values).toEqual(
      [lower, upper, plus],
    );
    expect(reverse.rows.concat(reverse.trading).find((row) => row.label === label)?.values).toEqual(
      [upper, lower, minus],
    );
  }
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
  expect(rows.flatMap((row) => row.values).join(' ')).not.toContain(' USD');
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
  expect(frozenPlanComparison(a, { ...b, mode: a.mode })).toMatchObject({
    status: 'Matching',
    scopeOnly: false,
  });
  expect(frozenPlanComparison(a, { ...b, source_checksum: 'other' })).toMatchObject({
    status: 'Different',
    scopeOnly: false,
  });
  expect(
    frozenPlanComparison(a, {
      ...b,
      source_checksum: null,
      input_fingerprint: a.input_fingerprint,
    }),
  ).toMatchObject({ status: 'Unknown', scopeOnly: false });
  expect(frozenPlanComparison(a, { ...b, basket_revision: 2 })).toMatchObject({
    status: 'Adjusted',
    scopeOnly: false,
  });
  expect(
    frozenPlanComparison(a, { ...b, source_checksum: null, policy_revision_id: 'other' }),
  ).toMatchObject({
    status: 'Different',
    reason: expect.stringContaining('policy revision'),
    scopeOnly: false,
  });
  expect(frozenPlanComparison(a, { ...b, proposed_trade_date: '2026-04-07' })).toMatchObject({
    status: 'Unknown',
    reason: expect.stringContaining('proposed trade date'),
    scopeOnly: false,
  });
  expect(
    frozenPlanComparison(a, { ...b, source_generation: 2, source_checksum: 'other' }),
  ).toMatchObject({
    status: 'Different',
    reason: expect.stringContaining('portfolio generation'),
    scopeOnly: false,
  });
  expect(
    frozenPlanComparison(a, {
      ...b,
      frozen_display_context: { ...b.frozen_display_context, transition_revision: 2 },
    }),
  ).toMatchObject({
    status: 'Unknown',
    reason: expect.stringContaining('transition context'),
    scopeOnly: false,
  });
});

it('derives the comparison preview from a common opening book, not a subset of orders', () => {
  const fixtures = recommendationComparisonFixtures();
  expect(fixtures[0]!.portfolio).toEqual(fixtures[1]!.portfolio);
  const sells = fixtures.map(({ run, portfolio }) => {
    const review = allocationReview(run);
    const sells = run.consolidated_legs.filter((leg) => leg.side === 'SELL');
    expect(review.no_trade.direct_usd).toBe(portfolio.portfolio_total_usd);
    const retired = sells.reduce((total, leg) => {
      const holding = portfolio.positions.find(({ ticker }) => ticker === leg.ticker)!;
      expect(Number(leg.shares)).toBeLessThanOrEqual(Number(holding.shares));
      return total + Number(leg.estimated_notional_usd);
    }, 0);
    expect(review.proposed.retired_usd).toBe(String(retired));
    expect(review.proposed.direct_usd).toBe(
      String(Number(portfolio.portfolio_total_usd) - retired),
    );
    return sells.map(({ ticker }) => ticker);
  });
  expect(sells[0]!.some((ticker) => !sells[1]!.includes(ticker))).toBe(true);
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
  async (field) => {
    const [a, b] = comparisonPair();
    if (field === 'opening direct-stock total') allocationReview(b).no_trade.direct_usd = '1785';
    else if (field === 'opening cash') b.cash_before_usd = '0.00001';
    else allocationReview(b).settled_buying_power_usd = '0.00001';
    const confirmed = (plan: OptimizerRecommendationsResponse) => ({
      status: 'confirmed' as const,
      plan,
      expectedRevision: plan.basket_revision,
      candidate: {
        runId: plan.run_id,
        eventId: plan.run_id,
        eventKind: 'production_optimizer_run' as const,
        recordedAt: '2026-04-06T14:48:00Z',
        createdAt: '2026-04-06T14:48:00Z',
        eventRevision: plan.basket_revision,
        eventFingerprint: plan.input_fingerprint,
      },
    });
    const html = await renderToString(
      createSSRApp(SavedPlanComparison, { pair: [confirmed(a), confirmed(b)] }),
    );
    expect(html).toContain(`Reported differences: ${field}.`);
    expect(html).toContain('The opening snapshots differ. Outcome differences are withheld.');
    expect(html).toContain('aria-label="Proposed outcome"');
    expect(savedPlanMeasures(a, b).rows.find(({ label }) => label === 'Orders')?.values).toEqual([
      '19',
      '46',
      '—',
    ]);
    expect(html).not.toContain('not of account value');
    expect(frozenPlanComparison(a, { ...b, source_checksum: null })).toMatchObject({
      status: 'Different',
      reason: expect.stringContaining(field),
      scopeOnly: false,
    });
  },
);

it.each([
  ['stale_optimizer_basket', 409, 'This revision changed. A newer basket was not substituted.'],
  ['run_not_found', 404, 'This plan was removed.'],
] as const)(
  'keeps only the verified result when the paired read returns %s',
  async (code, status, issue) => {
    const [a, b] = comparisonPair();
    const events = [a, b].map((plan, i): ActivityEventResponse => ({
      id: `${i}`,
      status: 'complete',
      event_type: 'production_optimizer_run',
      created_at: `2026-04-06T14:0${i}:00Z`,
      correlation_id: 'synthetic',
      details: { run_id: plan.run_id, input_fingerprint: plan.input_fingerprint },
    }));
    const requests: [string, number | undefined][] = [];
    let changed = false;
    const scope = effectScope();
    const reads = scope.run(() =>
      useSavedPlans(
        {
          activityHistoryRevision: 0,
          savedPlanReads: createSavedPlanReads({
            getActivity: (query) => {
              const items = query?.event_type === 'production_optimizer_run' ? events : [];
              return Promise.resolve({ items, total: items.length, limit: 25, offset: 0 });
            },
            getRecommendations: (id, revision) => {
              requests.push([id, revision]);
              if (changed && id === b.run_id) {
                return Promise.reject(
                  new ApiError(code, 'Revision changed', { basket_revision: 2 }, null, status),
                );
              }
              return Promise.resolve(id === a.run_id ? a : b);
            },
          }),
        },
        () => '/recommendations',
      ),
    )!;
    try {
      await reads.loadRecentSummaries();
      changed = true;
      await reads.loadPair(a.run_id, b.run_id);
      expect(requests.slice(2)).toEqual([
        [a.run_id, 1],
        [b.run_id, 1],
      ]);
      const html = await renderToString(
        createSSRApp(SavedPlanComparison, { pair: reads.comparedPlans.value! }),
      );
      expect(html).toContain('Only the verified result is shown.');
      expect(html).toContain(issue);
      expect(html).toContain('20-order maximum');
      expect(html).not.toContain('B · Full portfolio');
      expect(html).toContain('aria-label="Proposed outcome"');
      expect(html).not.toContain('Swap reference');
    } finally {
      scope.stop();
    }
  },
);

it('shows the different-policy Full portfolio trade-off and reverses the reported amounts', () => {
  const [a, b] = recommendationPolicyComparisonPlans();
  const forward = savedPlanMeasures(a!, b!);
  const reverse = savedPlanMeasures(b!, a!);
  expect(forward.share).toBeNull();
  expect(forward.summary).toContain('$375.00 higher modeled tax');
  expect(reverse.summary).toContain('$375.00 lower modeled tax');
  for (const [label, left, right, plus, minus] of [
    [
      'Proposed individual stock reduction',
      '$32,000.00',
      '$50,000.00',
      '+$18,000.00',
      '−$18,000.00',
    ],
    ['Modeled tax change', '+$150.00', '+$525.00', '+$375.00', '−$375.00'],
    ['Orders', '23', '31', '+8', '−8'],
    ['SELL lots', '64', '91', '+27', '−27'],
  ]) {
    expect(forward.rows.find((row) => row.label === label)?.values).toEqual([left, right, plus]);
    expect(reverse.rows.find((row) => row.label === label)?.values).toEqual([right, left, minus]);
  }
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
  expect(forward.trading.find(({ label }) => label === 'BUY orders')?.values).toEqual([
    '1',
    '1',
    '0',
  ]);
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
  const reverse = savedPlanMeasures(b!, a!);
  expect(forward.inputs).toMatchObject({
    compatible: false,
    matched: false,
    differenceLimit: expect.stringContaining('Conflicting saved targets'),
  });
  expect(forward.summary).toBe('Saved proposal outcomes');
  expect(forward.changedSettings.some(({ label }) => label === 'US equities target')).toBe(false);
  expect(forward.rows[0]?.values).toEqual(['$32,000.00', '$50,000.00', '—']);
  expect(reverse.rows[0]?.values).toEqual(['$50,000.00', '$32,000.00', '—']);
  expect(forward.sleeves.find(({ label }) => label === 'US equities')).toMatchObject({
    values: ['63.60%', '60.00%', '—'],
    detail: [
      ['Conflicting saved targets'],
      expect.arrayContaining(['Target 60.00% · gap 0.00 pp']),
    ],
  });
  expect(reverse.sleeves.find(({ label }) => label === 'US equities')?.detail?.[1]).toEqual([
    'Conflicting saved targets',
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
  for (const [left, right] of [
    [a, b],
    [b, a],
  ] as const) {
    const result = savedPlanMeasures(left, right);
    expect(result.inputs).toMatchObject({ status: 'Unknown', scopeOnly: false, compatible: false });
    expect(result.share).toBeNull();
    expect(result.changedSettings).toEqual([]);
    expect(result.savedSettings.find(({ label }) => label === 'extra target')?.values).toEqual([
      left === a ? '2.00%' : '1.00%',
      right === b ? '1.00%' : '2.00%',
      '—',
    ]);
  }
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
  expect(result.share).toBe(savedPlanMeasures(...comparisonPair()).share);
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
  const [fresh, compared] = comparisonPair();
  const adjusted = savedPlanMeasures(fresh, { ...compared, basket_revision: 2 });
  expect(adjusted.rows.find(({ label }) => label === 'Orders')?.values).toEqual([
    '19',
    '46',
    '+27',
  ]);
  expect(adjusted.share).toBeNull();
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
