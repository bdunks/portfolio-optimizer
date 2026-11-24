<template>
  <section class="transition-panel tw:min-w-0 tw:space-y-3" aria-labelledby="transition-title">
    <header class="transition-heading">
      <div class="tw:min-w-0">
        <h2 id="transition-title" class="tw:m-0! tw:text-lg tw:font-semibold">
          US Equities Transition
        </h2>
        <p class="tw:mt-1 tw:text-sm tw:text-muted-foreground">
          ETF and direct-index transition values within {{ transitionLabel }}.
        </p>
      </div>
      <Badge variant="secondary">{{ provenanceLabel }}</Badge>
    </header>
    <Alert v-if="snapshotStatus !== 'confirmed' && snapshotStatus !== 'saved'" role="status"
      ><AlertDescription>{{ snapshotStatusMessage }}</AlertDescription></Alert
    >
    <Alert v-if="basketStatus !== 'confirmed' && basketStatus !== 'saved'" role="status"
      ><AlertDescription>{{ basketStatusMessage }}</AlertDescription></Alert
    >
    <div class="whole-portfolio-summary" aria-label="US sleeve share of whole portfolio">
      <div v-for="summary in summaries" :key="summary.label">
        <span>{{ summary.label }}</span><strong>{{ summary.value }}</strong>
      </div>
    </div>
    <div class="tw:overflow-x-auto tw:rounded-md tw:border">
      <Table aria-label="US allocation transition comparison">
        <TableCaption
          >Current, after selected trades, and configured target percentages within the US
          sleeve.</TableCaption
        >
        <TableHeader
          ><TableRow
            ><TableHead>Allocation</TableHead><TableHead>Current</TableHead
            ><TableHead>After selected trades</TableHead><TableHead>Target</TableHead></TableRow
          ></TableHeader
        >
        <TableBody>
          <TableRow v-for="kind in kinds" :key="kind.key"
            ><TableHead scope="row">{{ kind.label }}</TableHead
            ><TableCell>{{
              snapshotPercent(transition?.current[kind.key].within_us_sleeve_pct)
            }}</TableCell
            ><TableCell>{{ basketPercent(kind.key) }}</TableCell
            ><TableCell>{{
              snapshotPercent(transition?.target[kind.key].within_us_sleeve_pct)
            }}</TableCell></TableRow
          >
          <TableRow
            ><TableHead scope="row">US sleeve · whole portfolio</TableHead
            ><TableCell>{{
              snapshotPercent(transition?.current.us_sleeve_whole_portfolio_pct)
            }}</TableCell
            ><TableCell>{{ basketWholePortfolioPercent }}</TableCell
            ><TableCell>{{
              snapshotPercent(transition?.target.us_sleeve_whole_portfolio_pct)
            }}</TableCell></TableRow
          >
        </TableBody>
      </Table>
    </div>
  </section>
</template>

