<script setup lang="ts">
import { computed, onMounted, onScopeDispose, useId } from 'vue';
import ApiActionError from '@/components/ApiActionError.vue';
import TransitionBudgetTable from '@/components/TransitionBudgetTable.vue';
import { Alert, AlertDescription } from '@/components/ui/alert';
import { Button } from '@/components/ui/button';
import { useWorkspaceStore } from '@/stores/workspace-store';
import type { TransitionEstimatePreviewInput } from '@/types/api';
import { transitionUsd } from '@/utils/transition-display';

const props = defineProps<{ identity: TransitionEstimatePreviewInput }>();
const store = useWorkspaceStore();
const transition = store.transition;
const state = transition.state;
const headingId = useId();
function sameIdentity(identity: TransitionEstimatePreviewInput) {
  return (
    identity.run_id === props.identity.run_id &&
    identity.basket_revision === props.identity.basket_revision &&
    identity.transition_id === props.identity.transition_id &&
    identity.expected_transition_revision === props.identity.expected_transition_revision
  );
}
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
const liveBudget = computed(() => {
  const budget = transition.currentBudget();
  return state.value?.status !== 'finished' &&
    budget?.budget.transition_id === props.identity.transition_id
    ? budget
    : null;
});
const missingLiveBudget = computed(() => {
  const value = state.ready && !state.loading && !state.writing ? state.value : null;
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
const confirmable = computed(() => transition.canConfirm(props.identity));
onMounted(() => void store.loadTransition());
onScopeDispose(transition.clearPreview);

function count() {
  if (!confirmable.value) return;
  void transition.count(props.identity);
}
</script>

<template>
  <section class="grid gap-3" :aria-labelledby="headingId">
    <h3 :id="headingId" class="m-0 text-base font-semibold">
      Advance with the frozen basket estimate
    </h3>
    <p class="m-0 text-sm">
      Run {{ identity.run_id }} · basket revision {{ identity.basket_revision }}. Review and count
      the frozen estimate without syncing. Counting does not verify execution.
    </p>
    <Alert variant="warning">
      <AlertDescription>
        The whole estimate is counted, even if you skipped trades, filled only part of the basket,
        or left reminders unchecked. Skipped losses, different execution and unrelated trades can
        overstate remaining headroom. These are provisional limits, not actual gains or tax.
      </AlertDescription>
    </Alert>
    <div v-if="portfolio" class="grid gap-1 text-sm">
      <h4 class="m-0 text-sm font-semibold">Broker-synced holdings and cash</h4>
      <p class="m-0">
        {{ portfolio.position_count }} positions · Cash {{ transitionUsd(portfolio.cash_usd) }} ·
        Settled buying power {{ transitionUsd(portfolio.settled_buying_power_usd) }}. Full-sync as
        of {{ portfolio.as_of }} · Prices updated
        {{ portfolio.prices_updated_at ?? 'Unavailable' }}.
        <span v-if="store.resourceFreshness.portfolio.status !== 'fresh'"
          >Last known data; current status is unverified.</span
        >
      </p>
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
    <p class="m-0 text-sm">
      Saved actual YTD ST / LT (separate from provisional estimates):
      {{ transitionUsd(actualTax?.ytd_realized_st_usd ?? null) }} /
      {{ transitionUsd(actualTax?.ytd_realized_lt_usd ?? null) }}.
    </p>
    <Alert
      v-if="
        portfolio &&
        store.lastSync?.generation === portfolio.sync.generation &&
        store.lastSync.omitted_tickers?.length
      "
      variant="warning"
    >
      <AlertDescription
        >Sync omitted holdings with missing lot detail:
        {{ store.lastSync.omitted_tickers.join(', ') }}. This snapshot is not a complete account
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
        <TransitionBudgetTable :budget="liveBudget" />
      </template>
      <p v-else class="m-0 text-sm">{{ missingLiveBudget }}</p>
      <p v-if="canPlanAfterCount" class="m-0 text-sm">
        Close this review to use Plan Next Batch. After external trades, we recommend Sync Portfolio
        in Overview first. You can continue without syncing, but holdings, lots, and cash may be out
        of date.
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
        v-if="!reviewable && !syncPending && !state.loading && !state.writing"
        class="m-0 text-sm"
        role="status"
      >
        This frozen revision cannot currently advance. Check transition status and policy; the saved
        basket remains a review, not current execution evidence.
      </p>
      <template v-if="preview">
        <p class="m-0 text-sm" role="status">
          {{ preview.proposed_trade_date }} · {{ preview.order_count }} consolidated orders ·
          {{ preview.sell_lots.length }} SELL lots.
        </p>
        <p class="m-0 text-sm">
          Current per-basket ceilings:
          {{ transitionUsd(preview.current_per_basket_gain_cap_usd, 'Uncapped') }} gross gains ·
          {{ transitionUsd(preview.current_per_basket_tax_cap_usd, 'Uncapped') }} incremental tax.
        </p>
        <Alert v-if="!preview.fits_current_limits" variant="warning">
          <AlertDescription
            >This frozen estimate does not fit current limits. Counting it reflects the whole
            estimate and does not authorize a trade or relax any limit for the next
            plan.</AlertDescription
          >
        </Alert>
        <TransitionBudgetTable :budget="preview.before" :preview="preview" />
      </template>
      <Button
        type="button"
        class="justify-self-start"
        v-if="preview"
        :disabled="!confirmable"
        :aria-busy="state.writing"
        @click="count"
        >Confirm counting the whole estimate</Button
      >
    </template>
  </section>
</template>
