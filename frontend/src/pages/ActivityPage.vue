<template>
  <section
    class="workspace-page activity-page mx-auto my-0 min-w-0 px-4 py-4"
    data-activity-root
    aria-labelledby="activity-title"
  >
    <WorkspacePageHeader
      eyebrow="Workspace history"
      title="Activity"
      title-id="activity-title"
      subtitle="Review local events and open saved plans. Opening a plan does not approve or place trades."
    >
      <template #actions>
        <AlertDialog
          :open="deleteActivityDialogOpen"
          @update:open="if (!isDeletingActivity) deleteActivityDialogOpen = $event;"
        >
          <AlertDialogTrigger as-child>
            <Button type="button" variant="destructive" size="sm" :disabled="isDeletingActivity">
              Delete all activity
            </Button>
          </AlertDialogTrigger>
          <AlertDialogContent>
            <div class="grid gap-2 text-left">
              <AlertDialogTitle class="text-lg font-semibold">
                Permanently delete all local activity?
              </AlertDialogTitle>
              <AlertDialogDescription class="text-sm text-muted-foreground">
                This permanently deletes every Activity event and every saved optimizer run and
                trade basket, regardless of filters or page. This cannot be undone. Brokerage data,
                including transaction and wash-sale history, and synced account, portfolio, and
                pricing data are not deleted. The saved allocation policy remains. Order
                submissions, receipts, holds, and transition budgets remain. No orders are
                cancelled.
              </AlertDialogDescription>
            </div>
            <p class="sr-only" role="status">
              {{ isDeletingActivity ? 'Deleting local activity. Please wait.' : '' }}
            </p>
            <div class="flex flex-col-reverse gap-2 sm:flex-row sm:justify-end">
              <AlertDialogCancel as-child>
                <Button type="button" variant="outline" :disabled="isDeletingActivity">
                  Cancel
                </Button>
              </AlertDialogCancel>
              <Button
                type="button"
                variant="destructive"
                :disabled="isDeletingActivity"
                @click="deleteAllActivity"
              >
                {{ isDeletingActivity ? 'Deleting…' : 'Delete all activity' }}
              </Button>
            </div>
          </AlertDialogContent>
        </AlertDialog>
        <Button type="button" variant="outline" size="sm" :disabled="isLoading" @click="refresh">
          {{ isLoading ? 'Loading…' : 'Refresh activity' }}
        </Button>
      </template>
    </WorkspacePageHeader>

    <div
      v-if="
        store.actionState.loadActivity.error ||
        store.actionState.openSavedRun.error ||
        store.actionState.deleteActivity.error
      "
      class="grid min-w-0 gap-2"
      aria-label="Activity request errors"
    >
      <ApiActionError
        :error="store.actionState.loadActivity.error"
        title="Activity could not be loaded"
      />
      <ApiActionError
        :error="store.actionState.openSavedRun.error"
        title="Saved plan could not be opened"
      />
      <ApiActionError
        :error="store.actionState.deleteActivity.error"
        title="Activity could not be deleted"
      />
    </div>

    <ResourceFreshnessNotice :resources="['activity']" />

    <p
      v-if="store.actionState.openSavedRun.pending"
      role="status"
      class="m-0 text-sm text-muted-foreground"
    >
      Opening saved plan…
    </p>

    <form aria-label="Activity filters" class="min-w-0" @submit.prevent="applyFilters">
      <Card class="min-w-0">
        <CardHeader class="sr-only">
          <CardTitle id="activity-filter-title" role="heading" aria-level="2">
            Activity filters
          </CardTitle>
          <CardDescription>Filter API events and choose the returned page size.</CardDescription>
        </CardHeader>
        <CardContent>
          <FieldGroup
            class="grid min-w-0 grid-cols-1 gap-4 md:grid-cols-2 lg:grid-cols-3"
            data-activity-filter-grid
          >
            <div class="grid gap-1">
              <span class="text-sm font-medium">Common event filters</span>
              <select
                class="h-9 w-full rounded-md border border-input bg-background px-3 text-sm text-foreground"
                id="activity-common-event-type"
                aria-label="Quick category selection"
                @change="selectCommonEventType"
              >
                <option value="">Choose an event type</option>
                <option
                  v-for="choice in COMMON_ACTIVITY_EVENT_TYPES"
                  :key="choice.code"
                  :value="choice.code"
                >
                  {{ choice.label }}
                </option>
              </select>
            </div>
            <UiField>
              <FieldLabel for="activity-event-type">Event type</FieldLabel>
              <Input
                class="text-sm"
                id="activity-event-type"
                type="search"
                :model-value="filters.eventType"
                placeholder="Exact API event type"
                @update:model-value="filters.eventType = String($event)"
              />
            </UiField>

            <UiField>
              <FieldLabel for="activity-status">Status</FieldLabel>
              <Input
                class="text-sm"
                id="activity-status"
                type="search"
                :model-value="filters.status"
                placeholder="Exact API status"
                @update:model-value="filters.status = String($event)"
              />
            </UiField>

            <UiField>
              <FieldLabel for="activity-correlation-id">Correlation ID</FieldLabel>
              <Input
                class="text-sm"
                id="activity-correlation-id"
                type="search"
                :model-value="filters.correlationId"
                placeholder="Correlation ID"
                @update:model-value="filters.correlationId = String($event)"
              />
            </UiField>

            <UiField>
              <FieldLabel for="activity-since">Since (UTC)</FieldLabel>
              <Input
                class="text-sm"
                id="activity-since"
                type="datetime-local"
                step="any"
                :model-value="filters.since"
                @update:model-value="(value) => setDateFilter('since', value)"
              />
            </UiField>

            <UiField>
              <FieldLabel for="activity-until">Until (UTC)</FieldLabel>
              <Input
                class="text-sm"
                id="activity-until"
                type="datetime-local"
                step="any"
                :model-value="filters.until"
                @update:model-value="(value) => setDateFilter('until', value)"
              />
            </UiField>

            <UiField>
              <FieldLabel for="activity-page-limit">Rows per page</FieldLabel>
              <Select :model-value="String(filters.limit)" @update:model-value="updatePageLimit">
                <SelectTrigger id="activity-page-limit" class="w-full" aria-label="Rows per page">
                  <SelectValue />
                </SelectTrigger>
                <SelectContent>
                  <SelectGroup>
                    <SelectItem
                      v-for="limit in ACTIVITY_PAGE_LIMITS"
                      :key="limit"
                      :value="String(limit)"
                    >
                      {{ limit }}
                    </SelectItem>
                  </SelectGroup>
                </SelectContent>
              </Select>
            </UiField>
          </FieldGroup>

          <div class="mt-4 flex flex-wrap items-center gap-2">
            <Button type="submit" size="sm" :disabled="isLoading">Apply filters</Button>
            <Button
              type="button"
              variant="ghost"
              size="sm"
              :disabled="isLoading"
              @click="clearFilters"
            >
              Clear filters
            </Button>
          </div>
        </CardContent>
      </Card>
    </form>

    <Alert
      variant="info"
      v-if="store.actionState.loadActivity.pending && !activity"
      role="status"
      aria-live="polite"
    >
      <AlertDescription>Loading activity from the local API…</AlertDescription>
    </Alert>

    <Empty v-else-if="!activity" class="my-2 border border-border" role="status" aria-live="polite">
      <EmptyHeader>
        <EmptyTitle role="heading" aria-level="2">No activity page loaded</EmptyTitle>
        <EmptyDescription class="m-0">
          Retry to request current activity. No events are generated by this page.
        </EmptyDescription>
      </EmptyHeader>
      <EmptyContent>
        <Button type="button" variant="outline" size="sm" :disabled="isLoading" @click="refresh">
          Retry loading activity
        </Button>
      </EmptyContent>
    </Empty>

    <Empty
      v-else-if="activity.total === 0"
      class="my-2 border border-border"
      role="status"
      aria-live="polite"
    >
      <EmptyHeader>
        <EmptyTitle role="heading" aria-level="2">No activity events returned</EmptyTitle>
        <EmptyDescription class="m-0">
          The API returned no events for the selected filters.
        </EmptyDescription>
      </EmptyHeader>
    </Empty>

    <template v-else>
      <p class="m-0 text-sm leading-relaxed text-muted-foreground">
        {{ activity.items.length }} events on this page · {{ activity.total }} matching events ·
        page {{ pageNumber }} of {{ pageCount }}
      </p>
      <Empty
        v-if="activity.items.length === 0"
        class="my-2 border border-border"
        role="status"
        aria-live="polite"
      >
        <EmptyHeader>
          <EmptyTitle role="heading" aria-level="2">No events on this page</EmptyTitle>
          <EmptyDescription class="m-0">
            The API returned no events for this offset. Use the filters or return to a previous
            page.
          </EmptyDescription>
        </EmptyHeader>
      </Empty>
      <ol v-else class="m-0 grid min-w-0 list-none gap-3 p-0" aria-label="Activity events">
        <li v-for="event in activity.items" :key="event.id" class="min-w-0">
          <Card class="event-card min-w-0">
            <CardHeader
              class="activity-event-header flex min-w-0 flex-row items-start justify-between gap-4 border-b bg-muted/20 pb-3"
            >
              <div class="grid min-w-0 gap-1">
                <h2 class="m-0! break-words text-foreground text-base font-semibold leading-snug">
                  <Badge as="span" variant="info" class="activity-category-badge text-sm">{{
                    event.event_type === 'sync'
                      ? syncEventLabel(event)
                      : eventCategoryLabel(event.event_type)
                  }}</Badge>
                </h2>
                <p class="m-0 break-all text-xs text-muted-foreground">
                  API event: {{ event.event_type }}
                </p>
                <p class="m-0 text-sm leading-relaxed">{{ eventSummary(event) }}</p>
                <p class="m-0 break-all text-sm text-muted-foreground">
                  <time :datetime="event.created_at">{{
                    formatEasternInstant(event.created_at)
                  }}</time>
                </p>
              </div>
              <Badge
                as="span"
                role="status"
                class="shrink-0"
                :variant="statusBadgeVariant(event.status)"
              >
                {{ eventStatusLabel(event.status) }}
              </Badge>
            </CardHeader>
            <CardContent class="grid min-w-0 gap-4">
              <dl class="m-0 grid min-w-0 grid-cols-1 gap-2 sm:grid-cols-2">
                <div class="grid min-w-0 gap-1 rounded-lg border border-border bg-muted/30 p-3">
                  <dt class="text-xs text-muted-foreground">Correlation ID</dt>
                  <dd class="m-0 break-all text-sm font-medium">
                    {{ event.correlation_id }}
                  </dd>
                </div>
                <div class="grid min-w-0 gap-1 rounded-lg border border-border bg-muted/30 p-3">
                  <dt class="text-xs text-muted-foreground">Event ID</dt>
                  <dd class="m-0 break-all text-sm font-medium">{{ event.id }}</dd>
                </div>
              </dl>
              <details class="min-w-0">
                <summary class="cursor-pointer font-medium">
                  Event details, including any returned error information
                </summary>
                <p class="mb-0 mt-2 break-words text-sm">
                  Source timestamp:
                  {{ event.created_at?.trim() ? event.created_at : 'Unavailable' }}
                </p>
                <pre
                  class="mt-2 max-h-80 min-w-0 overflow-auto rounded-md border bg-muted/50 p-3 text-xs text-foreground whitespace-pre-wrap break-all"
                  >{{ formatJson(event.details) }}</pre>
              </details>
            </CardContent>
            <CardFooter v-if="savedRunId(event)" class="flex flex-wrap gap-2">
              <Button
                type="button"
                variant="outline"
                size="sm"
                class="reopen-button"
                :disabled="store.actionState.openSavedRun.pending"
                @click="reopenRun(savedRunId(event)!)"
              >
                {{
                  store.actionState.openSavedRun.pending ? 'Opening saved plan…' : 'Open saved plan'
                }}
              </Button>
            </CardFooter>
          </Card>
        </li>
      </ol>
    </template>

    <WorkspacePagination
      v-if="activity"
      :offset="activity.offset"
      :limit="activity.limit"
      :total="activity.total"
      :pending="isLoading"
      label="Activity pages"
      @page="loadActivity"
    />
  </section>
