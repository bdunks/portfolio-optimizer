<script setup lang="ts">
import { computed } from 'vue';
import { RouterLink } from 'vue-router';
import { Alert, AlertDescription } from '@/components/ui/alert';
import { useWorkspaceStore } from '@/stores/workspace-store';
import {
  isPortfolioInputConflict,
  selectRequiredPortfolioCoverage,
} from '@/stores/workspace-selectors';
import type { holdingAssignmentIssues } from '@/components/overview-values';

const props = defineProps<{
  first: boolean;
  checkSyncStatus: boolean;
  assignment: ReturnType<typeof holdingAssignmentIssues> | null;
}>();
const emit = defineEmits<{ connection: [] }>();
const store = useWorkspaceStore();
const portfolio = computed(() => (store.portfolio?.status === 'ready' ? store.portfolio : null));
const pricesError = computed(() => store.actionState.refreshPrices?.error);
const unusableQuoteTickers = computed(() => {
  const error = pricesError.value;
  if (error?.code !== 'etrade_sync_quote_unavailable') return '';
  const details = error.details;
  if (!details || typeof details !== 'object' || !('tickers' in details)) return '';
  const { tickers } = details;
  return Array.isArray(tickers)
    ? tickers
        .filter((ticker): ticker is string => typeof ticker === 'string' && ticker.trim() !== '')
        .join(', ')
    : '';
});
const persistedSyncError = computed(
  () => store.portfolio?.sync.last_error_code || store.portfolio?.sync.last_error_summary,
);
const syncError = computed(
  () =>
    isPortfolioInputConflict(store.actionState.syncPortfolio.error?.code) ||
    (!store.actionState.syncPortfolio.pending &&
      (store.actionState.syncPortfolio.error || persistedSyncError.value)),
);
const syncConflictCode = computed(() => {
  const code = store.actionState.syncPortfolio.error?.code ?? store.portfolio?.sync.last_error_code;
  return isPortfolioInputConflict(code) ? code : null;
});
const historyError = computed(() => {
  const error = store.actionState.syncPortfolio.error;
  const sync = store.portfolio?.sync;
  if ((error?.code ?? sync?.last_error_code) !== 'incomplete_transaction_history') return null;
  return error?.message ?? sync?.last_error_summary;
});
const omissions = computed(() => portfolio.value?.sync.omitted_tickers ?? []);
const unpriced = computed(() => portfolio.value?.unpriced_tickers ?? []);
const unrefreshed = computed(() => portfolio.value?.unrefreshed_tickers ?? []);
const retained = computed(() =>
  unrefreshed.value.filter((ticker) => !unpriced.value.includes(ticker)),
);
const updatedCount = computed(
  () => (portfolio.value?.positions.length ?? 0) - retained.value.length - unpriced.value.length,
);
const portfolioUnverified = computed(() =>
  ['stale', 'error'].includes(store.resourceFreshness.portfolio?.status),
);
const loadProblem = computed(() => {
  if (store.workspaceResourceLoadPending) return null;
  if (portfolioUnverified.value) return 'The saved portfolio could not be loaded.';
  if (['stale', 'error'].includes(store.resourceFreshness.policy?.status))
    return 'The allocation policy could not be loaded.';
  if (
    store.actionState.loadHealth?.error ||
    (store.health && (store.health.status !== 'ok' || !store.health.schema_ready))
  )
    return 'The local API is not ready.';
  return null;
});
const incomplete = computed(
  () =>
    portfolio.value &&
    (!portfolio.value.sync.complete ||
      selectRequiredPortfolioCoverage(portfolio.value.source).some(
        (key) => portfolio.value!.coverage[key] !== true,
      )),
);
</script>

