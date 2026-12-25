import { ref } from 'vue';

export interface Session {
  id: string;
  name: string;
  at: string;
  saved: number;
  incomplete: boolean;
  interrupted?: boolean;
}

export const enabled = ref(false);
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

export async function refreshRecorder() {
  try {
    const state = await debugRequest<{ enabled: boolean; active?: Session }>('');
    enabled.value = state.enabled;
    active.value = state.active ?? null;
    statusError.value = false;
    if (active.value) stopped.value = '';
    return enabled.value;
  } catch {
    statusError.value = true;
    return false;
  }
}
