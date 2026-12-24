<script setup lang="ts">
import { computed } from 'vue';
import type { PortfolioReadyResponse } from '@/types/api';
import { formatEasternInstant } from '@/utils/date-display';
import { useWorkspaceStore } from '@/stores/workspace-store';

const props = defineProps<{
  portfolio: PortfolioReadyResponse | null;
  oldestQuote: string | null;
  lotCount: number | null;
}>();
const store = useWorkspaceStore();
const etrade = computed(() => props.portfolio?.source.toUpperCase() === 'ETRADE');
const coverage = computed(() => props.portfolio?.coverage ?? store.portfolio?.coverage ?? {});
const heldPrices = computed(() => {
  const positions = props.portfolio?.positions ?? [];
  const missing = props.portfolio?.unpriced_tickers ?? [];
  if (!positions.length) return 'No holdings to price';
  if (missing.length)
    return `Missing held ${missing.length === 1 ? 'quote' : 'quotes'}: ${missing.join(', ')}`;
  if (etrade.value)
    return props.oldestQuote ? 'Held quotes available' : 'Held quote times unavailable';
  return coverage.value.quotes === true ? 'Quotes available' : 'Quote coverage not confirmed';
});
const pricesEvidence = computed(() => {
  const positions = props.portfolio?.positions ?? [];
  const statuses = new Set(
    positions
      .filter(
        (position) =>
          position.last_price_usd != null && position.quote_source?.toUpperCase() === 'ETRADE',
      )
      .map((position) =>
        position.quote_status === 'REALTIME'
          ? 'real-time'
          : position.quote_status === 'DELAYED'
            ? 'delayed'
            : position.quote_status || 'not reported',
      ),
  );
  if (!positions.length) return null;
  if (!statuses.size || (statuses.size === 1 && statuses.has('not reported')))
    return 'Broker status not reported';
  return `Reported as ${[...statuses].join(', ')}`;
});
const diagnostics = computed(() => {
  const actions = [
    ['Sync Portfolio', store.actionState.syncPortfolio],
    ['Refresh Prices', store.actionState.refreshPrices],
    ['Load portfolio or policy', store.actionState.loadPortfolio],
    ['Load local API health', store.actionState.loadHealth],
    ['Check connection', store.actionState.loadEtradeAuthStatus],
    ['Start authorization', store.actionState.startEtradeAuth],
    ['Verify authorization', store.actionState.verifyEtradeAuth],
  ] as const;
  return actions.flatMap(([label, action]) =>
    action?.error
      ? [{ label, code: action.error.code, correlation: action.error.correlationId }]
      : [],
  );
});
const lastSyncCode = computed(() => store.portfolio?.sync.last_error_code);
</script>

<template>
  <template v-if="portfolio">
    <div>
      <h2 class="font-semibold">Held prices</h2>
      <p id="overview-prices-scope" class="mt-1 leading-normal">
        <template v-if="etrade"
          >Refresh Prices updates held quotes only. Last trades are not executable prices.</template
        >
        <template v-else>Price-only refresh is available for a synced E*TRADE portfolio.</template>
      </p>
      <p class="evidence mt-2.5 text-muted-foreground">
        <template v-if="etrade && pricesEvidence">{{ pricesEvidence }} · </template>
        {{
          portfolio.prices_updated_at
            ? `Saved ${formatEasternInstant(portfolio.prices_updated_at)}`
            : 'Local price publication unavailable'
        }}
      </p>
    </div>
    <div>
      <h2 class="font-semibold">Portfolio data</h2>
      <p class="mt-1 leading-normal">
        {{ portfolio.position_count }}
        {{ portfolio.position_count === 1 ? 'position' : 'positions' }} ·
        {{
          lotCount == null
            ? 'Tax lot count unavailable'
            : `${lotCount} tax ${lotCount === 1 ? 'lot' : 'lots'}`
        }}<br />
        {{
          coverage.balances === true && heldPrices === 'Held quotes available'
            ? 'Balances and held quotes available'
            : `${coverage.balances === true ? 'Balances available' : 'Balance coverage not confirmed'} · ${heldPrices}`
        }}
      </p>
      <p class="evidence mt-2.5 text-muted-foreground">
        Transaction history<br />
        <template
          v-if="coverage.transaction_history_start_date && coverage.transaction_history_end_date"
        >
          {{ coverage.transaction_history_start_date }} to
          {{ coverage.transaction_history_end_date }}
        </template>
        <template v-else>Coverage dates not reported</template>
      </p>
    </div>
    <details>
      <summary class="cursor-pointer py-1 font-medium text-primary">Source timestamps</summary>
      <dl class="evidence grid gap-1 leading-relaxed">
        <div>
          <dt class="inline">Portfolio as of</dt>
          <dd class="ms-1 inline">
            {{ portfolio.as_of }}
            <span class="whitespace-nowrap">· Sync {{ portfolio.sync.generation }}</span>
          </dd>
        </div>
        <div>
          <dt class="inline">Oldest held quote</dt>
          <dd class="ms-1 inline">{{ oldestQuote ?? 'Unavailable' }}</dd>
        </div>
        <div>
          <dt class="inline">Prices saved</dt>
          <dd class="ms-1 inline">{{ portfolio.prices_updated_at ?? 'Unavailable' }}</dd>
        </div>
        <div>
          <dt class="inline">Sync finished</dt>
          <dd class="ms-1 inline">{{ portfolio.sync.completed_at ?? 'Unavailable' }}</dd>
        </div>
      </dl>
      <details class="evidence mt-2">
        <summary class="cursor-pointer py-1 font-medium text-primary">Source coverage</summary>
        <dl class="grid gap-1">
          <div v-for="(value, key) in coverage" :key="key">
            <dt class="inline">{{ key }}:</dt>
            <dd class="ms-1 inline">
              {{
                value === true
                  ? 'Available'
                  : value === false
                    ? 'Unavailable'
                    : (value ?? 'Not reported')
              }}
            </dd>
          </div>
        </dl>
      </details>
    </details>
  </template>
  <details v-if="diagnostics.length || lastSyncCode" class="request-details text-sm">
    <summary class="cursor-pointer py-1 font-medium text-primary">
      Request technical details
    </summary>
    <ul class="evidence grid list-none gap-1 p-0">
      <li v-for="{ label, code, correlation } in diagnostics" :key="label">
        {{ label }}: <code>{{ code }}</code><template v-if="correlation">
          · Reference {{ correlation }}</template
        >
      </li>
      <li
        v-if="
          lastSyncCode &&
          !diagnostics.some(
            ({ label, code }) => label === 'Sync Portfolio' && code === lastSyncCode,
          )
        "
      >
        Last recorded sync error: <code>{{ lastSyncCode }}</code>
      </li>
    </ul>
  </details>
</template>

<style scoped>
.evidence {
  font-size: 0.8125rem;
  line-height: 1.55;
}
</style>
