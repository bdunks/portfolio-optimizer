<template>
  <section
    class="workspace-page mx-auto my-0 min-w-0 px-4 py-4"
    data-workspace-foundation
    data-wash-sales-root
    aria-labelledby="wash-title"
  >
    <WorkspacePageHeader
      eyebrow="Managed-account restrictions"
      title="Wash Sales"
      title-id="wash-title"
      subtitle="Transaction history and restrictions from the local API; no wash-sale validation is implied."
    >
      <template #actions>
        <Button type="button" :disabled="isLoading" @click="refresh">
          {{ isLoading ? 'Loading…' : 'Refresh wash data' }}
        </Button>
      </template>
    </WorkspacePageHeader>

    <ApiActionError
      :error="store.actionState.loadWashSales.error"
      title="Wash-sale data could not be loaded"
    />

    <ResourceFreshnessNotice :resources="['washSales']" />

    <template v-if="washSales">
      <Alert
        variant="warning"
        role="status"
        aria-live="polite"
        aria-label="Wash-sale coverage limitations"
      >
        <AlertTitle>Coverage is not complete or independently validated</AlertTitle>
        <AlertDescription>
          Overall coverage is unknown beyond returned rows. The API omits conflicting-transaction
          links and affected tax-lot IDs; missing required managed-account history must block
          affected recommendations, not be treated as a pass.
        </AlertDescription>
      </Alert>
      <Card class="min-w-0">
        <CardHeader>
          <CardTitle>Policy assumptions and safeguards</CardTitle>
          <CardDescription
            >These are requirements and configured policy assumptions, not wash-sale
            clearance.</CardDescription
          >
        </CardHeader>
        <CardContent class="flex flex-col gap-3">
          <p class="m-0 text-sm leading-relaxed">
            Scope is the single managed brokerage account; outside or spouse-account transactions
            are assumed absent, and DRIP is assumed disabled. Existing lots require
            broker-authoritative adjusted basis and tacked acquisition dates.
          </p>
          <p class="m-0 text-sm leading-relaxed">
            Before a loss sale, inspect same-ticker acquisitions during the prior 30 calendar days
            and in the proposed basket. A recent acquisition blocks all loss sales of that ticker
            unless every share acquired in that window is sold in full in the same trade group, with
            no retained replacement lot.
          </p>
          <p class="m-0 text-sm leading-relaxed">
            An executed or proposed loss sale restricts purchases of that ticker through day +30;
            day +31 is eligible. Revalidate the full basket before any order and check each order
            individually when authorization becomes available. Different configured replacement
            tickers are assumed non-substantially-identical, not legally cleared; same-ticker
            repurchases remain restricted.
          </p>
          <p class="m-0 text-sm leading-relaxed">
            <RouterLink :to="{ path: '/policy', hash: '#replacement-sets' }"
              >Review configured replacement-set assumptions in Policy</RouterLink
            >. This is not broker approval: individual order authorization is not available here.
          </p>
        </CardContent>
      </Card>
    </template>
    <form aria-label="Wash-sale filters" class="min-w-0" @submit.prevent>
      <Card class="min-w-0">
        <CardHeader class="sr-only">
          <CardTitle id="wash-filter-title" role="heading" aria-level="2">
            Wash-sale filters
          </CardTitle>
          <CardDescription>Filter returned wash-sale records.</CardDescription>
        </CardHeader>
        <CardContent>
          <FieldGroup class="grid grid-cols-1 gap-4 md:grid-cols-2">
            <UiField>
              <FieldLabel for="wash-search">Filter records</FieldLabel>
              <Input
                class="text-sm"
                id="wash-search"
                type="search"
                :model-value="filters.search"
                placeholder="Ticker, source, trigger, or ID"
                @update:model-value="filters.search = String($event)"
              />
            </UiField>

            <UiField>
              <FieldLabel for="wash-transaction-kind">Transaction kind</FieldLabel>
              <Select
                :model-value="selectedTransactionKind"
                @update:model-value="updateTransactionKind"
              >
                <SelectTrigger
                  id="wash-transaction-kind"
                  class="w-full"
                  aria-label="Transaction kind"
                >
                  <SelectValue placeholder="All transaction kinds" />
                </SelectTrigger>
                <SelectContent>
                  <SelectGroup>
                    <SelectItem value="all">All transaction kinds</SelectItem>
                    <SelectItem
                      v-for="kind in WASH_SALES_TRANSACTION_KINDS"
                      :key="kind"
                      :value="kind"
                    >
                      {{ kind }}
                    </SelectItem>
                  </SelectGroup>
                </SelectContent>
              </Select>
            </UiField>
          </FieldGroup>
        </CardContent>
      </Card>
    </form>

    <Alert
      variant="info"
      v-if="store.actionState.loadWashSales.pending && !washSales"
      role="status"
      aria-live="polite"
    >
      <AlertDescription>
        Loading wash-sale history and restrictions from the local API…
      </AlertDescription>
    </Alert>

    <Empty
      v-else-if="!washSales"
      class="my-2 border border-border"
      role="status"
      aria-live="polite"
    >
      <EmptyHeader>
        <EmptyTitle id="wash-data-empty-title" role="heading" aria-level="2">
          No wash-sale data loaded
        </EmptyTitle>
        <EmptyDescription class="m-0">
          Retry to request the current API response. No history or restrictions have been inferred.
        </EmptyDescription>
      </EmptyHeader>
      <EmptyContent>
        <Button variant="outline" type="button" :disabled="isLoading" @click="refresh">
          Retry loading wash data
        </Button>
      </EmptyContent>
    </Empty>

    <template v-else>
      <section aria-labelledby="restrictions-title" class="min-w-0">
        <Card class="min-w-0">
          <CardHeader>
            <CardTitle id="restrictions-title" role="heading" aria-level="2">
              Purchase restrictions
            </CardTitle>
            <CardDescription>
              Current and proposed restrictions are separate API lists. Proposed records are not
              represented as executed sales.
            </CardDescription>
          </CardHeader>
          <CardContent>
            <WorkspaceTableFrame
              v-if="filteredRestrictions.length"
              label="Wash-sale purchase restrictions"
            >
              <Table class="min-w-[940px] border-collapse tabular-nums">
                <TableCaption class="sr-only">
                  Current and proposed purchase restrictions
                </TableCaption>
                <TableHeader>
                  <TableRow>
                    <TableHead scope="col">Status</TableHead>
                    <TableHead scope="col">Ticker</TableHead>
                    <TableHead scope="col">Trigger</TableHead>
                    <TableHead scope="col">Loss-sale date</TableHead>
                    <TableHead scope="col">Next eligible purchase</TableHead>
                    <TableHead scope="col">Validation</TableHead>
                    <TableHead scope="col">Run / source</TableHead>
                  </TableRow>
                </TableHeader>
                <TableBody>
                  <TableRow v-for="(row, index) in filteredRestrictions" :key="index">
                    <TableHead scope="row" class="text-left font-medium">
                      <Badge variant="warning">{{ row.statusLabel }}</Badge>
                    </TableHead>
                    <TableCell>{{ row.ticker }}</TableCell>
                    <TableCell>{{ row.trigger }}</TableCell>
                    <TableCell>{{ row.loss_sale_date }}</TableCell>
                    <TableCell>{{ row.next_eligible_purchase_date }}</TableCell>
                    <TableCell>{{ row.validation }}</TableCell>
                    <TableCell class="max-w-56 wrap-anywhere whitespace-normal">
                      {{ row.run_id ?? 'No run ID returned' }} · {{ row.source }}
                    </TableCell>
                  </TableRow>
                </TableBody>
              </Table>
            </WorkspaceTableFrame>
            <Empty v-else class="border border-border" role="status" aria-live="polite">
              <EmptyHeader>
                <EmptyTitle>
                  {{
                    allRestrictions.length
                      ? 'No restrictions match these filters.'
                      : 'The API returned no current or proposed restrictions.'
                  }}
                </EmptyTitle>
              </EmptyHeader>
            </Empty>
          </CardContent>
        </Card>
      </section>
      <section aria-labelledby="coverage-title" class="min-w-0">
        <Card class="min-w-0">
          <CardHeader class="flex flex-row items-start justify-between gap-4">
            <div class="min-w-0">
              <CardTitle id="coverage-title" role="heading" aria-level="2">
                API coverage
              </CardTitle>
              <CardDescription>Source: {{ washSales.source }}</CardDescription>
            </div>
          </CardHeader>
          <CardContent class="flex min-w-0 flex-col gap-4">
            <dl class="m-0 grid grid-cols-1 gap-2 sm:grid-cols-2 lg:grid-cols-4">
              <div
                class="flex min-w-0 flex-col gap-1 rounded-lg border border-border bg-muted/30 p-3"
              >
                <dt class="text-sm text-muted-foreground">Transaction history rows</dt>
                <dd class="m-0 text-lg font-semibold tabular-nums">
                  {{ washSales.history.length }}
                </dd>
              </div>
              <div
                class="flex min-w-0 flex-col gap-1 rounded-lg border border-border bg-muted/30 p-3"
              >
                <dt class="text-sm text-muted-foreground">Acquisition rows</dt>
                <dd class="m-0 text-lg font-semibold tabular-nums">
                  {{ washSales.acquisitions.length }}
                </dd>
              </div>
              <div
                class="flex min-w-0 flex-col gap-1 rounded-lg border border-border bg-muted/30 p-3"
              >
                <dt class="text-sm text-muted-foreground">Current restrictions</dt>
                <dd class="m-0 text-lg font-semibold tabular-nums">
                  {{ washSales.current_restrictions.length }}
                </dd>
              </div>
              <div
                class="flex min-w-0 flex-col gap-1 rounded-lg border border-border bg-muted/30 p-3"
              >
                <dt class="text-sm text-muted-foreground">Proposed restrictions</dt>
                <dd class="m-0 text-lg font-semibold tabular-nums">
                  {{ washSales.proposed_restrictions.length }}
                </dd>
              </div>
            </dl>

            <p class="m-0 text-sm leading-relaxed text-muted-foreground">
              Overall API coverage is unknown beyond returned rows. Conflicting-transaction links
              and affected tax-lot IDs are not included in this API response; they are not inferred
              here. Counts are returned-record counts; the endpoint provides no pagination or
              total-coverage indicator.
            </p>

            <Alert
              variant="warning"
              v-if="washSales.warnings.length"
              role="status"
              aria-live="polite"
              aria-label="API coverage warnings"
            >
              <AlertTitle>API coverage warnings</AlertTitle>
              <AlertDescription>
                <ul aria-label="API coverage warnings" class="m-0 list-disc pl-4">
                  <li v-for="warning in washSales.warnings" :key="warning">{{ warning }}</li>
                </ul>
              </AlertDescription>
            </Alert>
            <p v-else class="m-0 text-sm text-muted-foreground">
              The API returned no coverage warnings.
            </p>
          </CardContent>
        </Card>
      </section>

      <section aria-labelledby="history-title" class="min-w-0">
        <Card class="min-w-0">
          <CardHeader>
            <CardTitle id="history-title" role="heading" aria-level="2">
              Acquisition and transaction history
            </CardTitle>
            <CardDescription>
              Acquisition rows include the API-provided lookback-window end date; transaction keys
              and quantities are shown as returned.
            </CardDescription>
          </CardHeader>
          <CardContent class="flex min-w-0 flex-col gap-4">
            <WorkspaceTableFrame
              v-if="filteredAcquisitions.length"
              label="Wash-sale acquisition rows"
            >
              <Table class="min-w-[940px] border-collapse tabular-nums">
                <TableCaption class="sr-only">
                  Acquisition history with API-provided lookback dates
                </TableCaption>
                <TableHeader>
                  <TableRow>
                    <TableHead scope="col">Ticker</TableHead>
                    <TableHead scope="col">Kind</TableHead>
                    <TableHead scope="col">Trade date / time</TableHead>
                    <TableHead scope="col">Shares</TableHead>
                    <TableHead scope="col">Lookback window ends</TableHead>
                    <TableHead scope="col">Transaction key</TableHead>
                    <TableHead scope="col">Source</TableHead>
                  </TableRow>
                </TableHeader>
                <TableBody>
                  <TableRow v-for="row in filteredAcquisitions" :key="row.broker_transaction_key">
                    <TableHead scope="row" class="text-left font-medium">
                      {{ row.ticker ?? 'Ticker unavailable' }}
                    </TableHead>
                    <TableCell
                      ><Badge variant="info">{{ row.transaction_kind }}</Badge></TableCell
                    >
                    <TableCell>{{ row.trade_date }} · {{ row.transaction_time }}</TableCell>
                    <TableCell>{{ row.shares }}</TableCell>
                    <TableCell>{{ row.lookback_window_end_date }}</TableCell>
                    <TableCell class="max-w-56 wrap-anywhere whitespace-normal">
                      {{ row.broker_transaction_key }}
                    </TableCell>
                    <TableCell>{{ row.source }}</TableCell>
                  </TableRow>
                </TableBody>
              </Table>
            </WorkspaceTableFrame>
            <Empty v-else class="border border-border" role="status" aria-live="polite">
              <EmptyHeader>
                <EmptyTitle>
                  {{
                    washSales.acquisitions.length
                      ? 'No acquisition rows match these filters.'
                      : 'The API returned no acquisition rows.'
                  }}
                </EmptyTitle>
              </EmptyHeader>
            </Empty>

            <CardTitle class="pt-2" role="heading" aria-level="3">
              All transaction history
            </CardTitle>
            <WorkspaceTableFrame
              v-if="filteredHistory.length"
              label="Wash-sale transaction history"
            >
              <Table class="min-w-[940px] border-collapse tabular-nums">
                <TableCaption class="sr-only">
                  Managed-account transaction history returned by the API
                </TableCaption>
                <TableHeader>
                  <TableRow>
                    <TableHead scope="col">Ticker</TableHead>
                    <TableHead scope="col">Kind</TableHead>
                    <TableHead scope="col">Acquisition?</TableHead>
                    <TableHead scope="col">Trade date / time</TableHead>
                    <TableHead scope="col">Shares</TableHead>
                    <TableHead scope="col">Transaction key</TableHead>
                    <TableHead scope="col">Source</TableHead>
                  </TableRow>
                </TableHeader>
                <TableBody>
                  <TableRow v-for="row in filteredHistory" :key="row.broker_transaction_key">
                    <TableHead scope="row" class="text-left font-medium">
                      {{ row.ticker ?? 'Ticker unavailable' }}
                    </TableHead>
                    <TableCell
                      ><Badge variant="secondary">{{ row.transaction_kind }}</Badge></TableCell
                    >
                    <TableCell
                      ><Badge :variant="row.is_acquisition ? 'info' : 'secondary'">{{
                        row.is_acquisition ? 'Yes' : 'No'
                      }}</Badge></TableCell
                    >
                    <TableCell>{{ row.trade_date }} · {{ row.transaction_time }}</TableCell>
                    <TableCell>{{ row.shares }}</TableCell>
                    <TableCell class="max-w-56 wrap-anywhere whitespace-normal">
                      {{ row.broker_transaction_key }}
                    </TableCell>
                    <TableCell>{{ row.source }}</TableCell>
                  </TableRow>
                </TableBody>
              </Table>
            </WorkspaceTableFrame>
            <Empty v-else class="border border-border" role="status" aria-live="polite">
              <EmptyHeader>
                <EmptyTitle>
                  {{
                    washSales.history.length
                      ? 'No transaction rows match these filters.'
                      : 'The API returned no transaction-history rows.'
                  }}
                </EmptyTitle>
              </EmptyHeader>
            </Empty>
          </CardContent>
        </Card>
      </section>
    </template>
  </section>