</template>

<script setup lang="ts">
import { computed, onMounted, reactive, ref } from 'vue';
import { useRouter } from 'vue-router';
import {
  AlertDialog,
  AlertDialogCancel,
  AlertDialogContent,
  AlertDialogDescription,
  AlertDialogTitle,
  AlertDialogTrigger,
} from '@/components/ui/alert-dialog';
import ApiActionError from '@/components/ApiActionError.vue';
import { formatEasternInstant } from '@/utils/date-display';
import WorkspacePageHeader from '@/components/WorkspacePageHeader.vue';
import WorkspacePagination from '@/components/WorkspacePagination.vue';
import ResourceFreshnessNotice from '@/components/ResourceFreshnessNotice.vue';
import { getPaginationMetadata } from '@/components/workspace-pagination-state';
import { Alert, AlertDescription } from '@/components/ui/alert';
import { Badge } from '@/components/ui/badge';
import { Button } from '@/components/ui/button';
import {
  Card,
  CardContent,
  CardDescription,
  CardFooter,
  CardHeader,
  CardTitle,
} from '@/components/ui/card';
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
import { useWorkspaceStore } from '@/stores/workspace-store';
import {
  ACTIVITY_PAGE_LIMITS,
  activityFilterDefaults,
  isActivityPageLimit,
  selectedDateTimeFilter,
  type ActivityFilterValues,
} from '@/forms/activity-filters';
import type { ActivityQuery } from '@/services/api';
import type { ActivityEventResponse } from '@/types/api';

