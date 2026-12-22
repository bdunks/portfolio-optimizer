<script setup lang="ts">
import { computed, ref } from 'vue';
import { Button } from '@/components/ui/button';
import { Badge } from '@/components/ui/badge';
import { TableBody, TableCell, TableHead, TableHeader, TableRow } from '@/components/ui/table';
import type { useSavedPlans } from '@/composables/useSavedPlans';
import { formatCalendarDate, formatEasternInstant } from '@/utils/date-display';
import { confirmedPlanScopeLabel } from '@/utils/optimizer-mode';
import {
  hasValidRunLinkage,
  recommendationResult,
  recommendationWarnings,
  reportedRecord,
  reportedText,
} from './recommendations-state';
import { frozenPlanComparison, savedPlanMeasures } from './saved-plan-comparison';

const props = defineProps<{
  pair: NonNullable<ReturnType<typeof useSavedPlans>['comparedPlans']['value']>;
}>();
const reversed = ref(false);
const entries = computed(() => (reversed.value ? [props.pair[1], props.pair[0]] : props.pair));
const plans = computed(() =>
  entries.value.map((entry) => {
    if (entry.status !== 'confirmed') {
      const reason = {
        deleted: 'This plan was removed.',
        superseded: 'This revision changed. A newer basket was not substituted.',
        mismatched: 'The returned identity did not match the selected result.',
        unknown: 'The saved result could not be verified.',
      }[entry.status];
      return { entry, plan: null, reason };
    }
    if (entry.expectedRevision !== entry.plan.basket_revision || !hasValidRunLinkage(entry.plan)) {
      return { entry, plan: null, reason: 'The selected revision could not be verified.' };
    }
    return { entry, plan: entry.plan, reason: null };
  }),
);
const comparison = computed(() => {
  const [reference, compared] = plans.value;
  if (!reference?.plan || !compared?.plan) {
    return {
      status: 'Unknown',
      reason:
        'Both selected revisions could not be confirmed. Only the verified results are shown.',
      measures: null,
    };
  }
  const { status, reason, scopeOnly } = frozenPlanComparison(reference.plan, compared.plan);
  return {
    status,
    reason,
    measures: scopeOnly ? savedPlanMeasures(reference.plan, compared.plan) : null,
  };
});
const headers = computed(() => {
  const [reference, compared] = plans.value;
  const a = reference?.plan ? confirmedPlanScopeLabel[reference.plan.mode] : 'Plan A';
  const b = compared?.plan ? confirmedPlanScopeLabel[compared.plan.mode] : 'Plan B';
  return [`${a} (A · reference)`, `${b} (B)`, 'Difference (B − A)'];
});
</script>

