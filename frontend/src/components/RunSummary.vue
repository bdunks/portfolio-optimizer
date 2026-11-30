<template>
  <section
    v-if="mode === 'overview'"
    class="overview-run-summary flex min-w-0 flex-col gap-2.5"
    aria-label="Run summary and frozen context"
  >
    <Alert variant="info" v-if="pending" role="status" aria-live="polite">
      A review update is awaiting API confirmation. Prior run metrics and basket effects are
      withheld.
    </Alert>
    <template v-else>
      <dl
        v-if="record && showMetrics"
        class="overview-metrics m-0 grid grid-cols-1 gap-2 sm:grid-cols-2 xl:grid-cols-4"
      >
        <div class="min-w-0 rounded-md border border-border p-3">
          <dt class="text-xs text-muted-foreground">Realized short-term P/L (estimated)</dt>
          <dd
            class="m-0 mt-1 break-words font-semibold tabular-nums"
            :class="usdTone(record.estimated_realized_st_usd)"
          >
            {{ formatUsd(record.estimated_realized_st_usd) }}
          </dd>
        </div>
        <div class="min-w-0 rounded-md border border-border p-3">
          <dt class="text-xs text-muted-foreground">Realized long-term P/L (estimated)</dt>
          <dd
            class="m-0 mt-1 break-words font-semibold tabular-nums"
            :class="usdTone(record.estimated_realized_lt_usd)"
          >
            {{ formatUsd(record.estimated_realized_lt_usd) }}
          </dd>
        </div>
        <div class="min-w-0 rounded-md border border-border p-3">
          <dt class="text-xs text-muted-foreground">Estimated tax benefit</dt>
          <dd
            class="m-0 mt-1 break-words font-semibold tabular-nums"
            :class="usdTone(record.estimated_tax_benefit_usd)"
          >
            {{ formatUsd(record.estimated_tax_benefit_usd) }}
          </dd>
        </div>
        <div class="min-w-0 rounded-md border border-border p-3">
          <dt class="text-xs text-muted-foreground">Lots sold / positions exited</dt>
          <dd class="m-0 mt-1 break-words font-semibold tabular-nums">
            {{ record.lots_sold_count }} / {{ record.positions_exited_count }}
          </dd>
        </div>
        <div class="min-w-0 rounded-md border border-border p-3">
          <dt class="text-xs text-muted-foreground">Orders in recommendation</dt>
          <dd class="m-0 mt-1 break-words font-semibold tabular-nums">{{ record.orders_count }}</dd>
        </div>
        <div class="min-w-0 rounded-md border border-border p-3">
          <dt class="text-xs text-muted-foreground">Cash before / after</dt>
          <dd class="m-0 mt-1 break-words font-semibold tabular-nums">
            {{ formatUsd(record.cash_before_usd) }} / {{ formatUsd(record.cash_after_usd) }}
          </dd>
        </div>
        <div class="min-w-0 rounded-md border border-border p-3">
          <dt class="text-xs text-muted-foreground">Tax estimate status</dt>
          <dd class="m-0 mt-1 break-words font-semibold">
            {{ record.estimated_tax_benefit_status }}
          </dd>
        </div>
      </dl>
      <section
        v-if="record || context"
        class="frozen-context overview-context min-w-0 rounded-lg border border-border p-3"
        aria-label="Overview frozen run context"
      >
        <h3 class="m-0! text-base font-semibold">Frozen run policy context</h3>
        <template v-if="context?.available">
          <p class="mb-0 mt-2 text-sm text-muted-foreground">
            {{ view === 'saved' ? 'Historical saved run' : 'Run policy snapshot' }} · revision
            {{ context.policy_revision_id }} · {{ context.source ?? 'Unavailable source' }}
          </p>
          <p class="mb-0 mt-2 text-sm" v-if="context.sleeves === null">
            Frozen sleeve labels and targets: Unavailable
          </p>
          <ul class="mb-0 mt-2 list-disc pl-5 text-sm" v-else>
            <li v-for="sleeve in context.sleeves" :key="sleeve.sleeve_key">
              {{ sleeve.display_name }} · target {{ formatPercent(sleeve.target_pct) }}
            </li>
          </ul>
          <details class="mt-2 min-w-0 rounded-md border border-border">
            <summary
              class="cursor-pointer px-3 py-2 font-medium focus-visible:rounded-sm focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring"
            >
              Frozen policy assumptions and allowed securities
            </summary>
            <div class="space-y-2 border-t border-border p-3">
              <pre
                class="m-0 max-h-64 overflow-auto rounded-md bg-muted p-3 text-xs whitespace-pre-wrap break-words"
                >{{ formatJson(context.settings) }}</pre>
              <p class="m-0 break-words text-sm">
                Allowed securities: {{ formatJson(context.allowed_securities) }}
              </p>
            </div>
          </details>
        </template>
        <p class="mb-0 mt-2 text-sm" v-else>
          Unavailable ({{
            context?.unavailable_reason ?? 'the API returned no frozen run context'
          }}). Active policy data is not used to reconstruct run history.
        </p>
      </section>
    </template>
  </section>

  <Card
    v-else-if="record || pending"
    role="region"
    class="run-summary min-w-0 flex flex-col gap-4 p-4 sm:p-6"
    :aria-labelledby="headingId"
  >
    <h2 v-if="pending" :id="headingId" class="sr-only">Run summary pending</h2>
    <Alert variant="info" v-if="pending" role="status" aria-live="polite">
      The requested selection is being saved or re-solved. Previous basket effects are withheld
      until the API responds; no unconfirmed selection is shown as active.
    </Alert>
    <template v-else-if="record">
      <div class="run-title-row flex min-w-0 flex-wrap items-center justify-between gap-4">
        <div class="min-w-0">
          <h2 class="m-0! text-lg font-semibold tracking-tight" :id="headingId">
            Saved run and frozen settings
          </h2>
          <p class="mb-0 mt-2 text-sm text-muted-foreground">
            Historical API run only. Missing assumptions are not reconstructed from current policy.
          </p>
        </div>
        <Badge variant="secondary" class="h-auto whitespace-normal px-2 py-1" role="status">
          NON-ACTIONABLE
        </Badge>
      </div>
      <dl
        class="run-metrics saved-metrics m-0 grid grid-cols-1 gap-2 sm:grid-cols-2 xl:grid-cols-3"
      >
        <div class="min-w-0 rounded-md border border-border p-3">
          <dt class="text-xs text-muted-foreground">Run ID</dt>
          <dd class="m-0 mt-1 break-words font-semibold">{{ record.run_id }}</dd>
        </div>
        <div class="min-w-0 rounded-md border border-border p-3">
          <dt class="text-xs text-muted-foreground">Status</dt>
          <dd class="m-0 mt-1 break-words font-semibold">{{ record.status }}</dd>
        </div>
        <div class="min-w-0 rounded-md border border-border p-3">
          <dt class="text-xs text-muted-foreground">Policy revision</dt>
          <dd class="m-0 mt-1 break-words font-semibold">
            {{ record.policy_revision_id }}
          </dd>
        </div>
        <div class="min-w-0 rounded-md border border-border p-3">
          <dt class="text-xs text-muted-foreground">Source generation</dt>
          <dd class="m-0 mt-1 break-words font-semibold">
            {{ record.source_generation }}
          </dd>
        </div>
        <div class="min-w-0 rounded-md border border-border p-3">
          <dt class="text-xs text-muted-foreground">As of</dt>
          <dd class="m-0 mt-1 break-words font-semibold">{{ record.as_of }}</dd>
        </div>
        <div class="min-w-0 rounded-md border border-border p-3">
          <dt class="text-xs text-muted-foreground">Proposed trade date</dt>
          <dd class="m-0 mt-1 break-words font-semibold">
            {{ record.proposed_trade_date ?? 'Unavailable' }}
          </dd>
        </div>
      </dl>
      <section
        class="frozen-context min-w-0 rounded-lg border border-border p-3"
        aria-label="Frozen run display context"
      >
        <h3 class="m-0! text-base font-semibold">Frozen policy display context</h3>
        <template v-if="context?.available">
          <p class="mb-0 mt-2 text-sm text-muted-foreground">
            Policy revision {{ context.policy_revision_id }} ·
            {{ context.source ?? 'Unavailable source' }}
          </p>
          <p v-if="context.sleeves === null" class="mb-0 mt-2 text-sm">
            Frozen sleeve labels and targets: Unavailable
          </p>
          <ul v-else class="mb-0 mt-2 list-disc pl-5 text-sm">
            <li v-for="sleeve in context.sleeves" :key="sleeve.sleeve_key">
              {{ sleeve.display_name }} · target {{ formatPercent(sleeve.target_pct) }}
            </li>
          </ul>
        </template>
        <p v-else class="mb-0 mt-2 text-sm">
          Unavailable ({{
            context?.unavailable_reason ?? 'the API returned no frozen run context'
          }}). Active policy data is not used to reconstruct this historical run.
        </p>
      </section>
      <ul
        v-if="record.warnings.length"
        class="warning-list m-0 list-disc pl-5 text-sm text-warning"
        aria-label="Run warnings"
      >
        <li v-for="warning in record.warnings" :key="warning">{{ warning }}</li>
      </ul>
    </template>
  </Card>
