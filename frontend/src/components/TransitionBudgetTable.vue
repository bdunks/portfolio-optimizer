<script setup lang="ts">
import { computed } from 'vue';
import { TableBody, TableCell, TableHead, TableHeader, TableRow } from '@/components/ui/table';
import type { TransitionBudgetResponse, TransitionEstimatePreviewResponse } from '@/types/api';
import { formatUsdDetail } from '@/utils/display-values';
import { grossLimitStatus, transitionUsd } from '@/utils/transition-display';

const props = defineProps<{
  budget: TransitionBudgetResponse;
  preview?: TransitionEstimatePreviewResponse;
  report?: boolean;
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
  <div
    :class="report ? 'budget-report @container' : 'relative w-full overflow-x-auto'"
    :tabindex="report ? undefined : 0"
    role="region"
    aria-label="Provisional transition budget"
  >
    <table role="table" class="w-full caption-bottom text-sm tabular-nums">
      <caption class="sr-only">
        Provisional planning estimates, not actual YTD
      </caption>
      <TableHeader role="rowgroup">
        <TableRow role="row">
          <TableHead role="columnheader" scope="col">Planning estimate</TableHead>
          <TableHead
            v-for="column in columns"
            :key="column.label"
            role="columnheader"
            scope="col"
            >{{ column.label }}</TableHead
          >
        </TableRow>
      </TableHeader>
      <TableBody role="rowgroup">
        <TableRow
          role="row"
          v-for="[field, label] in [
            ['gross_gain_usd', 'Gross positive lot gains'],
            ['realized_st_usd', 'Signed short-term P/L'],
            ['realized_lt_usd', 'Signed long-term P/L'],
          ] as const"
          :key="field"
        >
          <TableHead role="rowheader" scope="row">{{ label }}</TableHead>
          <TableCell v-for="column in columns" :key="column.label" role="cell">
            <span v-if="report" class="budget-cell-label" aria-hidden="true">{{
              column.label
            }}</span>
            {{
              formatUsdDetail(column.totals[field], undefined, field !== 'gross_gain_usd')
            }}</TableCell
          >
        </TableRow>
        <TableRow role="row">
          <TableHead role="rowheader" scope="row">Modeled tax cost</TableHead>
          <TableCell v-for="column in columns" :key="column.label" role="cell">
            <span v-if="report" class="budget-cell-label" aria-hidden="true">{{
              column.label
            }}</span>

            <template v-if="column.budget"
              >{{ transitionUsd(column.budget.counted_cumulative_tax_usd) }} cumulative</template
            >
            <template v-else-if="preview"
              >{{ transitionUsd(preview.incremental_tax_cost_usd) }} incremental</template
            >
          </TableCell>
        </TableRow>
        <TableRow role="row">
          <TableHead role="rowheader" scope="row">Remaining gross gain limit</TableHead>
          <TableCell v-for="column in columns" :key="column.label" role="cell">
            <span v-if="report" class="budget-cell-label" aria-hidden="true">{{
              column.label
            }}</span>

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
        <TableRow role="row">
          <TableHead role="rowheader" scope="row">Remaining cumulative tax limit</TableHead>
          <TableCell v-for="column in columns" :key="column.label" role="cell">
            <span v-if="report" class="budget-cell-label" aria-hidden="true">{{
              column.label
            }}</span>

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
    </table>
  </div>
  <p class="m-0 text-sm text-muted-foreground">
    Effective shared ceilings: {{ transitionUsd(budget.effective_gain_cap_usd, 'Uncapped') }} gross
    gains · {{ transitionUsd(budget.effective_cumulative_tax_cap_usd, 'Uncapped') }} cumulative
    modeled tax. Each uses the tighter opening and current ceiling. Negative tax headroom means the
    ceiling is exceeded.
  </p>
</template>

<style scoped>
.budget-report :is(th, td) {
  white-space: normal;
  overflow-wrap: anywhere;
}

.budget-report :is(th, td):not(:first-child) {
  text-align: right;
}

.budget-report table {
  table-layout: fixed;
}

.budget-cell-label {
  display: none;
}

@container (width < 40rem) {
  .budget-report :is(table, tbody) {
    display: block;
  }

  .budget-report thead {
    /* Keep column headers available to assistive technology. */
    position: absolute;
    width: 1px;
    height: 1px;
    overflow: hidden;
    clip-path: inset(50%);
  }

  .budget-report tbody tr {
    display: grid;
    grid-template-columns: repeat(2, minmax(0, 1fr));
    padding-block: 0.25rem;
  }

  .budget-report th[scope='row'] {
    grid-column: 1 / -1;
    height: auto;
    padding-block: 0.25rem;
  }

  .budget-report :is(th, td):not(:first-child) {
    text-align: start;
  }

  .budget-report td:nth-child(4) {
    grid-column: 1 / -1;
  }

  .budget-cell-label {
    display: block;
    color: var(--muted-foreground);
    font-size: 0.75rem;
  }
}
</style>
