<script setup lang="ts">
import { ChevronRight } from '@lucide/vue';
import { computed, nextTick, onMounted, ref, useId, watch } from 'vue';
import ApiActionError from '@/components/ApiActionError.vue';
import {
  AlertDialog,
  AlertDialogCancel,
  AlertDialogContent,
  AlertDialogDescription,
  AlertDialogTitle,
  AlertDialogTrigger,
} from '@/components/ui/alert-dialog';
import { Button } from '@/components/ui/button';
import { Checkbox } from '@/components/ui/checkbox';
import { FieldLabel } from '@/components/ui/field';
import { useWorkspaceStore } from '@/stores/workspace-store';
import { formatPercentDetail } from '@/utils/display-values';
import { exactUsdRatio, fractionToPercentString } from '@/utils/exact-usd';
import { easternTaxYear, grossLimitStatus, transitionUsd } from '@/utils/transition-display';

const store = useWorkspaceStore();
const { state, start, change, isBusy, startBlockReason, evidenceBlockReason, currentBudget } =
  store.transition;
const section = ref<HTMLElement>();
const reviewId = useId();
const reviewOpen = ref(false);
const reviewed = ref(false);
const finishRevision = ref<number | null>(null);
const value = computed(() => state.value);
const policyVerified = computed(() => store.resourceFreshness.policy.status === 'fresh');
const policy = computed(() => (policyVerified.value ? store.activePolicy : null));
const taxYear = ref(easternTaxYear());
const busy = computed(isBusy);
const startBlock = computed(startBlockReason);
const evidenceBlock = computed(evidenceBlockReason);
const budget = computed(currentBudget);
const locked = computed(() => value.value?.tax_facts_locked === true);
const historical = computed(() => value.value?.status === 'finished');
const canStart = computed(() => !startBlock.value && !!policy.value && !locked.value);
const rollover = computed(() => value.value?.planning_block_reason === 'tax_year_changed');
const changed = computed(() => value.value?.planning_block_reason === 'tax_facts_changed');
const canResume = computed(() => value.value?.planning_block_reason === 'paused');
const status = computed(() => {
  if (state.writing) return 'Saving transition change…';
  if (state.loading) return 'Checking transition status…';
  if (!state.ready || !value.value)
    return state.readError ? 'Status unverified' : 'Checking transition status…';
  const label = {
    not_started: 'Not started',
    active: 'Active',
    paused: 'Paused',
    finished: 'Finished',
  }[value.value.status];
  const year = value.value.provisional?.budget.tax_year;
  return year ? `${label} · ${year}` : label;
});
const policySavePending = computed(() => store.actionState.savePolicy.pending);
const refreshBusy = computed(
  () =>
    state.loading ||
    state.writing ||
    store.actionState.loadPortfolio.pending ||
    store.actionState.syncPortfolio.pending ||
    policySavePending.value,
);
const needsFirstSave = computed(
  () => state.ready && !locked.value && policyVerified.value && !policy.value,
);
const showRecovery = computed(
  () =>
    !policySavePending.value &&
    evidenceBlock.value &&
    (state.ready || state.readError) &&
    !needsFirstSave.value &&
    !state.writing,
);

watch(
  [canStart, reviewOpen, taxYear, () => policy.value?.id, () => value.value?.revision],
  () => {
    reviewed.value = false;
  },
  { flush: 'sync' },
);
watch(
  locked,
  (nowLocked) => {
    if (nowLocked) {
      reviewOpen.value = false;
    } else {
      const focused = section.value?.ownerDocument.activeElement;
      if (
        finishRevision.value !== null &&
        focused?.closest('[role="alertdialog"]:has(> .finish-title)')
      ) {
        void restoreLostFocus();
      }
      finishRevision.value = null;
    }
  },
  { flush: 'sync' },
);
onMounted(() => void store.loadTransition());

function toggleReview() {
  taxYear.value = easternTaxYear();
  reviewOpen.value = !reviewOpen.value;
}

