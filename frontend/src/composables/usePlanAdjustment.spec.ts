import { effectScope, ref, shallowRef } from 'vue';
import { expect, it, vi } from 'vitest';
import { recommendationReviewFixture } from '@/test-utils/recommendation-review-fixture';
import type { OptimizerRecommendationsResponse } from '@/types/api';
import { usePlanAdjustment } from './usePlanAdjustment';

function setup(
  run: OptimizerRecommendationsResponse = recommendationReviewFixture('shared-buy').run,
) {
  const scope = effectScope();
  const confirmed = shallowRef(run);
  const editable = ref(true);
  const request = vi
    .fn<(selection: { selected_group_ids: string[] }) => Promise<unknown>>()
    .mockResolvedValue(undefined);
  const adjustment = scope.run(() => usePlanAdjustment(confirmed, editable, request))!;
  return { adjustment, confirmed, editable, request, stop: () => scope.stop() };
}

it('keeps edits local, does not submit unchanged choices, and discards on cancel', async () => {
  const { adjustment, confirmed, request, stop } = setup();
  adjustment.begin();
  expect([...adjustment.draft.value!]).toEqual(['review-1', 'review-2']);
  await adjustment.apply();
  adjustment.choose('review-1', false);
  expect(adjustment.changes.value).toBe(1);
  expect(confirmed.value.groups.every((group) => group.selected)).toBe(true);
  expect(confirmed.value.orders_count).toBe(3);
  adjustment.cancel();
  adjustment.begin();
  expect(adjustment.changes.value).toBe(0);
  expect(request).not.toHaveBeenCalled();
  stop();
});

it('applies several edits once, including an explicit empty set for no sales', async () => {
  const { adjustment, request, stop } = setup();
  const response = Promise.withResolvers<void>();
  request.mockReturnValue(response.promise);
  adjustment.begin();
  adjustment.choose('review-1', false);
  adjustment.choose('review-2', false);
  const applying = adjustment.apply();
  await adjustment.apply();
  expect(request.mock.calls).toEqual([[{ selected_group_ids: [] }]]);
  response.resolve();
  await applying;
  stop();
});

it('includes untouched sale groups and restored sales, but never automatic buys, by exact ID', async () => {
  const { run } = recommendationReviewFixture('shared-buy');
  const [group] = run.groups;
  const [buy] = run.consolidated_legs.filter((leg) => leg.side === 'BUY');
  run.groups.push(
    { ...group!, group_id: 'restorable', rank: 3, selected: false, leg_ids: [] },
    { ...group!, group_id: 'cash-buy', rank: 4, leg_ids: [buy!.leg_id] },
  );
  buy!.group_ids.push('cash-buy');
  const { adjustment, request, stop } = setup(run);
  adjustment.begin();
  adjustment.choose('restorable', true);
  adjustment.choose('review-1', false);
  adjustment.choose('cash-buy', false);
  await adjustment.apply();
  expect(request.mock.calls).toEqual([[{ selected_group_ids: ['review-2', 'restorable'] }]]);
  stop();
});

it.each(['revision', 'run', 'eligibility'] as const)(
  'discards the draft when %s changes before Apply',
  async (reason) => {
    const { adjustment, confirmed, editable, request, stop } = setup();
    adjustment.begin();
    adjustment.choose('review-1', false);
    if (reason === 'eligibility') editable.value = false;
    else
      confirmed.value =
        reason === 'run'
          ? { ...confirmed.value, run_id: 'other-run' }
          : { ...confirmed.value, basket_revision: confirmed.value.basket_revision + 1 };
    await adjustment.apply();
    expect(adjustment.draft.value).toBeNull();
    expect(adjustment.discarded.value).toBe(true);
    expect(request).not.toHaveBeenCalled();
    stop();
  },
);

it('leaves verified output and choices unchanged when the request fails', async () => {
  const { adjustment, confirmed, request, stop } = setup();
  const before = structuredClone(confirmed.value);
  request.mockRejectedValue(new Error('Selection rejected'));
  adjustment.begin();
  adjustment.choose('review-1', false);
  await expect(adjustment.apply()).rejects.toThrow('Selection rejected');
  expect(confirmed.value).toEqual(before);
  adjustment.begin();
  expect([...adjustment.draft.value!]).toEqual(['review-1', 'review-2']);
  expect(request).toHaveBeenCalledTimes(1);
  stop();
});
