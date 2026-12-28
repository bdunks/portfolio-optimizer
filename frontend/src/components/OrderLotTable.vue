<template>
  <section class="grid min-w-0 gap-2">
    <div class="flex flex-wrap items-center justify-between gap-2">
      <h3 class="m-0 text-sm font-semibold">
        Tax lots <span class="text-xs text-muted-foreground">· {{ selected.size }} selected</span>
      </h3>
      <div
        v-if="rows.length > selected.size"
        class="flex rounded-md bg-muted/70 p-0.5"
        role="group"
        aria-label="Show lots"
      >
        <Button
          type="button"
          size="xs"
          variant="ghost"
          class="text-muted-foreground aria-pressed:bg-card aria-pressed:text-primary aria-pressed:shadow-sm"
          :aria-pressed="!selectedOnly"
          @click="selectedOnly = false"
          >All {{ rows.length }}</Button
        >
        <Button
          type="button"
          size="xs"
          variant="ghost"
          class="text-muted-foreground aria-pressed:bg-card aria-pressed:text-primary aria-pressed:shadow-sm"
          :aria-pressed="selectedOnly"
          @click="selectedOnly = true"
          >Selected {{ selected.size }}</Button
        >
      </div>
    </div>
    <slot name="context" />
    <Table class="text-[0.8125rem] tabular-nums">
      <TableCaption class="sr-only"
        >{{ leg.ticker }} SELL lots for order #{{ leg.sequence }}</TableCaption
      >
      <TableHeader class="bg-muted/50 text-xs">
        <TableRow>
          <TableHead scope="col">Date acquired</TableHead>
          <TableHead scope="col" class="text-end">Cost / share $</TableHead>
          <TableHead scope="col" class="text-end">Available<br />at plan</TableHead>
          <TableHead scope="col" class="bg-primary/10 text-end text-primary"
            >Quantity<br />for sale</TableHead
          >
          <TableHead scope="col">Term</TableHead>
          <TableHead scope="col" class="text-end">Plan<br />gain / loss</TableHead>
        </TableRow>
      </TableHeader>
      <TableBody>
        <TableRow
          v-for="{ lot, sale } in visible"
          :key="lot.broker_lot_id"
          :class="{ 'bg-muted/25 text-muted-foreground': !sale }"
        >
          <TableCell>
            {{ lot.acquired_date.replace(/^(\d{4})-(\d{2})-(\d{2})$/, '$2/$3/$1') }}
            <slot v-if="sale" name="reminder" :lot="sale" />
          </TableCell>
          <TableCell class="text-end">{{ lot.cost_per_share_usd }}</TableCell>
          <TableCell class="text-end">{{ lot.available_shares ?? '—' }}</TableCell>
          <TableCell
            class="bg-primary/5 text-end"
            :class="{ 'font-semibold text-primary': sale }"
            >{{ sale?.shares ?? '0' }}</TableCell
          >
          <TableCell>{{ lot.st_lt === 'ST' ? 'Short' : 'Long' }}</TableCell>
          <TableCell
            class="text-end"
            :class="{ 'text-negative': isNegativeExactUsd(sale?.realized_pl_usd) === true }"
            >{{ sale ? formatSignedUsd(sale.realized_pl_usd) : '—' }}</TableCell
          >
        </TableRow>
      </TableBody>
      <TableFooter>
        <TableRow>
          <TableCell colspan="3" class="font-semibold"
            >{{ selected.size }} {{ selected.size === 1 ? 'lot' : 'lots' }} selected</TableCell
          >
          <TableCell class="bg-primary/10 text-end font-semibold text-primary">{{
            leg.shares
          }}</TableCell>
          <TableCell />
          <TableCell
            class="text-end font-semibold"
            :class="{ 'text-negative': isNegativeExactUsd(total) === true }"
            >{{ formatSignedUsd(total) }}</TableCell
          >
        </TableRow>
      </TableFooter>
    </Table>
    <p class="m-0 text-xs text-muted-foreground">
      Cost / share is adjusted basis and may differ from E*TRADE’s Price paid. Gain/loss uses the
      plan price of {{ formatUsdDetail(leg.estimated_unit_price_usd) }}.
    </p>
  </section>
</template>

<script setup lang="ts">
import { computed, ref } from 'vue';
import { Button } from '@/components/ui/button';
import {
  Table,
  TableBody,
  TableCaption,
  TableCell,
  TableFooter,
  TableHead,
  TableHeader,
  TableRow,
} from '@/components/ui/table';
import { compareReportedUsd } from '@/pages/recommendations-state';
import type { RecommendationLegResponse } from '@/types/api';
import { formatSignedUsd, formatUsd, formatUsdDetail } from '@/utils/display-values';
import { isNegativeExactUsd, sumExactUsd } from '@/utils/exact-usd';

const props = defineProps<{ leg: RecommendationLegResponse }>();
const total = computed(() =>
  sumExactUsd([props.leg.net_st_realized_usd, props.leg.net_lt_realized_usd]),
);
const selectedOnly = ref(false);
const selected = computed(
  () =>
    new Map(
      props.leg.selected_lots.filter((lot) => lot.selected).map((lot) => [lot.broker_lot_id, lot]),
    ),
);
const rows = computed(() => {
  const plan = new Map(props.leg.plan_lots?.map((lot) => [lot.broker_lot_id, lot]));
  // Never hide a requested lot when older plan data lacks availability.
  const lots = [
    ...plan.values(),
    ...[...selected.value.values()]
      .filter((lot) => !plan.has(lot.broker_lot_id))
      .map((lot) => ({
        ...lot,
        available_shares: null,
        cost_per_share_usd: formatUsd(lot.adjusted_basis_usd).replace(/^\$/, ''),
      })),
  ];
  return lots
    .sort(
      (a, b) =>
        a.acquired_date.localeCompare(b.acquired_date) ||
        (compareReportedUsd(a.cost_per_share_usd, b.cost_per_share_usd) ?? 0),
    )
    .map((lot) => ({ lot, sale: selected.value.get(lot.broker_lot_id) }));
});
const visible = computed(() =>
  selectedOnly.value ? rows.value.filter((row) => row.sale) : rows.value,
);
</script>
