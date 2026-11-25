<template>
  <section
    v-if="mode === 'overview'"
    class="overview-run-summary tw:flex tw:min-w-0 tw:flex-col tw:gap-2.5"
    aria-label="Run summary and frozen context"
  >
    <Alert v-if="pending" role="status" aria-live="polite">
      A review update is awaiting API confirmation. Prior run metrics and basket effects are
      withheld.
    </Alert>
    <template v-else>
      <dl
        v-if="record && showMetrics"
        class="overview-metrics tw:m-0 tw:grid tw:grid-cols-1 tw:gap-2 tw:sm:grid-cols-2 tw:xl:grid-cols-4"
      >
        <div class="tw:min-w-0 tw:rounded-md tw:border tw:border-border tw:p-3">
          <dt class="tw:text-xs tw:text-muted-foreground">Realized short-term P/L (estimated)</dt>
          <dd class="tw:m-0 tw:mt-1 tw:break-words tw:font-semibold tw:tabular-nums">
            {{ formatUsd(record.estimated_realized_st_usd) }}
          </dd>
        </div>
        <div class="tw:min-w-0 tw:rounded-md tw:border tw:border-border tw:p-3">
          <dt class="tw:text-xs tw:text-muted-foreground">Realized long-term P/L (estimated)</dt>
          <dd class="tw:m-0 tw:mt-1 tw:break-words tw:font-semibold tw:tabular-nums">
            {{ formatUsd(record.estimated_realized_lt_usd) }}
          </dd>
        </div>
        <div class="tw:min-w-0 tw:rounded-md tw:border tw:border-border tw:p-3">
          <dt class="tw:text-xs tw:text-muted-foreground">Estimated tax benefit</dt>
          <dd class="tw:m-0 tw:mt-1 tw:break-words tw:font-semibold tw:tabular-nums">
            {{ formatUsd(record.estimated_tax_benefit_usd) }}
          </dd>
        </div>
        <div class="tw:min-w-0 tw:rounded-md tw:border tw:border-border tw:p-3">
          <dt class="tw:text-xs tw:text-muted-foreground">Lots sold / positions exited</dt>
          <dd class="tw:m-0 tw:mt-1 tw:break-words tw:font-semibold">
            {{ record.lots_sold_count }} / {{ record.positions_exited_count }}
          </dd>
        </div>
        <div class="tw:min-w-0 tw:rounded-md tw:border tw:border-border tw:p-3">
          <dt class="tw:text-xs tw:text-muted-foreground">Orders in recommendation</dt>
          <dd class="tw:m-0 tw:mt-1 tw:break-words tw:font-semibold">{{ record.orders_count }}</dd>
        </div>
        <div class="tw:min-w-0 tw:rounded-md tw:border tw:border-border tw:p-3">
          <dt class="tw:text-xs tw:text-muted-foreground">Cash before / after</dt>
          <dd class="tw:m-0 tw:mt-1 tw:break-words tw:font-semibold tw:tabular-nums">
            {{ formatUsd(record.cash_before_usd) }} / {{ formatUsd(record.cash_after_usd) }}
          </dd>
        </div>
        <div class="tw:min-w-0 tw:rounded-md tw:border tw:border-border tw:p-3">
          <dt class="tw:text-xs tw:text-muted-foreground">Tax estimate status</dt>
          <dd class="tw:m-0 tw:mt-1 tw:break-words tw:font-semibold">
            {{ record.estimated_tax_benefit_status }}
          </dd>
        </div>
      </dl>
      <section
        v-if="record || context"
        class="frozen-context overview-context tw:min-w-0 tw:rounded-lg tw:border tw:border-border tw:p-3"
        aria-label="Overview frozen run context"
      >
        <h3 class="tw:m-0! tw:text-base tw:font-semibold">Frozen run policy context</h3>
        <template v-if="context?.available">
          <p class="tw:mb-0 tw:mt-2 tw:text-sm tw:text-muted-foreground">
            {{ view === 'saved' ? 'Historical saved run' : 'Run policy snapshot' }} · revision
            {{ context.policy_revision_id }} · {{ context.source ?? 'Unavailable source' }}
          </p>
          <p class="tw:mb-0 tw:mt-2 tw:text-sm" v-if="context.sleeves === null">
            Frozen sleeve labels and targets: Unavailable
          </p>
          <ul class="tw:mb-0 tw:mt-2 tw:list-disc tw:pl-5 tw:text-sm" v-else>
            <li v-for="sleeve in context.sleeves" :key="sleeve.sleeve_key">
              {{ sleeve.display_name }} · target {{ formatPercent(sleeve.target_pct) }}
            </li>
          </ul>
          <details class="tw:mt-2 tw:min-w-0 tw:rounded-md tw:border tw:border-border">
            <summary
              class="tw:cursor-pointer tw:px-3 tw:py-2 tw:font-medium tw:focus-visible:rounded-sm tw:focus-visible:outline-none tw:focus-visible:ring-2 tw:focus-visible:ring-ring"
            >
              Frozen policy assumptions and allowed securities
            </summary>
            <div class="tw:space-y-2 tw:border-t tw:border-border tw:p-3">
              <pre
                class="tw:m-0 tw:max-h-64 tw:overflow-auto tw:rounded-md tw:bg-muted tw:p-3 tw:text-xs tw:whitespace-pre-wrap tw:break-words"
                >{{ formatJson(context.settings) }}</pre>
              <p class="tw:m-0 tw:break-words tw:text-sm">
                Allowed securities: {{ formatJson(context.allowed_securities) }}
              </p>
            </div>
          </details>
        </template>
        <p class="tw:mb-0 tw:mt-2 tw:text-sm" v-else>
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
    class="run-summary tw:min-w-0 tw:flex tw:flex-col tw:gap-4 tw:p-4 tw:sm:p-6"
    :aria-labelledby="headingId"
  >
    <h2 v-if="pending" :id="headingId" class="tw:sr-only">Run summary pending</h2>
    <Alert v-if="pending" role="status" aria-live="polite">
      The requested selection is being saved or re-solved. Previous basket effects are withheld
      until the API responds; no unconfirmed selection is shown as active.
    </Alert>
    <template v-else-if="record">
      <div
        class="run-title-row tw:flex tw:min-w-0 tw:flex-wrap tw:items-center tw:justify-between tw:gap-4"
      >
        <div class="tw:min-w-0">
          <h2 class="tw:m-0! tw:text-lg tw:font-semibold tw:tracking-tight" :id="headingId">
            Saved run and frozen settings
          </h2>
          <p class="tw:mb-0 tw:mt-2 tw:text-sm tw:text-muted-foreground">
            Historical API run only. Missing assumptions are not reconstructed from current policy.
          </p>
        </div>
        <Badge
          variant="secondary"
          class="tw:h-auto tw:whitespace-normal tw:px-2 tw:py-1"
          role="status"
        >
          NON-ACTIONABLE
        </Badge>
      </div>
      <dl
        class="run-metrics saved-metrics tw:m-0 tw:grid tw:grid-cols-1 tw:gap-2 tw:sm:grid-cols-2 tw:xl:grid-cols-3"
      >
        <div class="tw:min-w-0 tw:rounded-md tw:border tw:border-border tw:p-3">
          <dt class="tw:text-xs tw:text-muted-foreground">Run ID</dt>
          <dd class="tw:m-0 tw:mt-1 tw:break-words tw:font-semibold">{{ record.run_id }}</dd>
        </div>
        <div class="tw:min-w-0 tw:rounded-md tw:border tw:border-border tw:p-3">
          <dt class="tw:text-xs tw:text-muted-foreground">Status</dt>
          <dd class="tw:m-0 tw:mt-1 tw:break-words tw:font-semibold">{{ record.status }}</dd>
        </div>
        <div class="tw:min-w-0 tw:rounded-md tw:border tw:border-border tw:p-3">
          <dt class="tw:text-xs tw:text-muted-foreground">Policy revision</dt>
          <dd class="tw:m-0 tw:mt-1 tw:break-words tw:font-semibold">
            {{ record.policy_revision_id }}
          </dd>
        </div>
        <div class="tw:min-w-0 tw:rounded-md tw:border tw:border-border tw:p-3">
          <dt class="tw:text-xs tw:text-muted-foreground">Source generation</dt>
          <dd class="tw:m-0 tw:mt-1 tw:break-words tw:font-semibold">
            {{ record.source_generation }}
          </dd>
        </div>
        <div class="tw:min-w-0 tw:rounded-md tw:border tw:border-border tw:p-3">
          <dt class="tw:text-xs tw:text-muted-foreground">As of</dt>
          <dd class="tw:m-0 tw:mt-1 tw:break-words tw:font-semibold">{{ record.as_of }}</dd>
        </div>
        <div class="tw:min-w-0 tw:rounded-md tw:border tw:border-border tw:p-3">
          <dt class="tw:text-xs tw:text-muted-foreground">Proposed trade date</dt>
          <dd class="tw:m-0 tw:mt-1 tw:break-words tw:font-semibold">
            {{ record.proposed_trade_date ?? 'Unavailable' }}
          </dd>
        </div>
      </dl>
      <section
        class="frozen-context tw:min-w-0 tw:rounded-lg tw:border tw:border-border tw:p-3"
        aria-label="Frozen run display context"
      >
        <h3 class="tw:m-0! tw:text-base tw:font-semibold">Frozen policy display context</h3>
        <template v-if="context?.available">
          <p class="tw:mb-0 tw:mt-2 tw:text-sm tw:text-muted-foreground">
            Policy revision {{ context.policy_revision_id }} ·
            {{ context.source ?? 'Unavailable source' }}
          </p>
          <p v-if="context.sleeves === null" class="tw:mb-0 tw:mt-2 tw:text-sm">
            Frozen sleeve labels and targets: Unavailable
          </p>
          <ul v-else class="tw:mb-0 tw:mt-2 tw:list-disc tw:pl-5 tw:text-sm">
            <li v-for="sleeve in context.sleeves" :key="sleeve.sleeve_key">
              {{ sleeve.display_name }} · target {{ formatPercent(sleeve.target_pct) }}
            </li>
          </ul>
        </template>
        <p v-else class="tw:mb-0 tw:mt-2 tw:text-sm">
          Unavailable ({{
            context?.unavailable_reason ?? 'the API returned no frozen run context'
          }}). Active policy data is not used to reconstruct this historical run.
        </p>
      </section>
      <ul
        v-if="record.warnings.length"
        class="warning-list tw:m-0 tw:list-disc tw:pl-5 tw:text-sm tw:text-destructive"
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
</script>

<style scoped>
.run-summary h2 {
  font-size: var(--tw-text-lg);
  line-height: var(--tw-text-lg--line-height);
  font-weight: var(--tw-font-weight-semibold);
  letter-spacing: var(--tw-tracking-tight);
}

.run-summary h3,
.overview-run-summary h3 {
  font-size: var(--tw-text-base);
  line-height: var(--tw-text-base--line-height);
  font-weight: var(--tw-font-weight-semibold);
}
</style>