async function restoreLostFocus(action?: Promise<void>, successor?: EventTarget | null) {
  await action;
  await nextTick();
  const region = section.value;
  if (!region?.isConnected || region.ownerDocument.activeElement !== region.ownerDocument.body)
    return;
  if (successor instanceof HTMLButtonElement && successor.isConnected && !successor.disabled) {
    successor.focus();
  } else {
    region.focus();
  }
}

function startReviewed() {
  if (!canStart.value || !reviewOpen.value || !reviewed.value || !value.value || !policy.value)
    return;
  const year = easternTaxYear();
  if (year !== taxYear.value) {
    taxYear.value = year;
    return;
  }
  reviewed.value = false;
  void restoreLostFocus(
    start({
      expected_revision: value.value.revision,
      reviewed_policy_save_token: policy.value.id,
      reviewed_tax_year: year,
    }),
  );
}

function togglePause(event: MouseEvent) {
  if (!value.value || busy.value) return;
  const action = value.value.status === 'active' ? 'pause' : 'resume';
  if (action === 'resume' && !canResume.value) return;
  void restoreLostFocus(change(action, value.value.revision), event.currentTarget);
}

function finish() {
  const revision = finishRevision.value;
  if (revision === null || revision !== value.value?.revision || busy.value) return;
  finishRevision.value = null;
  void restoreLostFocus(change('finish', revision));
}

function rate(value: string | null) {
  return value === null ? 'Not provided' : formatPercentDetail(fractionToPercentString(value));
}

const openingRows = computed(() => {
  const settings = policy.value?.settings;
  return settings
    ? [
        ['Rates', rate(settings.short_term_tax_rate), rate(settings.long_term_tax_rate)],
        [
          'Loss carryforward',
          transitionUsd(settings.st_loss_carryforward_usd),
          transitionUsd(settings.lt_loss_carryforward_usd),
        ],
        [
          'Realized this year',
          transitionUsd(settings.ytd_realized_st_usd, undefined, true),
          transitionUsd(settings.ytd_realized_lt_usd, undefined, true),
        ],
      ]
    : [];
});

const budgetRows = computed(() => {
  const result = budget.value;
  if (!result || !policy.value) return [];
  const { opening, counted } = result.budget;
  const settings = policy.value.settings;
  const openingRow = [
    'Opening limit',
    transitionUsd(opening.gain_budget_usd, 'Uncapped'),
    transitionUsd(opening.max_incremental_tax_cost_usd, 'Uncapped'),
  ];
  const countedRow = [
    'Counted to date',
    transitionUsd(counted.gross_gain_usd),
    transitionUsd(result.counted_cumulative_tax_usd, undefined, true),
  ];
  // Finished readbacks still use today's ceilings. Only opening and counted history belong here.
  if (historical.value) return [openingRow, countedRow];
  return [
    openingRow,
    [
      'Saved limit per plan',
      transitionUsd(settings.gain_budget_usd, 'Uncapped'),
      transitionUsd(settings.max_incremental_tax_cost_usd, 'Uncapped'),
    ],
    [
      'Shared limit',
      transitionUsd(result.effective_gain_cap_usd, 'Uncapped'),
      transitionUsd(result.effective_cumulative_tax_cap_usd, 'Uncapped'),
    ],
    countedRow,
    [
      'Remaining',
      transitionUsd(
        result.remaining_gain_budget_usd,
        result.effective_gain_cap_usd === null ? 'Uncapped' : 'Unavailable',
      ),
      transitionUsd(
        result.remaining_cumulative_tax_usd,
        result.effective_cumulative_tax_cap_usd === null ? 'Uncapped' : 'Unavailable',
      ),
    ],
  ];
});
const grossStatus = computed(() => budget.value && grossLimitStatus(budget.value));
const taxExceeded = computed(() => {
  const remaining = budget.value?.remaining_cumulative_tax_usd;
  const amount = remaining == null ? null : exactUsdRatio(remaining);
  return amount !== null && amount.numerator < 0n;
});
</script>

