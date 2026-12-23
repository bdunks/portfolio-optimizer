<script setup lang="ts">
import { TableBody, TableCell, TableHead, TableHeader, TableRow } from '@/components/ui/table';
import type { ComparisonRow } from './saved-plan-comparison';

defineProps<{ label: string; rows: ComparisonRow[] }>();
const columns = ['A · Reference', 'B', 'B − A'];
</script>

<template>
  <table
    role="table"
    :aria-label="label"
    class="block w-full table-fixed text-sm @min-[36rem]:table"
  >
    <TableHeader
      role="rowgroup"
      class="sr-only @min-[36rem]:not-sr-only @min-[36rem]:table-header-group"
    >
      <TableRow role="row">
        <TableHead role="columnheader" scope="col" class="w-[34%] whitespace-normal">{{
          label
        }}</TableHead>
        <TableHead
          v-for="column in columns"
          :key="column"
          role="columnheader"
          scope="col"
          class="text-right whitespace-normal"
        >
          {{ column }}
        </TableHead>
      </TableRow>
    </TableHeader>
    <TableBody role="rowgroup" class="block @min-[36rem]:table-row-group">
      <TableRow
        v-for="row in rows"
        :key="row.label"
        role="row"
        class="grid grid-cols-1 @min-[17rem]:grid-cols-3 py-1 tabular-nums @min-[36rem]:table-row"
      >
        <TableHead
          role="rowheader"
          scope="row"
          class="col-span-full h-auto p-2 pb-0 whitespace-normal @min-[36rem]:pb-2"
          >{{ row.label }}</TableHead
        >
        <TableCell
          v-for="(value, index) in row.values"
          :key="index"
          role="cell"
          class="min-w-0 align-top whitespace-normal wrap-anywhere last:font-semibold @min-[36rem]:text-right"
        >
          <span
            aria-hidden="true"
            class="block text-xs text-muted-foreground @min-[36rem]:hidden"
            >{{ columns[index] }}</span
          >
          <template v-if="value === '—'"
            ><span aria-hidden="true">—</span><span class="sr-only">No figure shown</span></template
          >
          <template v-else>{{ value }}</template>
          <span
            v-for="line in row.detail?.[index]"
            :key="line"
            class="block text-xs font-normal text-muted-foreground"
            >{{ line }}</span
          >
        </TableCell>
      </TableRow>
    </TableBody>
  </table>
</template>