<template>
  <Alert
    v-if="syncError || (checkSyncStatus && !store.actionState.syncPortfolio.pending)"
    class="notice bad"
  >
    <AlertDescription>
      <template
        v-if="
          checkSyncStatus && !isPortfolioInputConflict(store.actionState.syncPortfolio.error?.code)
        "
      >
        <strong>Portfolio sync status is unconfirmed.</strong>
        Select Check sync status to look up the previous request or see if one is running. This does
        not start another sync.
      </template>
      <template
        v-else-if="store.actionState.syncPortfolio.error?.code === 'sync_operation_not_found'"
      >
        <strong>The previous sync request could not be found.</strong>
        Check <RouterLink to="/activity" class="inline-action">Activity</RouterLink> before starting
        another sync.
      </template>
      <template v-else-if="store.actionState.syncPortfolio.error?.code === 'sync_interrupted'">
        <strong>Portfolio sync was interrupted.</strong> It was not restarted. Check the E*TRADE
        connection before retrying the sync.
      </template>
      <template v-else-if="historyError">
        <strong>Transaction sync failed.</strong> {{ historyError }} Check the transaction in
        E*TRADE. See <RouterLink to="/activity" class="inline-action">Activity</RouterLink> for
        details.
      </template>
      <template v-else-if="syncConflictCode">
        <strong>{{
          store.actionState.syncPortfolio.error
            ? 'Portfolio sync failed.'
            : 'The last portfolio sync failed.'
        }}</strong>
        {{
          syncConflictCode === 'etrade_sync_policy_changed'
            ? 'The saved allocation policy changed'
            : 'The saved portfolio or prices changed'
        }}
        during the request. This sync did not replace the changed data.
      </template>
      <template v-else>
        <strong>Portfolio sync failed.</strong>
        <template v-if="portfolio && !portfolioUnverified">
          The previous holdings and prices are still in use.</template
        >
        <template v-else-if="portfolio"> Showing the last portfolio this page could read.</template>
        <template v-if="!props.first">
          Check
          <button type="button" class="inline-action" @click="emit('connection')">
            Data &amp; connection
          </button>
          and retry the sync.</template
        >
        <template v-else> Check the E*TRADE connection and retry the sync.</template>
      </template>
    </AlertDescription>
  </Alert>
  <Alert v-if="store.priceRefreshOutcome === 'conflict'" class="notice bad">
    <AlertDescription>
      <strong>Prices could not be refreshed.</strong>
      The saved portfolio or prices changed during the request. This refresh did not replace the
      changed data.
    </AlertDescription>
  </Alert>
  <Alert
    v-if="store.priceRefreshOutcome === 'rejected' && !store.actionState.refreshPrices.pending"
    class="notice bad"
  >
    <AlertDescription>
      <strong>Prices could not be refreshed.</strong>
      <template v-if="portfolio?.positions.some((position) => position.last_price_usd != null)">
        {{
          portfolioUnverified
            ? ' Showing the last prices this page could read.'
            : ' Previous prices are still in use.'
        }}
      </template>
      <template v-if="pricesError?.code.startsWith('etrade_auth_')">
        Reconnect in
        <button type="button" class="inline-action" @click="emit('connection')">
          Data &amp; connection</button
        >, then choose Prices from the sync menu again.
      </template>
      <template v-else-if="unusableQuoteTickers">
        E*TRADE did not return usable prices for {{ unusableQuoteTickers }}.
      </template>
      <template v-else> Choose Prices from the sync menu to retry.</template>
    </AlertDescription>
  </Alert>
  <Alert
    v-if="store.priceRefreshOutcome === 'unconfirmed' && !store.actionState.refreshPrices.pending"
    class="notice bad"
  >
    <AlertDescription>
      <strong>Price refresh status is unconfirmed.</strong>
      <template v-if="portfolio?.positions.some((position) => position.last_price_usd != null)">
        Showing the last prices this page could read.
      </template>
      Reload the page to check saved prices without refreshing again.
    </AlertDescription>
  </Alert>
  <Alert v-if="loadProblem" class="notice bad">
    <AlertDescription>
      <strong>{{ loadProblem }}</strong>
      <template v-if="store.priceRefreshOutcome === 'published'">
        The broker price refresh completed.</template
      >
      <template v-if="portfolio && portfolioUnverified">
        Showing the last portfolio this page could read.</template
      >
      Reload the page to check the saved data. Reloading does not start a sync.
    </AlertDescription>
  </Alert>
  <Alert v-if="unrefreshed.length" class="notice caution" role="status">
    <AlertDescription>
      <strong v-if="updatedCount > 0"
        >{{ updatedCount }} of {{ portfolio?.positions.length }} held prices updated.</strong
      >
      <strong v-else>No held prices updated.</strong>
      E*TRADE did not return usable prices for {{ unrefreshed.join(', ') }}.
      <template v-if="retained.length"
        >Previous quotes are still in use for {{ retained.join(', ') }}.</template
      >
      <template v-if="retained.length && !unpriced.length">
        Portfolio totals and weights include carried-forward prices.
      </template>
    </AlertDescription>
  </Alert>
  <Alert v-if="unpriced.length" class="notice bad">
    <AlertDescription>
      <strong
        >{{ unpriced.join(', ') }} {{ unpriced.length === 1 ? 'has' : 'have' }} no usable
        price.</strong
      >
      Choose Prices from the sync menu to value
      {{ unpriced.length === 1 ? 'this holding' : 'these holdings' }}. New plans need usable prices.
    </AlertDescription>
  </Alert>
  <Alert v-if="portfolio?.unpriced_candidates?.length" class="notice caution" role="status">
    <AlertDescription>
      <strong>Missing BUY prices: {{ portfolio.unpriced_candidates.join(', ') }}.</strong>
      New plans can run but cannot buy these funds. Choose Sync All to retry.
    </AlertDescription>
  </Alert>
  <Alert v-if="assignment?.unsupported.length || assignment?.unassigned.length" class="notice bad">
    <AlertDescription>
      <strong>Planning is blocked.</strong>
      <template v-if="assignment.unsupported.length">
        Check the broker security classification for {{ assignment.unsupported.join(', ') }}, then
        choose Holdings or Sync All. A policy assignment cannot resolve an unsupported security
        type.
      </template>
      <template v-if="assignment.unassigned.length">
        Check the ETF lists in
        <RouterLink to="/policy" class="inline-action">Allocation Policy</RouterLink> for
        {{ assignment.unassigned.join(', ') }}
        before creating or adjusting a plan.
      </template>
    </AlertDescription>
  </Alert>
  <Alert v-if="omissions.length || (incomplete && !syncError)" class="notice caution" role="status">
    <AlertDescription>
      <p v-if="omissions.length">
        <strong>{{ omissions.join(', ') }} excluded.</strong>
        E*TRADE did not return {{ omissions.length === 1 ? 'its' : 'their' }} tax lots. Totals and
        analysis exclude {{ omissions.join(', ') }} until Holdings or Sync All retrieves them.
      </p>
      <p v-if="incomplete && !syncError">
        Required data is missing from the saved portfolio. Check
        <button type="button" class="inline-action" @click="emit('connection')">
          Data &amp; connection
        </button>
        and choose Sync All.
      </p>
    </AlertDescription>
  </Alert>
</template>

<style scoped>
.notice {
  display: block;
  width: auto;
  border: 0;
  border-inline-start: 3px solid currentColor;
  border-radius: 0;
  max-width: 86ch;
  padding: 2px 0 2px 12px;
  background: transparent;
}
.notice :deep([data-slot='alert-description']) {
  color: inherit;
}
.bad {
  color: var(--negative);
}
.caution {
  color: var(--warning);
}
.inline-action {
  text-decoration: underline;
  text-underline-offset: 3px;
  font-weight: 600;
}
</style>