const store = useWorkspaceStore();
const router = useRouter();
const activity = computed(() => store.activity);
const savedSinceBound = store.activityFilters.since ?? null;
const savedUntilBound = store.activityFilters.until ?? null;
const sinceEdited = ref(false);
const untilEdited = ref(false);
const filters = reactive(activityFilterDefaults(store.activityFilters));
const isLoading = computed(() => store.actionState.loadActivity.pending);
const deleteActivityDialogOpen = ref(false);
const isDeletingActivity = computed(() => store.actionState.deleteActivity.pending);
const pagination = computed(() => {
  const page = activity.value;
  return getPaginationMetadata(page?.offset ?? 0, page?.limit ?? 1, page?.total ?? 0);
});
const pageNumber = computed(() => pagination.value.pageNumber);
const pageCount = computed(() => pagination.value.pageCount);

const COMMON_ACTIVITY_EVENT_TYPES = [
  { code: 'policy_saved', label: 'Policy saved' },
  { code: 'sync', label: 'Portfolio sync' },
  { code: 'production_optimizer_run', label: 'Optimizer run' },
  { code: 'production_recommendation_selection', label: 'Recommendation selection' },
] as const;

const EVENT_CATEGORY_LABELS = new Map<string, string>(
  COMMON_ACTIVITY_EVENT_TYPES.map(({ code, label }): [string, string] => [code, label]),
);

