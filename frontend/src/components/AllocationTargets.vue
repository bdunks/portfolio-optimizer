<template>
  <section
    class="workspace-foundation allocation-targets @container grid min-w-0 gap-4"
    aria-labelledby="allocation-title"
  >
    <header class="grid gap-1">
      <h2 id="allocation-title" class="m-0! text-lg font-semibold">Portfolio Allocation</h2>
      <p class="m-0! text-sm text-muted-foreground">
        API-reported sleeve weights as percentages of the whole portfolio.
      </p>
    </header>

    <WorkspaceEmptyState
      v-if="!allocation"
      title="Allocation data is unavailable from the portfolio API."
    />
    <template v-else>
      <WorkspaceEmptyState v-if="!sleeveKeys.length" title="No allocation data is available." />
      <div
        v-else
        class="allocation-content grid min-w-0 items-center gap-4 @min-[36rem]:grid-cols-[minmax(0,1fr)_auto]"
      >
        <WorkspaceTableFrame label="Portfolio allocation weights">
          <Table class="min-w-[440px]">
            <TableCaption class="sr-only">
              Current, proposed basket, and policy target allocation weights
            </TableCaption>
            <TableHeader>
              <TableRow>
                <TableHead scope="col">Sleeve</TableHead>
                <TableHead scope="col" class="text-right">Current (%)</TableHead>
                <TableHead scope="col" class="text-right">Proposed basket (%)</TableHead>
                <TableHead scope="col" class="text-right">Policy target (%)</TableHead>
              </TableRow>
            </TableHeader>
            <TableBody>
              <TableRow v-for="(key, index) in sleeveKeys" :key="key">
                <TableHead scope="row">
                  <span
                    v-if="chartWeights.some((item) => item.key === key)"
                    aria-hidden="true"
                    class="allocation-swatch mr-1.5 inline-block size-3 rounded-full align-middle ring-1 ring-foreground"
                    :style="{ backgroundColor: color(index) }"
                  />
                  {{ labels[key] ?? key }}
                </TableHead>
                <TableCell class="text-right tabular-nums">{{
                  value(allocation.current?.sleeve_weights_pct[key])
                }}</TableCell>
                <TableCell class="text-right tabular-nums">{{
                  value(allocation.proposed?.sleeve_weights_pct[key])
                }}</TableCell>
                <TableCell class="text-right tabular-nums">{{
                  value(allocation.target?.sleeve_weights_pct[key])
                }}</TableCell>
              </TableRow>
            </TableBody>
          </Table>
        </WorkspaceTableFrame>

        <div
          v-if="chartWeights.length"
          class="donut grid size-44 justify-self-center place-items-center rounded-full ring-1 ring-foreground"
          :style="{ background: donutBackground }"
          aria-hidden="true"
        >
          <div
            class="donut-center grid size-28 content-center justify-items-center rounded-full bg-card text-center text-sm ring-2 ring-foreground"
          >
            <strong class="tabular-nums"
              >{{ currentKeys.length }}
              {{ currentKeys.length === 1 ? 'sleeve' : 'sleeves' }}</strong
            >
            <span>current portfolio</span>
          </div>
        </div>
        <WorkspaceEmptyState v-else title="No current allocation weights are available to chart." />
      </div>
    </template>

    <footer class="exposure-footer flex flex-wrap items-center gap-3 text-xs text-muted-foreground">
      <span
        :class="
          exposureStatus === 'current'
            ? 'text-positive'
            : exposureStatus === 'loading' || exposureStatus === 'not configured'
              ? ''
              : exposureStatus.includes('failed') || exposureStatus === 'cache unavailable'
                ? 'text-negative'
                : 'text-warning'
        "
        >Look-through: {{ exposureStatus }} · {{ exposureDateLabel }}</span
      >
      <span v-if="coverageSummary">coverage: {{ coverageSummary }}</span>
      <Button
        type="button"
        variant="outline"
        aria-label="Refresh ETF Look-Through"
        :disabled="exposurePending"
        :aria-busy="exposurePending"
        @click="emit('refresh')"
      >
        {{ exposurePending ? 'Refreshing…' : 'Refresh' }}
      </Button>
      <details class="open:basis-full" :open="hasError">
        <summary class="cursor-pointer">ETF ticker details</summary>
        <p v-if="exposureError" role="alert" class="text-negative">{{ exposureError }}</p>
        <p v-if="exposureLoadError" role="alert" class="text-negative">{{ exposureLoadError }}</p>
        <p v-if="!exposureCache" role="status">Look-through cache is unavailable.</p>
        <p v-else-if="!exposureCache.length" role="status">No look-through source is configured.</p>
        <ul v-else>
          <li v-for="item in exposureCache" :key="item.ticker">
            <strong>{{ item.ticker }}</strong>
            · {{ item.freshness === 'configured_missing' ? 'not yet cached' : item.freshness }} ·
            {{ item.as_of_date ?? 'No holdings date' }} · provider
            {{ item.provider ?? item.configured_provider }}
            <template v-if="item.dimensions.length">
              · coverage
              {{
                item.dimensions
                  .map((dimension) => `${dimension.dimension} ${dimension.covered_weight}`)
                  .join(', ')
              }}
            </template>
            <template v-if="item.last_attempted_at">
              · last attempted {{ item.last_attempted_at }}
            </template>
            <template v-if="item.last_attempt_status === 'failure'">
              · latest refresh failed
              <template v-if="item.last_error_summary">: {{ item.last_error_summary }}</template>
            </template>
          </li>
        </ul>
      </details>
    </footer>
  </section>
