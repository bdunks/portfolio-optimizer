<template>
  <Alert
    v-if="notices.size"
    variant="info"
    role="region"
    :aria-labelledby="titleId"
    class="rounded-none border-0 border-s-3 border-info bg-transparent py-0 ps-3 pe-0"
  >
    <AlertTitle :id="titleId">Group #{{ group.rank }} · Manual wash history review</AlertTitle>
    <AlertDescription>
      <p class="m-0!">
        Informational planning check. Missing history does not establish wash-sale clearance.
      </p>
      <ul class="mt-2 mb-0 grid list-disc gap-2 pl-5">
        <li
          v-for="[key, { review, lotIds }] in notices"
          :key="key"
          class="[overflow-wrap:anywhere]"
        >
          <strong>{{ review.ticker }} {{ review.side === 'SELL' ? 'loss SELL' : 'BUY' }}</strong>
          <template v-if="review.side === 'SELL'"> · Lots: {{ [...lotIds].join(', ') }}</template>
          <br />Order reference: {{ review.leg_id }} <br />Proposed trade date:
          {{ review.proposed_trade_date }} <br />Verified coverage:
          {{ formatWashHistoryInterval(review.verified_interval) }} <br />Uncovered dates:
          {{ formatWashHistoryMissingIntervals(review.missing_intervals) }}
          <br />{{ review.verification_instruction }}
        </li>
      </ul>
    </AlertDescription>
  </Alert>
</template>

<script setup lang="ts">
import { computed, useId } from 'vue';
import { Alert, AlertDescription, AlertTitle } from '@/components/ui/alert';
import {
  formatWashHistoryInterval,
  formatWashHistoryMissingIntervals,
  washHistoryEvidence,
} from '@/pages/recommendations-state';
import type { RecommendationGroupResponse, WashHistoryReviewResponse } from '@/types/api';

const props = defineProps<{ group: RecommendationGroupResponse }>();
const titleId = useId();

const notices = computed(() => {
  const byEvidence = new Map<string, { review: WashHistoryReviewResponse; lotIds: Set<string> }>();
  for (const review of props.group.wash_history_reviews ?? []) {
    const key = JSON.stringify(washHistoryEvidence(review));
    const existing = byEvidence.get(key);
    if (existing) {
      for (const lotId of review.broker_lot_ids) existing.lotIds.add(lotId);
    } else {
      byEvidence.set(key, { review, lotIds: new Set(review.broker_lot_ids) });
    }
  }
  return byEvidence;
});
</script>
