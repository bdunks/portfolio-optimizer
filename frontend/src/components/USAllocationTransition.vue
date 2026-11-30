<template>
  <section
    class="transition-hero @container flex min-w-0 flex-col gap-4"
    aria-labelledby="transition-title"
  >
    <header class="flex flex-wrap items-start justify-between gap-3">
      <div class="min-w-0">
        <h2 id="transition-title" class="m-0! text-lg font-semibold">US Equities Transition</h2>
        <p class="mt-1 text-sm text-muted-foreground">Direct Indexing → ETFs</p>
      </div>
      <Badge v-if="transition" variant="secondary" class="shrink-0">
        Target · {{ formatPercent(transition.target.us_sleeve_whole_portfolio_pct) }} of portfolio
      </Badge>
      <div v-if="transition" class="ml-auto grid min-w-36 gap-1 text-right">
        <template v-if="transition.current.etf_pct !== null">
          <p class="progress-label m-0! text-xs">
            <strong class="tabular-nums">{{ formatPercent(transition.current.etf_pct) }}</strong> in
            ETFs today
          </p>
          <div
            class="progress-track h-2 overflow-hidden rounded-full bg-muted ring-1 ring-foreground"
            role="progressbar"
            aria-label="Current ETF share of US sleeve"
            :aria-valuenow="clampedCurrentEtfPct"
            aria-valuemin="0"
            aria-valuemax="100"
            :aria-valuetext="formatPercent(transition.current.etf_pct)"
          >
            <span
              class="block h-full rounded-full bg-primary"
              :style="{ width: `${clampedCurrentEtfPct}%` }"
            />
          </div>
        </template>
        <p v-else class="progress-label m-0! text-xs">Current ETF share unavailable</p>
      </div>
    </header>

    <p v-if="!transition" role="status" class="m-0! text-sm text-muted-foreground">
      US transition data unavailable.
    </p>
    <template v-else>
      <div class="transition-grid grid min-w-0 gap-3 @min-[60rem]:grid-cols-3 @min-[60rem]:gap-4">
        <section
          class="transition-values grid min-w-0 content-start gap-2"
          aria-label="US allocation percentages"
        >
          <div
            class="value-group min-w-0 rounded-lg border border-border bg-muted/30 p-2 @min-[60rem]:p-3"
          >
            <h3 class="m-0! mb-2 text-sm font-semibold">Current</h3>
            <dl class="m-0! grid gap-1.5 text-sm">
              <div class="flex items-start justify-between gap-2">
                <dt class="text-muted-foreground">ETF sleeve</dt>
                <dd class="m-0! text-right tabular-nums">
                  {{ formatPercent(transition.current.etf_pct) }}
                </dd>
              </div>
              <div class="flex items-start justify-between gap-2">
                <dt class="text-muted-foreground">Direct indexing</dt>
                <dd class="m-0! text-right tabular-nums">
                  {{ formatPercent(transition.current.direct_index_pct) }}
                </dd>
              </div>
            </dl>
          </div>
          <div
            class="value-group min-w-0 rounded-lg border border-border bg-muted/30 p-2 @min-[60rem]:p-3"
          >
            <h3 class="m-0! mb-2 text-sm font-semibold">Proposed basket</h3>
            <dl class="m-0! grid gap-1.5 text-sm" v-if="transition.proposed_basket">
              <div class="flex items-start justify-between gap-2">
                <dt class="text-muted-foreground">ETF sleeve</dt>
                <dd class="m-0! text-right tabular-nums">
                  {{ formatPercent(transition.proposed_basket.etf_pct) }}
                </dd>
              </div>
              <div class="flex items-start justify-between gap-2">
                <dt class="text-muted-foreground">Direct indexing</dt>
                <dd class="m-0! text-right tabular-nums">
                  {{ formatPercent(transition.proposed_basket.direct_index_pct) }}
                </dd>
              </div>
            </dl>
            <p v-else class="m-0! text-sm text-muted-foreground">No proposed basket returned.</p>
          </div>
          <div
            class="value-group min-w-0 rounded-lg border border-border bg-muted/30 p-2 @min-[60rem]:p-3"
            role="region"
            aria-label="Policy target"
          >
            <h3 class="m-0! mb-2 text-sm font-semibold">Policy target</h3>
            <dl class="m-0! grid gap-1.5 text-sm">
              <div class="flex items-start justify-between gap-2">
                <dt class="text-muted-foreground">ETF sleeve</dt>
                <dd class="m-0! text-right tabular-nums">
                  {{ formatPercent(transition.target.etf_pct) }}
                </dd>
              </div>
              <div class="flex items-start justify-between gap-2">
                <dt class="text-muted-foreground">Direct indexing</dt>
                <dd class="m-0! text-right tabular-nums">
                  {{ formatPercent(transition.target.direct_index_pct) }}
                </dd>
              </div>
            </dl>
          </div>
        </section>

        <section
          class="transition-flow grid min-w-0 content-center gap-3 border-y border-border py-3 @min-[60rem]:border-x @min-[60rem]:border-y-0 @min-[60rem]:px-4"
          aria-label="Current and proposed allocation flow to target"
        >
          <div class="flex flex-wrap justify-between gap-2 text-sm font-medium">
            <p class="m-0! text-xs text-muted-foreground">Percentages within the US sleeve</p>
            <span>Current (within US sleeve)</span>
            <span>Proposed basket → Policy target</span>
          </div>
          <div
            class="flow-track grid min-w-0 gap-1 @min-[60rem]:flex @min-[60rem]:items-center @min-[60rem]:justify-center"
            aria-hidden="true"
          >
            <div
              class="flow-pair grid min-w-0 grid-cols-2 items-center gap-2 @min-[60rem]:flex @min-[60rem]:flex-1 @min-[60rem]:flex-col @min-[60rem]:gap-1"
            >
              <span
                class="flow-node min-w-0 rounded-lg border border-input bg-accent/40 px-1 py-2 text-center text-xs tabular-nums wrap-anywhere @min-[60rem]:w-full @min-[60rem]:px-2"
                >ETF {{ formatPercent(transition.current.etf_pct) }}</span
              >
              <span
                class="flow-node min-w-0 rounded-lg border border-input bg-accent/40 px-1 py-2 text-center text-xs tabular-nums wrap-anywhere @min-[60rem]:w-full @min-[60rem]:px-2"
                >DI {{ formatPercent(transition.current.direct_index_pct) }}</span
              >
            </div>
            <svg
              class="flow-arrow size-4 justify-self-center rotate-90 fill-none stroke-muted-foreground stroke-2 [stroke-linecap:round] [stroke-linejoin:round] @min-[60rem]:h-6 @min-[60rem]:w-5 @min-[60rem]:rotate-0"
              viewBox="0 0 48 24"
              focusable="false"
            >
              <path d="M2 12h40m-9-9 9 9-9 9" />
            </svg>
            <div
              class="flow-pair grid min-w-0 grid-cols-2 items-center gap-2 @min-[60rem]:flex @min-[60rem]:flex-1 @min-[60rem]:flex-col @min-[60rem]:gap-1"
            >
              <span
                class="flow-node min-w-0 rounded-lg border border-input bg-accent/40 px-1 py-2 text-center text-xs tabular-nums wrap-anywhere @min-[60rem]:w-full @min-[60rem]:px-2"
                >ETF {{ formatPercent(transition.proposed_basket?.etf_pct, '—') }}</span
              >
              <span
                class="flow-node min-w-0 rounded-lg border border-input bg-accent/40 px-1 py-2 text-center text-xs tabular-nums wrap-anywhere @min-[60rem]:w-full @min-[60rem]:px-2"
                >DI {{ formatPercent(transition.proposed_basket?.direct_index_pct, '—') }}</span
              >
            </div>
            <svg
              class="flow-arrow size-4 justify-self-center rotate-90 fill-none stroke-muted-foreground stroke-2 [stroke-linecap:round] [stroke-linejoin:round] @min-[60rem]:h-6 @min-[60rem]:w-5 @min-[60rem]:rotate-0"
              viewBox="0 0 48 24"
              focusable="false"
            >
              <path d="M2 12h40m-9-9 9 9-9 9" />
            </svg>
            <div
              class="flow-pair grid min-w-0 grid-cols-2 items-center gap-2 @min-[60rem]:flex @min-[60rem]:flex-1 @min-[60rem]:flex-col @min-[60rem]:gap-1"
            >
              <span
                class="flow-node min-w-0 rounded-lg border border-input bg-accent/40 px-1 py-2 text-center text-xs tabular-nums wrap-anywhere @min-[60rem]:w-full @min-[60rem]:px-2"
                >ETF {{ formatPercent(transition.target.etf_pct) }}</span
              >
              <span
                class="flow-node min-w-0 rounded-lg border border-input bg-accent/40 px-1 py-2 text-center text-xs tabular-nums wrap-anywhere @min-[60rem]:w-full @min-[60rem]:px-2"
                >DI {{ formatPercent(transition.target.direct_index_pct) }}</span
              >
            </div>
          </div>
        </section>

        <section
          class="transition-details grid min-w-0 content-start gap-2"
          aria-label="ETF candidates and direct-index holdings"
        >
          <div
            class="detail-group min-w-0 rounded-lg border border-border bg-muted/30 p-2 @min-[60rem]:p-3"
          >
            <h3 class="m-0! mb-2 text-sm font-semibold">Target ETF sleeve</h3>
            <ul
              v-if="allowedEtfTickers.length"
              class="ticker-list m-0! flex list-none flex-wrap gap-1.5 p-0!"
            >
              <li v-for="ticker in allowedEtfTickers" :key="ticker">
                <Badge variant="outline">{{ ticker }}</Badge>
              </li>
            </ul>
            <p v-else class="m-0! text-sm text-muted-foreground">No allowed ETF tickers.</p>
          </div>
          <div
            class="detail-group min-w-0 rounded-lg border border-border bg-muted/30 p-2 @min-[60rem]:p-3"
          >
            <h3 class="m-0! mb-2 text-sm font-semibold">Current direct-index sleeve</h3>
            <p class="m-0! text-sm tabular-nums">
              {{ transition.direct_equity_count }} individual equities
            </p>
            <p class="mt-1! text-xs text-muted-foreground">Completion tickers</p>
            <ul
              v-if="transition.completion_etf_tickers.length"
              class="ticker-list m-0! flex list-none flex-wrap gap-1.5 p-0!"
            >
              <li v-for="ticker in transition.completion_etf_tickers" :key="ticker">
                <Badge variant="secondary">{{ ticker }}</Badge>
              </li>
            </ul>
            <p v-else class="m-0! text-sm text-muted-foreground">No completion tickers returned.</p>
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
