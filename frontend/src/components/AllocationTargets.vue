<script setup lang="ts">
import { computed } from 'vue';
import { RouterLink } from 'vue-router';
import { ArrowRight } from '@lucide/vue';
import type { PortfolioReadyResponse } from '@/types/api';
import { formatPercent, formatSignedPercentagePoints, formatUsd } from '@/utils/display-values';
import type { exactUsdRatio } from '@/utils/exact-usd';
import { absolute, compareMagnitude, ratio, shareOf } from './overview-values';

const props = defineProps<{
  portfolio: PortfolioReadyResponse;
  comparisonAvailable: boolean;
  lotCount: number | null;
}>();

const sleeves = computed(() =>
  props.comparisonAvailable ? props.portfolio.current_sleeves : null,
);
const unassigned = computed(() =>
  props.portfolio.positions.filter((position) =>
    props.portfolio.unassigned_tickers.includes(position.ticker),
  ),
);
const rows = computed(() =>
  (sleeves.value ?? []).map((sleeve) => {
    const departure = ratio(sleeve.outside_band_usd)?.numerator;
    return {
      ...sleeve,
      gap: ratio(sleeve.target_gap_pp),
      status:
        departure === undefined
          ? '—'
          : departure > 0n
            ? 'Above'
            : departure < 0n
              ? 'Below'
              : 'Within',
      outside: departure !== undefined && departure !== 0n,
    };
  }),
);
const scale = computed(() => {
  const largest = rows.value.flatMap((row) => (row.gap ? [row.gap] : [])).sort(compareMagnitude)[0];
  return largest && absolute(largest.numerator) > 4n * largest.denominator
    ? (absolute(largest.numerator) + largest.denominator - 1n) / largest.denominator
    : 4n;
});

function mark(gap: NonNullable<ReturnType<typeof exactUsdRatio>>) {
  const width = (absolute(gap.numerator) * 5000n) / (scale.value * gap.denominator);
  return {
    width: `${width / 100n}.${String(width % 100n).padStart(2, '0')}%`,
    ...(gap.numerator < 0n ? { right: '50%' } : { left: '50%' }),
  };
}

function policyRange(lower: string, upper: string) {
  return `${formatPercent(lower).replace(/%$/, '')}–${formatPercent(upper)}`;
}
</script>

<template>
  <section class="allocation-work" aria-labelledby="overview-allocation">
    <div class="allocation-heading flex flex-wrap items-center justify-between gap-x-3">
      <div class="flex flex-wrap items-baseline gap-x-3 gap-y-1">
        <h2 id="overview-allocation">Allocation</h2>
        <small v-if="sleeves?.length" class="text-[.8125rem] text-muted-foreground">
          {{ sleeves.length }} {{ sleeves.length === 1 ? 'sleeve' : 'sleeves' }}
        </small>
      </div>
      <div
        class="allocation-actions flex flex-wrap items-center justify-between gap-x-6 text-[.8125rem]"
      >
        <RouterLink class="allocation-link" to="/lots">
          {{ portfolio.position_count }}
          {{ portfolio.position_count === 1 ? 'position' : 'positions' }} ·
          {{
            lotCount === null
              ? 'Tax lot count unavailable'
              : `${lotCount} tax ${lotCount === 1 ? 'lot' : 'lots'}`
          }}
          <ArrowRight aria-hidden="true" />
        </RouterLink>
        <RouterLink class="allocation-link" to="/policy"
          >Edit policy <ArrowRight aria-hidden="true"
        /></RouterLink>
      </div>
    </div>
    <p v-if="!sleeves?.length" class="mt-2 text-muted-foreground">Sleeve comparison unavailable.</p>
    <table
      v-else
      class="allocation-table"
      role="table"
      aria-label="Current weights compared with policy targets and ranges"
    >
      <thead role="rowgroup">
        <tr role="row">
          <th scope="col" role="columnheader">Sleeve</th>
          <th scope="col" role="columnheader">Value</th>
          <th scope="col" role="columnheader">Weight</th>
          <th scope="col" role="columnheader">Target</th>
          <th scope="col" role="columnheader">Gap to target</th>
          <th scope="col" role="columnheader">Policy range</th>
          <th scope="col" role="columnheader">Status</th>
        </tr>
      </thead>
      <tbody role="rowgroup">
        <tr v-for="row in rows" :key="row.sleeve_key" role="row">
          <th scope="row" role="rowheader">{{ row.display_name }}</th>
          <td role="cell" class="amount">{{ formatUsd(row.market_value_usd) }}</td>
          <td role="cell" class="weight">
            <span class="mobile-label" aria-hidden="true">Weight</span
            >{{ formatPercent(row.weight_pct) }}
          </td>
          <td role="cell" class="target">
            <span class="mobile-label" aria-hidden="true">Target</span
            >{{ formatPercent(row.target_pct) }}
          </td>
          <td role="cell" class="gap">
            <span class="mobile-label" aria-hidden="true">Gap to target</span>
            <div class="gap-value">
              <span v-if="row.gap" class="gap-axis" aria-hidden="true"
                ><span :style="mark(row.gap)"
              /></span>
              <span>{{
                row.target_gap_pp == null ? '—' : formatSignedPercentagePoints(row.target_gap_pp)
              }}</span>
            </div>
          </td>
          <td role="cell" class="band">
            <span class="mobile-label" aria-hidden="true">Policy range</span
            >{{ policyRange(row.lower_pct, row.upper_pct) }}
          </td>
          <td
            role="cell"
            class="status"
            :class="row.outside ? 'font-semibold text-warning' : 'text-muted-foreground'"
          >
            {{ row.status }}
          </td>
        </tr>
        <tr v-for="position in unassigned" :key="`unassigned-${position.ticker}`" role="row">
          <th scope="row" role="rowheader">
            {{ position.asset_type === 'UNCLASSIFIED' ? 'Unclassified' : 'Unassigned' }} ·
            {{ position.ticker }}
          </th>
          <td role="cell" class="amount">{{ formatUsd(position.market_value_usd) }}</td>
          <td role="cell" class="weight">
            <span class="mobile-label" aria-hidden="true">Weight</span
            >{{ shareOf(position.market_value_usd, portfolio.portfolio_total_usd) }}
          </td>
          <td role="cell" class="target">
            <span class="mobile-label" aria-hidden="true">Target</span>—
          </td>
          <td role="cell" class="gap">
            <span class="mobile-label" aria-hidden="true">Gap to target</span>—
          </td>
          <td role="cell" class="band">
            <span class="mobile-label" aria-hidden="true">Policy range</span>—
          </td>
          <td role="cell" class="status text-muted-foreground">—</td>
        </tr>
      </tbody>
    </table>
  </section>
