<script setup lang="ts">
import {
  computed,
  nextTick,
  onMounted,
  onScopeDispose,
  shallowRef,
  useId,
  useTemplateRef,
} from 'vue';
import ApiActionError from '@/components/ApiActionError.vue';
import TransitionBudgetTable from '@/components/TransitionBudgetTable.vue';
import { Alert, AlertDescription } from '@/components/ui/alert';
import {
  AlertDialog,
  AlertDialogCancel,
  AlertDialogContent,
  AlertDialogDescription,
  AlertDialogTitle,
  AlertDialogTrigger,
} from '@/components/ui/alert-dialog';
import { Button } from '@/components/ui/button';
import { useWorkspaceStore } from '@/stores/workspace-store';
import type {
  TransitionEstimatePreviewInput,
  TransitionEstimatePreviewResponse,
} from '@/types/api';
import { transitionUsd } from '@/utils/transition-display';
import PortfolioDataTimes from '@/components/PortfolioDataTimes.vue';
import { formatCalendarDate } from '@/utils/date-display';

const props = defineProps<{ identity: TransitionEstimatePreviewInput }>();
const store = useWorkspaceStore();
const transition = store.transition;
const state = transition.state;
const headingId = useId();
const heading = useTemplateRef<HTMLHeadingElement>('heading');
function sameIdentity(identity: TransitionEstimatePreviewInput) {
  return (
    identity.run_id === props.identity.run_id &&
    identity.basket_revision === props.identity.basket_revision &&
    identity.transition_id === props.identity.transition_id &&
    identity.expected_transition_revision === props.identity.expected_transition_revision
  );
}
const frozenRun = computed(() => {
  const run = store.currentRun;
  const context = run?.frozen_display_context;
  return run &&
    run.run_id === props.identity.run_id &&
    run.basket_revision === props.identity.basket_revision &&
    context?.provisional_transition?.budget.transition_id === props.identity.transition_id &&
    context.transition_revision === props.identity.expected_transition_revision
    ? run
    : null;
});
const syncPending = computed(() => store.actionState.syncPortfolio.pending);
const preview = computed(() => {
  const result = state.preview;
  return result?.run_id === props.identity.run_id &&
    result.basket_revision === props.identity.basket_revision &&
    result.transition_id === props.identity.transition_id &&
    result.transition_revision === props.identity.expected_transition_revision
    ? result
    : null;
});
const counted = computed(() => {
  const receipt = state.receipt;
  return receipt && sameIdentity(receipt.identity) ? receipt : null;
});
const evidenceBlock = computed(transition.evidenceBlockReason);
const transitionStatus = computed(() =>
  state.ready && !state.loading && !state.writing ? state.value : null,
);
const planningBlock = computed(() => {
  switch (transitionStatus.value?.planning_block_reason) {
    case 'paused':
      return 'The transition is paused. Resume it in Policy before counting.';
    case 'tax_year_changed':
      return 'The tax year changed. Finish the transition and review saved tax facts in Policy before starting another.';
    case 'tax_facts_changed':
      return 'Saved tax assumptions changed. Finish the transition and review saved tax facts in Policy before starting another.';
    default:
      return null;
  }
});
const liveBudget = computed(() => {
  const budget = transition.currentBudget();
  return state.value?.status !== 'finished' &&
    budget?.budget.transition_id === props.identity.transition_id
    ? budget
    : null;
});
const missingLiveBudget = computed(() => {
  const value = transitionStatus.value;
  if (value?.provisional && value.provisional.budget.transition_id !== props.identity.transition_id)
    return 'A different transition is now open. This acknowledgment does not describe its headroom.';
  if (value?.status === 'finished')
    return 'This transition has ended; the acknowledgment is not current headroom.';
  return 'Current headroom for this transition is unavailable.';
});
const canPlanAfterCount = computed(() => store.canStartOptimizer && transition.hasCurrentAdvance());
const countError = computed(() =>
  state.failedCount && sameIdentity(state.failedCount.identity) ? state.failedCount.error : null,
);
const portfolio = computed(() => (store.portfolio?.status === 'ready' ? store.portfolio : null));
const actualTax = computed(() =>
  store.resourceFreshness.policy.status === 'fresh' ? store.policy?.policy?.settings : null,
);
const reviewable = computed(() => transition.canReview(props.identity));
const confirmable = computed(
  () => frozenRun.value !== null && transition.canConfirm(props.identity),
);
const confirmation = shallowRef<TransitionEstimatePreviewResponse | null>(null);
const confirmationValid = computed(
  () => confirmation.value !== null && confirmation.value === preview.value && confirmable.value,
);
function setConfirmation(open: boolean) {
  confirmation.value = open && confirmable.value ? preview.value : null;
}
onMounted(() => void store.loadTransition());
onScopeDispose(transition.clearPreview);

