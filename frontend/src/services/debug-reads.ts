import { ref } from 'vue';
import { ApiError } from '@/services/api';
import type {
  ErrorEnvelope,
  FundingCheckResponse,
  OrderActivityResponse,
  OrderCheckResponse,
  PositionCheckResponse,
} from '@/types/api';

export interface BrokerRead {
  number: number;
  at: string;
  operation: string;
  request: string;
  outcome: string;
  content_type?: string;
  body: string;
}

type ShowReads = (reads: BrokerRead[]) => void;

export interface Session {
  id: string;
  name: string;
  at: string;
  saved: number;
  incomplete: boolean;
  interrupted?: boolean;
}

export const active = ref<Session | null>(null);
export const statusError = ref(false);
export const stopped = ref('');
export const stopError = ref(false);

export async function debugRequest<T>(path: string, body?: object): Promise<T> {
  const response = await fetch('/api/v1/debug' + path, {
    cache: 'no-store',
    ...(path === '' && { signal: AbortSignal.timeout(3000) }),
    ...(body && {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(body),
    }),
  });
  if (!response.ok) throw new Error('Debug Tools unavailable');
  return response.json();
}

async function inspect<T>(action: string, showReads: ShowReads, value?: string): Promise<T> {
  const query = value === undefined ? '' : `?${new URLSearchParams({ value })}`;
  const payload = await debugRequest<
    | { reads: BrokerRead[]; result: T }
    | { reads: BrokerRead[]; error: ErrorEnvelope & { status: number } }
  >(`/inspect/${action}${query}`, {});
  showReads(payload.reads);
  if ('error' in payload) {
    const { code, message, details, correlation_id, status } = payload.error;
    throw new ApiError(code, message, details, correlation_id, status);
  }
  return payload.result;
}

export const debugOrders = {
  checkOrders: (showReads: ShowReads) => inspect<OrderCheckResponse>('orders', showReads),
  checkPosition: (ticker: string, showReads: ShowReads) =>
    inspect<PositionCheckResponse>('position', showReads, ticker),
  checkFunding: (ticker: string, showReads: ShowReads) =>
    inspect<FundingCheckResponse>('funding', showReads, ticker),
  checkOrderActivity: (orderId: string, showReads: ShowReads) =>
    inspect<OrderActivityResponse>('activity', showReads, orderId),
  probe: (
    showReads: ShowReads,
    action: 'compare' | 'fills' | 'transaction',
    transactionId?: string,
  ) => inspect<string>(action, showReads, transactionId),
};

export async function refreshRecorder() {
  try {
    const state = await debugRequest<{ active: Session | null }>('');
    active.value = state.active ?? null;
    statusError.value = false;
    if (active.value) stopped.value = '';
  } catch {
    statusError.value = true;
  }
}
