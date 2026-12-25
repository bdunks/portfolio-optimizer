import { defineStore } from 'pinia';
import { ref, shallowRef } from 'vue';
import { api, ApiError } from '@/services/api';
import type { BrokerOrder, OrderCheckResponse, PositionCheckResponse } from '@/types/api';

export const useOrderInspection = defineStore('order-inspection', () => {
  const pending = ref(false);
  const error = shallowRef<ApiError | null>(null);
  const latest = shallowRef<OrderCheckResponse | null>(null);
  const observations = shallowRef<{ order: BrokerOrder; seen: string; presentInLatest: boolean }[]>(
    [],
  );

  async function check() {
    if (pending.value) return;
    pending.value = true;
    try {
      const result = await api.checkOrders();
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
    } catch (cause) {
      error.value =
        cause instanceof ApiError
          ? cause
          : new ApiError('order_check_failed', 'Unable to read E*TRADE orders.');
    } finally {
      pending.value = false;
    }
  }

  const inspecting = ref(false);
  const position = shallowRef<PositionCheckResponse | null>(null);
  const positionError = shallowRef<ApiError | null>(null);

  async function inspect(ticker: string) {
    if (inspecting.value || !ticker.trim()) return;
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

  return {
    pending,
    error,
    latest,
    observations,
    check,
    inspecting,
    position,
    positionError,
    inspect,
  };
});
