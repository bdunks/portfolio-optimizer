<template>
  <Dialog v-model:open="open">
    <DialogTrigger as-child>
      <Button type="button" variant="link">Recent plans</Button>
    </DialogTrigger>
    <DialogContent
      :class="comparisonAttempt ? 'max-w-5xl p-4 sm:p-6 dark:scheme-dark' : 'p-4 sm:p-6'"
      @open-auto-focus="focusOnOpen"
      @close-auto-focus="focusSavedPlan"
    >
      <DialogHeader class="border-b border-border pb-3 pr-8 text-left">
        <DialogTitle data-recent-plans-title tabindex="-1">
          {{ comparisonAttempt ? 'Compare saved plans' : 'Recent plans' }}
        </DialogTitle>
        <DialogDescription v-if="comparisonAttempt">
          Compare two saved results without changing the plan under review.
        </DialogDescription>
        <DialogDescription v-else>
          Browsing leaves the open plan unchanged. Open one to review it, or select two to compare.
          Your first selection is the reference.
        </DialogDescription>
      </DialogHeader>
      <template v-if="comparisonAttempt">
        <div class="flex flex-wrap gap-2">
          <Button variant="outline" size="sm" @click="open = false">Back to review</Button>
          <Button variant="ghost" size="sm" @click="chooseAnother">Choose another plan</Button>
        </div>
        <SavedPlanComparison v-if="comparedPlans" :pair="comparedPlans" />
        <p v-else-if="comparisonInterrupted" class="m-0 text-sm" role="alert">
          The selected results could not be confirmed. Choose another plan to return to Recent
          plans.
        </p>
        <p v-else class="m-0 text-sm" role="status">Checking the selected revisions…</p>
      </template>
      <template v-else>
        <div class="flex flex-wrap items-center justify-between gap-2">
          <Button
            type="button"
            variant="outline"
            size="sm"
            :disabled="loading || opening"
            @click="refresh"
          >
            Refresh recent plans
          </Button>
          <Button as-child variant="link" size="sm">
            <RouterLink to="/activity">Older plans in Activity</RouterLink>
          </Button>
        </div>
        <p v-if="loading" class="m-0 text-sm" role="status">Loading recent plans…</p>
        <p v-else-if="listFailed" class="m-0 text-sm text-destructive" role="alert">
          Recent plans could not be loaded. Refresh to try again or check Activity.
        </p>
        <p v-else-if="recentSummaries?.length === 0" class="m-0 text-sm" role="status">
          No recent saved plans. Start a new plan when ready, or check older history in Activity.
        </p>
        <ol
          v-if="rows.length"
          aria-label="Saved results"
          class="m-0 list-none divide-y border-y border-border p-0"
        >
          <li
            v-for="row in rows"
            :key="row.runId"
            class="grid min-w-0 gap-2 py-3 sm:grid-cols-[minmax(0,1fr)_auto]"
          >
            <div :id="`recent-plan-${row.number}`" class="grid min-w-0 gap-1 text-sm wrap-anywhere">
              <div class="flex flex-wrap items-center gap-x-2 gap-y-1">
                <h3 class="m-0 font-semibold">{{ row.scope }}</h3>
                <Badge v-if="selectedRunIds[0] === row.runId" variant="secondary"
                  >Reference (A)</Badge
                >
                <Badge v-else-if="selectedRunIds[1] === row.runId" variant="secondary"
                  >Compared (B)</Badge
                >
              </div>
              <p class="m-0 text-xs text-muted-foreground">First saved: {{ row.savedTime }}</p>
              <p v-if="row.selectionTime" class="m-0 text-xs text-muted-foreground">
                Selection recorded: {{ row.selectionTime }}
              </p>
              <template v-if="row.plan">
                <p class="m-0 text-xs text-muted-foreground">
                  Proposed trade date: {{ formatCalendarDate(row.plan.proposed_trade_date) }} ·
                  Revision {{ row.plan.basket_revision }}
                </p>
                <p class="m-0 tabular-nums">
                  {{ count(row.plan.orders_count, 'order') }} ·
                  {{ count(row.plan.lots_sold_count, 'sell lot') }}
                </p>
                <p class="m-0">{{ row.outcome }}</p>
              </template>
              <p v-else class="m-0" role="status">{{ row.issue }}</p>
            </div>
            <div v-if="row.plan" class="flex flex-wrap items-center gap-3 self-start">
              <label class="flex min-h-9 cursor-pointer items-center gap-2 text-sm">
                <Checkbox
                  :aria-describedby="`recent-plan-${row.number}`"
                  :model-value="selectedRunIds.includes(row.runId)"
                  :disabled="
                    loading || (selectedRunIds.length === 2 && !selectedRunIds.includes(row.runId))
                  "
                  @update:model-value="select(row.runId, $event === true)"
                />
                <span
                  >Compare<span class="sr-only">: {{ row.label }}</span></span
                >
              </label>
              <Button
                type="button"
                size="sm"
                variant="outline"
                :aria-label="`Open ${row.label}`"
                :disabled="loading || opening"
                @click="openPlan(row.runId, row.plan.basket_revision)"
                >Open</Button
              >
            </div>
          </li>
        </ol>
        <p v-if="opening" class="m-0 text-sm" role="status">Opening saved plan…</p>
        <p v-else-if="openInterrupted" class="m-0 text-sm" role="status">
          The review changed before this plan could be opened. Choose Open again to review it.
        </p>
        <div
          v-if="rows.some((row) => row.plan)"
          class="flex flex-wrap items-center justify-between gap-2"
        >
          <p class="m-0 text-sm text-muted-foreground" role="status">
            {{ selectedRunIds.length }} of 2 plans selected for comparison.
          </p>
          <Button type="button" size="sm" :disabled="!canCompare" @click="compareSelected"
            >Compare plans</Button
          >
        </div>
      </template>
    </DialogContent>
  </Dialog>
