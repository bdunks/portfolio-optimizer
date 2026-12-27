import { computed, onScopeDispose, ref, watch } from 'vue';
import type { useWorkspaceStore } from '@/stores/workspace-store';

export function useLocalBuyReview(store: ReturnType<typeof useWorkspaceStore>) {
  const checkedOnEntry = ref(false);
  let disposed = false;
  onScopeDispose(() => {
    disposed = true;
  });

  async function checkConnection() {
    if (disposed || store.health?.broker_mode !== 'etrade') return;
    await store.loadEtradeAuthStatus().catch(() => undefined);
    if (!disposed) checkedOnEntry.value = true;
  }

  const expiresAt = computed(() => {
    const { loadEtradeAuthStatus, verifyEtradeAuth } = store.actionState;
    const auth = store.etradeAuthStatus;
    if (
      !checkedOnEntry.value ||
      store.health?.broker_mode !== 'etrade' ||
      auth?.authenticated !== true ||
      loadEtradeAuthStatus.error ||
      loadEtradeAuthStatus.pending ||
      verifyEtradeAuth.pending
    )
      return NaN;
    return Math.min(Date.parse(auth.expires_at ?? ''), Date.parse(auth.idle_expires_at ?? ''));
  });
  const expired = ref(true);
  watch(
    expiresAt,
    (expiry, _, onCleanup) => {
      const remaining = expiry - Date.now();
      expired.value = !(remaining > 0);
      if (!expired.value) {
        const timer = setTimeout(() => {
          expired.value = true;
        }, remaining);
        onCleanup(() => clearTimeout(timer));
      }
    },
    { flush: 'sync', immediate: true },
  );

  const localReviewBlock = computed(() => {
    if (expired.value)
      return 'Check the managed E*TRADE connection in Overview before reviewing an order.';
    return null;
  });
  return { checkConnection, localReviewBlock };
}