<script setup lang="ts">
import { computed } from 'vue';
import { Alert, AlertDescription } from '@/components/ui/alert';
import { Badge } from '@/components/ui/badge';
import {
  Table,
  TableBody,
  TableCaption,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from '@/components/ui/table';
import { formatPercent, formatUsd } from '@/utils/display-values';
import type { USTransitionResponse } from '@/types/api';

type SnapshotStatus = 'confirmed' | 'saved' | 'pending' | 'stale' | 'unverified' | 'unavailable';
type BasketStatus =
  'confirmed' | 'saved' | 'no-selection' | 'pending' | 'stale' | 'unverified' | 'unavailable';
const props = withDefaults(
  defineProps<{
    transition: USTransitionResponse | null;
    labels?: Record<string, string>;
    snapshotStatus?: SnapshotStatus;
    basketStatus?: BasketStatus;
    provenance?: 'current_portfolio' | 'current_run' | 'saved_run';
  }>(),
  {
    labels: () => ({}),
    snapshotStatus: 'confirmed',
    basketStatus: 'no-selection',
    provenance: 'current_portfolio',
  },
);
const kinds = [
  { key: 'etf', label: 'ETF' },
  { key: 'direct_index', label: 'Direct index' },
] as const;
const transitionLabel = computed(() =>
  props.transition
    ? (props.labels[props.transition.sleeve_key] ?? props.transition.sleeve_key)
    : 'Unavailable',
);
const hasConfirmedSnapshot = computed(
  () => props.snapshotStatus === 'confirmed' || props.snapshotStatus === 'saved',
);
const hasBasketValues = computed(
  () =>
    hasConfirmedSnapshot.value &&
    (props.basketStatus === 'confirmed' || props.basketStatus === 'saved'),
);
const provenanceLabel = computed(() =>
  props.provenance === 'saved_run'
    ? 'Saved run · frozen context · read-only'
    : props.provenance === 'current_run'
      ? 'Current selected-basket API context'
      : 'Current portfolio API context',
);
const snapshotMessages: Partial<Record<SnapshotStatus, string>> = {
  pending: 'Current US transition data is pending confirmation; values are withheld.',
  stale: 'Current US transition data is stale; values are withheld.',
  unverified: 'Current US transition provenance is unverified; values are withheld.',
  unavailable: 'Current US transition data is unavailable from the API.',
};
const snapshotStatusMessage = computed(() => snapshotMessages[props.snapshotStatus] ?? '');
const basketMessages: Partial<Record<BasketStatus, string>> = {
  'no-selection': 'No trades selected. Proposed values are not shown.',
  pending:
    'Selected-trade effects are pending API confirmation; prior proposed values are withheld.',
  stale: 'Selected-trade effects are stale; no proposed values are shown.',
  unverified: 'Selected-trade context is unverified; no proposed values are shown.',
  unavailable: 'Selected-trade effects are unavailable; no proposed values are shown.',
};
const basketStatusMessage = computed(() => basketMessages[props.basketStatus] ?? '');
function snapshotPercent(value: string | null | undefined): string {
  return hasConfirmedSnapshot.value
    ? formatPercent(value)
    : props.snapshotStatus === 'pending'
      ? 'Pending'
      : `Unavailable (${props.snapshotStatus})`;
}
function basketPercent(key: 'etf' | 'direct_index'): string {
  return hasBasketValues.value && props.transition
    ? formatPercent(props.transition.proposed_basket[key].within_us_sleeve_pct)
    : props.basketStatus === 'no-selection'
      ? '—'
      : props.basketStatus === 'pending'
        ? 'Pending'
        : `Unavailable (${props.basketStatus})`;
}
const basketWholePortfolioPercent = computed(() =>
  hasBasketValues.value && props.transition
    ? formatPercent(props.transition.proposed_basket.us_sleeve_whole_portfolio_pct)
    : props.basketStatus === 'no-selection'
      ? '—'
      : props.basketStatus === 'pending'
        ? 'Pending'
        : `Unavailable (${props.basketStatus})`,
);
const summaries = computed(() => {
  const transition = props.transition;
  return [
    {
      label: 'Current US sleeve · whole portfolio',
      value: transition
        ? `${hasConfirmedSnapshot.value ? formatUsd(transition.current.us_sleeve_value_usd) : snapshotPercent(null)} · ${snapshotPercent(transition.current.us_sleeve_whole_portfolio_pct)}`
        : 'Unavailable',
    },
    {
      label: 'After selected trades · whole portfolio',
      value:
        transition && hasBasketValues.value
          ? `${formatUsd(transition.proposed_basket.us_sleeve_value_usd)} · ${formatPercent(transition.proposed_basket.us_sleeve_whole_portfolio_pct)}`
          : basketStatusMessage.value || 'Unavailable',
    },
    {
      label: 'Target US sleeve · whole portfolio',
      value: transition
        ? `${snapshotPercent(transition.target.us_sleeve_whole_portfolio_pct)} · dollar value unavailable`
        : 'Unavailable',
    },
  ];
});
</script>

<style scoped>
.transition-heading {
  display: flex;
  min-width: 0;
  align-items: flex-start;
  justify-content: space-between;
  gap: 16px;
}
.whole-portfolio-summary {
  display: grid;
  min-width: 0;
  grid-template-columns: repeat(auto-fit, minmax(min(100%, 13rem), 1fr));
  gap: 8px;
}
.whole-portfolio-summary > div {
  display: grid;
  min-width: 0;
  gap: 4px;
  border: 1px solid var(--border);
  border-radius: var(--radius);
  padding: 10px 12px;
}
.whole-portfolio-summary span {
  color: var(--muted-foreground);
  font-size: var(--tw-text-xs);
}
.whole-portfolio-summary strong {
  color: var(--foreground);
  font-size: var(--tw-text-sm);
}
</style>
