<template>
  <section
    class="workspace-page tax-lots-page mx-auto my-0! min-w-0 px-4 py-4"
    data-tax-lots-root
    aria-labelledby="lots-title"
  >
    <WorkspacePageHeader
      eyebrow="Portfolio inventory"
      title="Tax Lots"
      title-id="lots-title"
      subtitle="Account-wide lot search and review."
    >
      <template #actions>
        <Button
          type="button"
          variant="outline"
          size="sm"
          :disabled="isLoading"
          @click="refreshLots"
        >
          {{ isLoading ? 'Loading…' : 'Refresh lots' }}
        </Button>
      </template>
    </WorkspacePageHeader>

    <ApiActionError
      :error="store.actionState.loadLots.error"
      title="Tax lots could not be loaded"
    />
    <ResourceFreshnessNotice :resources="['lots']" />

    <Card class="mt-4! min-w-0 border-l-4 border-l-info" aria-labelledby="lot-interpretation-title">
      <CardHeader>
        <CardTitle id="lot-interpretation-title" role="heading" aria-level="2"
          >How to interpret these lots</CardTitle
        >
        <CardDescription>
          Adjusted unit basis is the adjusted cost per share; adjusted total basis is the basis for
          the remaining lot. Broker lot IDs and remaining shares identify the specific position and
          quantity reported for review.
        </CardDescription>
      </CardHeader>
      <CardContent class="grid gap-2 text-sm">
        <p class="m-0!">
          Unrealized P/L is a financial review signal, not an eligibility or authorization decision:
          a loss may be an opportunity to review, but is not automatically harvestable; an
          appreciated lot may merit gain review, but is not authorized for sale. Eligibility is
          unknown here. Quality and cleanup flags describe data or position conditions separately.
        </p>
        <p class="m-0!">
          ST/LT describes the holding period, not the actual tax benefit or tax due. Wash-sale
          restrictions can apply across the account; see <a href="#/wash-sales">Wash Sales</a>
          for the available account view. Small legacy or DRIP lots may still be considered for
          cleanup; there is no minimum SELL notional, and multiple lots of one ticker can be
          consolidated into one SELL order.
        </p>
      </CardContent>
    </Card>
    <form aria-label="Tax lot filters" class="min-w-0" @submit.prevent="applyFilters">
      <Card class="min-w-0">
        <CardHeader class="sr-only">
          <CardTitle id="tax-lot-filter-title" role="heading" aria-level="2"
            >Tax lot filters</CardTitle
          >
          <CardDescription
            >Filter account-wide tax lots and choose the API page size and sort
            order.</CardDescription
          >
        </CardHeader>
        <CardContent>
          <FieldGroup class="grid min-w-0 grid-cols-1 gap-4 md:grid-cols-2 xl:grid-cols-4">
            <Field>
              <FieldLabel for="tax-lot-search">Search all account lots</FieldLabel>
              <Input
                class="text-sm"
                id="tax-lot-search"
                type="search"
                :model-value="filters.search"
                placeholder="Ticker or broker lot ID"
                aria-describedby="tax-lot-search-hint"
                @update:model-value="filters.search = String($event)"
              />
              <FieldDescription id="tax-lot-search-hint"
                >Search is trimmed only when the API request is applied.</FieldDescription
              >
            </Field>

            <Field>
              <FieldLabel for="tax-lot-term">Holding term</FieldLabel>
              <Select :model-value="filters.term || 'all'" @update:model-value="setTermFilter">
                <SelectTrigger id="tax-lot-term" aria-label="Holding term">
                  <SelectValue placeholder="All terms" />
                </SelectTrigger>
                <SelectContent>
                  <SelectItem value="all">All terms</SelectItem>
                  <SelectItem value="ST">Short term</SelectItem>
                  <SelectItem value="LT">Long term</SelectItem>
                </SelectContent>
              </Select>
            </Field>

            <Field>
              <FieldLabel for="tax-lot-fractional">Fractional shares</FieldLabel>
              <Select
                :model-value="filters.fractional || 'all'"
                @update:model-value="setFractionalFilter"
              >
                <SelectTrigger id="tax-lot-fractional" aria-label="Fractional shares">
                  <SelectValue placeholder="All lots" />
                </SelectTrigger>
                <SelectContent>
                  <SelectItem value="all">All lots</SelectItem>
                  <SelectItem value="true">Has fractional shares</SelectItem>
                  <SelectItem value="false">No fractional shares</SelectItem>
                </SelectContent>
              </Select>
            </Field>

            <Field>
              <FieldLabel for="tax-lot-limit">Rows per API page</FieldLabel>
              <Select :model-value="String(filters.limit)" @update:model-value="setPageLimit">
                <SelectTrigger id="tax-lot-limit" aria-label="Rows per API page">
                  <SelectValue />
                </SelectTrigger>
                <SelectContent>
                  <SelectItem
                    v-for="limit in TAX_LOT_PAGE_LIMITS"
                    :key="limit"
                    :value="String(limit)"
                  >
                    {{ limit }}
                  </SelectItem>
                </SelectContent>
              </Select>
            </Field>

            <Field>
              <FieldLabel for="tax-lot-sort">Sort API results by</FieldLabel>
              <Select
                :model-value="filters.sortBy"
                :disabled="isLoading"
                @update:model-value="setSortField"
              >
                <SelectTrigger id="tax-lot-sort" aria-label="Sort API results by">
                  <SelectValue />
                </SelectTrigger>
                <SelectContent>
                  <SelectItem value="ticker">Security</SelectItem>
                  <SelectItem value="broker_lot_id">Broker lot ID</SelectItem>
                  <SelectItem value="acquired_date">Acquired date</SelectItem>
                  <SelectItem value="remaining_shares">Remaining shares</SelectItem>
                  <SelectItem value="adjusted_unit_basis_usd">Unit basis</SelectItem>
                  <SelectItem value="adjusted_total_basis_usd">Total basis</SelectItem>
                  <SelectItem value="current_price_usd">Current price</SelectItem>
                  <SelectItem value="unrealized_pl_usd">Unrealized P/L (USD)</SelectItem>
                  <SelectItem value="unrealized_pl_pct">Unrealized P/L (%)</SelectItem>
                  <SelectItem value="term">Holding term</SelectItem>
                  <SelectItem value="sleeve_key">Sleeve</SelectItem>
                  <SelectItem value="sub_sleeve_key">Sub-sleeve</SelectItem>
                </SelectContent>
              </Select>
            </Field>

            <Field orientation="horizontal" class="items-end gap-2">
              <Button
                type="button"
                variant="outline"
                size="sm"
                class="mb-0!"
                :disabled="isLoading"
                :aria-label="filters.sortDirection === 'asc' ? 'Sort ascending' : 'Sort descending'"
                @click="toggleSortDirection"
              >
                {{ filters.sortDirection === 'asc' ? 'Ascending' : 'Descending' }}
              </Button>
              <Button type="submit" size="sm" class="mb-0!" :disabled="isLoading">
                Apply API filters
              </Button>
            </Field>
          </FieldGroup>
        </CardContent>
      </Card>
    </form>

    <Alert
      v-if="store.actionState.loadLots.pending && !store.lots"
      variant="info"
      role="status"
      class="mt-4!"
    >
      <AlertDescription>Loading tax lots from the local API…</AlertDescription>
    </Alert>
    <Empty v-else-if="!store.lots" class="mt-4! min-h-40">
      <EmptyHeader>
        <EmptyTitle>No lot page loaded</EmptyTitle>
        <EmptyDescription>Load the current API page to see broker-reported lots.</EmptyDescription>
      </EmptyHeader>
      <EmptyContent>
        <Button
          type="button"
          variant="outline"
          size="sm"
          :disabled="isLoading"
          @click="refreshLots"
        >
          Retry loading lots
        </Button>
      </EmptyContent>
    </Empty>
    <Empty v-else-if="store.lots.items.length === 0" class="mt-4! min-h-40">
      <EmptyHeader>
        <EmptyTitle role="heading" aria-level="2">No lots returned</EmptyTitle>
        <EmptyDescription>The API returned an empty page for these filters.</EmptyDescription>
      </EmptyHeader>
    </Empty>
    <template v-else>
      <div
        class="results-heading mt-4! flex min-w-0 flex-wrap items-center justify-between gap-3 text-sm text-muted-foreground"
      >
        <p class="m-0!">
          API page {{ pageNumber }} · {{ store.lots.items.length }} rows returned ·
          {{ store.lots.total }} rows match the account-wide filters before pagination.
        </p>
      </div>

      <div class="security-groups mt-4! grid min-w-0 gap-4">
        <section
          v-for="group in groupedLots"
          :key="group.ticker"
          class="security-card min-w-0 overflow-hidden rounded-xl border bg-card text-card-foreground"
          :aria-labelledby="`security-${group.ticker}`"
        >
          <header
            class="security-heading flex min-w-0 flex-wrap items-center justify-between gap-3 border-b bg-muted/30 p-4"
          >
            <h2
              :id="`security-${group.ticker}`"
              class="m-0! text-foreground text-base font-semibold leading-snug"
            >
              {{ group.ticker }}
            </h2>
            <span class="text-sm text-muted-foreground"
              >{{ group.lots.length }} {{ group.lots.length === 1 ? 'lot' : 'lots' }}</span
            >
          </header>
          <div class="p-1">
            <WorkspaceTableFrame :label="`Tax lots for ${group.ticker}`">
              <TaxLotGroupTable
                :ticker="group.ticker"
                :lots="group.lots"
                :confirmed-sell-lot-ids="confirmedLotIds"
              />
            </WorkspaceTableFrame>
          </div>
        </section>
      </div>
    </template>

    <WorkspacePagination
      v-if="store.lots"
      :offset="store.lots.offset"
      :limit="store.lots.limit"
      :total="store.lots.total"
      :pending="isLoading || filterDraftChanged"
      label="Tax lot API pages"
      @page="loadLots"
    />
  </section>