</template>

<style scoped>
.allocation-work {
  margin-top: 20px;
}
h2 {
  font-size: 1.125rem;
  line-height: 1.333;
  font-weight: 650;
  letter-spacing: -0.017em;
}
.allocation-link {
  display: inline-flex;
  min-height: 36px;
  align-items: center;
  gap: 5px;
  font-weight: 550;
  color: var(--primary);
}
.allocation-link:hover {
  text-decoration: underline;
  text-underline-offset: 3px;
}
.allocation-link svg {
  width: 1em;
  height: 1em;
  flex: none;
}
.allocation-table {
  width: 100%;
  margin-top: 4px;
  border-collapse: separate;
  border-spacing: 0;
  text-align: right;
}
th,
td {
  padding: 11px 9px;
  border-bottom: 1px solid var(--border);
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
  position: sticky;
  top: 0;
  z-index: 1;
  background: var(--card);
  padding-block: 8px;
  color: var(--muted-foreground);
  font-size: 0.8125rem;
  font-weight: 500;
  vertical-align: bottom;
}
tbody th {
  font-weight: 550;
}
tbody td {
  height: 46px;
}
tbody tr:hover {
  background: color-mix(in oklch, var(--muted) 52%, var(--card));
}
.amount {
  white-space: nowrap;
}
.weight {
  font-weight: 580;
}
.status {
  font-size: 0.8125rem;
}
.gap-value {
  display: flex;
  align-items: center;
  justify-content: flex-end;
  gap: 12px;
}
.gap-axis {
  position: relative;
  display: inline-flex;
  flex: none;
  align-items: center;
  width: 90px;
  height: 16px;
}
@container (width >= 1024px) {
  .gap-value > span:last-child {
    min-width: 5.4em;
  }
}
.gap-axis::before {
  content: '';
  width: 100%;
  height: 1px;
  background: var(--border);
}
.gap-axis::after {
  content: '';
  position: absolute;
  inset: 1px auto 1px 50%;
  width: 1px;
  background: var(--input);
}
.gap-axis span {
  position: absolute;
  height: 6px;
  border-radius: 1px;
  background: var(--chart-1);
}
.mobile-label {
  display: none;
}
@container (width < 1024px) {
  .gap-axis {
    display: none;
  }
  th,
  td {
    padding-inline: 6px;
  }
}
@container (width < 860px) {
  th,
  td {
    font-size: 0.8125rem;
    padding-inline: 4px;
  }
  .allocation-actions {
    column-gap: 12px;
  }
}
@container (width < 680px) {
  .allocation-work {
    margin-top: 18px;
  }
  h2 {
    font-size: 1rem;
    line-height: 1.375;
  }
  .allocation-actions {
    flex-basis: 100%;
    column-gap: 8px;
  }
  .allocation-link {
    min-height: 44px;
  }
  table,
  tbody {
    display: block;
    margin: 0;
  }
  thead {
    position: absolute;
    clip-path: inset(50%);
    width: 1px;
    height: 1px;
    overflow: hidden;
  }
  tbody tr {
    display: grid;
    grid-template-columns: minmax(0, 1fr) minmax(0, 1fr) minmax(max-content, 1fr);
    column-gap: 4px;
    row-gap: 6px;
    padding-block: 12px;
    border-bottom: 1px solid var(--border);
    align-items: start;
  }
  tbody tr:first-child {
    border-top: 1px solid var(--border);
  }
  tbody th,
  tbody td {
    height: auto;
    padding: 0;
    border: 0;
    line-height: 1.385;
  }
  tbody th {
    grid-column: 1 / 3;
    font-size: 0.875rem;
    line-height: 1.43;
  }
  .amount {
    grid-row: 1;
    grid-column: 3;
    font-weight: 600;
    font-size: 0.875rem;
    line-height: 1.43;
  }
  .mobile-label {
    display: block;
    margin-bottom: 2px;
    color: var(--muted-foreground);
    font-size: 0.75rem;
    font-weight: 400;
    line-height: 1.5;
  }
  .weight,
  .band {
    text-align: left;
  }
  .target {
    text-align: center;
  }
  .band {
    grid-column: 1 / 3;
  }
  .band .mobile-label {
    display: inline;
    margin-right: 6px;
  }
  .status {
    grid-column: 3;
  }
  .gap-value {
    display: block;
  }
}
@container (width < 365px) {
  tbody tr {
    grid-template-columns: minmax(0, 2fr) minmax(0, 3fr) minmax(max-content, 3fr);
  }
  .band .mobile-label {
    display: block;
    margin: 0 0 2px;
  }
  .status {
    align-self: end;
  }
}
</style>
