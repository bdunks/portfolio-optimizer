<template>
  <Alert
    v-if="!dataReady || hasErrors || warnings.length > 0"
    :variant="hasErrors ? 'negative' : warnings.length ? 'warning' : 'info'"
    :role="hasErrors ? 'alert' : 'status'"
  >
    <AlertDescription>
      <p v-if="!dataReady">
        Portfolio data is not ready yet. Load health, portfolio, and policy data before relying on
        recommendations.
      </p>
      <ul v-if="actionErrors.length">
        <li v-for="item in actionErrors" :key="item.name">
          {{ actionLabels[item.name] }}: <code>{{ item.error.code }}</code> —
          {{ item.error.message }}
          <span v-if="item.error.correlationId">
            (Correlation ID: {{ item.error.correlationId }})</span
          >
        </li>
      </ul>
      <ul v-if="warnings.length">
        <li v-for="warning in warnings" :key="warning">{{ warning }}</li>
      </ul>
      <ul v-if="unclassifiedPositions.length" class="grid gap-1" aria-label="Unclassified holdings">
        <li v-for="position in unclassifiedPositions" :key="position.ticker">
          {{ position.ticker }} — Unclassified — market value:
          {{ formatUsd(position.market_value_usd) }}
        </li>
      </ul>
    </AlertDescription>
  </Alert>
</template>

<script setup lang="ts">
import { computed } from 'vue';
import { Alert, AlertDescription } from '@/components/ui/alert';
import { formatUsd } from '@/utils/display-values';
import { useWorkspaceStore } from '@/stores/workspace-store';
import {
  selectRequiredPortfolioCoverage,
  selectResourceFreshnessNotices,
} from '@/stores/workspace-selectors';
const unclassifiedPositions = computed(() => {
  const portfolio = store.portfolio;
  return portfolio?.status === 'ready'
    ? portfolio.positions.filter((position) => position.asset_type === 'UNCLASSIFIED')
    : [];
});

defineProps<{ dataReady: boolean }>();
const store = useWorkspaceStore();
const names = [
  'loadHealth',
  'loadPortfolio',
  'syncPortfolio',
  'refreshPrices',
  'runOptimizer',
  'recalculateSelection',
] as const;
const actionLabels: Record<(typeof names)[number], string> = {
  loadHealth: 'Load health',
  loadPortfolio: 'Load portfolio',
  syncPortfolio: 'Sync portfolio',
  refreshPrices: 'Refresh prices',
  runOptimizer: 'Run optimizer',
  recalculateSelection: 'Recalculate selection',
};
const actionErrors = computed(() =>
  names.flatMap((name) => {
    const error = store.actionState[name]?.error;
    return error ? [{ name, error }] : [];
  }),
);
const warnings = computed(() => {
  const result = selectResourceFreshnessNotices(store.resourceFreshness, [
    'health',
    'portfolio',
    'policy',
  ]);
  const portfolio = store.portfolio;
  const omittedTickers = portfolio?.sync.omitted_tickers ?? [];
  if (omittedTickers.length > 0) {
    const tickers = omittedTickers.join(', ');
    const noun = omittedTickers.length === 1 ? 'holding' : 'holdings';
    result.push(
      `E*TRADE did not return tax lots for ${tickers}; totals and analysis exclude the ${noun}.`,
    );
  }
  if (portfolio) {
    if (portfolio.status === 'not_synced') result.push('Portfolio has not been synced.');
    if (!portfolio.sync.complete) result.push('Portfolio sync is incomplete.');
    if (portfolio.status === 'ready' && portfolio.unpriced_tickers?.length) {
      result.push(
        `E*TRADE prices are missing for ${portfolio.unpriced_tickers.join(', ')}. Select Refresh Prices to value these holdings.`,
      );
    }
    if (portfolio.sync.last_error_code || portfolio.sync.last_error_summary) {
      result.push(
        `Sync error: ${portfolio.sync.last_error_code ?? ''} ${portfolio.sync.last_error_summary ?? ''}`.trim(),
      );
    }
    if (portfolio.status === 'ready' && unclassifiedPositions.value.length > 0) {
      result.push(
        'Unclassified holdings remain included in account value, but are not assigned to a sleeve or treated as equity, ETF, or cash. Review the broker classification and sync again; recommendations and re-solves are blocked until classification is supported.',
      );
    }
    const coverage = portfolio.coverage;
    for (const key of selectRequiredPortfolioCoverage(
      portfolio.status === 'ready' ? portfolio.source : null,
    )) {
      if (coverage[key] !== true) result.push(`Required portfolio coverage is missing: ${key}.`);
    }
  }
  return result;
});
const hasErrors = computed(() => actionErrors.value.length > 0);
</script>
