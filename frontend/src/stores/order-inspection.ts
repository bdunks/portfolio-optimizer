import { defineStore } from 'pinia';
import { computed, ref, shallowRef, shallowReactive, watch } from 'vue';
import { active as recording, debugRequest } from '@/services/debug-reads';
import { api, ApiError } from '@/services/api';
import type {
  BrokerOrder,
  FundingCheckResponse,
  OrderActivityResponse,
  OrderCheckResponse,
  OrderSubmission,
  PositionCheckResponse,
} from '@/types/api';

export const useOrderInspection = defineStore('order-inspection', () => {
  const pending = ref(false);
  const error = shallowRef<ApiError | null>(null);
  const latest = shallowRef<OrderCheckResponse | null>(null);
  const observations = shallowRef<{ order: BrokerOrder; seen: string; presentInLatest: boolean }[]>(
    [],
  );

  const submissions = shallowRef<OrderSubmission[] | null>(null);
  const loadingSubmissions = ref(false);
  const submissionsError = shallowRef<ApiError | null>(null);
  let submissionRead = 0;

  async function loadSubmissions() {
    const read = ++submissionRead;
    loadingSubmissions.value = true;
    try {
      const result = await api.getOrderSubmissions();
      if (read !== submissionRead) return;
      if (!Array.isArray(result)) {
        throw new ApiError(
          'order_submissions_invalid',
          'The local submission list could not be read.',
        );
      }
      submissions.value = result;
      submissionsError.value = null;
    } catch (cause) {
      if (read === submissionRead) {
        submissionsError.value =
          cause instanceof ApiError
            ? cause
            : new ApiError('order_submissions_failed', 'Unable to load local submissions.');
      }
    } finally {
      if (read === submissionRead) loadingSubmissions.value = false;
    }
  }
  async function check() {
    if (busy.value) return;
    pending.value = true;
    try {
      const result = await api.checkOrders();
      recordOrders(result);
    } catch (cause) {
      error.value =
        cause instanceof ApiError
          ? cause
          : new ApiError('order_check_failed', 'Unable to read E*TRADE orders.');
    } finally {
      await loadSubmissions();
      pending.value = false;
    }
  }

  const inspecting = ref(false);
  const position = shallowRef<PositionCheckResponse | null>(null);
  const positionError = shallowRef<ApiError | null>(null);

  async function inspect(ticker: string) {
    if (busy.value || !ticker.trim()) return;
    inspecting.value = true;
    if (position.value?.ticker !== ticker.trim().toUpperCase()) position.value = null;
    positionError.value = null;
    try {
      position.value = await api.checkPosition(ticker.trim());
    } catch (cause) {
      positionError.value =
        cause instanceof ApiError
          ? cause
          : new ApiError('position_check_failed', 'Unable to verify lots and open orders.');
    } finally {
      inspecting.value = false;
    }
  }

  const ticker = ref('');
  const checkingFunding = ref(false);
  const funding = shallowRef<FundingCheckResponse | null>(null);
  const fundingError = shallowRef<ApiError | null>(null);

  function clearFunding() {
    funding.value = null;
    fundingError.value = null;
  }
  const fundingSymbol = computed(() => ticker.value.trim().toUpperCase());
  watch(fundingSymbol, clearFunding, { flush: 'sync' });

  async function checkFunding() {
    const symbol = ticker.value.trim();
    if (busy.value || !symbol) return;
    checkingFunding.value = true;
    clearFunding();
    try {
      const result = await api.checkFunding(symbol);
      recordOrders(result.listing);
      if (fundingSymbol.value === result.ticker) funding.value = result;
    } catch (cause) {
      if (fundingSymbol.value !== symbol.toUpperCase()) return;
      fundingError.value =
        cause instanceof ApiError
          ? cause
          : new ApiError('funding_check_failed', 'Unable to check E*TRADE funding evidence.');
    } finally {
      checkingFunding.value = false;
    }
  }
  const checkingActivity = ref<string | null>(null);
  const probe = ref<string | null>(null);
  const busy = computed(
    () =>
      pending.value ||
      inspecting.value ||
      checkingFunding.value ||
      !!checkingActivity.value ||
      !!probe.value,
  );
  const lastProbe = shallowRef<{ session: string; key: string; status: string } | null>(null);
  const probeResult = computed(() =>
    lastProbe.value?.session === recording.value?.id ? lastProbe.value : null,
  );

  async function recordProbe(detail?: { orderId: string; transactionId: string }) {
    if (!recording.value || busy.value) return;
    const session = recording.value.id;
    const key = detail ? `${detail.orderId}:${detail.transactionId}` : 'fills';
    probe.value = key;
    lastProbe.value = null;
    try {
      const path = detail
        ? `/transaction-details/${session}?transaction_id=${encodeURIComponent(detail.transactionId)}`
        : `/individual-fills/${session}`;
      const status = await debugRequest<string>(path, {});
      lastProbe.value = { session, key, status };
    } catch {
      const status = detail
        ? 'Detail check failed. Check recent activity in this recording and review Debug Tools for the response.'
        : 'Individual fills check failed. Review the requests in Debug Tools.';
      lastProbe.value = { session, key, status };
    } finally {
      probe.value = null;
    }
  }
  type Activity = Omit<OrderActivityResponse, 'listing'> & { ordersObservedAt: string };
  const activities = shallowReactive<Record<string, Activity>>({});
  const activityErrors = shallowReactive<Record<string, ApiError>>({});

  async function checkActivity(orderId: string) {
    if (busy.value) return;
    checkingActivity.value = orderId;
    try {
      const { listing, ...result } = await api.checkOrderActivity(orderId);
      recordOrders(listing);
      activities[orderId] = { ...result, ordersObservedAt: listing.observed_at };
      delete activityErrors[orderId];
    } catch (cause) {
      activityErrors[orderId] =
        cause instanceof ApiError
          ? cause
          : new ApiError('activity_check_failed', 'Unable to check transactions.');
    } finally {
      await loadSubmissions();
      checkingActivity.value = null;
    }
  }
  function recordOrders(result: OrderCheckResponse) {
    funding.value = null;
    const ids = new Set(result.orders.map((order) => order.order_id));
    observations.value = [
      ...result.orders.map((order) => ({
        order,
        seen: result.observed_at,
        presentInLatest: true,
      })),
      ...observations.value
        .filter(({ order }) => !ids.has(order.order_id))
        .map((entry) => ({ ...entry, presentInLatest: false })),
    ];
    latest.value = result;
    error.value = null;
  }
  return {
    submissions,
    submissionsError,
    loadingSubmissions,
    loadSubmissions,
    pending,
    error,
    latest,
    observations,
    check,
    inspecting,
    position,
    positionError,
    busy,
    probe,
    probeResult,
    recordProbe,
    checkingActivity,
    activities,
    activityErrors,
    checkActivity,
    inspect,
    checkingFunding,
    funding,
    fundingError,
    checkFunding,
    ticker,
  };
});