</template>

<script setup lang="ts">
import { computed, onMounted, reactive } from 'vue';
import { RouterLink } from 'vue-router';
import type {
  WashAcquisitionResponse,
  WashRestrictionResponse,
  WashTransactionResponse,
} from '@/types/api';
import ApiActionError from '@/components/ApiActionError.vue';
import WorkspacePageHeader from '@/components/WorkspacePageHeader.vue';
import WorkspaceTableFrame from '@/components/WorkspaceTableFrame.vue';
import ResourceFreshnessNotice from '@/components/ResourceFreshnessNotice.vue';
import { Alert, AlertDescription, AlertTitle } from '@/components/ui/alert';
import { Button } from '@/components/ui/button';
import { Badge } from '@/components/ui/badge';
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from '@/components/ui/card';
import {
  Empty,
  EmptyContent,
  EmptyDescription,
  EmptyHeader,
  EmptyTitle,
} from '@/components/ui/empty';
import { FieldGroup, FieldLabel, Field as UiField } from '@/components/ui/field';
import { Input } from '@/components/ui/input';
import {
  Select,
  SelectContent,
  SelectGroup,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from '@/components/ui/select';
import {
  Table,
  TableBody,
  TableCaption,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from '@/components/ui/table';
import {
  isWashSalesTransactionKind,
  WASH_SALES_TRANSACTION_KINDS,
  type WashSalesFilterValues,
} from '@/forms/wash-sales-filters';
import { useWorkspaceStore } from '@/stores/workspace-store';

const store = useWorkspaceStore();
const filters = reactive<WashSalesFilterValues>({ search: '', transactionKind: '' });
const washSales = computed(() => store.washSales);
const isLoading = computed(() => store.actionState.loadWashSales.pending);
const searchNeedle = computed(() => filters.search.trim().toLocaleLowerCase());
const allKindValue = 'all';
const selectedTransactionKind = computed(() => filters.transactionKind || allKindValue);

const filteredHistory = computed(() =>
  (washSales.value?.history ?? []).filter(
    (row) => kindMatches(row) && matchesText([row.ticker, row.broker_transaction_key, row.source]),
  ),
);
const filteredAcquisitions = computed(() =>
  (washSales.value?.acquisitions ?? []).filter(
    (row) => kindMatches(row) && matchesText([row.ticker, row.broker_transaction_key, row.source]),
  ),
);
type WashRestrictionTableRow = WashRestrictionResponse & { statusLabel: 'Current' | 'Proposed' };
const allRestrictions = computed<WashRestrictionTableRow[]>(() => [
  ...(washSales.value?.current_restrictions ?? []).map((row) => ({
    ...row,
    statusLabel: 'Current' as const,
  })),
  ...(washSales.value?.proposed_restrictions ?? []).map((row) => ({
    ...row,
    statusLabel: 'Proposed' as const,
  })),
]);
const filteredRestrictions = computed(() =>
  allRestrictions.value.filter((row) =>
    matchesText([row.ticker, row.trigger, row.source, row.validation, row.run_id]),
  ),
);

function kindMatches(row: WashTransactionResponse | WashAcquisitionResponse): boolean {
  return filters.transactionKind === '' || row.transaction_kind === filters.transactionKind;
}

function matchesText(values: Array<string | null | undefined>): boolean {
  if (!searchNeedle.value) return true;
  return values.some((value) => value?.toLocaleLowerCase().includes(searchNeedle.value));
}

function updateTransactionKind(value: unknown): void {
  if (typeof value !== 'string') return;
  if (value === allKindValue) {
    filters.transactionKind = '';
  } else if (isWashSalesTransactionKind(value)) {
    filters.transactionKind = value;
  }
}

async function refresh(): Promise<void> {
  try {
    await store.loadWashSales();
  } catch {
    // The shared store retains the structured API error for the page.
  }
}

onMounted(() => {
  void refresh();
});
</script>
