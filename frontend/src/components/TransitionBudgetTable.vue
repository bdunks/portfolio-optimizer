<script setup lang="ts">
import { computed } from 'vue';
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from '@/components/ui/table';
import type { TransitionBudgetResponse, TransitionEstimatePreviewResponse } from '@/types/api';
import { formatUsdDetail } from '@/utils/display-values';
import { grossLimitStatus, transitionUsd } from '@/utils/transition-display';

const props = defineProps<{
  budget: TransitionBudgetResponse;
  preview?: TransitionEstimatePreviewResponse;
}>();
const columns = computed(() => [
  { label: 'Counted to date', budget: props.budget, totals: props.budget.budget.counted },
  ...(props.preview
    ? [
        { label: 'Proposed basket', budget: null, totals: props.preview.proposed },
        {
          label: 'Combined if counted',
          budget: props.preview.projected_after,
          totals: props.preview.projected_after.budget.counted,
        },
      ]
    : []),
]);
</script>

<template>
  <Table
    tabindex="0"
    role="region"
    aria-label="Provisional transition budget"
    class="text-sm tabular-nums"
  >
    <caption class="sr-only">
      Provisional planning estimates, not actual YTD
    </caption>
    <TableHeader>
      <TableRow>
        <TableHead scope="col">Planning estimate</TableHead>
        <TableHead v-for="column in columns" :key="column.label" scope="col">{{
          column.label
        }}</TableHead>
      </TableRow>
    </TableHeader>
    <TableBody>
      <TableRow
        v-for="[field, label] in [
          ['gross_gain_usd', 'Gross positive lot gains'],
          ['realized_st_usd', 'Signed short-term P/L'],
          ['realized_lt_usd', 'Signed long-term P/L'],
        ] as const"
        :key="field"
      >
        <TableHead scope="row">{{ label }}</TableHead>
        <TableCell v-for="column in columns" :key="column.label">{{
          formatUsdDetail(column.totals[field], undefined, field !== 'gross_gain_usd')
        }}</TableCell>
      </TableRow>
      <TableRow>
        <TableHead scope="row">Modeled tax cost</TableHead>
        <TableCell v-for="column in columns" :key="column.label">
          <template v-if="column.budget"
            >{{ transitionUsd(column.budget.counted_cumulative_tax_usd) }} cumulative</template
          >
          <template v-else-if="preview"
            >{{ transitionUsd(preview.incremental_tax_cost_usd) }} incremental</template
          >
        </TableCell>
      </TableRow>
      <TableRow>
        <TableHead scope="row">Remaining gross gain limit</TableHead>
        <TableCell v-for="column in columns" :key="column.label">
          {{
            column.budget
              ? transitionUsd(
                  column.budget.remaining_gain_budget_usd,
                  column.budget.effective_gain_cap_usd === null ? 'Uncapped' : 'Unavailable',
                )
              : 'Not applicable'
          }}
          <div v-if="column.budget">{{ grossLimitStatus(column.budget) }}</div>
        </TableCell>
      </TableRow>
      <TableRow>
        <TableHead scope="row">Remaining cumulative tax limit</TableHead>
        <TableCell v-for="column in columns" :key="column.label">
          {{
            column.budget
              ? transitionUsd(
                  column.budget.remaining_cumulative_tax_usd,
                  column.budget.effective_cumulative_tax_cap_usd === null
                    ? 'Uncapped'
                    : 'Unavailable',
                )
              : 'Not applicable'
          }}
        </TableCell>
      </TableRow>
    </TableBody>
  </Table>
  <p class="m-0 text-sm text-muted-foreground">
    Effective shared ceilings: {{ transitionUsd(budget.effective_gain_cap_usd, 'Uncapped') }} gross
    gains · {{ transitionUsd(budget.effective_cumulative_tax_cap_usd, 'Uncapped') }} cumulative
    modeled tax. Each uses the tighter opening and current ceiling. Negative tax headroom means the
    ceiling is exceeded.
  </p>
</template>
