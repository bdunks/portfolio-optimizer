<script setup lang="ts">
import { computed, ref } from 'vue';
import { ChevronDown } from '@lucide/vue';
import { Alert, AlertDescription } from '@/components/ui/alert';
import { Button } from '@/components/ui/button';
import type {
  ExposureCacheTickerResponse,
  ManagedTransitionResponse,
  PolicyDocument,
  PortfolioReadyResponse,
  TransitionBudgetResponse,
} from '@/types/api';
import { formatEasternInstant } from '@/utils/date-display';
import { formatPercent, formatUsd } from '@/utils/display-values';
import { exactUsdRatio, fractionToPercentString, isZeroExactUsd } from '@/utils/exact-usd';
import { shareOf } from './overview-values';

const props = defineProps<{
  portfolio: PortfolioReadyResponse | null;
  comparisonAvailable: boolean;
  policy: PolicyDocument | null;
  transition: ManagedTransitionResponse | null;
  budget: TransitionBudgetResponse | null;
  exposureCache: readonly ExposureCacheTickerResponse[] | null;
  exposurePending: boolean;
  exposureError: string | null;
  exposureLoadError: string | null;
}>();
const emit = defineEmits<{ refresh: [] }>();
const lookOpen = ref(false);
const us = computed(() => (props.comparisonAvailable ? props.portfolio?.us_transition : null));
const mix = computed(() => {
  const transition = us.value;
  if (!transition) return [];
  const current = transition.current;
  const protectedTickers = transition.completion_etf_tickers;
  const approved = (props.portfolio?.positions ?? [])
    .filter(
      (position) =>
        position.asset_type === 'ETF' &&
        position.sleeve_key === transition.sleeve_key &&
        !protectedTickers.includes(position.ticker),
    )
    .map((position) => position.ticker);
  const rows = [
    {
      name: 'Approved ETFs',
      qualifier: approved.join(', '),
      amount: current.etf_value_usd,
      summary: 'approved ETFs',
    },
    {
      name: 'Individual stocks',
      qualifier: transition.stock_exit ? String(transition.direct_equity_count) : '',
      amount: transition.stock_exit?.opening_usd,
      summary: 'individual stocks',
    },
    {
      name: 'Completion funds',
      qualifier: protectedTickers.join(', '),
      amount: current.completion_etf_value_usd,
      summary: 'completion funds',
    },
  ];
  return rows.map((row) => ({
    ...row,
    usShare: shareOf(row.amount, current.us_sleeve_value_usd),
    accountShare: shareOf(row.amount, props.portfolio?.portfolio_total_usd),
  }));
});
const settings = computed(() => props.policy?.settings);
const sleeves = computed(() =>
  [...(props.policy?.sleeves ?? [])].sort(
    (a, b) =>
      a.sort_order - b.sort_order ||
      (a.sleeve_key < b.sleeve_key ? -1 : a.sleeve_key > b.sleeve_key ? 1 : 0),
  ),
);
const exitPolicy = computed(() =>
  settings.value?.stock_exit === 'full' ? 'Full stock exit over time' : 'Hold individual stocks',
);
const providers = { ishares: 'iShares', vanguard: 'Vanguard', manual_csv: 'Local CSV' } as const;
const summary = computed(() => {
  if (!props.exposureCache)
    return props.exposureLoadError ? 'Cache unavailable' : 'Loading cached data…';
  if (!props.exposureCache.length) return 'No look-through source configured';
  const reporting = props.exposureCache.filter((item) => item.dimensions.length > 0);
  const dates = [
    ...new Set(reporting.flatMap((item) => (item.as_of_date ? [item.as_of_date] : []))),
  ].sort();
  const dateLabel =
    dates.length === 1
      ? `Holdings dated ${dates[0]}`
      : dates.length
        ? `Oldest holdings dated ${dates[0]}`
        : 'Holdings dates unavailable';
  const stale = reporting.some((item) => item.freshness === 'stale');
  const partial = reporting.some(
    (item) =>
      !['security', 'sector'].every((key) =>
        item.dimensions.some((dimension) => dimension.dimension === key && dimension.complete),
      ),
  );
  return [
    `${reporting.length} of ${props.exposureCache.length} ${props.exposureCache.length === 1 ? 'fund' : 'funds'} reporting`,
    dateLabel,
    stale ? 'Stale source data' : '',
    partial ? 'Incomplete coverage' : '',
  ]
    .filter(Boolean)
    .join(' · ');
});
const commonDownload = computed(() => {
  const cache = props.exposureCache;
  const first = cache?.[0]?.cached_at;
  return first && cache?.length && cache.every((item) => item.cached_at === first) ? first : null;
});
const failed = computed(
  () => props.exposureCache?.filter((item) => item.last_attempt_status === 'failure') ?? [],
);