function eventCategoryLabel(code: string): string {
  return EVENT_CATEGORY_LABELS.get(code) ?? 'Other activity event';
}

function syncEventLabel(event: ActivityEventResponse): string {
  const details = event.details;
  const scope =
    details && typeof details === 'object' && !Array.isArray(details) ? details.scope : null;
  if (scope === 'transactions') return 'Transactions sync';
  if (scope === 'holdings') return 'Holdings sync';
  return 'Sync All';
}

function eventSummary(event: ActivityEventResponse): string {
  const details = event.details;
  if (typeof details !== 'object' || details === null || Array.isArray(details)) {
    return 'Activity recorded; additional details were not returned.';
  }
  const value = details as Record<string, unknown>;
  const textValue = (key: string): string | null =>
    typeof value[key] === 'string' && value[key].trim() ? value[key].trim() : null;
  const numberValue = (key: string): string | null =>
    typeof value[key] === 'number' && Number.isFinite(value[key]) ? String(value[key]) : null;
  if (event.status.toLowerCase() === 'failed' || event.status.toLowerCase() === 'error') {
    const code = textValue('code') ?? textValue('error_code');
    const message = textValue('message') ?? textValue('error_summary');
    return (
      [message, code ? `Code: ${code}` : null].filter(Boolean).join(' · ') ||
      'The operation failed; no readable error details were returned.'
    );
  }
  if (event.event_type === 'policy_saved') return 'Policy saved.';
  if (event.event_type === 'sync' && event.status.toLowerCase() === 'complete') {
    const generation = numberValue('generation');
    const source = textValue('source');
    return `${syncEventLabel(event)} completed${generation ? ` for generation ${generation}` : ''}${source ? ` from ${source}` : ''}. This records the sync outcome, not a current-state confirmation.`;
  }
  if (event.event_type === 'production_optimizer_run') {
    return 'A plan was saved. It does not place orders or record trades.';
  }
  if (
    event.event_type === 'production_recommendation_selection' &&
    event.status.toLowerCase() === 'complete'
  ) {
    const ids = Array.isArray(value.selected_group_ids) ? value.selected_group_ids : null;
    return `Recommendation selection updated${ids ? ` (${ids.length} groups selected)` : ''}; no trade was authorized or executed.`;
  }
  return 'Activity recorded; see the returned details for information.';
}
function formatJson(value: unknown): string {
  return JSON.stringify(value, null, 2) ?? 'Unavailable';
}

