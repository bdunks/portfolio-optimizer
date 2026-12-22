import { renderToString } from '@vue/server-renderer';
import { createSSRApp, effectScope } from 'vue';
import { expect, it } from 'vitest';
import { createSavedPlanReads, useSavedPlans } from '@/composables/useSavedPlans';
import { ApiError } from '@/services/api';
import { recommendationComparisonFixtures } from '@/test-utils/recommendation-review-fixture';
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
  expect(html).toContain('Full portfolio (B) minus 20-order maximum (A · reference)');
  const orders = html.match(/>Orders<\/th>.*?<\/tr>/)?.[0];
  expect(orders).toMatch(/20-order maximum \(A · reference\)<\/span>\s*19/);
  expect(orders).toMatch(/Full portfolio \(B\)<\/span>\s*46/);
  expect(orders).toMatch(/Difference \(B − A\)<\/span>\s*\+27/);
});

it('compares the two proposals without scoring them, using either scope as reference', () => {
  const [smaller, larger] = comparisonPair('7810', '10000');
  const forward = savedPlanMeasures(smaller, larger);
  const reverse = savedPlanMeasures(larger, smaller);
  expect(forward.summary).toContain(
    'Full portfolio vs 20-order maximum: $2,190.00 more in proposed individual stock sales, with 27 more orders and 63 more SELL lots',
  );
  expect(reverse.summary).toContain(
    '20-order maximum vs Full portfolio: $2,190.00 less in proposed individual stock sales, with 27 fewer orders and 63 fewer SELL lots',
  );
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
    expect(forward.rows.find((row) => row.label === label)?.values).toEqual([lower, upper, plus]);
    expect(reverse.rows.find((row) => row.label === label)?.values).toEqual([upper, lower, minus]);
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
        savedAt: '2026-04-06T14:48:00Z',
        eventRevision: plan.basket_revision,
        eventFingerprint: plan.input_fingerprint,
      },
    });
    const html = await renderToString(
      createSSRApp(SavedPlanComparison, { pair: [confirmed(a), confirmed(b)] }),
    );
    expect(html).toContain('Unknown inputs');
    expect(html).toContain(`Reported differences: ${field}.`);
    expect(html).toContain('Scope-only differences are not shown.');
    expect(html).not.toContain('<table');
    expect(html).not.toContain('not of account value');
    expect(frozenPlanComparison(a, { ...b, source_checksum: null })).toMatchObject({
      status: 'Different',
      reason: expect.stringContaining(field),
      scopeOnly: false,
    });
  },
);

it('withholds differences after a selected pinned revision changes and preserves the verified result', async () => {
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
                new ApiError(
                  'stale_optimizer_basket',
                  'Revision changed',
                  { basket_revision: 2 },
                  null,
                  409,
                ),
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
    expect(html).toContain('Unknown inputs');
    expect(html).toContain('This revision changed. A newer basket was not substituted.');
    expect(html).toContain('20-order maximum');
    expect(html).toContain('open a verified result on its own');
    expect(html).not.toContain('<table');
  } finally {
    scope.stop();
  }
});