</template>

<script setup lang="ts">
import { computed, onMounted, reactive } from 'vue';
import ApiActionError from '@/components/ApiActionError.vue';
import ResourceFreshnessNotice from '@/components/ResourceFreshnessNotice.vue';
import WorkspacePageHeader from '@/components/WorkspacePageHeader.vue';
import WorkspacePagination from '@/components/WorkspacePagination.vue';
import WorkspaceTableFrame from '@/components/WorkspaceTableFrame.vue';
import { Alert, AlertDescription } from '@/components/ui/alert';

import { Button } from '@/components/ui/button';
import type { AcceptableValue } from 'reka-ui';
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from '@/components/ui/card';
import {
  Empty,
  EmptyContent,
  EmptyDescription,
  EmptyHeader,
  EmptyTitle,
} from '@/components/ui/empty';
import { Field, FieldDescription, FieldGroup, FieldLabel } from '@/components/ui/field';
import { Input } from '@/components/ui/input';
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from '@/components/ui/select';
import { getPaginationMetadata } from '@/components/workspace-pagination-state';
import { useWorkspaceStore } from '@/stores/workspace-store';
import {
  TAX_LOT_PAGE_LIMITS,
  isTaxLotPageLimit,
  isTaxLotSortField,
  taxLotFilterDefaults,
  type TaxLotFilterValues,
} from '@/forms/tax-lot-filters';
import type { LotQuery } from '@/services/api';
import type { LotResponse } from '@/types/api';
import TaxLotGroupTable from './TaxLotGroupTable.vue';