</template>

<script setup lang="ts">
import { computed, nextTick, onScopeDispose, ref, watch } from 'vue';
import { RouterLink, useRouter } from 'vue-router';
import { Button } from '@/components/ui/button';
import { Checkbox } from '@/components/ui/checkbox';
import { Badge } from '@/components/ui/badge';
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogHeader,
  DialogTitle,
  DialogTrigger,
} from '@/components/ui/dialog';
import { useSavedPlans } from '@/composables/useSavedPlans';
import { ApiError } from '@/services/api';
import { useWorkspaceStore } from '@/stores/workspace-store';
import { formatCalendarDate, formatEasternInstant } from '@/utils/date-display';
import { confirmedPlanScopeLabel } from '@/utils/optimizer-mode';
import { hasValidRunLinkage, recommendationResult } from './recommendations-state';
import SavedPlanComparison from './SavedPlanComparison.vue';

const store = useWorkspaceStore();
const router = useRouter();
const { recentSummaries, loadRecentSummaries, comparedPlans, loadPair } = useSavedPlans(
  store,
  () => router.currentRoute.value.fullPath,
);
const open = ref(false);
const loading = ref(false);
const listFailed = ref(false);
const pendingOpen = ref<symbol | null>(null);
const opening = computed(() => pendingOpen.value !== null);
const openInterrupted = ref(false);
const openIssues = ref<Record<string, string>>({});
const comparisonAttempt = ref<symbol | null>(null);
const comparisonInterrupted = ref(false);
const canCompare = computed(
  () => selectedRunIds.value.length === 2 && !loading.value && !opening.value,
);
const selectedRunIds = ref<string[]>([]);
let requestScope = 0;
let focusPlanOnClose = false;

const issues = {
  deleted: 'This saved plan was removed. Refresh recent plans or check Activity.',
  superseded:
    'This saved revision changed. Refresh recent plans or reopen the available result from Activity.',
  mismatched: 'The saved result could not be verified. Refresh recent plans or check Activity.',
  unknown: 'Saved result unavailable. Refresh recent plans to try again or check Activity.',
};

function count(value: number, label: string) {
  return Number.isSafeInteger(value) && value >= 0
    ? `${value} ${label}${value === 1 ? '' : 's'}`
    : `${label} count unavailable`;
}

const rows = computed(
  () =>
    recentSummaries.value?.map((row, index) => {
      const runId = row.candidate.runId;
      const issue = Object.hasOwn(openIssues.value, runId) ? openIssues.value[runId] : undefined;
      const plan =
        !issue && row.status === 'confirmed' && hasValidRunLinkage(row.plan) ? row.plan : null;
      const savedTime = formatEasternInstant(row.candidate.createdAt);
      const adjusted = row.candidate.eventRevision === null;
      const scope = plan
        ? `${confirmedPlanScopeLabel[plan.mode]}${row.candidate.original ? ' · Adjusted plan' : ''}`
        : 'Saved plan unavailable';
      const label = `${scope} · First saved: ${savedTime}`;
      const outcome =
        plan &&
        (recommendationResult(plan)?.message ??
          (plan.positions_exited_count > 0
            ? `${count(plan.positions_exited_count, 'proposed position exit')}.`
            : plan.orders_count > 0
              ? 'Orders proposed.'
              : plan.orders_count === 0
                ? 'No orders proposed.'
                : 'Outcome unavailable.'));
      return {
        runId,
        plan,
        label,
        scope,
        savedTime,
        outcome,
        number: index + 1,
        selectionTime: adjusted ? formatEasternInstant(row.candidate.recordedAt) : null,
        issue: issue ?? issues[row.status === 'confirmed' ? 'mismatched' : row.status],
      };
    }) ?? [],
);

