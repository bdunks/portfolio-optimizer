import { nextTick, onScopeDispose, reactive, shallowRef, watch, type Ref } from 'vue';
import { compareReportedUsd } from '@/pages/recommendations-state';
import { api, ApiError } from '@/services/api';
import { useWorkspaceStore } from '@/stores/workspace-store';
import { transitionUsd } from '@/utils/transition-display';
import type {
  OptimizerRecommendationsResponse,
  OrderLot,
  OrderPreviewResponse,
  RecommendationLegResponse,
} from '@/types/api';
import { formatEasternInstant } from '@/utils/date-display';
import { sumExactUsd } from '@/utils/exact-usd';

function selectedLots(leg: RecommendationLegResponse): OrderLot[] {
  return leg.selected_lots
    .filter((lot) => lot.selected)
    .map((lot) => ({ lot_id: lot.broker_lot_id, shares: lot.shares }));
}

function sameOrderLots(expected: OrderLot[], observed: OrderLot[] | null): boolean {
  if (!Array.isArray(observed) || observed.length !== expected.length) return false;
  const shares = new Map(observed.map((lot) => [lot?.lot_id, lot?.shares]));
  return (
    shares.size === expected.length &&
    expected.every((lot) => compareReportedUsd(lot.shares, shares.get(lot.lot_id)) === 0)
  );
}

function ticketTerms(leg: RecommendationLegResponse): string {
  return JSON.stringify([
    leg.leg_id,
    leg.ticker,
    leg.side,
    leg.shares,
    leg.estimated_unit_price_usd,
    leg.estimated_notional_usd,
    leg.net_st_realized_usd,
    leg.net_lt_realized_usd,
    selectedLots(leg),
  ]);
}

function matchesOrder(
  leg: RecommendationLegResponse,
  run: OptimizerRecommendationsResponse,
  preview: OrderPreviewResponse,
) {
  const { run_id, basket_revision, proposed_trade_date } = run;
  const result = preview?.review;
  const broker = preview?.broker;
  if (
    result?.run_id !== run_id ||
    result.basket_revision !== basket_revision ||
    result.leg_id !== leg.leg_id ||
    result.ticker !== leg.ticker ||
    result.side !== leg.side ||
    result.proposed_trade_date !== proposed_trade_date ||
    (result.quote_as_of !== null && formatEasternInstant(result.quote_as_of) === 'Unavailable') ||
    (result.quote_status !== null && typeof result.quote_status !== 'string') ||
    compareReportedUsd(result.shares, leg.shares) !== 0 ||
    compareReportedUsd(result.estimated_unit_price_usd, leg.estimated_unit_price_usd) !== 0 ||
    compareReportedUsd(result.estimated_notional_usd, leg.estimated_notional_usd) !== 0 ||
    !sameOrderLots(selectedLots(leg), result.lots) ||
    (result.side === 'BUY'
      ? result.estimated_gain_usd !== null
      : compareReportedUsd(
          result.estimated_gain_usd,
          sumExactUsd([leg.net_st_realized_usd, leg.net_lt_realized_usd]) ?? undefined,
        ) !== 0)
  )
    return false;
  return (
    broker?.market_session === 'REGULAR' &&
    [broker.messages, broker.disclosures, broker.blockers, preview.blockers].every(
      (items) => Array.isArray(items) && items.every((item) => typeof item === 'string'),
    ) &&
    formatEasternInstant(preview.observed_at) !== 'Unavailable'
  );
}