function coverage(item: ExposureCacheTickerResponse, key: string) {
  const dimension = item.dimensions.find((entry) => entry.dimension === key);
  if (!dimension) return 'Not reported';
  const ratio = exactUsdRatio(dimension.covered_weight);
  const unmapped = ratio ? ratio.denominator - ratio.numerator : 0n;
  const mapped =
    ratio && unmapped > 0n && unmapped * 10_000n < ratio.denominator
      ? '>99.99%'
      : formatPercent(fractionToPercentString(dimension.covered_weight));
  return `${mapped}${dimension.complete ? '' : ' (partial)'}`;
}
</script>

<template>
  <div class="disclosures">
    <details v-if="portfolio" class="fold">
      <summary class="trigger">
        <span class="fold-label"><ChevronDown aria-hidden="true" />US equity mix</span>
        <span class="description">{{
          mix.length
            ? mix
                .map((row) =>
                  row.usShare === 'Unavailable'
                    ? `${row.summary} share unavailable`
                    : `${row.usShare} ${row.summary}`,
                )
                .join(' · ')
            : 'Current mix unavailable'
        }}</span>
      </summary>
      <div class="detail">
        <template v-if="mix.length">
          <table role="table" aria-label="Holdings within US equities">
            <thead role="rowgroup">
              <tr role="row">
                <th scope="col" role="columnheader">Holdings</th>
                <th scope="col" role="columnheader">Value</th>
                <th scope="col" role="columnheader">Share of US equities</th>
                <th scope="col" role="columnheader">Share of portfolio</th>
              </tr>
            </thead>
            <tbody role="rowgroup">
              <tr v-for="row in mix" :key="row.name" role="row">
                <th scope="row" role="rowheader">
                  {{ row.name }}{{ row.qualifier ? ` · ${row.qualifier}` : '' }}
                </th>
                <td role="cell" class="mix-amount">
                  <span class="mobile-label" aria-hidden="true">Value</span
                  >{{ formatUsd(row.amount) }}
                </td>
                <td role="cell">
                  <span class="mobile-label" aria-hidden="true">US share</span>{{ row.usShare }}
                </td>
                <td role="cell">
                  <span class="mobile-label" aria-hidden="true">Portfolio share</span
                  >{{ row.accountShare }}
                </td>
              </tr>
            </tbody>
          </table>
          <p v-if="settings || us?.completion_etf_tickers.length">
            <template v-if="settings?.stock_exit === 'full'"
              >Policy calls for exiting individual stocks over time.
            </template>
            <template v-else-if="settings">Policy holds individual stocks. </template>
            <template v-if="us?.completion_etf_tickers.length">
              {{ us.completion_etf_tickers.join(', ') }}
              {{
                us.completion_etf_tickers.length === 1
                  ? 'is protected and does'
                  : 'are protected and do'
              }}
              not count toward the stock exit.
            </template>
          </p>
        </template>
        <p v-else>There is no verified US equity mix to compare.</p>
      </div>
    </details>

    <section class="fold" aria-label="ETF look-through">
      <div class="flex flex-wrap items-center gap-x-[18px]">
        <Button
          type="button"
          variant="ghost"
          class="trigger look-trigger"
          aria-controls="overview-exposure"
          :aria-expanded="lookOpen"
          @click="lookOpen = !lookOpen"
        >
          <span class="fold-label"><ChevronDown aria-hidden="true" />ETF look-through</span>
          <span class="description" aria-hidden="true">{{ summary }}</span>
        </Button>
        <Button
          type="button"
          variant="outline"
          class="refresh-exposure"
          :aria-disabled="exposurePending"
          :aria-busy="exposurePending"
          @click="emit('refresh')"
        >
          {{ exposurePending ? 'Refreshing ETF look-through…' : 'Refresh ETF Look-Through' }}
        </Button>
      </div>
      <span class="sr-only" role="status">{{
        exposurePending ? 'Refreshing ETF look-through.' : summary
      }}</span>
      <Alert
        v-if="exposureError || exposureLoadError || failed.length"
        variant="negative"
        role="alert"
        class="my-2"
      >
        <AlertDescription>
          <p v-if="exposureError">ETF look-through could not be refreshed. {{ exposureError }}</p>
          <p v-if="exposureLoadError">
            Look-through status could not be loaded. {{ exposureLoadError }}
          </p>
          <p v-if="failed.length">
            Latest attempt failed for {{ failed.map((item) => item.ticker).join(', ') }}.
          </p>
          <p v-if="exposureCache?.some((item) => item.cached_at)">
            Any previously downloaded holdings remain dated below.
          </p>
        </AlertDescription>
      </Alert>
      <div v-show="lookOpen" id="overview-exposure" class="detail">
        <template v-if="exposureCache?.length">
          <table role="table" aria-label="ETF holdings coverage by source">
            <thead role="rowgroup">
              <tr role="row">
                <th scope="col" role="columnheader">Fund</th>
                <th scope="col" role="columnheader">Provider</th>
                <th scope="col" role="columnheader">Holdings date</th>
                <th scope="col" role="columnheader">Security coverage</th>
                <th scope="col" role="columnheader">Sector coverage</th>
              </tr>
            </thead>
            <tbody role="rowgroup">
              <tr v-for="item in exposureCache" :key="item.ticker" role="row">
                <th scope="row" role="rowheader">{{ item.ticker }}</th>
                <td role="cell">
                  <span class="mobile-label" aria-hidden="true">Provider</span
                  >{{ providers[item.provider ?? item.configured_provider] }}
                </td>
                <td role="cell">
                  <span class="mobile-label" aria-hidden="true">Holdings date</span
                  >{{ item.as_of_date ?? 'Not yet cached'
                  }}{{ item.freshness === 'stale' ? ' (stale)' : '' }}
                </td>
                <td role="cell">
                  <span class="mobile-label" aria-hidden="true">Securities</span
                  >{{ coverage(item, 'security') }}
                </td>
                <td role="cell">
                  <span class="mobile-label" aria-hidden="true">Sectors</span
                  >{{ coverage(item, 'sector') }}
                </td>
              </tr>
            </tbody>
          </table>
          <p class="text-muted-foreground">
            <template v-if="commonDownload"
              >Holdings cached {{ formatEasternInstant(commonDownload) }}.
            </template>
            IVV is the benchmark for individual stocks. Look-through is analysis, not a sale
            restriction.
          </p>
          <details class="mt-2">
            <summary class="cursor-pointer py-1 font-medium text-primary">
              Downloads, refresh attempts and coverage details
            </summary>
            <ul class="mt-1 grid list-none gap-3 p-0">
              <li v-for="item in exposureCache" :key="item.ticker">
                <strong>{{ item.ticker }}</strong> · Cached
                {{ formatEasternInstant(item.cached_at) }} ·
                {{
                  item.last_attempted_at
                    ? `Last attempted ${formatEasternInstant(item.last_attempted_at)}`
                    : 'No refresh attempted'
                }}
                <template v-if="item.last_attempt_provider">
                  · {{ providers[item.last_attempt_provider] }}</template
                >
                <template v-if="item.last_attempt_status === 'failure'">
                  · Failed{{
                    item.last_error_summary ? `: ${item.last_error_summary}` : ''
                  }}</template
                >
                <ul v-if="item.dimensions.length" class="mt-1 list-disc pl-5">
                  <li v-for="dimension in item.dimensions" :key="dimension.dimension">
                    <template v-if="dimension.dimension === 'security'">
                      {{ item.provider === 'ishares' ? 'Equity' : 'Holdings' }} value mapped: by
                      ticker
                      {{ coverage(item, dimension.dimension) }}
                    </template>
                    <template v-else>
                      {{ dimension.dimension }}: {{ coverage(item, dimension.dimension) }}
                    </template>
                    ·
                    {{ dimension.observed_item_count }} of {{ dimension.scope_item_count }} source
                    items ·
                    {{
                      dimension.provider_universe_verified
                        ? 'Provider universe verified'
                        : 'Provider universe not verified'
                    }}
                  </li>
                </ul>
                <div v-if="item.unmatched_holdings?.length" class="mt-1">
                  Not mapped by ticker:
                  <ul class="list-disc pl-5">
                    <li v-for="(holding, index) in item.unmatched_holdings" :key="index">
                      {{ holding.ticker && holding.ticker !== '-' ? holding.ticker : 'No ticker' }}
                      <template v-if="holding.name"> — {{ holding.name }}</template>
                    </li>
                  </ul>
                </div>
              </li>
            </ul>
          </details>
        </template>
        <p v-else>{{ summary }}</p>
      </div>
    </section>

    <details class="fold">
      <summary class="trigger">
        <span class="fold-label"><ChevronDown aria-hidden="true" />Planning rules</span>
        <span v-if="settings" class="description">
          {{ exitPolicy }} · {{ formatUsd(settings.gain_budget_usd, 'Uncapped') }} gross gain limit
          · {{ formatUsd(settings.max_incremental_tax_cost_usd, 'Uncapped') }} added tax limit
        </span>
        <span v-else class="description">Saved rules unavailable</span>
      </summary>
      <div class="detail">
        <template v-if="settings">
          <div
            class="facts grid grid-cols-[repeat(auto-fit,minmax(min(100%,200px),1fr))] gap-x-6 gap-y-3"
          >
            <div>
              <strong>Individual stocks</strong>
              {{
                settings.stock_exit === 'full'
                  ? 'Full exit over time. A plan may sell some, all or none of the shares.'
                  : 'Hold individual stocks. The saved policy does not permit stock sales.'
              }}
            </div>
            <div>
              <strong
                >Gross gains allowed · {{ formatUsd(settings.gain_budget_usd, 'Uncapped') }}</strong
              >
              {{
                isZeroExactUsd(settings.gain_budget_usd)
                  ? 'This blocks appreciated gains.'
                  : 'Gains count before losses. A loss does not restore the allowance.'
              }}
            </div>
            <div>
              <strong
                >Maximum added tax ·
                {{ formatUsd(settings.max_incremental_tax_cost_usd, 'Uncapped') }}</strong
              >
              This limit applies to the modeled tax increase, not sale proceeds.
            </div>
          </div>
          <p v-if="transition?.status === 'active' || transition?.planning_block_reason">
            <strong
              >Transition{{
                transition.planning_block_reason
                  ? ` · ${transition.planning_block_reason === 'paused' ? 'Paused' : 'Review required'}`
                  : ' · Active'
              }}</strong
            >
            <template v-if="budget">
              · Provisional gross gains remaining
              {{
                formatUsd(
                  budget.remaining_gain_budget_usd,
                  budget.effective_gain_cap_usd === null ? 'Uncapped' : 'Unavailable',
                )
              }}
              · Provisional cumulative added tax remaining
              {{
                formatUsd(
                  budget.remaining_cumulative_tax_usd,
                  budget.effective_cumulative_tax_cap_usd === null ? 'Uncapped' : 'Unavailable',
                )
              }}. Counted estimates affect limits, not holdings or actual tax history.</template
            >
            <template v-else> · Provisional allowances unavailable.</template>
          </p>
          <table role="table" class="preferences" aria-label="ETF preferences">
            <thead role="rowgroup">
              <tr role="row">
                <th scope="col" role="columnheader">Sleeve</th>
                <th scope="col" role="columnheader">ETF preference order</th>
              </tr>
            </thead>
            <tbody role="rowgroup">
              <tr v-for="sleeve in sleeves" :key="sleeve.sleeve_key" role="row">
                <th scope="row" role="rowheader">{{ sleeve.display_name }}</th>
                <td role="cell">
                  <span class="mobile-label" aria-hidden="true">ETF preference order</span
                  >{{ sleeve.etfs.join(' → ') || '—' }}
                </td>
              </tr>
            </tbody>
          </table>
          <p class="text-muted-foreground">
            Preferences are not holdings or permission to trade. Wash-sale restrictions still apply.
          </p>
        </template>
        <p v-else>Saved planning rules are unavailable.</p>
      </div>
    </details>
  </div>
