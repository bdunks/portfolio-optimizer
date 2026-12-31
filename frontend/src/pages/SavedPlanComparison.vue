<script setup lang="ts">
import { computed, ref } from 'vue';
import { Button } from '@/components/ui/button';
import type { useSavedPlans } from '@/composables/useSavedPlans';
import { formatCalendarDate, formatEasternInstant } from '@/utils/date-display';
import { confirmedPlanScopeLabel } from '@/utils/optimizer-mode';
import { grossLimitStatus } from '@/utils/transition-display';
import {
  compareReportedUsd,
  hasValidRunLinkage,
  recommendationResult,
  recommendationWarnings,
  reportedRecord,
  reportedText,
} from './recommendations-state';
import { savedPlanMeasures } from './saved-plan-comparison';
import SavedPlanMeasureTable from './SavedPlanMeasureTable.vue';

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
      return { entry, plan: null, reason, cautions: [] };
    }
    const plan = entry.plan;
    if (
      entry.candidate.runId !== plan.run_id ||
      entry.expectedRevision !== plan.basket_revision ||
      !hasValidRunLinkage(plan)
    ) {
      return {
        entry,
        plan: null,
        reason: 'The selected revision could not be verified.',
        cautions: [],
      };
    }
    const result = recommendationResult(plan);
    const protection = reportedText(
      reportedRecord(plan.optimizer_metrics?.allocation_review)?.protection,
    );
    const cautions = recommendationWarnings(plan, { includeFutureSteps: false }).map((warning) =>
      warning.startsWith('The optimizer returned an additional warning.')
        ? 'Additional optimizer warnings are in Saved assumptions and sources.'
        : warning,
    );
    if (result) cautions.unshift(result.message);
    if (
      plan.estimated_tax_benefit_usd == null &&
      plan.estimated_tax_benefit_status !== 'tax_profile_incomplete'
    )
      cautions.push('Modeled tax change unavailable.');
    if (
      plan.estimated_tax_benefit_status === 'tax_profile_incomplete' &&
      !cautions.some((warning) => warning.includes('Tax rates are incomplete'))
    ) {
      cautions.push('Modeled tax change unavailable: the saved tax profile is incomplete.');
    }
    if (plan.groups.some((group) => group.wash_history_reviews?.length)) {
      cautions.push('Manual wash-history checks are still required; see the individual review.');
    }
    if (
      plan.consolidated_legs.some(
        (leg) => leg.selected && leg.side === 'BUY' && leg.dependencies.length,
      )
    ) {
      cautions.push('Check settlement before buying with sale proceeds.');
    }
    const budget = plan.frozen_display_context?.provisional_transition;
    if (budget) {
      const limit = grossLimitStatus(budget);
      if (limit) cautions.push(`At planning time: ${limit}.`);
      if (compareReportedUsd(budget.remaining_cumulative_tax_usd, '0') === -1) {
        cautions.push(
          'The frozen transition estimate was over its cumulative modeled tax ceiling.',
        );
      }
    }
    return { entry, plan, reason: null, protection, cautions: [...new Set(cautions)] };
  }),
);
const report = computed(() =>
  savedPlanMeasures(
    plans.value[0]?.plan ?? null,
    plans.value[1]?.plan ?? null,
    entries.value.some((entry) => Boolean(entry.candidate.original)),
  ),
);
const hasResult = computed(() => plans.value.some(({ plan }) => plan !== null));
const sharedCautions = computed<string[]>(() => {
  const [a, b] = plans.value;
  return a?.cautions.filter((caution) => b?.cautions.some((other) => other === caution)) ?? [];
});
const cautionsBySide = computed(() =>
  plans.value.map(({ entry, cautions }) => ({
    entry,
    cautions: cautions.filter((caution) => !sharedCautions.value.includes(caution)),
  })),
);
const differentPolicy = computed(() => {
  const [a, b] = plans.value;
  return (
    !!a?.plan?.policy_revision_id &&
    !!b?.plan?.policy_revision_id &&
    a.plan.policy_revision_id !== b.plan.policy_revision_id
  );
});
const sections = computed(() => [
  {
    title: 'Tax and realized gains',
    label: 'Tax breakdown',
    rows: report.value.tax,
    note: 'Gross gains are before offsets. A realized loss is not automatically a tax saving. Transition room is as saved at planning time, not current headroom.',
  },
  {
    title: 'Orders and cash',
    label: 'Trading activity',
    rows: report.value.trading,
    note: 'A ticker in both plans can have different quantities or lots. These are not consecutive batches.',
  },
]);
</script>