<template>
  <div class="grid min-w-0 gap-4 text-sm wrap-anywhere">
    <div v-if="comparison.measures" class="grid gap-1" aria-live="polite">
      <h3 class="m-0 text-lg font-semibold">{{ comparison.measures.summary }}</h3>
      <p v-if="comparison.measures.share" class="m-0 text-muted-foreground">
        {{ comparison.measures.share }}
      </p>
    </div>
    <div class="flex flex-wrap items-baseline justify-between gap-2 border-y border-border py-2">
      <p class="m-0">
        <Badge as="span" variant="secondary">{{
          comparison.status === 'Adjusted' ? 'Adjusted plan' : `${comparison.status} inputs`
        }}</Badge>
        {{ comparison.reason }}
        <template v-if="!comparison.measures"> Scope-only differences are not shown. </template>
      </p>
      <Button v-if="comparison.measures" size="sm" variant="outline" @click="reversed = !reversed">
        Swap reference
      </Button>
    </div>
    <template v-if="comparison.measures">
      <div class="@container min-w-0">
        <p class="m-0 px-2 pb-2 text-sm font-medium">
          Difference: {{ headers[1] }} minus {{ headers[0] }}.
        </p>
        <table role="table" class="block w-full table-fixed text-sm @min-[42rem]:table">
          <caption class="sr-only">
            Saved plan differences:
            {{
              headers[1]
            }}
            minus
            {{
              headers[0]
            }}.
          </caption>
          <TableHeader
            role="rowgroup"
            class="sr-only @min-[42rem]:not-sr-only @min-[42rem]:table-header-group"
          >
            <TableRow role="row">
              <TableHead role="columnheader" scope="col">Measure</TableHead>
              <TableHead
                v-for="header in headers"
                :key="header"
                role="columnheader"
                scope="col"
                class="h-auto py-2 text-right whitespace-normal"
                >{{ header }}</TableHead
              >
            </TableRow>
          </TableHeader>
          <TableBody role="rowgroup" class="block @min-[42rem]:table-row-group">
            <TableRow
              v-for="row in comparison.measures.rows"
              :key="row.label"
              role="row"
              class="grid grid-cols-2 py-1 tabular-nums @min-[42rem]:table-row"
            >
              <TableHead
                role="rowheader"
                scope="row"
                class="col-span-full h-auto p-2 whitespace-normal"
                >{{ row.label }}</TableHead
              >
              <TableCell
                v-for="(value, index) in row.values"
                :key="index"
                role="cell"
                class="min-w-0 align-top whitespace-normal last:col-span-full last:font-semibold @min-[42rem]:text-right"
              >
                <span
                  aria-hidden="true"
                  class="block text-xs text-muted-foreground @min-[42rem]:hidden"
                  >{{ headers[index] }}</span
                >
                {{ value }}
              </TableCell>
            </TableRow>
          </TableBody>
        </table>
      </div>
      <p class="m-0 text-muted-foreground">
        These are independent proposals, not consecutive batches. Differences do not show shared
        orders or imply either plan contains the other. Matching inputs do not guarantee complete
        exposure data or a complete search.
      </p>
    </template>
    <p v-else class="m-0 text-muted-foreground">
      Choose another plan to return to Recent plans and open a verified result on its own.
    </p>
    <div class="grid min-w-0 gap-3 sm:grid-cols-2">
      <section
        v-for="({ entry, plan, reason }, index) in plans"
        :key="entry.candidate.runId"
        class="grid min-w-0 content-start gap-1 border-t py-3"
      >
        <h3 class="m-0 font-semibold">
          {{ plan ? confirmedPlanScopeLabel[plan.mode] : 'Saved plan unavailable' }}
          · {{ index === 0 ? 'Reference (A)' : 'Compared (B)' }}
        </h3>
        <p class="m-0 text-muted-foreground">
          First saved: {{ formatEasternInstant(entry.candidate.createdAt) }}
        </p>
        <template v-if="plan">
          <p class="m-0">
            Proposed trade date: {{ formatCalendarDate(plan.proposed_trade_date) }} · Revision
            {{ plan.basket_revision }}
          </p>
          <p class="m-0">Frozen portfolio as of: {{ formatEasternInstant(plan.as_of) }}</p>
          <p class="m-0">
            Frozen prices published: {{ formatEasternInstant(plan.prices_updated_at) }}
          </p>
          <p class="m-0">
            Frozen policy revision:
            {{ plan.frozen_display_context?.revision_number ?? plan.policy_revision_id }}
          </p>
          <p class="m-0">
            IVV holdings date:
            {{
              formatCalendarDate(
                reportedText(
                  reportedRecord(plan.optimizer_metrics?.allocation_review)?.ivv_as_of_date,
                ),
              )
            }}
          </p>
          <p v-if="plan.estimated_tax_benefit_usd == null" class="m-0">
            Modeled tax change unavailable{{
              plan.estimated_tax_benefit_status === 'tax_profile_incomplete'
                ? ' (incomplete saved tax profile)'
                : ''
            }}.
          </p>
          <p v-if="recommendationResult(plan)" class="m-0">
            {{ recommendationResult(plan)?.message }}
          </p>
          <p v-if="plan.groups.some((group) => group.wash_history_reviews?.length)" class="m-0">
            Manual wash-history checks are still required; see the individual review.
          </p>
          <ul
            v-if="recommendationWarnings(plan, { includeFutureSteps: false }).length"
            class="m-0 list-disc pl-5"
          >
            <li
              v-for="warning in recommendationWarnings(plan, { includeFutureSteps: false })"
              :key="warning"
            >
              {{ warning }}
            </li>
          </ul>
        </template>
        <p v-else class="m-0">
          Expected revision {{ entry.expectedRevision ?? 'unavailable' }}. {{ reason }}
        </p>
      </section>
    </div>
  </div>
</template>