export function useOrderReview(
  run: Ref<OptimizerRecommendationsResponse>,
  eligible: Ref<RecommendationLegResponse[]>,
  reviewId: string,
) {
  const preview = shallowRef<{
    legId: string;
    terms: string;
    trigger: HTMLElement;
    controller: AbortController;
    result: OrderPreviewResponse | null;
    pending: boolean;
    error: ApiError | null;
  } | null>(null);

  function closePreview(restoreFocus = false) {
    const active = preview.value;
    if (!active) return;
    preview.value = null;
    active.controller.abort();
    if (restoreFocus) {
      void nextTick(() => {
        if (preview.value) return;
        if (active.trigger.isConnected && eligible.value.some((leg) => leg.leg_id === active.legId))
          active.trigger.focus();
        else
          (
            document.getElementById('order-ticker-search') ??
            document.getElementById('orders-title')
          )?.focus();
      });
    }
  }

  function invalidatePreview() {
    const active = preview.value;
    if (active) closePreview(Boolean(active.result) || document.activeElement === active.trigger);
  }

  watch(
    [() => run.value.run_id, () => run.value.basket_revision, () => run.value.proposed_trade_date],
    invalidatePreview,
    { flush: 'sync' },
  );
  watch(
    () =>
      eligible.value.some(
        (leg) => leg.leg_id === preview.value?.legId && ticketTerms(leg) === preview.value.terms,
      ),
    (stillEligible) => {
      if (!stillEligible) invalidatePreview();
    },
    { flush: 'sync' },
  );
  onScopeDispose(() => closePreview());

  const submissions = reactive(
    new Map<
      string,
      {
        state: 'sending' | 'unknown' | 'received';
        text: string;
        notices: string[];
        notice?: string | undefined;
      }
    >(),
  );
  function joinNotices(notices: readonly string[], checkNotice?: string): string | undefined {
    const parts = [...(checkNotice ? [checkNotice] : []), ...notices].filter(Boolean);
    return parts.length ? parts.join(' ') : undefined;
  }
  const placementErrors = reactive(new Map<string, ApiError>());
  const checking = shallowRef<string | null>(null);
  const statusError = shallowRef(false);
  async function restoreSubmissions(checkedIds?: Set<string>) {
    try {
      const rows = await api.getOrderSubmissions();
      const seen = new Set<string>();
      for (const row of rows) {
        const key = JSON.stringify([row.run_id, row.basket_revision, row.leg_id]);
        if (seen.has(key)) continue;
        seen.add(key);
        const previous = submissions.get(key);
        if (previous && (!checkedIds || previous.state === 'sending')) continue;
        if (row.rejection_code != null || row.rejection_message != null) {
          submissions.delete(key);
          placementErrors.set(
            key,
            new ApiError('order_placement_rejected', [row.status, ...row.notices].join('. ')),
          );
          continue;
        }
        placementErrors.delete(key);
        const receipt = row.broker_order_id ? ` · Order ${row.broker_order_id}` : '';
        const filled = row.filled != null ? ` · ${row.filled} of ${row.shares} filled` : '';
        const asOf = row.observed_at
          ? ` · As of ${formatEasternInstant(row.observed_at, 'second')}`
          : '';
        const missing = checkedIds && row.broker_order_id && !checkedIds.has(row.broker_order_id);
        const notices = row.notices ?? [];
        const checkNotice = missing
          ? 'Not in the latest check. Last known status shown; verify at E*TRADE.'
          : undefined;
        const sale = row.sale_accounting;
        const counted =
          sale && sale.accounted_shares !== '0'
            ? ` · Net gain/loss ${transitionUsd(sale.verified_net_gain_usd)} · Gross gain ${transitionUsd(sale.verified_gross_gain_usd)}`
            : '';
        submissions.set(key, {
          state: row.broker_order_id ? 'received' : 'unknown',
          text: row.status + receipt + filled + counted + asOf,
          notices,
          notice: joinNotices(notices, checkNotice),
        });
      }
      statusError.value = false;
    } catch (error) {
      statusError.value = true;
      if (checkedIds) throw error;
    }
  }
  async function checkStatus(legId: string) {
    const current = submission(legId);
    if (checking.value || !current || current.state === 'sending') return;
    const key = ticketKey(legId);
    checking.value = key;
    try {
      const listing = await api.checkOrders();
      if (listing.budget_changed) await useWorkspaceStore().loadTransition();
      await restoreSubmissions(new Set(listing.orders.map((order) => order.order_id)));
    } catch {
      current.notice = joinNotices(
        current.notices,
        'Status check failed. Last known status shown; check E*TRADE.',
      );
    } finally {
      checking.value = null;
    }
  }
  function isUnresolved(legId: string) {
    return submission(legId)?.state === 'unknown';
  }
  function ticketKey(legId: string) {
    return JSON.stringify([run.value.run_id, run.value.basket_revision, legId]);
  }
  function submission(legId: string) {
    return submissions.get(ticketKey(legId));
  }

  async function placeOrder() {
    const ticket = preview.value;
    const result = ticket?.result;
    if (
      !result?.approval_token ||
      !ticket ||
      ticket.pending ||
      ticket.error ||
      !result.expires_at ||
      !(Date.parse(result.expires_at) > Date.now()) ||
      result.blockers.length ||
      result.broker.blockers.length ||
      submission(result.review.leg_id)
    )
      return;
    const legId = result.review.leg_id;
    const key = ticketKey(legId);
    const requestId = crypto.randomUUID();
    submissions.set(key, { state: 'sending', text: 'Submitting…', notices: [] });
    closePreview();
    void nextTick(() => document.getElementById(`${reviewId}-status-${legId}`)?.focus());
    // Leaving the row must never abort or repeat a submission.
    const unknown = 'May have been placed. Do not resubmit. Check status here and at E*TRADE.';
    try {
      const receipt = await api.submitOrder(legId, {
        approval_token: result.approval_token,
        request_id: requestId,
        confirm: true,
      });
      const id = receipt?.broker_order_id;
      if (typeof id === 'string' && /^[1-9][0-9]*$/.test(id)) {
        submissions.set(key, {
          state: 'received',
          text: `Submitted · pending · Order ${id}. Fill not confirmed.`,
          notices: [],
        });
      } else {
        submissions.set(key, { state: 'unknown', text: unknown, notices: [] });
      }
    } catch (error) {
      if (
        error instanceof ApiError &&
        [401, 403, 404, 409, 422].includes(error.status ?? 0) &&
        [
          'order_recheck_failed',
          'order_placement_rejected',
          'order_preview_expired',
          'run_not_found',
          'stale_optimizer_basket',
          'stale_optimizer_input',
          'stale_run_source',
          'etrade_preview_session',
          'etrade_auth_expired',
          'etrade_auth_required',
          'origin_not_allowed',
          'order_not_authorized',
          'order_not_found',
        ].includes(error.code)
      ) {
        submissions.delete(key);
        placementErrors.set(key, error);
        void nextTick(() => {
          if (preview.value) return;
          const button = document.getElementById(`${reviewId}-preview-${legId}`);
          if (eligible.value.some((leg) => leg.leg_id === legId)) {
            if (typeof button?.focus === 'function') button.focus();
            else if (ticket.trigger.isConnected) ticket.trigger.focus();
          } else {
            (
              document.getElementById('order-ticker-search') ??
              document.getElementById('orders-title')
            )?.focus();
          }
        });
      } else {
        submissions.set(key, { state: 'unknown', text: unknown, notices: [] });
      }
    }
  }
  async function requestPreview(leg: RecommendationLegResponse, trigger?: HTMLElement) {
    if (!eligible.value.includes(leg) || submission(leg.leg_id)) return;
    const active = preview.value;
    if (trigger) {
      if (active?.legId === leg.leg_id && !active.error) return;
      closePreview();
    } else if (!active?.result || active.pending || active.legId !== leg.leg_id) return;
    placementErrors.delete(ticketKey(leg.leg_id));
    const request = {
      legId: leg.leg_id,
      terms: ticketTerms(leg),
      trigger: trigger ?? active!.trigger,
      controller: new AbortController(),
      pending: true,
      result: trigger ? null : active!.result,
      error: null,
    };
    preview.value = request;
    const { signal } = request.controller;
    const { run_id, basket_revision } = run.value;
    try {
      const result = await api.previewOrder(leg.leg_id, { run_id, basket_revision }, signal);
      if (signal.aborted) return;
      if (!matchesOrder(leg, run.value, result)) {
        throw new ApiError(
          'order_preview_mismatch',
          'The preview could not be matched to this saved order. No order was sent.',
        );
      }
      preview.value = { ...request, pending: false, result };
    } catch (error) {
      if (!signal.aborted) {
        preview.value = {
          ...request,
          pending: false,
          error:
            error instanceof ApiError
              ? error
              : new ApiError('order_preview_failed', 'Could not preview this order with E*TRADE.'),
        };
      }
    }
  }

  return {
    preview,
    closePreview,
    requestPreview,
    placeOrder,
    submission,
    restoreSubmissions,
    statusError,
    isUnresolved,
    checkStatus,
    checking,
    ticketKey,
    placementErrors,
  };
}