async function count() {
  if (!confirmationValid.value) return;
  setConfirmation(false);
  await transition.count(props.identity);
  await nextTick();
  // The preview trigger can disappear after counting. Do not override a user's new focus.
  if (document.activeElement === document.body) heading.value?.focus();
}
</script>

<template>
  <section
    class="grid min-w-0 gap-4 border-y border-border py-4 wrap-anywhere"
    :aria-labelledby="headingId"
  >
    <h3 :id="headingId" ref="heading" tabindex="-1" class="m-0 text-base font-semibold">
      Advance with the frozen basket estimate
    </h3>
    <div class="grid gap-1 text-sm">
      <p class="m-0 font-medium tabular-nums">
        Frozen basket · Revision {{ identity.basket_revision }}
      </p>
      <p class="m-0 text-muted-foreground">
        You can count without syncing. Counting does not verify execution.
      </p>
      <PortfolioDataTimes
        v-if="frozenRun"
        source="frozen"
        :snapshot-at="frozenRun.as_of"
        :prices-updated-at="frozenRun.prices_updated_at"
      />
    </div>
    <Alert variant="warning">
      <AlertDescription>
        Counting uses the whole estimate, even for skipped trades, partial fills or unchecked
        reminders. Skipped losses, different fills or unrelated trades can leave less headroom than
        shown. These are provisional limits, not actual gains or tax.
      </AlertDescription>
    </Alert>
    <div v-if="portfolio" class="grid gap-1 border-t border-border pt-3 text-sm">
      <h4 class="m-0 text-sm font-semibold">Broker-synced holdings and cash</h4>
      <p class="m-0">
        {{ portfolio.position_count }} positions · Cash {{ transitionUsd(portfolio.cash_usd) }} ·
        Settled buying power {{ transitionUsd(portfolio.settled_buying_power_usd) }}.
        <span v-if="store.resourceFreshness.portfolio.status !== 'fresh'"
          >Last known data; current status is unverified.</span
        >
      </p>
      <PortfolioDataTimes
        source="local"
        :snapshot-at="portfolio.as_of"
        :prices-updated-at="portfolio.prices_updated_at"
      />
      <details v-if="portfolio.positions.length">
        <summary>Show synced holdings</summary>
        <ul class="m-0 list-disc pl-5">
          <li v-for="position in portfolio.positions" :key="position.ticker">
            {{ position.ticker }} · {{ position.shares }} shares
          </li>
        </ul>
      </details>
    </div>
    <p v-else class="m-0 text-sm">Synced holdings and cash are unavailable.</p>
    <dl class="m-0 flex flex-wrap gap-x-5 gap-y-1 text-sm tabular-nums">
      <div>
        <dt class="text-xs text-muted-foreground">Saved actual YTD short-term gain / loss</dt>
        <dd class="m-0">{{ transitionUsd(actualTax?.ytd_realized_st_usd ?? null) }}</dd>
      </div>
      <div>
        <dt class="text-xs text-muted-foreground">Saved actual YTD long-term gain / loss</dt>
        <dd class="m-0">{{ transitionUsd(actualTax?.ytd_realized_lt_usd ?? null) }}</dd>
      </div>
    </dl>
    <Alert v-if="portfolio?.sync.omitted_tickers?.length" variant="warning">
      <AlertDescription
        >Sync omitted holdings with missing lot detail:
        {{ portfolio.sync.omitted_tickers.join(', ') }}. This snapshot is not a complete account
        reconciliation.</AlertDescription
      >
    </Alert>
    <ApiActionError :error="state.readError" title="Transition status unavailable" />
    <ApiActionError :error="state.previewError" title="Frozen estimate could not be reviewed" />
    <ApiActionError :error="countError" title="Confirmation not established" />
    <p v-if="countError" role="status" class="m-0 text-sm">
      This response does not establish whether this basket was counted. Transition status is re-read
      locally, not the confirmation request. If this frozen revision is still eligible, review its
      evidence again before deciding whether to confirm.
    </p>
    <p v-if="evidenceBlock" role="status" class="m-0 text-sm">{{ evidenceBlock }}</p>
    <Alert v-if="planningBlock" variant="warning" role="status">
      <AlertDescription>
        {{ planningBlock }}
        <template v-if="transitionStatus?.provisional"
          >Transition tax year: {{ transitionStatus.provisional.budget.tax_year }}.</template
        >
      </AlertDescription>
    </Alert>
    <Button
      v-if="evidenceBlock || state.previewError"
      type="button"
      variant="outline"
      class="justify-self-start"
      name="refresh-transition-evidence"
      :disabled="
        state.loading ||
        state.writing ||
        syncPending ||
        store.actionState.loadPortfolio.pending ||
        store.actionState.savePolicy.pending
      "
      @click="store.refreshTransitionEvidence"
      >Refresh local evidence</Button
    >
    <template v-if="counted">
      <p role="status" class="m-0 text-sm">
        Whole estimate counted at transition revision {{ counted.revision }}. This acknowledgment is
        historical. No change to actual YTD or synced holdings; no new plan started.
        {{
          counted.fitAtConfirmation
            ? ''
            : 'The counted basket did not fit the limits in effect at confirmation.'
        }}
      </p>
      <template v-if="liveBudget">
        <h4 class="m-0 text-sm font-semibold">Current headroom for this transition</h4>
        <TransitionBudgetTable :budget="liveBudget" report />
      </template>
      <p v-else class="m-0 text-sm">{{ missingLiveBudget }}</p>
      <p class="m-0 text-sm">
        After external trades, we recommend Sync Portfolio in Overview before planning again. You
        can continue without it. Refresh Prices alone does not update holdings, lots, cash or wash
        history.
      </p>
      <p v-if="canPlanAfterCount" class="m-0 text-sm">
        When you’re ready, use Plan Next Batch under New plan.
      </p>
    </template>
    <template v-else>
      <Button
        type="button"
        variant="outline"
        class="justify-self-start"
        name="review-transition-estimate"
        :disabled="!reviewable || state.previewing"
        :aria-busy="state.previewing"
        @click="transition.preview(identity)"
        >Review frozen estimate</Button
      >
      <p
        v-if="!reviewable && !planningBlock && !syncPending && !state.loading && !state.writing"
        class="m-0 text-sm"
        role="status"
      >
        This frozen revision cannot currently advance. Check transition status and policy; the saved
        basket remains a review, not current execution evidence.
      </p>
      <template v-if="preview">
        <header class="grid gap-1 border-t border-border pt-3 text-sm">
          <h4 class="m-0 font-semibold">Provisional budget impact</h4>
          <p class="m-0 tabular-nums text-muted-foreground" role="status">
            Proposed trade date: {{ formatCalendarDate(preview.proposed_trade_date) }} ·
            {{ preview.order_count }} orders · {{ preview.sell_lots.length }} SELL lots
          </p>
          <p class="m-0 tabular-nums">
            Tax year {{ preview.before.budget.tax_year }} · Per-basket ceilings:
            {{ transitionUsd(preview.current_per_basket_gain_cap_usd, 'Uncapped') }} gross gains ·
            {{ transitionUsd(preview.current_per_basket_tax_cap_usd, 'Uncapped') }} incremental tax.
          </p>
        </header>
        <Alert v-if="!preview.fits_current_limits" variant="warning">
          <AlertDescription
            >This frozen estimate does not fit current limits. Counting it reflects the whole
            estimate and does not authorize a trade or relax any limit for the next
            plan.</AlertDescription
          >
        </Alert>
        <TransitionBudgetTable :budget="preview.before" :preview="preview" report />
      </template>
      <AlertDialog :open="confirmation !== null" @update:open="setConfirmation">
        <AlertDialogTrigger v-if="preview" as-child>
          <Button type="button" class="justify-self-start" :disabled="!confirmable">
            Continue to confirmation
          </Button>
        </AlertDialogTrigger>
        <AlertDialogContent>
          <AlertDialogTitle class="text-lg font-semibold"
            >Count the whole estimate?</AlertDialogTitle
          >
          <AlertDialogDescription class="grid gap-2 text-sm">
            <span v-if="confirmation" class="font-medium text-foreground tabular-nums">
              Basket revision {{ confirmation.basket_revision }} ·
              {{ confirmation.order_count }} orders · {{ confirmation.sell_lots.length }} SELL lots
            </span>
            <span>
              Count this frozen basket once against provisional limits, even if trades were skipped,
              partly filled or left unchecked. Actual YTD and synced holdings do not change.
            </span>
            <span>
              Skipped losses, different fills and unrelated trades can reduce actual headroom.
            </span>
          </AlertDialogDescription>
          <p v-if="!confirmationValid" role="status" class="m-0 text-sm text-warning">
            The reviewed evidence changed or is unavailable. Go back and review the estimate again.
          </p>
          <div class="flex flex-wrap justify-end gap-2">
            <AlertDialogCancel as-child>
              <Button type="button" variant="outline">Back without counting</Button>
            </AlertDialogCancel>
            <Button type="button" :disabled="!confirmationValid" @click="count">
              Count whole estimate
            </Button>
          </div>
        </AlertDialogContent>
      </AlertDialog>
    </template>
  </section>
</template>
