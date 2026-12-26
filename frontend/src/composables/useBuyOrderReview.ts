import { nextTick, onScopeDispose, shallowRef, watch, type Ref } from 'vue';
import { compareReportedUsd } from '@/pages/recommendations-state';
import { api, ApiError } from '@/services/api';
import type {
  BuyOrderReviewResponse,
  OptimizerRecommendationsResponse,
  RecommendationLegResponse,
} from '@/types/api';
import { formatEasternInstant } from '@/utils/date-display';

export function useBuyOrderReview(
  run: Ref<OptimizerRecommendationsResponse>,
  eligible: Ref<RecommendationLegResponse[]>,
  reviewId: string,
) {
  const buyReview = shallowRef<{
    legId: string;
    trigger: HTMLElement;
    controller: AbortController;
    result: BuyOrderReviewResponse | null;
    error: ApiError | null;
  } | null>(null);
  function closeBuyReview(restoreFocus = false) {
    const active = buyReview.value;
    if (!active) return;
    buyReview.value = null;
    active.controller.abort();
    if (restoreFocus) {
      void nextTick(() => {
        if (buyReview.value) return;
        if (active.trigger.isConnected) active.trigger.focus();
        else document.getElementById('order-ticker-search')?.focus();
      });
    }
  }

  watch([() => run.value.run_id, () => run.value.basket_revision], () => closeBuyReview(), {
    flush: 'sync',
  });
  watch(
    () => eligible.value.some((leg) => leg.leg_id === buyReview.value?.legId),
    (stillVisible) => {
      if (!stillVisible && buyReview.value) {
        const focus = document.activeElement;
        closeBuyReview(
          focus === buyReview.value.trigger ||
            Boolean(document.getElementById(reviewId)?.contains(focus)),
        );
      }
    },
    { flush: 'sync' },
  );
  onScopeDispose(() => closeBuyReview());

  async function toggleBuyReview(leg: RecommendationLegResponse, trigger: HTMLElement) {
    if (buyReview.value?.legId === leg.leg_id) {
      closeBuyReview(true);
      return;
    }
    if (!eligible.value.includes(leg)) return;
    closeBuyReview();
    const controller = new AbortController();
    const { run_id, basket_revision, proposed_trade_date } = run.value;
    const request = {
      legId: leg.leg_id,
      trigger,
      controller,
      result: null,
      error: null,
    };
    buyReview.value = request;
    void nextTick(() => {
      if (!controller.signal.aborted) document.getElementById(`${reviewId}-title`)?.focus();
    });
    try {
      const result = await api.reviewBuyOrder(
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
        result.proposed_trade_date !== proposed_trade_date ||
        typeof result.quote_as_of !== 'string' ||
        formatEasternInstant(result.quote_as_of) === 'Unavailable' ||
        (result.quote_status !== null && typeof result.quote_status !== 'string') ||
        compareReportedUsd(result.shares, leg.shares) !== 0 ||
        compareReportedUsd(result.estimated_unit_price_usd, leg.estimated_unit_price_usd) !== 0 ||
        compareReportedUsd(result.estimated_notional_usd, leg.estimated_notional_usd) !== 0 ||
        (compareReportedUsd(result.cash_usd, result.estimated_notional_usd) ?? -1) < 0 ||
        (compareReportedUsd(result.settled_buying_power_usd, result.estimated_notional_usd) ?? -1) <
          0
      ) {
        throw new ApiError(
          'order_review_mismatch',
          'The review did not match the frozen BUY. No order was sent.',
        );
      }
      buyReview.value = { ...request, result };
    } catch (error) {
      if (!controller.signal.aborted) {
        buyReview.value = {
          ...request,
          error:
            error instanceof ApiError
              ? error
              : new ApiError('order_review_failed', 'Could not read the local order review.'),
        };
      }
    }
  }

  return { buyReview, closeBuyReview, toggleBuyReview };
}