<template>
  <div class="@container grid min-w-0 gap-4 text-sm wrap-anywhere">
    <div class="flex flex-wrap items-start justify-between gap-3">
      <div class="grid min-w-0 basis-full @min-[32rem]:flex-1 grid-cols-2 gap-3" aria-live="polite">
        <section
          v-for="({ entry, plan, reason }, index) in plans"
          :key="entry.candidate.runId"
          class="grid min-w-0 content-start gap-1"
        >
          <h3 class="m-0 font-semibold">
            {{ index === 0 ? 'A · Reference' : 'B' }} ·
            {{ plan ? confirmedPlanScopeLabel[plan.mode] : 'Revision unavailable' }}
          </h3>
          <p class="m-0 text-xs text-muted-foreground">
            First saved: {{ formatEasternInstant(entry.candidate.createdAt) }}<br />
            Revision {{ plan?.basket_revision ?? entry.expectedRevision ?? 'unavailable'
            }}{{ plan && plan.basket_revision > 1 ? ' · Adjusted selection' : '' }}
          </p>
          <p v-if="reason" class="m-0">{{ reason }} Choose another plan to reselect.</p>
        </section>
      </div>
      <Button
        v-if="report.inputs"
        type="button"
        size="sm"
        variant="outline"
        @click="reversed = !reversed"
      >
        Swap reference
      </Button>
    </div>

    <template v-if="hasResult">
      <div class="grid gap-1" aria-live="polite">
        <h3 class="m-0 text-lg font-semibold">{{ report.summary }}</h3>
        <p v-if="report.share" class="m-0">{{ report.share }}</p>
        <p v-if="report.inputs?.scopeOnly" class="m-0 text-muted-foreground">
          {{ report.inputs.reason }}
        </p>
        <p v-else-if="report.inputs?.differenceLimit" class="m-0">
          {{ report.inputs.differenceLimit }}
        </p>
        <p v-else-if="!report.inputs" class="m-0">
          Only the verified result is shown. No differences are available.
        </p>
        <p v-if="differentPolicy" class="m-0 font-medium">Different saved policy revisions.</p>
        <p class="m-0 text-muted-foreground">
          B − A means B minus the reference, A. Differences describe independent proposals, not the
          effect of changing one input or a new trade list.
        </p>
      </div>
      <SavedPlanMeasureTable
        v-if="report.changedSettings.length"
        label="Changed saved settings"
        :rows="report.changedSettings"
        class="border-y"
      />
      <div
        v-if="plans.some(({ cautions }) => cautions.length)"
        class="grid gap-2 border-l-2 border-warning pl-3"
      >
        <p v-if="sharedCautions.length" class="m-0">
          <strong>Both plans:</strong> {{ sharedCautions.join(' ') }}
        </p>
        <div
          v-for="({ cautions, entry }, index) in cautionsBySide"
          v-show="cautions.length"
          :key="entry.candidate.runId"
        >
          <p class="m-0">
            <strong>{{ index === 0 ? 'A' : 'B' }}:</strong> {{ cautions.join(' ') }}
          </p>
        </div>
      </div>
      <SavedPlanMeasureTable label="Proposed outcome" :rows="report.rows" class="border-y" />
      <p class="m-0 text-muted-foreground">
        Positive modeled tax change means added tax; negative means a modeled saving.
      </p>
      <div class="flex min-w-0 flex-col">
        <details v-for="section in sections" :key="section.title" class="analysis-disclosure">
          <summary>{{ section.title }}</summary>
          <div class="mt-2 grid min-w-0 gap-2">
            <SavedPlanMeasureTable :label="section.label" :rows="section.rows" />
            <p class="m-0 text-muted-foreground">{{ section.note }}</p>
          </div>
        </details>
        <details class="analysis-disclosure">
          <summary>Allocation after trades</summary>
          <div class="mt-2 grid min-w-0 gap-3">
            <p class="m-0 text-muted-foreground">
              Each gap uses that plan’s own target. B − A compares proposed weights, not gaps to
              different targets. Band totals are not subtracted when targets or bands cannot be
              matched.
            </p>
            <SavedPlanMeasureTable
              v-if="report.sleeves.length"
              label="Proposed sleeve weights"
              :rows="report.sleeves"
            />
            <p v-else class="m-0">Saved sleeve weights are unavailable.</p>
            <SavedPlanMeasureTable label="Allocation dollar gaps" :rows="report.allocation" />
            <h4 class="m-0 font-semibold">IVV coverage (remaining individual stocks only)</h4>
            <SavedPlanMeasureTable label="IVV coverage" :rows="[report.ivv]" />
            <p class="m-0 text-muted-foreground">
              IVV evidence does not determine the sleeve weights.
            </p>
          </div>
        </details>
        <details class="analysis-disclosure">
          <summary>Saved assumptions and sources</summary>
          <div class="mt-2 grid min-w-0 gap-3">
            <p v-if="report.inputs && !report.inputs.scopeOnly" class="m-0">
              {{ report.inputs.reason }}
            </p>
            <SavedPlanMeasureTable
              v-if="report.savedSettings.length"
              label="Other saved settings"
              :rows="report.savedSettings"
            />
            <SavedPlanMeasureTable label="Opening amounts" :rows="report.opening" />
            <div class="grid min-w-0 gap-3 sm:grid-cols-2">
              <section
                v-for="({ entry, plan, protection }, index) in plans"
                :key="entry.candidate.runId"
                class="grid min-w-0 content-start gap-1 border-t py-2"
              >
                <h4 class="m-0 font-semibold">
                  {{ index === 0 ? 'A · Reference' : 'B' }} · Saved evidence
                </h4>
                <template v-if="plan">
                  <p class="m-0">
                    Proposed date: {{ formatCalendarDate(plan.proposed_trade_date) }}
                  </p>
                  <p class="m-0">Portfolio as of: {{ formatEasternInstant(plan.as_of) }}</p>
                  <p class="m-0">
                    Prices published: {{ formatEasternInstant(plan.prices_updated_at) }}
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
                  <p v-if="plan.basket_revision > 1" class="m-0">
                    Recalculated for a fixed selection of SELL lots, not planned fresh for this
                    scope.
                  </p>
                  <p class="m-0">
                    Policy revision:
                    {{ plan.frozen_display_context?.revision_number ?? 'Unavailable' }} ({{
                      plan.policy_revision_id
                    }})
                  </p>
                  <p class="m-0">
                    Run ID: {{ plan.run_id }} · Portfolio generation: {{ plan.source_generation }}
                  </p>
                  <p class="m-0">Optimizer version: {{ plan.solver_version }}</p>
                  <p class="m-0">Source identity: {{ plan.source_checksum || 'Unavailable' }}</p>
                  <p v-if="protection" class="m-0">{{ protection }}</p>
                  <p v-if="plan.warnings.length" class="m-0">
                    Saved optimizer warnings: {{ plan.warnings.join('; ') }}
                  </p>
                </template>
                <p v-else class="m-0">Unavailable</p>
              </section>
            </div>
          </div>
        </details>
      </div>
    </template>
  </div>
</template>