<template>
  <section
    id="policy-transition"
    ref="section"
    tabindex="-1"
    aria-labelledby="policy-transition-title"
    class="transition-section"
  >
    <div class="transition-heading">
      <div class="title-line">
        <h2 id="policy-transition-title">Managed transition</h2>
        <span class="detail-text" role="status">{{ status }}</span>
      </div>
      <div v-if="locked && value" class="transition-actions">
        <Button
          type="button"
          class="action"
          size="lg"
          variant="outline"
          :disabled="busy || (value.status === 'paused' && !canResume)"
          @click="togglePause"
        >
          {{ value.status === 'paused' ? 'Resume transition' : 'Pause transition' }}
        </Button>
        <AlertDialog
          :open="finishRevision !== null"
          @update:open="finishRevision = $event ? value.revision : null"
        >
          <AlertDialogTrigger as-child>
            <Button type="button" class="transition-link" variant="link" :disabled="busy"
              >Finish transition…</Button
            >
          </AlertDialogTrigger>
          <AlertDialogContent>
            <AlertDialogTitle class="finish-title">Finish managed transition?</AlertDialogTitle>
            <AlertDialogDescription class="finish-copy">
              This ends the transition and unlocks tax facts. Counted estimates won’t be added to
              actual year-to-date amounts. Review actuals before starting again.
            </AlertDialogDescription>
            <p v-if="finishRevision !== value.revision" role="status" class="text-sm text-warning">
              The transition changed. Keep it and review the latest status before trying again.
            </p>
            <div class="finish-actions">
              <AlertDialogCancel as-child>
                <Button type="button" size="lg" variant="outline">Keep transition</Button>
              </AlertDialogCancel>
              <Button
                type="button"
                size="lg"
                variant="outline"
                class="finish-confirm"
                :disabled="busy || finishRevision !== value.revision"
                @click="finish"
                >Finish and unlock</Button
              >
            </div>
          </AlertDialogContent>
        </AlertDialog>
      </div>
    </div>

    <ApiActionError :error="state.readError" title="Transition status unavailable" />
    <ApiActionError :error="state.writeError" title="Transition change not confirmed" />
    <p v-if="state.writeError" role="status" class="hint">
      Review the refreshed status before taking another action. No request was retried.
    </p>
    <div v-if="rollover || changed" class="note" role="status">
      {{
        rollover
          ? 'The Eastern tax year changed.'
          : 'The saved tax facts no longer match the opening reference.'
      }}
      Finish this transition, review actual year-to-date amounts and tax assumptions, then
      explicitly start again. Allowances do not reset automatically.
    </div>

    <template v-if="locked || historical">
      <p class="prose-line">
        {{
          historical
            ? 'Historical estimates. Review actual year-to-date results before starting again.'
            : 'These are planning estimates, not actual year-to-date results.'
        }}
      </p>
      <template v-if="budget && budgetRows.length">
        <table class="comparison foot">
          <thead>
            <tr>
              <th scope="col">{{ budget.budget.tax_year }} transition</th>
              <th scope="col">Gross gains</th>
              <th scope="col">Added tax</th>
            </tr>
          </thead>
          <tbody>
            <tr
              v-for="[label, gains, tax] in budgetRows"
              :key="label"
              :class="{ remaining: label === 'Remaining' }"
            >
              <th scope="row">{{ label }}</th>
              <td>{{ gains }}</td>
              <td>{{ tax }}</td>
            </tr>
          </tbody>
        </table>
        <p class="hint">
          Counted estimates:
          {{ transitionUsd(budget.budget.counted.realized_st_usd, undefined, true) }} short-term and
          {{ transitionUsd(budget.budget.counted.realized_lt_usd, undefined, true) }} long-term. Tax
          is recalculated across all counted plans.
        </p>
        <template v-if="!historical">
          <p
            v-if="grossStatus || taxExceeded"
            class="hint"
            :class="{ 'text-warning': taxExceeded || grossStatus?.includes('exceeded') }"
          >
            <template v-if="grossStatus">{{ grossStatus }}.</template>
            <template v-if="taxExceeded"> The shared added tax ceiling is exceeded.</template>
          </p>
          <p class="hint">
            The tighter limit applies across all plans. Each plan must also meet its own limits.
            Pausing doesn’t reset usage.
          </p>
          <p class="note">Skipped losses or other trades can leave less available than shown.</p>
        </template>
      </template>
      <p v-else class="hint" role="status">
        {{
          policySavePending || state.loading || state.writing
            ? 'Checking transition budget…'
            : 'Transition budget unavailable.'
        }}
      </p>
    </template>

    <div v-if="showRecovery" class="recovery foot">
      <p class="detail-text" role="status">{{ evidenceBlock }}</p>
      <Button
        type="button"
        variant="link"
        class="transition-link"
        name="refresh-transition-evidence"
        :disabled="refreshBusy"
        @click="restoreLostFocus(store.refreshTransitionEvidence())"
        >Refresh local evidence</Button
      >
    </div>

    <template v-if="!locked && state.ready && value">
      <p class="prose-line" :class="{ foot: historical || showRecovery }">
        Share gain and tax limits across plans. Starting locks your saved tax facts, including
        year-to-date amounts, until you finish.
      </p>
      <p v-if="needsFirstSave" class="hint">
        Save your policy and sync the portfolio before starting.
      </p>
      <p v-else-if="startBlock && startBlock !== evidenceBlock" class="hint" role="status">
        {{ startBlock }}
      </p>
      <Button
        v-if="policy"
        type="button"
        variant="link"
        class="transition-link review-toggle foot"
        :aria-expanded="reviewOpen"
        :aria-controls="`${reviewId}-facts`"
        @click="toggleReview"
      >
        <ChevronRight data-icon="inline-start" aria-hidden="true" />Review saved facts and limits
      </Button>
      <div v-if="policy" v-show="reviewOpen" :id="`${reviewId}-facts`" class="opening-detail">
        <h3>Opening tax facts · {{ taxYear }}</h3>
        <table class="comparison">
          <thead>
            <tr>
              <th scope="col">Saved facts</th>
              <th scope="col">Short-term</th>
              <th scope="col">Long-term</th>
            </tr>
          </thead>
          <tbody>
            <tr v-for="[label, short, long] in openingRows" :key="label">
              <th scope="row">{{ label }}</th>
              <td>{{ short }}</td>
              <td>{{ long }}</td>
            </tr>
          </tbody>
        </table>
        <p class="foot">
          Gross gains allowed: {{ transitionUsd(policy.settings.gain_budget_usd, 'Uncapped') }} ·
          Maximum added tax:
          {{ transitionUsd(policy.settings.max_incremental_tax_cost_usd, 'Uncapped') }}
        </p>
        <p class="hint">
          Retained-loss target: {{ transitionUsd(policy.settings.target_retained_net_loss_usd) }} ·
          Ordinary deduction limit: $3,000.00 · Carryforward credit: 50% of the long-term rate.
        </p>
        <div class="review-check foot">
          <Checkbox :id="reviewId" v-model="reviewed" :disabled="!canStart" />
          <FieldLabel :for="reviewId"
            >I reviewed my saved {{ taxYear }} tax facts and opening limits.</FieldLabel
          >
        </div>
        <div class="start-actions foot">
          <Button
            type="button"
            size="lg"
            class="action"
            :disabled="!canStart || !reviewed"
            @click="startReviewed"
            >Start managed transition</Button
          >
          <span class="detail-text">Does not sync, plan or trade.</span>
        </div>
      </div>
    </template>
  </section>