</template>

<script setup lang="ts">
import { computed, useId } from 'vue';
import { Alert } from '@/components/ui/alert';
import { Badge } from '@/components/ui/badge';
import { Card } from '@/components/ui/card';
import type {
  FrozenRunDisplayContextResponse,
  OptimizerRecommendationsResponse,
} from '@/types/api';
import { isNegativeExactUsd, isZeroExactUsd } from '@/utils/exact-usd';
import { formatPercent, formatUsd } from '@/utils/display-values';

const props = withDefaults(
  defineProps<{
    mode: 'overview' | 'saved';
    run?: OptimizerRecommendationsResponse | null;
    context?: FrozenRunDisplayContextResponse | null;
    pending?: boolean;
    showMetrics?: boolean;
    view?: string | null;
  }>(),
  {
    run: null,
    context: null,
    pending: false,
    showMetrics: true,
    view: null,
  },
);

const record = computed(() => props.run);
const context = computed(() => props.context ?? record.value?.frozen_display_context ?? null);
const headingId = `run-summary-${useId()}`;

function formatJson(value: unknown): string {
  if (value == null) return 'Unavailable';
  if (typeof value === 'string') return value;
  try {
    return JSON.stringify(value, null, 2) ?? 'Unavailable';
  } catch {
    return 'Unavailable';
  }
}
function usdTone(value: string | null | undefined): string {
  if (isZeroExactUsd(value) !== false) return '';
  return isNegativeExactUsd(value) ? 'text-negative' : 'text-positive';
}
</script>
