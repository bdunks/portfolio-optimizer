import { nextTick, onScopeDispose, reactive, shallowRef, watch, type Ref } from 'vue';
import { compareReportedUsd } from '@/pages/recommendations-state';
import { api, ApiError } from '@/services/api';
import type {
  OptimizerRecommendationsResponse,
  OrderLot,
  OrderPreviewResponse,
  OrderReviewResponse,
  RecommendationLegResponse,
} from '@/types/api';
import { formatEasternInstant } from '@/utils/date-display';
import { sumExactUsd } from '@/utils/exact-usd';

function selectedLots(leg: RecommendationLegResponse): OrderLot[] {
  return leg.selected_lots
    .filter((lot) => lot.selected)
    .map((lot) => ({ lot_id: lot.broker_lot_id, shares: lot.shares }));
}

export function sameOrderLots(expected: OrderLot[], observed: OrderLot[] | null): boolean {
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

function matchesReview(requested: OrderReviewResponse, result: OrderReviewResponse): boolean {
  return Boolean(
    result &&
    result.run_id === requested.run_id &&
    result.basket_revision === requested.basket_revision &&
    result.leg_id === requested.leg_id &&
    result.side === requested.side &&
    result.ticker === requested.ticker &&
    result.proposed_trade_date === requested.proposed_trade_date &&
    compareReportedUsd(result.shares, requested.shares) === 0 &&
    compareReportedUsd(result.estimated_unit_price_usd, requested.estimated_unit_price_usd) === 0 &&
    compareReportedUsd(result.estimated_notional_usd, requested.estimated_notional_usd) === 0 &&
    sameOrderLots(requested.lots, result.lots) &&
    (requested.side === 'BUY'
      ? result.estimated_gain_usd === null
      : compareReportedUsd(result.estimated_gain_usd, requested.estimated_gain_usd) === 0) &&
    result.quote_as_of === requested.quote_as_of &&
    result.quote_status === requested.quote_status &&
    compareReportedUsd(result.cash_usd, requested.cash_usd) === 0 &&
    compareReportedUsd(result.settled_buying_power_usd, requested.settled_buying_power_usd) === 0,
  );
}

export function useOrderReview(
  run: Ref<OptimizerRecommendationsResponse>,
  eligible: Ref<RecommendationLegResponse[]>,
  reviewId: string,
) {
  const review = shallowRef<{
    legId: string;
    terms: string;
    trigger: HTMLElement;
    controller: AbortController;
    result: OrderReviewResponse | null;
    error: ApiError | null;
  } | null>(null);
  const preview = shallowRef<{
    trigger: HTMLElement;
    controller: AbortController;
    result: OrderPreviewResponse | null;
    error: ApiError | null;
  } | null>(null);

  function closePreview(restoreFocus = false) {
    const active = preview.value;
    if (!active) return;
    preview.value = null;
    active.controller.abort();
    if (restoreFocus) {
      void nextTick(() => {
        if (!preview.value && review.value && active.trigger.isConnected) active.trigger.focus();
      });
    }
  }

  function closeReview(restoreFocus = false) {
    const active = review.value;
    if (!active) return;
    closePreview();
    review.value = null;
    active.controller.abort();
    if (restoreFocus) {
      void nextTick(() => {
        if (review.value) return;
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

  function invalidateReview() {
    if (!review.value) return;
    const focus = document.activeElement;
    closeReview(
      Boolean(preview.value?.result) ||
        focus === review.value.trigger ||
        Boolean(document.getElementById(reviewId)?.contains(focus)),
    );
  }

  watch(
    [() => run.value.run_id, () => run.value.basket_revision, () => run.value.proposed_trade_date],
    invalidateReview,
    { flush: 'sync' },
  );
  watch(
    () =>
      eligible.value.some(
        (leg) => leg.leg_id === review.value?.legId && ticketTerms(leg) === review.value.terms,
      ),
    (stillEligible) => {
      if (!stillEligible) invalidateReview();
    },
    { flush: 'sync' },
  );
  onScopeDispose(() => closeReview());

  async function toggleReview(leg: RecommendationLegResponse, trigger: HTMLElement) {
    if (review.value?.legId === leg.leg_id) {
      closeReview(true);
      return;
    }
    if (!eligible.value.includes(leg)) return;
    closeReview();
    const controller = new AbortController();
    const { run_id, basket_revision, proposed_trade_date } = run.value;
    const request = {
      legId: leg.leg_id,
      terms: ticketTerms(leg),
      trigger,
      controller,
      result: null,
      error: null,
    };
    review.value = request;
    void nextTick(() => {
      if (!controller.signal.aborted) document.getElementById(`${reviewId}-title`)?.focus();
    });
    try {
      const result = await api.reviewOrder(
        leg.leg_id,
        { run_id, basket_revision },
        controller.signal,
      );
      if (controller.signal.aborted) return;
      if (
        result?.run_id !== run_id ||
        result.basket_revision !== basket_revision ||
        result.leg_id !== leg.leg_id ||
        result.ticker !== leg.ticker ||
        result.side !== leg.side ||
        result.proposed_trade_date !== proposed_trade_date ||
        (result.quote_as_of !== null &&
          formatEasternInstant(result.quote_as_of) === 'Unavailable') ||
        (result.quote_status !== null && typeof result.quote_status !== 'string') ||
        compareReportedUsd(result.shares, leg.shares) !== 0 ||
        compareReportedUsd(result.estimated_unit_price_usd, leg.estimated_unit_price_usd) !== 0 ||
        compareReportedUsd(result.estimated_notional_usd, leg.estimated_notional_usd) !== 0 ||
        !sameOrderLots(selectedLots(leg), result.lots) ||
        (result.side === 'BUY'
          ? result.estimated_gain_usd !== null ||
            (compareReportedUsd(result.cash_usd, result.estimated_notional_usd) ?? -1) < 0 ||
            (compareReportedUsd(result.settled_buying_power_usd, result.estimated_notional_usd) ??
              -1) < 0
          : compareReportedUsd(
              result.estimated_gain_usd,
              sumExactUsd([leg.net_st_realized_usd, leg.net_lt_realized_usd]) ?? undefined,
            ) !== 0)
      ) {
        throw new ApiError(
          'order_review_mismatch',
          'The review did not match the frozen order. No order was sent.',
        );
      }
      review.value = { ...request, result };
    } catch (error) {
      if (!controller.signal.aborted) {
        review.value = {
          ...request,
          error:
            error instanceof ApiError
              ? error
              : new ApiError('order_review_failed', 'Could not read the local order review.'),
        };
      }
    }
  }

  const submissions = reactive(new Map<string, string>());
  const unresolved = reactive(new Set<string>());
  const statusError = shallowRef(false);
  async function restoreSubmissions() {
    try {
      const rows = await api.getOrderSubmissions();
      for (const row of rows) {
        const key = JSON.stringify([row.run_id, row.basket_revision, row.leg_id]);
        if (submissions.has(key)) continue;
        if (!row.broker_order_id) unresolved.add(key);
        const receipt = row.broker_order_id ? ` · Order ${row.broker_order_id}` : '';
        submissions.set(key, `${row.status}${receipt}. Check status in Debug Tools.`);
      }
      statusError.value = false;
    } catch {
      statusError.value = true;
    }
  }
  function isUnresolved(legId: string) {
    return unresolved.has(ticketKey(legId));
  }
  function ticketKey(legId: string) {
    return JSON.stringify([run.value.run_id, run.value.basket_revision, legId]);
  }
  function submission(legId: string) {
    return submissions.get(ticketKey(legId));
  }

  async function placeOrder() {
    const result = preview.value?.result;
    if (
      !result?.approval_token ||
      !result.expires_at ||
      !(Date.parse(result.expires_at) > Date.now()) ||
      result.blockers.length ||
      result.broker.blockers.length ||
      submission(result.review.leg_id)
    )
      return;
    const legId = result.review.leg_id;
    const ticket = review.value;
    const key = ticketKey(legId);
    const requestId = crypto.randomUUID();
    submissions.set(key, 'Submitting…');
    closePreview();
    void nextTick(() => document.getElementById(`${reviewId}-status-${legId}`)?.focus());
    // Closing the review must never abort or repeat a submission.
    const unknown =
      'May have been placed. Do not resubmit. Check status in Debug Tools and at E*TRADE.';
    try {
      const receipt = await api.submitOrder(legId, {
        approval_token: result.approval_token,
        request_id: requestId,
        confirm: true,
      });
      const id = receipt?.broker_order_id;
      if (typeof id === 'string' && /^[1-9][0-9]*$/.test(id)) {
        submissions.set(key, `Submitted · pending · Order ${id}. Check status in Debug Tools.`);
      } else {
        unresolved.add(key);
        submissions.set(key, unknown);
      }
    } catch (error) {
      if (
        error instanceof ApiError &&
        ((error.code === 'order_workflow_unavailable' && error.status === 503) ||
          ([401, 403, 404, 409, 422].includes(error.status ?? 0) &&
            [
              'order_recheck_failed',
              'order_preview_expired',
              'order_lots_changed',
              'insufficient_order_funding',
              'order_conflict',
              'order_quote_mismatch',
              'order_ineligible',
              'stale_optimizer_input',
              'stale_run_source',
              'etrade_preview_session',
              'etrade_auth_expired',
              'etrade_auth_required',
              'origin_not_allowed',
              'order_not_authorized',
              'order_not_found',
              'unsupported_order',
            ].includes(error.code)))
      ) {
        submissions.delete(key);
        if (ticket && review.value === ticket) {
          review.value = { ...ticket, result: null, error };
          void nextTick(() => document.getElementById(`${reviewId}-title`)?.focus());
        }
      } else {
        unresolved.add(key);
        submissions.set(key, unknown);
      }
    }
  }
  async function requestPreview(trigger: HTMLElement) {
    const ticket = review.value;
    if (!ticket?.result || submission(ticket.legId) || (preview.value && !preview.value.error))
      return;
    closePreview();
    const controller = new AbortController();
    const request = { trigger, controller, result: null, error: null };
    preview.value = request;
    const { run_id, basket_revision } = ticket.result;
    try {
      const result = await api.previewOrder(
        ticket.legId,
        { run_id, basket_revision },
        controller.signal,
      );
      if (controller.signal.aborted) return;
      const lots = result?.broker?.echoed_lots;
      if (
        !result ||
        !matchesReview(ticket.result, result.review) ||
        result.broker?.market_session !== 'REGULAR' ||
        [
          result.broker.messages,
          result.broker.disclosures,
          result.broker.blockers,
          result.blockers,
        ].some(
          (items) => !Array.isArray(items) || items.some((item) => typeof item !== 'string'),
        ) ||
        (lots !== null &&
          (!Array.isArray(lots) ||
            lots.some(
              (lot) =>
                typeof lot?.lot_id !== 'string' || (compareReportedUsd(lot.shares, '0') ?? -1) <= 0,
            ))) ||
        formatEasternInstant(result.observed_at) === 'Unavailable'
      ) {
        throw new ApiError(
          'order_preview_mismatch',
          'The broker preview could not be matched to this order. No order was sent.',
        );
      }
      preview.value = { ...request, result };
    } catch (error) {
      if (!controller.signal.aborted) {
        const failure =
          error instanceof ApiError
            ? error
            : new ApiError('order_preview_failed', 'Could not preview this order with E*TRADE.');
        if (
          failure.status === 401 ||
          [
            'etrade_read_auth_error',
            'etrade_preview_session',
            'order_session_changed',
            'order_changed',
          ].includes(failure.code)
        ) {
          closePreview();
          review.value = { ...ticket, result: null, error: failure };
          if (document.activeElement === trigger) {
            void nextTick(() => {
              if (!ticket.controller.signal.aborted)
                document.getElementById(`${reviewId}-title`)?.focus();
            });
          }
        } else {
          preview.value = { ...request, error: failure };
        }
      }
    }
  }

  return {
    review,
    closeReview,
    toggleReview,
    preview,
    closePreview,
    requestPreview,
    placeOrder,
    submission,
    restoreSubmissions,
    statusError,
    isUnresolved,
  };
}
