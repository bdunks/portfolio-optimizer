<template>
  <section class="workspace-foundation allocation-targets" aria-labelledby="allocation-title">
    <header>
      <h2 id="allocation-title">Portfolio Allocation</h2>
      <p>API-reported sleeve weights as percentages of the whole portfolio.</p>
    </header>

    <WorkspaceEmptyState
      v-if="!allocation"
      title="Allocation data is unavailable from the portfolio API."
    />
    <template v-else>
      <WorkspaceEmptyState v-if="!sleeveKeys.length" title="No allocation data is available." />
      <div v-else class="allocation-content">
        <WorkspaceTableFrame label="Portfolio allocation weights">
          <Table>
            <TableCaption class="tw:sr-only">
              Current, proposed basket, and policy target allocation weights
            </TableCaption>
            <TableHeader>
              <TableRow>
                <TableHead scope="col">Sleeve</TableHead>
                <TableHead scope="col">Current (%)</TableHead>
                <TableHead scope="col">Proposed basket (%)</TableHead>
                <TableHead scope="col">Policy target (%)</TableHead>
              </TableRow>
            </TableHeader>
            <TableBody>
              <TableRow v-for="(key, index) in sleeveKeys" :key="key">
                <TableHead scope="row">
                  <span
                    v-if="chartWeights.some((item) => item.key === key)"
                    aria-hidden="true"
                    class="allocation-swatch"
                    :style="{ backgroundColor: color(index) }"
                  />
                  {{ labels[key] ?? key }}
                </TableHead>
                <TableCell>{{ value(allocation.current?.sleeve_weights_pct[key]) }}</TableCell>
                <TableCell>{{ value(allocation.proposed?.sleeve_weights_pct[key]) }}</TableCell>
                <TableCell>{{ value(allocation.target?.sleeve_weights_pct[key]) }}</TableCell>
              </TableRow>
            </TableBody>
          </Table>
        </WorkspaceTableFrame>

        <div
          v-if="chartWeights.length"
          class="donut"
          :style="{ background: donutBackground }"
          aria-hidden="true"
        >
          <div class="donut-center">
            <strong
              >{{ currentKeys.length }}
              {{ currentKeys.length === 1 ? 'sleeve' : 'sleeves' }}</strong
            >
            <span>current portfolio</span>
          </div>
        </div>
        <WorkspaceEmptyState v-else title="No current allocation weights are available to chart." />
      </div>
    </template>

    <footer class="exposure-footer">
      <span>Look-through: {{ exposureStatus }} · {{ exposureDateLabel }}</span>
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
      <details :open="hasError">
        <summary>ETF ticker details</summary>
        <p v-if="exposureError" role="alert">{{ exposureError }}</p>
        <p v-if="exposureLoadError" role="alert">{{ exposureLoadError }}</p>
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

<style scoped>
.allocation-content {
  display: grid;
  gap: 1rem;
  align-items: center;
}

.donut {
  width: 11rem;
  height: 11rem;
  justify-self: center;
  border-radius: 50%;
  display: grid;
  place-items: center;
}

.donut-center {
  width: 7rem;
  height: 7rem;
  border-radius: 50%;
  background: var(--background);
  display: grid;
  align-content: center;
  justify-items: center;
  text-align: center;
}

.allocation-swatch {
  display: inline-block;
  width: 0.65rem;
  height: 0.65rem;
  margin-inline-end: 0.375rem;
  border-radius: 50%;
}

.exposure-footer {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 0.75rem;
}

.exposure-footer details[open] {
  flex-basis: 100%;
}
#allocation-title {
  font-size: var(--tw-text-lg);
  font-weight: var(--tw-font-weight-semibold);
}

@media (min-width: 48rem) {
  .allocation-content {
    grid-template-columns: minmax(0, 1fr) auto;
  }
}
</style>