</template>

<script setup lang="ts">
import { computed } from 'vue';
import type { AllocationResponse, ExposureCacheTickerResponse } from '@/types/api';
import {
  Table,
  TableBody,
  TableCaption,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from '@/components/ui/table';
import { Button } from '@/components/ui/button';
import WorkspaceEmptyState from '@/components/WorkspaceEmptyState.vue';
import WorkspaceTableFrame from '@/components/WorkspaceTableFrame.vue';

const props = defineProps<{
  allocation: AllocationResponse | null;
  labels?: Record<string, string>;
  exposureCache: readonly ExposureCacheTickerResponse[] | null;
  exposurePending: boolean;
  exposureError: string | null;
  exposureLoadError: string | null;
}>();
const emit = defineEmits<{ refresh: [] }>();

const labels = computed(() => props.labels ?? {});
const allocation = computed(() => props.allocation);
const sleeveKeys = computed(() => [
  ...new Set([
    ...Object.keys(props.allocation?.current?.sleeve_weights_pct ?? {}),
    ...Object.keys(props.allocation?.proposed?.sleeve_weights_pct ?? {}),
    ...Object.keys(props.allocation?.target?.sleeve_weights_pct ?? {}),
  ]),
]);
const currentKeys = computed(() =>
  Object.keys(props.allocation?.current?.sleeve_weights_pct ?? {}),
);
const colors = [
  'var(--chart-1)',
  'var(--chart-2)',
  'var(--chart-3)',
  'var(--chart-4)',
  'var(--chart-5)',
];
const color = (index: number) => colors[index % colors.length]!;
const value = (raw: string | undefined) => raw ?? '—';
const chartWeights = computed(() =>
  Object.entries(props.allocation?.current?.sleeve_weights_pct ?? {})
    .map(([key, raw]) => ({ key, amount: Number(raw) }))
    .filter((item) => Number.isFinite(item.amount) && item.amount > 0),
);
const donutBackground = computed(() => {
  const total = chartWeights.value.reduce((sum, item) => sum + item.amount, 0);
  const scale = Math.max(100, total);
  let cursor = 0;
  const slices: string[] = [];
  chartWeights.value.forEach((item, index) => {
    const start = cursor;
    cursor += (item.amount / scale) * 100;
    if (scale > 100 && index === chartWeights.value.length - 1) cursor = 100;
    slices.push(`${color(sleeveKeys.value.indexOf(item.key))} ${start}% ${cursor}%`);
  });
  if (total < 100) slices.push(`var(--muted) ${cursor}% 100%`);
  return `conic-gradient(${slices.join(', ')})`;
});
const hasError = computed(
  () =>
    !!(
      props.exposureError ||
      props.exposureLoadError ||
      props.exposureCache?.some((item) => item.last_attempt_status === 'failure')
    ),
);
const oldestDate = computed(
  () =>
    props.exposureCache
      ?.map((item) => item.as_of_date)
      .filter((date): date is string => date !== null)
      .sort()[0] ?? null,
);
const exposureDateLabel = computed(() => {
  if (!oldestDate.value) return 'as of unavailable';
  const dates = new Set(props.exposureCache?.map((item) => item.as_of_date).filter(Boolean));
  return dates.size > 1 ? `oldest date ${oldestDate.value}` : `as of ${oldestDate.value}`;
});
const coverageSummary = computed(() => {
  const configuredRows = props.exposureCache;
  if (!configuredRows?.length) return null;
  const reported = configuredRows.filter((item) => item.dimensions.length > 0).length;
  return `${reported}/${configuredRows.length} tickers reported`;
});
const exposureStatus = computed(() => {
  if (props.exposureError) return 'refresh failed';
  if (props.exposureLoadError) return 'cache unavailable';
  if (!props.exposureCache) return 'loading';
  if (!props.exposureCache.length) return 'not configured';
  if (props.exposureCache.some((item) => item.last_attempt_status === 'failure')) {
    return 'latest refresh failed';
  }
  if (props.exposureCache.some((item) => item.freshness === 'stale')) return 'stale';
  if (props.exposureCache.some((item) => item.freshness === 'configured_missing')) {
    return 'not yet cached';
  }
  return 'current';
});
</script>
