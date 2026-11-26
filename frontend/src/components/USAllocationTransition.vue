<template>
  <section class="transition-hero tw:min-w-0 tw:space-y-4" aria-labelledby="transition-title">
    <header class="tw:flex tw:flex-wrap tw:items-start tw:justify-between tw:gap-3">
      <div class="tw:min-w-0">
        <h2 id="transition-title" class="tw:m-0! tw:text-lg tw:font-semibold">
          US Equities Transition
        </h2>
        <p class="tw:mt-1 tw:text-sm tw:text-muted-foreground">Direct Indexing → ETFs</p>
      </div>
      <Badge v-if="transition" variant="secondary" class="tw:shrink-0">
        Target · {{ formatPercent(transition.target.us_sleeve_whole_portfolio_pct) }} of portfolio
      </Badge>
      <div v-if="transition" class="tw:ml-auto tw:grid tw:min-w-36 tw:gap-1 tw:text-right">
        <template v-if="transition.current.etf_pct !== null">
          <p class="progress-label">
            <strong>{{ formatPercent(transition.current.etf_pct) }}</strong> in ETFs today
          </p>
          <div
            class="progress-track"
            role="progressbar"
            aria-label="Current ETF share of US sleeve"
            :aria-valuenow="clampedCurrentEtfPct"
            aria-valuemin="0"
            aria-valuemax="100"
            :aria-valuetext="formatPercent(transition.current.etf_pct)"
          >
            <span :style="{ width: `${clampedCurrentEtfPct}%` }" />
          </div>
        </template>
        <p v-else class="progress-label">Current ETF share unavailable</p>
      </div>
    </header>

    <p v-if="!transition" role="status" class="tw:m-0! tw:text-sm tw:text-muted-foreground">
      US transition data unavailable.
    </p>
    <template v-else>
      <div class="transition-grid">
        <section class="transition-values" aria-label="US allocation percentages">
          <div class="value-group">
            <h3>Current</h3>
            <dl>
              <div>
                <dt>ETF sleeve</dt>
                <dd>{{ formatPercent(transition.current.etf_pct) }}</dd>
              </div>
              <div>
                <dt>Direct indexing</dt>
                <dd>{{ formatPercent(transition.current.direct_index_pct) }}</dd>
              </div>
            </dl>
          </div>
          <div class="value-group">
            <h3>Proposed basket</h3>
            <dl v-if="transition.proposed_basket">
              <div>
                <dt>ETF sleeve</dt>
                <dd>{{ formatPercent(transition.proposed_basket.etf_pct) }}</dd>
              </div>
              <div>
                <dt>Direct indexing</dt>
                <dd>{{ formatPercent(transition.proposed_basket.direct_index_pct) }}</dd>
              </div>
            </dl>
            <p v-else class="tw:m-0! tw:text-sm tw:text-muted-foreground">
              No proposed basket returned.
            </p>
          </div>
          <div class="value-group" role="region" aria-label="Policy target">
            <h3>Policy target</h3>
            <dl>
              <div>
                <dt>ETF sleeve</dt>
                <dd>{{ formatPercent(transition.target.etf_pct) }}</dd>
              </div>
              <div>
                <dt>Direct indexing</dt>
                <dd>{{ formatPercent(transition.target.direct_index_pct) }}</dd>
              </div>
            </dl>
          </div>
        </section>

        <section
          class="transition-flow"
          aria-label="Current and proposed allocation flow to target"
        >
          <div class="tw:flex tw:flex-wrap tw:justify-between tw:gap-2 tw:text-sm tw:font-medium">
            <p class="tw:m-0! tw:text-xs tw:text-muted-foreground">
              Percentages within the US sleeve
            </p>
            <span>Current (within US sleeve)</span>
            <span>Proposed basket → Policy target</span>
          </div>
          <div class="flow-track" aria-hidden="true">
            <div class="flow-pair">
              <span class="flow-node">ETF {{ formatPercent(transition.current.etf_pct) }}</span>
              <span class="flow-node"
                >DI {{ formatPercent(transition.current.direct_index_pct) }}</span
              >
            </div>
            <svg class="flow-arrow" viewBox="0 0 48 24" focusable="false">
              <path d="M2 12h40m-9-9 9 9-9 9" />
            </svg>
            <div class="flow-pair">
              <span class="flow-node"
                >ETF {{ formatPercent(transition.proposed_basket?.etf_pct, '—') }}</span
              >
              <span class="flow-node"
                >DI {{ formatPercent(transition.proposed_basket?.direct_index_pct, '—') }}</span
              >
            </div>
            <svg class="flow-arrow" viewBox="0 0 48 24" focusable="false">
              <path d="M2 12h40m-9-9 9 9-9 9" />
            </svg>
            <div class="flow-pair">
              <span class="flow-node">ETF {{ formatPercent(transition.target.etf_pct) }}</span>
              <span class="flow-node"
                >DI {{ formatPercent(transition.target.direct_index_pct) }}</span
              >
            </div>
          </div>
        </section>

        <section class="transition-details" aria-label="ETF candidates and direct-index holdings">
          <div class="detail-group">
            <h3>Target ETF sleeve</h3>
            <ul v-if="allowedEtfTickers.length" class="ticker-list">
              <li v-for="ticker in allowedEtfTickers" :key="ticker">
                <Badge variant="outline">{{ ticker }}</Badge>
              </li>
            </ul>
            <p v-else class="tw:m-0! tw:text-sm tw:text-muted-foreground">
              No allowed ETF tickers.
            </p>
          </div>
          <div class="detail-group">
            <h3>Current direct-index sleeve</h3>
            <p class="tw:m-0! tw:text-sm">
              {{ transition.direct_equity_count }} individual equities
            </p>
            <p class="tw:mt-1! tw:text-xs tw:text-muted-foreground">Completion tickers</p>
            <ul v-if="transition.completion_etf_tickers.length" class="ticker-list">
              <li v-for="ticker in transition.completion_etf_tickers" :key="ticker">
                <Badge variant="secondary">{{ ticker }}</Badge>
              </li>
            </ul>
            <p v-else class="tw:m-0! tw:text-sm tw:text-muted-foreground">
              No completion tickers returned.
            </p>
          </div>
        </section>
      </div>
    </template>
  </section>
