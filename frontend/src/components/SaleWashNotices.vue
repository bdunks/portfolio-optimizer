<template>
  <ul v-if="notices.size" class="my-2 grid list-none gap-2 p-0 text-xs wrap-anywhere">
    <li
      v-for="[key, notice] in notices"
      :key="key"
      class="border-s-2 ps-2"
      :class="kind === 'blocking' ? 'border-negative text-negative' : 'border-warning text-warning'"
    >
      <component :is="kind === 'blocking' ? 'details' : 'div'">
        <summary v-if="kind === 'blocking'" class="cursor-pointer font-semibold">
          Blocking wash-sale evidence reported · {{ notice.lotIds.size }}
          {{ notice.lotIds.size === 1 ? 'lot' : 'lots' }}
        </summary>
        <p v-else class="m-0 font-semibold">
          Conditional repurchase restriction · {{ notice.lotIds.size }}
          {{ notice.lotIds.size === 1 ? 'lot' : 'lots' }}
        </p>
        <p v-if="kind === 'blocking'" class="mt-1 mb-0">
          The frozen assessment reported a blocker, not a manual history check.
        </p>
        <p v-else class="mt-1 mb-0">
          Only if this proposed sale is executed: avoid buying {{ leg.ticker }} through
          {{ notice.through }}. Next eligible purchase date under this restriction:
          {{ notice.next }}.
        </p>
        <p class="mt-1 mb-0">Affected SELL lots: {{ [...notice.lotIds].join(', ') }}</p>
        <p v-if="notice.reasons.length" class="mt-1 mb-0">
          Reported reasons: {{ notice.reasons.join(', ') }}
        </p>
        <p v-if="notice.conflicts.length" class="mt-1 mb-0">
          Conflicting transaction references: {{ notice.conflicts.join(', ') }}
        </p>
      </component>
    </li>
  </ul>
</template>

<script setup lang="ts">
import { computed } from 'vue';
import { reportedRecord, reportedText, washHistoryEvidence } from '@/pages/recommendations-state';
import type {
  JSONValue,
  OptimizerRecommendationsResponse,
  RecommendationLegResponse,
} from '@/types/api';

const props = defineProps<{
  leg: RecommendationLegResponse;
  run: OptimizerRecommendationsResponse;
  kind: 'blocking' | 'conditional';
}>();
const notices = computed(() => {
  const groups = new Map<
    string,
    {
      lotIds: Set<string>;
      through: string | undefined;
      next: string | undefined;
      reasons: string[];
      conflicts: string[];
    }
  >();
  const rows = props.run.optimizer_metrics?.sale_wash_assessments;
  const ticker = props.leg.ticker?.toUpperCase();
  if (!ticker || !Array.isArray(rows)) return groups;
  const selectedIds = new Set(
    (props.leg.selected_lots ?? []).filter((lot) => lot.selected).map((lot) => lot.broker_lot_id),
  );
  const history = props.run.groups
    .filter((group) => props.leg.group_ids.includes(group.group_id))
    .flatMap((group) =>
      (group.wash_history_reviews ?? [])
        .filter(
          (item) =>
            item.leg_id === props.leg.leg_id &&
            item.side === 'SELL' &&
            item.ticker.toUpperCase() === ticker,
        )
        .map((item) => ({
          item,
          key: JSON.stringify([group.group_id, washHistoryEvidence(item)]),
        })),
    );
  for (const raw of rows) {
    const row = reportedRecord(raw);
    const id = reportedText(row?.broker_lot_id);
    if (!row || !id || !selectedIds.has(id) || reportedText(row.ticker)?.toUpperCase() !== ticker)
      continue;
    const through = reportedText(row.no_buy_through);
    const next = reportedText(row.next_eligible_purchase_date);
    const reasons = strings(row.blocking_reasons);
    const conflicts = strings(row.conflicting_transaction_keys);
    const blocked = row.planning_eligible === false || reasons.length > 0 || conflicts.length > 0;
    if (blocked !== (props.kind === 'blocking') || (!blocked && (!through || !next))) continue;
    // Keep source and assessment evidence distinct even for matching date labels.
    const evidence = Object.keys(row)
      .filter((key) => key !== 'broker_lot_id' && key !== 'ticker')
      .sort()
      .map((key) => [key, row[key]]);
    const reviews = [
      ...new Set(
        history.filter(({ item }) => item.broker_lot_ids.includes(id)).map(({ key }) => key),
      ),
    ].sort();
    const key = JSON.stringify([evidence, reviews]);
    const existing = groups.get(key);
    if (existing) existing.lotIds.add(id);
    else groups.set(key, { lotIds: new Set([id]), through, next, reasons, conflicts });
  }
  return groups;
});

function strings(value: JSONValue | undefined): string[] {
  return Array.isArray(value)
    ? value.filter((part): part is string => typeof part === 'string')
    : [];
}
</script>