watch(
  recentSummaries,
  () => {
    selectedRunIds.value = [];
    openIssues.value = {};
  },
  { flush: 'sync' },
);

function select(runId: string, checked: boolean) {
  if (!checked) selectedRunIds.value = selectedRunIds.value.filter((id) => id !== runId);
  else if (selectedRunIds.value.length < 2 && !selectedRunIds.value.includes(runId)) {
    selectedRunIds.value = [...selectedRunIds.value, runId];
  }
}

async function refresh() {
  if (loading.value || opening.value) return;
  const scope = requestScope;
  loading.value = true;
  listFailed.value = false;
  openInterrupted.value = false;
  try {
    await loadRecentSummaries();
  } catch {
    if (requestScope === scope) listFailed.value = true;
  } finally {
    if (requestScope === scope) loading.value = false;
  }
}

watch(
  open,
  (visible) => {
    if (!visible) {
      pendingOpen.value = null;
      comparisonAttempt.value = null;
    } else void refresh();
  },
  { flush: 'sync' },
);

watch(
  [router.currentRoute, () => store.activityHistoryRevision],
  () => {
    ++requestScope;
    loading.value = false;
    listFailed.value = false;
    openInterrupted.value = false;
    focusPlanOnClose = false;
    open.value = false;
  },
  { flush: 'sync' },
);
onScopeDispose(() => {
  ++requestScope;
  pendingOpen.value = null;
  comparisonAttempt.value = null;
});

function focusOnOpen(event: Event) {
  event.preventDefault();
  void focusBrowserTitle();
}
async function focusBrowserTitle() {
  await nextTick();
  const title = document.querySelector<HTMLElement>('[data-recent-plans-title]');
  if (!open.value || !title) return;
  title.closest('[role="dialog"]')?.scrollTo(0, 0);
  title.focus({ preventScroll: true });
}

async function compareSelected() {
  const [reference, compared] = selectedRunIds.value;
  if (!canCompare.value || !open.value || !reference || !compared || comparisonAttempt.value)
    return;
  const attempt = Symbol();
  comparisonAttempt.value = attempt;
  comparisonInterrupted.value = false;
  const pending = loadPair(reference, compared);
  void focusBrowserTitle();
  const pair = await pending;
  if (comparisonAttempt.value !== attempt) return;
  comparisonInterrupted.value = pair === null;
  for (const row of pair ?? []) {
    if (row.status === 'confirmed' && hasValidRunLinkage(row.plan)) continue;
    openIssues.value = {
      ...openIssues.value,
      [row.candidate.runId]: issues[row.status === 'confirmed' ? 'mismatched' : row.status],
    };
    select(row.candidate.runId, false);
  }
}

function chooseAnother() {
  comparisonAttempt.value = null;
  void focusBrowserTitle();
}

async function openPlan(runId: string, expectedRevision: number) {
  if (opening.value || loading.value || !open.value) return;
  const attempt = Symbol();
  pendingOpen.value = attempt;
  const isStillRequested = () => pendingOpen.value === attempt;
  openInterrupted.value = false;
  try {
    const result = await store.openSavedRun(runId, { expectedRevision, isStillRequested });
    if (!isStillRequested()) return;
    if (!result || store.currentRun !== result) {
      openInterrupted.value = true;
      return;
    }
    focusPlanOnClose = true;
    open.value = false;
  } catch (error) {
    if (!isStillRequested()) return;
    const code = error instanceof ApiError ? error.code : null;
    openIssues.value = {
      ...openIssues.value,
      [runId]:
        code === 'run_not_found'
          ? issues.deleted
          : code === 'stale_optimizer_basket'
            ? issues.superseded
            : issues.unknown,
    };
    select(runId, false);
  } finally {
    if (isStillRequested()) pendingOpen.value = null;
  }
}

async function focusSavedPlan(event: Event) {
  if (!focusPlanOnClose) return;
  focusPlanOnClose = false;
  event.preventDefault();
  await nextTick();
  document.getElementById('plan-identity-title')?.focus();
}
</script>
