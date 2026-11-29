<script setup lang="ts">
import { computed } from 'vue';
import { PopoverContent, PopoverPortal, PopoverRoot, PopoverTrigger } from 'reka-ui';
import { useWorkspaceStore } from '@/stores/workspace-store';
import { formatUsd } from '@/utils/display-values';

import { Button } from '@/components/ui/button';

const store = useWorkspaceStore();
const portfolio = computed(() => store.portfolio);
const coverageEntries = computed(() =>
  Object.entries<boolean | string | null>(portfolio.value?.coverage ?? {}),
);
const requiredCoverage = ['positions', 'lots', 'transactions', 'balances', 'quotes'];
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
    requiredCoverage.some((key) => value.coverage[key] !== true)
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
      <Button variant="outline" class="tw:gap-2">
        <span
          aria-hidden="true"
          class="tw:size-2 tw:rounded-full"
          :class="warning ? 'tw:bg-muted-foreground' : 'tw:bg-primary'"
        ></span>
        <span>{{
          portfolio?.status === 'ready'
            ? `As of ${portfolio.as_of}`
            : portfolio
              ? 'Not synced'
              : 'Loading'
        }}</span>
        <span class="tw:sr-only">{{ label }}</span>
      </Button>
    </PopoverTrigger>
    <PopoverPortal>
      <PopoverContent
        class="tw:z-50 tw:max-w-[calc(100vw-2rem)] tw:w-80 tw:border tw:border-border tw:bg-background tw:p-4 tw:text-foreground tw:rounded-md tw:shadow-md"
        align="end"
      >
        <div class="tw:grid tw:gap-3">
          <h2 class="tw:m-0! tw:text-base! tw:font-semibold">Portfolio sync status</h2>
          <dl class="tw:grid tw:gap-2 tw:text-sm">
            <div>
              <dt class="tw:text-muted-foreground">Account</dt>
              <dd>{{ portfolio?.account?.display_name ?? 'Unavailable' }}</dd>
            </div>
            <div>
              <dt class="tw:text-muted-foreground">Portfolio value</dt>
              <dd>
                {{
                  portfolio?.status === 'ready'
                    ? formatUsd(portfolio.portfolio_total_usd)
                    : 'Not available — portfolio not synced'
                }}
              </dd>
            </div>
            <div>
              <dt class="tw:text-muted-foreground">Cash</dt>
              <dd>
                {{
                  portfolio?.status === 'ready'
                    ? formatUsd(portfolio.cash_usd)
                    : 'Not available — portfolio not synced'
                }}
              </dd>
            </div>
            <div>
              <dt class="tw:text-muted-foreground">Sync generation</dt>
              <dd>{{ portfolio ? portfolio.sync.generation : 'Unavailable' }}</dd>
            </div>
          </dl>
          <section aria-label="Data coverage">
            <h3 class="tw:text-sm tw:font-semibold">Data coverage</h3>
            <ul class="tw:m-0 tw:grid tw:gap-1 tw:p-0 tw:text-sm">
              <li v-for="[key, covered] in coverageEntries" :key="key">
                {{ key }}:
                {{
                  covered === true
                    ? 'Available'
                    : covered === false
                      ? 'Unavailable'
                      : (covered ?? 'Not reported')
                }}
              </li>
            </ul>
          </section>
          <p class="tw:m-0 tw:text-sm">
            Last sync error:
            {{ syncError ?? 'None reported' }}
          </p>
        </div>
      </PopoverContent>
    </PopoverPortal>
  </PopoverRoot>
</template>
