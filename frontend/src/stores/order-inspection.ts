import { defineStore } from 'pinia';
import { computed, ref, shallowRef, shallowReactive, watch } from 'vue';
import { debugOrders, type BrokerRead } from '@/services/debug-reads';
import { api, ApiError } from '@/services/api';
import { useWorkspaceStore } from '@/stores/workspace-store';
import type {
  BrokerOrder,
  FundingCheckResponse,
  OrderActivityResponse,
  OrderCheckResponse,
  OrderSubmission,
  PositionCheckResponse,
} from '@/types/api';

export const useOrderInspection = defineStore('order-inspection', () => {
  const inspection = shallowRef<BrokerRead[] | null>(null);
  let inspectionRevision = 0;

  function clearInspection() {
    inspectionRevision += 1;
    inspection.value = null;
  }

  function startInspection() {
    clearInspection();
    probeResult.value = null;
    const revision = inspectionRevision;
    return (reads: BrokerRead[]) => {
      if (revision === inspectionRevision) inspection.value = reads;
    };
  }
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
  const linkingReceipt = ref(false);
  const linkError = shallowRef<ApiError | null>(null);

  async function linkReceipt(order: OrderSubmission, brokerId: string, placedAt: string) {
    if (!order.can_delete_reservation || busy.value || loadingSubmissions.value) return;
    linkingReceipt.value = true;
    linkError.value = null;
    deletionError.value = null;
    try {
      await api.linkOrderReceipt({
        run_id: order.run_id,
        basket_revision: order.basket_revision,
        leg_id: order.leg_id,
        claimed_at: order.claimed_at,
        broker_order_id: brokerId,
        placed_at: placedAt,
        confirmed_placement: true,
      });
    } catch (cause) {
      linkError.value =
        cause instanceof ApiError
          ? cause
          : new ApiError('order_link_failed', 'Could not confirm the receipt link.');
    } finally {
      await loadSubmissions();
      linkingReceipt.value = false;
    }
  }
  const deletingReservation = ref(false);
  const deletionError = shallowRef<ApiError | null>(null);

  async function deleteReservation(order: OrderSubmission) {
    if (!order.can_delete_reservation || busy.value || loadingSubmissions.value) return;
    deletingReservation.value = true;
    linkError.value = null;
    deletionError.value = null;
    try {
      await api.deleteOrderReservation({
        run_id: order.run_id,
        basket_revision: order.basket_revision,
        leg_id: order.leg_id,
        claimed_at: order.claimed_at,
        confirmed_not_placed: true,
      });
      submissions.value = submissions.value?.filter((row) => row !== order) ?? null;
    } catch (cause) {
      deletionError.value =
        cause instanceof ApiError
          ? cause
          : new ApiError(
              'order_deletion_failed',
              'Could not confirm deletion. Refresh submissions.',
            );
    } finally {
      await loadSubmissions();
      deletingReservation.value = false;
    }
  }
  async function check(source: 'inspection' | 'reconciliation' = 'inspection') {
    if (busy.value) return;
    pending.value = true;
    try {
      const result =
        source === 'reconciliation'
          ? await api.checkOrders()
          : await debugOrders.checkOrders(startInspection());
      recordOrders(result);
      if (result.budget_changed) await useWorkspaceStore().loadTransition();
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
      position.value = await debugOrders.checkPosition(ticker.trim(), startInspection());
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
      const result = await debugOrders.checkFunding(symbol, startInspection());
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
      linkingReceipt.value ||
      deletingReservation.value ||
      pending.value ||
      inspecting.value ||
      checkingFunding.value ||
      !!checkingActivity.value ||
      !!probe.value,
  );
  async function inspectProbe(action: 'transaction', transactionId?: string) {
    if (busy.value) return;
    probe.value = transactionId ? `transaction:${transactionId}` : action;
    const show = startInspection();
    try {
      probeResult.value = await debugOrders.probe(show, action, transactionId);
    } catch (cause) {
      probeResult.value = cause instanceof ApiError ? cause.message : 'The E*TRADE probe failed.';
    } finally {
      probe.value = null;
    }
  }

  const probeResult = ref<string | null>(null);
  type Activity = Omit<OrderActivityResponse, 'listing'> & { ordersObservedAt: string };
  const activities = shallowReactive<Record<string, Activity>>({});
  const recentActivity = shallowRef<Activity | null>(null);
  const activityErrors = shallowReactive<Record<string, ApiError>>({});

  async function checkActivity(orderId: string) {
    if (busy.value) return;
    checkingActivity.value = orderId;
    try {
      const { listing, ...result } = await debugOrders.checkOrderActivity(
        orderId,
        startInspection(),
      );
      recordOrders(listing);
      activities[orderId] = { ...result, ordersObservedAt: listing.observed_at };
      recentActivity.value = activities[orderId];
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
    linkingReceipt,
    linkError,
    linkReceipt,
    deletingReservation,
    deletionError,
    deleteReservation,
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
    inspectProbe,
    inspection,
    clearInspection,
    recentActivity,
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
