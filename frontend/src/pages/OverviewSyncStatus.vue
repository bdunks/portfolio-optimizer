<script setup lang="ts">
import { computed } from 'vue';
import { PopoverContent, PopoverPortal, PopoverRoot, PopoverTrigger } from 'reka-ui';
import { useWorkspaceStore } from '@/stores/workspace-store';
import { formatUsd } from '@/utils/display-values';
import { formatEasternInstant } from '@/utils/date-display';

import { Button } from '@/components/ui/button';

import { selectRequiredPortfolioCoverage } from '@/stores/workspace-selectors';
const store = useWorkspaceStore();
const portfolio = computed(() => store.portfolio);
const oldestQuote = computed(
  () =>
    portfolio.value?.positions
      .flatMap(({ quote_as_of }) => (quote_as_of ? [quote_as_of] : []))
      .sort()[0] ?? null,
);
const quoteStatuses = computed(() => [
  ...new Set(
    portfolio.value?.positions.flatMap(({ quote_status }) =>
      quote_status ? [quote_status] : [],
    ) ?? [],
  ),
]);
const coverageEntries = computed(() =>
  Object.entries<boolean | string | null>(portfolio.value?.coverage ?? {}),
);
const syncError = computed(() => {
  const code = portfolio.value?.sync.last_error_code;
  const summary = portfolio.value?.sync.last_error_summary;
  return code && summary ? `${code}: ${summary}` : code || summary || null;
});
const warning = computed(() => {
  const value = portfolio.value;
  return (
    !value ||
    value.status !== 'ready' ||
    store.resourceFreshness.portfolio.status !== 'fresh' ||
    !value.sync.complete ||
    Boolean(syncError.value) ||
    Boolean(value.sync.omitted_tickers?.length) ||
    Boolean(value.unpriced_tickers?.length) ||
    selectRequiredPortfolioCoverage(value.source).some((key) => value.coverage[key] !== true)
  );
});
const label = computed(() =>
  !portfolio.value || portfolio.value.status === 'not_synced'
    ? 'Not synced'
    : warning.value
      ? 'Attention needed'
      : 'Portfolio data current',
);
</script>

<template>
  <PopoverRoot>
    <PopoverTrigger as-child>
      <Button
        variant="outline"
        class="h-auto max-w-full min-w-0 flex-wrap justify-start gap-2 whitespace-normal"
      >
        <span
          aria-hidden="true"
          class="size-2 shrink-0 rounded-full"
          :class="warning ? 'bg-warning' : 'bg-positive'"
        ></span>
        <span class="min-w-0 break-all">{{
          portfolio?.status === 'ready'
            ? `Portfolio as of ${formatEasternInstant(portfolio.as_of)}`
            : portfolio
              ? 'Not synced'
              : 'Loading'
        }}</span>
        <span
          v-if="portfolio?.status === 'ready'"
          class="min-w-0"
          :class="warning ? 'text-warning' : 'text-positive'"
          >{{ label }}</span
        >
        <span v-if="portfolio?.status === 'ready' && portfolio.source.toUpperCase() === 'ETRADE'">
          {{
            !portfolio.positions.length
              ? 'No holdings to price'
              : oldestQuote
                ? `Oldest held quote: ${formatEasternInstant(oldestQuote)}`
                : 'Held quotes unavailable'
          }}
        </span>
      </Button>
    </PopoverTrigger>
    <PopoverPortal>
      <PopoverContent
        class="z-50 max-w-[calc(100vw-2rem)] w-80 border border-border bg-popover p-4 text-foreground rounded-md shadow-md"
        align="end"
      >
        <div class="grid gap-3">
          <h2 class="m-0! text-base! font-semibold">Portfolio sync status</h2>
          <dl class="grid gap-2 text-sm">
            <div>
              <dt class="text-muted-foreground">Account</dt>
              <dd>{{ portfolio?.account?.display_name ?? 'Unavailable' }}</dd>
            </div>
            <div>
              <dt class="text-muted-foreground">Portfolio value</dt>
              <dd class="tabular-nums">
                {{
                  portfolio?.status === 'ready'
                    ? formatUsd(portfolio.portfolio_total_usd)
                    : 'Not available — portfolio not synced'
                }}
              </dd>
            </div>
            <div>
              <dt class="text-muted-foreground">Cash</dt>
              <dd class="tabular-nums">
                {{
                  portfolio?.status === 'ready'
                    ? formatUsd(portfolio.cash_usd)
                    : 'Not available — portfolio not synced'
                }}
              </dd>
            </div>
            <div>
              <dt class="text-muted-foreground">Sync generation</dt>
              <dd class="tabular-nums">
                {{ portfolio ? portfolio.sync.generation : 'Unavailable' }}
              </dd>
            </div>
            <div
              v-if="
                portfolio?.status === 'ready' &&
                portfolio.source.toUpperCase() === 'ETRADE' &&
                portfolio.positions.length > 0
              "
            >
              <dt class="text-muted-foreground">E*TRADE held prices</dt>
              <dd>Last trade, not an executable price</dd>
              <dd>Oldest broker quote: {{ formatEasternInstant(oldestQuote) }}</dd>
              <dd>Broker status: {{ quoteStatuses.join(', ') || 'Not reported' }}</dd>
              <dd>
                Prices updated locally: {{ formatEasternInstant(portfolio.prices_updated_at) }}
              </dd>
            </div>
            <div v-if="portfolio?.status === 'ready'">
              <dt class="text-muted-foreground">Source timestamps</dt>
              <dd class="break-words">Snapshot: {{ portfolio.as_of || 'Unavailable' }}</dd>
              <dd class="break-words">
                Local prices updated: {{ portfolio.prices_updated_at || 'Unavailable' }}
              </dd>
              <dd v-if="oldestQuote" class="break-words">Oldest held quote: {{ oldestQuote }}</dd>
            </div>
          </dl>
          <section aria-label="Data coverage">
            <h3 class="text-sm font-semibold">Data coverage</h3>
            <ul class="m-0 grid gap-1 p-0 text-sm">
              <li v-for="[key, covered] in coverageEntries" :key="key">
                {{ key }}:
                <span
                  :class="
                    covered === true ? 'text-positive' : covered === false ? 'text-warning' : ''
                  "
                  >{{
                    covered === true
                      ? 'Available'
                      : covered === false
                        ? 'Unavailable'
                        : (covered ?? 'Not reported')
                  }}</span
                >
              </li>
            </ul>
          </section>
          <p class="m-0 text-sm">
            Last sync error:
            <span :class="syncError ? 'text-negative' : ''">{{
              syncError ?? 'None reported'
            }}</span>
          </p>
        </div>
      </PopoverContent>
    </PopoverPortal>
  </PopoverRoot>
</template>
