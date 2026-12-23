<script setup lang="ts">
import { computed } from 'vue';
import { RouterLink } from 'vue-router';
import BasketScope from '@/components/BasketScope.vue';
import OptimizerOperationNotice from '@/components/OptimizerOperationNotice.vue';
import RecommendationOutcome from '@/components/RecommendationOutcome.vue';
import { Button } from '@/components/ui/button';
import { Card, CardContent, CardHeader } from '@/components/ui/card';
import { useWorkspaceStore } from '@/stores/workspace-store';
import { formatCalendarDate } from '@/utils/date-display';
import { recommendationWarnings, selectableSellGroups } from './recommendations-state';
import { useRecommendationPlan } from './useRecommendationPlan';

const store = useWorkspaceStore();
const {
  currentRun,
  planBusy,
  canReviewPlan,
  showConfirmedMetrics,
  canChangeSelection,
  planTitle,
  planStatus,
  result,
} = useRecommendationPlan(store);
const canAdjust = computed(
  () =>
    canChangeSelection.value &&
    currentRun.value &&
    selectableSellGroups(currentRun.value).length > 0,
);
const warnings = computed(() =>
  currentRun.value && showConfirmedMetrics.value
    ? recommendationWarnings(currentRun.value, { includeFutureSteps: false })
    : [],
);
</script>

<template>
  <OptimizerOperationNotice :result-presented="showConfirmedMetrics" />
  <Card class="min-w-0 gap-3" role="region" aria-labelledby="overview-plan-title">
    <CardHeader class="flex flex-wrap items-center justify-between gap-2">
      <h2 id="overview-plan-title" class="m-0 text-lg font-semibold">
        {{ currentRun ? planTitle : 'Recommendations' }}
      </h2>
      <div v-if="currentRun" class="flex flex-wrap gap-2">
        <Button as-child size="sm">
          <RouterLink to="/recommendations#plan-identity-title">
            {{ canReviewPlan ? 'Review plan' : 'Open Recommendations' }}
          </RouterLink>
        </Button>
        <Button v-if="canAdjust" as-child size="sm" variant="outline">
          <RouterLink to="/recommendations#adjust-plan">Adjust plan</RouterLink>
        </Button>
      </div>
    </CardHeader>
    <CardContent class="grid min-w-0 gap-2 text-sm wrap-anywhere">
      <template v-if="currentRun">
        <template v-if="canReviewPlan">
          <p class="m-0">
            Proposed trade date: {{ formatCalendarDate(currentRun.proposed_trade_date) }}
          </p>
          <BasketScope
            :run="currentRun"
            :hide-counts="!showConfirmedMetrics || Boolean(result?.noPlan)"
          />
        </template>
        <p class="m-0 text-muted-foreground" role="status">{{ planStatus }}</p>
        <template v-if="showConfirmedMetrics">
          <RecommendationOutcome v-if="!result?.noPlan" :run="currentRun" compact />
          <p v-if="result" class="m-0" role="status">{{ result.message }}</p>
          <ul v-if="warnings.length" class="m-0 list-disc pl-5 text-warning">
            <li v-for="warning in warnings" :key="warning">{{ warning }}</li>
          </ul>
        </template>
      </template>
      <p v-else class="m-0 text-muted-foreground" role="status">
        {{
          planBusy || store.workspaceResourceLoadPending || store.actionState.openSavedRun.pending
            ? 'Waiting for a confirmed plan.'
            : 'No plan is open. Start a new plan when ready or open a saved plan from Activity.'
        }}
      </p>
    </CardContent>
  </Card>
</template>