</template>

<style scoped>
.disclosures {
  margin-top: 12px;
}
.fold {
  border-bottom: 1px solid var(--border);
}
.trigger {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  min-height: 56px;
  gap: 4px 16px;
  padding: 6px 0;
  cursor: pointer;
  color: var(--primary);
  text-align: left;
  font-weight: 550;
}
.trigger::-webkit-details-marker {
  display: none;
}
.look-trigger {
  flex: 1;
  min-width: 0;
  height: auto;
  justify-content: start;
  white-space: normal;
}
.look-trigger:hover,
.look-trigger[aria-expanded='true'] {
  background: transparent;
  color: var(--primary);
}
.fold-label {
  display: inline-flex;
  align-items: center;
  min-width: 170px;
  gap: 10px;
}
.fold-label svg {
  width: 12px;
  height: 12px;
  transform: rotate(-90deg);
}
.fold[open] > summary svg,
.trigger[aria-expanded='true'] svg {
  transform: none;
}
.trigger:hover .fold-label {
  text-decoration: underline;
  text-underline-offset: 3px;
}
.description {
  color: var(--muted-foreground);
  font-size: 0.8125rem;
  line-height: 1.385;
  font-weight: 400;
}
.refresh-exposure {
  border-radius: 6px;
  padding-inline: 12px;
  font-size: 0.8125rem;
  height: auto;
  min-height: 36px;
  white-space: normal;
}
.detail {
  padding: 16px 20px;
  margin-bottom: 16px;
  border-radius: 6px;
  background: color-mix(in oklch, var(--muted) 52%, var(--card));
}
.detail p:not(:first-child),
.preferences {
  margin-top: 10px;
}
.facts strong {
  display: block;
  margin-bottom: 4px;
  font-weight: 630;
}
table {
  width: 100%;
  font-size: 0.8125rem;
  text-align: right;
}
th,
td {
  border-bottom: 1px solid var(--border);
  padding: 8px 9px;
}
th:first-child {
  padding-left: 0;
  text-align: left;
}
th:last-child,
td:last-child {
  padding-right: 0;
}
thead th {
  color: var(--muted-foreground);
  font-weight: 500;
}
tbody th {
  font-weight: 550;
}
tbody td {
  height: 38px;
}
.mobile-label {
  display: none;
}
@container (width < 1024px) {
  .trigger {
    min-height: 64px;
  }
  .fold-label {
    min-width: 0;
  }
  .description {
    flex-basis: 100%;
    padding-left: 22px;
  }
  .detail {
    padding: 12px 16px;
  }
}
@container (width < 680px) {
  .trigger {
    gap: 3px;
    min-height: 0;
    padding-block: 12px;
  }
  .look-trigger {
    flex-basis: 100%;
  }
  .refresh-exposure {
    margin: 0 0 12px 22px;
    min-height: 44px;
  }
  .detail {
    padding: 8px 12px 12px;
  }
  .description {
    font-size: 0.78125rem;
    line-height: 18px;
  }
  table,
  tbody {
    display: block;
  }
  thead {
    position: absolute;
    clip-path: inset(50%);
    width: 1px;
    height: 1px;
    overflow: hidden;
  }
  tbody tr {
    display: flex;
    flex-wrap: wrap;
    align-items: baseline;
    gap: 6px 12px;
    padding-block: 12px;
    border-bottom: 1px solid var(--border);
  }
  tbody tr:last-child {
    border-bottom: 0;
  }
  tbody tr > * {
    flex: 1 1 38%;
    text-align: left;
    padding: 0;
    border: 0;
    height: auto;
  }
  tbody tr > th {
    flex-basis: 100%;
  }
  tbody tr > td:nth-child(odd) {
    text-align: right;
  }
  .mix-amount {
    white-space: nowrap;
  }
  .mobile-label {
    display: block;
    color: var(--muted-foreground);
    font-size: 0.75rem;
  }
}
</style>