const store = useWorkspaceStore();
const filters = reactive(taxLotFilterDefaults(store.lotFilters));
const isLoading = computed(() => store.actionState.loadLots.pending);
const pagination = computed(() => {
  const page = store.lots;
  return getPaginationMetadata(page?.offset ?? 0, page?.limit ?? 1, page?.total ?? 0);
});
const pageNumber = computed(() => pagination.value.pageNumber);
const confirmedLotIds = computed(() => {
  const ids = new Set<string>();
  for (const leg of store.currentRun?.consolidated_legs ?? []) {
    if (leg.side !== 'SELL') continue;
    for (const lot of leg.selected_lots) {
      if (lot.selected) ids.add(lot.broker_lot_id);
    }
  }
  return ids;
});
const groupedLots = computed(() => {
  const groups = new Map<string, LotResponse[]>();
  for (const lot of store.lots?.items ?? []) {
    const rows = groups.get(lot.ticker) ?? [];
    rows.push(lot);
    groups.set(lot.ticker, rows);
  }
  return [...groups.entries()].map(([ticker, lots]) => ({ ticker, lots }));
});
const filterDraftChanged = computed(() => {
  const draft = currentFilters(0);
  const applied = currentFilters(0, taxLotFilterDefaults(store.lotFilters));
  return (
    (draft.search ?? undefined) !== (applied.search ?? undefined) ||
    (draft.term ?? undefined) !== (applied.term ?? undefined) ||
    (draft.fractional ?? undefined) !== (applied.fractional ?? undefined) ||
    draft.sort_by !== applied.sort_by ||
    draft.sort_direction !== applied.sort_direction ||
    draft.limit !== applied.limit
  );
});

function currentFilters(offset: number, values: TaxLotFilterValues = filters): LotQuery {
  const search = values.search.trim();
  return {
    ...(search ? { search } : {}),
    ...(values.term ? { term: values.term } : {}),
    ...(values.fractional === '' ? {} : { fractional: values.fractional === 'true' }),
    sort_by: values.sortBy,
    sort_direction: values.sortDirection,
    offset,
    limit: values.limit,
  };
}

async function loadLots(offset: number): Promise<void> {
  try {
    await store.loadLots({ ...store.lotFilters, offset });
  } catch {
    // The shared store retains the structured API error for the page.
  }
}

async function loadWithFilters(offset: number): Promise<void> {
  try {
    await store.loadLots(currentFilters(offset));
  } catch {
    // The shared store retains the structured API error for the page.
  }
}

function applyFilters(): void {
  void loadWithFilters(0);
}

function setTermFilter(value: AcceptableValue): void {
  filters.term = value === 'ST' || value === 'LT' ? value : '';
}

function setFractionalFilter(value: AcceptableValue): void {
  filters.fractional = value === 'true' || value === 'false' ? value : '';
}

function setPageLimit(value: AcceptableValue): void {
  const limit = Number(value);
  if (isTaxLotPageLimit(limit)) filters.limit = limit;
}

function setSortField(value: AcceptableValue): void {
  if (typeof value !== 'string' || !isTaxLotSortField(value)) return;
  filters.sortBy = value;
  void loadWithFilters(0);
}

function toggleSortDirection(): void {
  filters.sortDirection = filters.sortDirection === 'asc' ? 'desc' : 'asc';
  void loadWithFilters(0);
}

function refreshLots(): void {
  void loadLots(store.lots?.offset ?? store.lotFilters.offset ?? 0);
}

onMounted(() => {
  void loadLots(store.lotFilters.offset ?? 0);
});
</script>
