import { defineStore } from 'pinia';
import { ref, shallowRef } from 'vue';
import { api, ApiError } from '@/services/api';
import type { BrokerOrder, OrderCheckResponse } from '@/types/api';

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

  return { pending, error, latest, observations, check };
});