</template>

<script setup lang="ts">
import { computed } from 'vue';
import { Badge } from '@/components/ui/badge';
import { formatPercent } from '@/utils/display-values';
import type { USTransitionResponse } from '@/types/api';

const props = defineProps<{
  transition: USTransitionResponse | null;
  allowedEtfTickers: readonly string[];
}>();
const clampedCurrentEtfPct = computed(() => {
  const value = props.transition?.current.etf_pct;
  if (value === null || value === undefined) return 0;
  const numeric = Number(value);
  return Number.isFinite(numeric) ? Math.min(100, Math.max(0, numeric)) : 0;
});
</script>

<style scoped>
.transition-hero {
  container-type: inline-size;
}
.transition-grid {
  display: grid;
  min-width: 0;
  grid-template-columns: minmax(0, 1fr);
  gap: 12px;
}
.value-group,
.detail-group {
  min-width: 0;
  border: 1px solid var(--border);
  border-radius: var(--radius);
  padding: 8px;
}
.value-group + .value-group,
.detail-group + .detail-group {
  margin-top: 8px;
}
.value-group h3,
.detail-group h3 {
  margin: 0 0 8px;
  font-size: var(--tw-text-sm);
  font-weight: 600;
}
.value-group dl {
  display: grid;
  gap: 6px;
  margin: 0;
}
.value-group dl > div {
  display: flex;
  justify-content: space-between;
  gap: 8px;
  font-size: var(--tw-text-sm);
}
.value-group dt {
  color: var(--muted-foreground);
}
.value-group dd {
  margin: 0;
  font-variant-numeric: tabular-nums;
  text-align: right;
}
.transition-flow {
  display: grid;
  align-content: center;
  gap: 12px;
  min-width: 0;
  border-block: 1px solid var(--border);
  padding: 12px 0;
}
.flow-track {
  display: grid;
  min-width: 0;
  gap: 4px;
}
.flow-pair {
  display: grid;
  min-width: 0;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  align-items: center;
  gap: 8px;
}
.flow-node {
  min-width: 0;
  border: 1px solid var(--border);
  border-radius: var(--radius);
  padding: 8px 4px;
  font-size: var(--tw-text-xs);
  text-align: center;
  font-variant-numeric: tabular-nums;
  overflow-wrap: anywhere;
}
.flow-arrow {
  width: 16px;
  height: 14px;
  justify-self: center;
  transform: rotate(90deg);
  fill: none;
  stroke: var(--muted-foreground);
  stroke-linecap: round;
  stroke-linejoin: round;
  stroke-width: 2;
}
.progress-label {
  margin: 0;
  font-size: var(--tw-text-xs);
}
.progress-label strong {
  font-variant-numeric: tabular-nums;
}
.progress-track {
  height: 6px;
  overflow: hidden;
  border-radius: 999px;
  background: var(--muted);
}
.progress-track span {
  display: block;
  height: 100%;
  border-radius: inherit;
  background: var(--primary);
}
.ticker-list {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
  margin: 0;
  padding: 0;
  list-style: none;
}
@container (min-width: 60rem) {
  .transition-grid {
    grid-template-columns: repeat(3, minmax(0, 1fr));
    gap: 16px;
  }
  .transition-grid > .transition-values,
  .transition-grid > .transition-flow,
  .transition-grid > .transition-details {
    min-width: 0;
  }
  .value-group,
  .detail-group {
    border: 1px solid var(--border);
    padding: 12px;
  }
  .value-group + .value-group,
  .detail-group + .detail-group {
    margin-top: 10px;
  }
  .transition-flow {
    border-block: 0;
    border-inline: 1px solid var(--border);
    padding: 12px 16px;
  }
  .flow-track {
    display: flex;
    align-items: center;
    justify-content: center;
    gap: 4px;
  }
  .flow-pair {
    display: flex;
    flex-direction: column;
    flex: 1 1 0;
    gap: 4px;
  }
  .flow-node {
    width: 100%;
    padding: 8px;
    overflow-wrap: anywhere;
  }
  .flow-arrow {
    width: 20px;
    height: 24px;
    min-width: 0;
    flex: 0 1 20px;
    transform: none;
  }
}
</style>
