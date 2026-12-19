<template>
  <section class="@container grid min-w-0 gap-3 text-sm wrap-anywhere" aria-label="US equities">
    <header class="flex flex-wrap items-center justify-between gap-2">
      <h3 class="m-0! font-semibold">US equities</h3>
      <Badge v-if="transition" variant="secondary">
        US target · {{ formatPercent(transition.target.us_sleeve_whole_portfolio_pct) }} of account
      </Badge>
    </header>
    <p v-if="!transition" class="m-0! text-muted-foreground">US transition data unavailable.</p>
    <template v-else>
      <div class="grid gap-3 @min-[38rem]:grid-cols-2">
        <section class="grid content-start gap-1 rounded-lg border p-3 tabular-nums">
          <h4 class="m-0! font-semibold">Individual stocks</h4>
          <p v-if="!progress" class="m-0! text-muted-foreground">Stock exit metrics unavailable.</p>
          <template v-else>
            <p class="m-0!">
              {{ review ? 'Opening' : 'Current' }}: {{ formatUsd(progress.opening_usd) }} · Names:
              {{ transition.direct_equity_count }}
            </p>
            <p v-if="progress.already_exited" class="m-0!">Already exited — no opening stocks.</p>
            <template v-else-if="review">
              <p class="m-0!">
                Proposed retirement: <strong>{{ formatUsd(progress.retired_usd) }}</strong> ({{
                  formatPercent(progress.retired_pct)
                }}
                of opening stock value)
              </p>
              <p class="m-0!">Remaining: {{ formatUsd(progress.remaining_usd) }}</p>
              <p class="m-0!">
                Names fully exited: {{ progress.exited_tickers.length }}
                <span v-if="progress.exited_tickers.length">
                  · {{ progress.exited_tickers.join(', ') }}</span
                >
              </p>
            </template>
            <p v-else class="m-0! text-muted-foreground">No proposed basket to compare.</p>
          </template>
        </section>
        <section class="grid content-start gap-1 rounded-lg border p-3 tabular-nums">
          <h4 class="m-0! font-semibold">US sleeve composition</h4>
          <p v-for="{ label, state } in states" :key="label" class="m-0!">
            <strong>{{ label }}:</strong> {{ formatUsd(state.us_sleeve_value_usd) }} ({{
              formatPercent(state.us_sleeve_whole_portfolio_pct)
            }}
            of account) · Approved ETFs: {{ formatUsd(state.etf_value_usd) }} ({{
              formatPercent(state.etf_pct)
            }}
            of US sleeve) · Completion ETFs: {{ formatUsd(state.completion_etf_value_usd) }}
          </p>
          <p v-if="transition.completion_etf_tickers.length" class="m-0!">
            {{ review ? 'Opening' : 'Current' }} completion funds:
            {{ transition.completion_etf_tickers.join(', ') }}
          </p>
          <p class="m-0! text-muted-foreground">
            Approved ETF target: {{ formatPercent(transition.target.etf_pct) }} of US sleeve, not a
            stock-exit goal.
          </p>
          <p v-if="allowedEtfTickers" class="m-0!">
            Ranked candidates: {{ allowedEtfTickers.join(', ') || 'None' }}
          </p>
        </section>
      </div>
      <p v-if="review" class="m-0! text-muted-foreground">
        <template v-if="transition.net_out_of_us_usd != null">
          Net out of US equities (negative means inflow):
          {{ formatUsd(transition.net_out_of_us_usd) }}.
        </template>
        Proposed changes use frozen prices. They are not executed trades.
      </p>
    </template>
  </section>
</template>

<script setup lang="ts">
import { computed } from 'vue';
import { Badge } from '@/components/ui/badge';
import { formatPercent, formatUsd } from '@/utils/display-values';
import type { USTransitionResponse } from '@/types/api';

const props = defineProps<{
  transition: USTransitionResponse | null;
  review?: boolean;
  allowedEtfTickers?: readonly string[] | undefined;
}>();
const progress = computed(() => props.transition?.stock_exit);
const states = computed(() => {
  const transition = props.transition;
  if (!transition) return [];
  const rows = [{ label: props.review ? 'Opening' : 'Current', state: transition.current }];
  if (props.review && transition.proposed_basket) {
    rows.push({ label: 'Proposed', state: transition.proposed_basket });
  }
  return rows;
});
</script>