function savedRunId(event: ActivityEventResponse): string | null {
  if (event.event_type !== 'production_optimizer_run') return null;
  const details = event.details;
  if (typeof details !== 'object' || details === null || Array.isArray(details)) return null;
  const runId = details.run_id;
  return typeof runId === 'string' && runId.length > 0 ? runId : null;
}

function statusBadgeVariant(value: string): 'destructive' | 'positive' | 'info' | 'secondary' {
  const status = value.toLocaleLowerCase();
  if (status === 'error' || status === 'failed') return 'destructive';
  if (status === 'complete') return 'positive';
  if (status === 'pending') return 'info';
  return 'secondary';
}

function selectCommonEventType(event: Event): void {
  const target = event.target;
  if (!(target instanceof HTMLSelectElement)) return;
  if (target.value) filters.eventType = target.value;
}

function eventStatusLabel(status: string): string {
  const labels = new Map([
    ['complete', 'Completed'],
    ['failed', 'Failed'],
    ['error', 'Error'],
  ]);
  return labels.get(status.toLowerCase()) ?? status;
}

function setDateFilter(field: 'since' | 'until', value: string | number): void {
  if (typeof value !== 'string') return;
  filters[field] = value;
  if (field === 'since') sinceEdited.value = true;
  else untilEdited.value = true;
}

function updatePageLimit(value: unknown): void {
  if (typeof value !== 'string') return;
  const limit = Number(value);
  if (isActivityPageLimit(limit)) filters.limit = limit;
}

function currentFilters(values: ActivityFilterValues, offset: number): ActivityQuery {
  const sinceFilter = selectedDateTimeFilter(values.since, sinceEdited.value, savedSinceBound);
  const untilFilter = selectedDateTimeFilter(values.until, untilEdited.value, savedUntilBound);
  return {
    ...(values.eventType.trim() ? { event_type: values.eventType.trim() } : {}),
    ...(values.status.trim() ? { status: values.status.trim() } : {}),
    ...(values.correlationId.trim() ? { correlation_id: values.correlationId.trim() } : {}),
    ...(sinceFilter ? { since: sinceFilter } : {}),
    ...(untilFilter ? { until: untilFilter } : {}),
    offset,
    limit: values.limit,
  };
}

async function loadActivity(offset: number): Promise<void> {
  try {
    await store.loadActivity(currentFilters(filters, offset));
  } catch {
    // The shared store retains the structured API error for the page.
  }
}

function applyFilters(): void {
  void loadActivity(0);
}

function clearFilters(): void {
  Object.assign(filters, activityFilterDefaults({}));
  sinceEdited.value = true;
  untilEdited.value = true;
  void loadActivity(0);
}

function refresh(): void {
  void loadActivity(activity.value?.offset ?? 0);
}

async function deleteAllActivity(): Promise<void> {
  try {
    await store.deleteActivity();
  } catch {
    deleteActivityDialogOpen.value = false;
    return;
  }
  deleteActivityDialogOpen.value = false;
  Object.assign(filters, activityFilterDefaults({}));
  sinceEdited.value = true;
  untilEdited.value = true;
  await loadActivity(0);
}
async function reopenRun(runId: string): Promise<void> {
  try {
    const location = router.currentRoute.value;
    const isStillRequested = () => router.currentRoute.value === location;
    const opened = await store.openSavedRun(runId, { isStillRequested });
    if (opened && isStillRequested() && store.currentRun === opened) {
      await router.push('/recommendations#plan-identity-title');
    }
  } catch {
    // A structured saved-run error is shown above; no order action is initiated.
  }
}

onMounted(() => {
  void loadActivity(store.activityFilters.offset ?? 0);
});
</script>