</template>

<style scoped>
.transition-section {
  padding-block: 24px;
  font-size: 0.875rem;
  line-height: 1.43;
  scroll-margin-block-start: 8rem;
}
.transition-section:focus-visible {
  outline: none;
}
.transition-section:focus-visible h2 {
  outline: 2px solid var(--ring);
  outline-offset: 3px;
}
.transition-heading,
.title-line,
.transition-actions,
.start-actions,
.recovery {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 8px 12px;
}
.transition-heading {
  justify-content: space-between;
  margin-bottom: 16px;
  min-height: 24px;
}
h2 {
  font-size: 1.125rem;
  line-height: 24px;
  font-weight: 650;
  letter-spacing: -0.018em;
}
h3 {
  margin-bottom: 8px;
  font-weight: 600;
}
.detail-text,
.hint,
.comparison thead {
  font-size: 0.8125rem;
  line-height: 18px;
  color: var(--muted-foreground);
}
.hint {
  margin-top: 5px;
  max-width: 74ch;
}
.hint.text-warning,
.note {
  color: var(--warning);
}
.prose-line {
  max-width: 74ch;
}
.foot {
  margin-top: 12px;
}
.note {
  border-inline-start: 3px solid currentColor;
  padding-inline-start: 10px;
  margin-block: 12px;
  font-size: 0.8125rem;
  line-height: 1.45;
  max-width: 84ch;
}
.note:last-child {
  margin-bottom: 0;
}
.action,
.transition-link {
  font-weight: 550;
}
.start-actions .action {
  height: 34px;
  font-size: 0.8125rem;
}
.action {
  border-radius: 6px;
}
.action:disabled {
  background: var(--muted);
  border-color: var(--border);
  color: var(--muted-foreground);
  opacity: 1;
}
.transition-link {
  padding-inline: 0;
  min-height: 36px;
  white-space: normal;
  text-align: start;
}
.review-toggle[aria-expanded='true'] svg {
  transform: rotate(90deg);
}
.opening-detail {
  padding: 16px 20px;
  background: color-mix(in oklab, var(--muted) 52%, var(--card));
  border-bottom: 1px solid var(--border);
}
.review-check {
  display: flex;
  align-items: flex-start;
  gap: 8px;
  min-height: 36px;
  padding-top: 7px;
}
.review-check button {
  flex: none;
  margin-top: 2px;
}
.review-check label {
  opacity: 1;
  font-weight: 400;
}
.comparison {
  width: 100%;
  table-layout: fixed;
  font-variant-numeric: tabular-nums;
}
.comparison :is(th, td) {
  padding: 9px 4px;
  border-bottom: 1px solid var(--border);
  text-align: end;
  vertical-align: top;
  font-weight: 400;
  overflow-wrap: anywhere;
}
.comparison th:first-child {
  width: 45%;
  text-align: start;
  padding-inline-start: 0;
}
.comparison :is(th, td):last-child {
  padding-inline-end: 0;
}
.comparison tbody tr:last-child > * {
  border-bottom: 0;
}
.comparison .remaining > *,
.opening-detail tbody tr:last-child > * {
  font-weight: 600;
}
/* The shared dialog portals outside the section; scope geometry to this decision. */
:global([role='alertdialog']:has(> .finish-title)) {
  width: min(440px, 95%);
  gap: 12px;
}
.finish-title {
  font-size: 1.125rem;
  line-height: 24px;
  font-weight: 650;
  letter-spacing: -0.018em;
}
.finish-copy {
  margin-bottom: 8px;
  font-size: 0.875rem;
  line-height: 20px;
}
.finish-actions {
  display: flex;
  flex-wrap: wrap;
  justify-content: flex-end;
  gap: 8px 16px;
}
.finish-confirm {
  color: var(--negative);
}
@media (width < 680px) {
  .finish-title {
    font-size: 1rem;
    line-height: 22px;
  }
  .finish-actions button {
    min-height: 44px;
  }
}
@container (width <= 705px) {
  .transition-section {
    padding-block: 20px;
  }
  .transition-heading {
    margin-bottom: 12px;
  }
  h2 {
    font-size: 1rem;
    line-height: 22px;
  }
  .action,
  .transition-link,
  .review-check {
    min-height: 44px;
  }
  .opening-detail {
    padding-inline: 10px;
  }
  .comparison {
    font-size: 0.8125rem;
  }
  .comparison th:first-child {
    width: 34%;
  }
}
@container (width <= 370px) {
  .transition-section > .comparison th:first-child {
    width: 30%;
  }
}
</style>
