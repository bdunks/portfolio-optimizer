<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, onMounted, ref, watch } from 'vue';
import { ArrowRight } from '@lucide/vue';
import { Button } from '@/components/ui/button';
import { Field, FieldGroup, FieldLabel } from '@/components/ui/field';
import { Input } from '@/components/ui/input';
import { useWorkspaceStore } from '@/stores/workspace-store';

const props = defineProps<{ first: boolean; showRecovery: boolean; showSyncStatus: boolean }>();
const store = useWorkspaceStore();
const panel = ref<HTMLElement>();
const link = ref<HTMLAnchorElement>();
const form = ref<HTMLFormElement>();
const verifierRegion = ref<HTMLElement>();
const authorizeUrl = ref<string | null>(null);
const verifier = ref('');
const notice = ref('');
const problem = ref('');
const pendingExpired = ref(false);
const statusPending = computed(() => store.actionState.loadEtradeAuthStatus?.pending);
const working = ref<'start' | 'verify' | null>(null);
const status = computed(() =>
  store.actionState.loadEtradeAuthStatus?.error ? null : store.etradeAuthStatus,
);
const connected = computed(() => status.value?.authenticated === true);
const normalizedVerifier = computed(() => verifier.value.trim());
const verifierValid = computed(
  () => normalizedVerifier.value.length >= 5 && normalizedVerifier.value.length <= 6,
);
const title = computed(() => {
  if (props.first && authorizeUrl.value) return 'Verify your E*TRADE connection.';
  if (connected.value) return props.first ? 'E*TRADE is connected.' : 'E*TRADE connected';
  if (props.first) return 'Connect E*TRADE to get started.';
  if (!status.value)
    return statusPending.value ? 'Checking E*TRADE connection…' : 'Connection status unavailable';
  if (!status.value.available) return 'E*TRADE is not configured';
  if (status.value.status === 'pending' && !pendingExpired.value)
    return 'E*TRADE authorization pending';
  return status.value.status === 'expired'
    ? 'E*TRADE authorization expired'
    : 'E*TRADE not connected';
});
const connectionHelp = computed(() => {
  if (!status.value)
    return statusPending.value
      ? 'Checking local connection status…'
      : 'Select Check status to try again.';
  if (!status.value.available)
    return 'Configure E*TRADE credentials in the backend environment and restart the backend, then check status.';
  if (pendingExpired.value) return 'The authorization link expired. Start again to get a new link.';
  if (status.value.pending_expires_at && !authorizeUrl.value && !working.value) {
    return connected.value
      ? 'Replacement authorization is pending. Your current session is still active. Start again to get a new link.'
      : 'Authorization is pending, but this page no longer has the link. Start again to get a new link.';
  }
  if (authorizeUrl.value) {
    return connected.value
      ? 'Your existing session stays connected until you verify the new one.'
      : 'Authorize access at E*TRADE, then enter the verifier here.';
  }
  if (props.first) {
    if (connected.value)
      return 'Choose Sync All to load balances, holdings, tax lots, transactions and prices.';
    if (status.value.status === 'expired')
      return 'Authorization expired. Reconnect, then sync your portfolio.';
    return 'Authorize read-only access, then sync your portfolio. Connecting does not start a sync.';
  }
  if (connected.value)
    return 'Sync All updates balances, positions, tax lots, transactions and quotes. Holdings updates balances, positions and tax lots. Transactions updates transaction history.';
  return 'Connect to update from E*TRADE. Connecting does not change the saved portfolio.';
});
const authorizeLabel = computed(() =>
  status.value?.pending_expires_at || pendingExpired.value
    ? 'Restart authorization'
    : connected.value || status.value?.status === 'expired' || !props.first
      ? 'Reconnect'
      : 'Connect E*TRADE',
);

function clearVerifier() {
  authorizeUrl.value = null;
  verifier.value = '';
}

function focusNextAction() {
  return nextTick(() => {
    const target =
      panel.value?.querySelector<HTMLElement>('[data-first-sync], [data-authorize]') ??
      panel.value?.querySelector<HTMLElement>('[data-check-connection]');
    target?.focus();
  });
}

async function refreshStatus(announce = false) {
  notice.value = '';
  if (announce) problem.value = '';
  try {
    const previousExpiry = store.etradeAuthStatus?.pending_expires_at;
    const result = await store.loadEtradeAuthStatus();
    if (!result.pending_expires_at || (announce && previousExpiry !== result.pending_expires_at)) {
      clearVerifier();
    }
    if (announce)
      notice.value = result.authenticated
        ? 'E*TRADE is connected. Checking the connection did not sync your portfolio.'
        : 'E*TRADE is not connected. Checking the connection did not sync your portfolio.';
    return result;
  } catch {
    return null;
  }
}

async function startAuthorization() {
  if (!status.value?.available || statusPending.value || working.value) return;
  working.value = 'start';
  notice.value = '';
  problem.value = '';
  clearVerifier();
  try {
    const result = await store.startEtradeAuth();
    const url = new URL(result.authorize_url);
    if (
      url.origin !== 'https://us.etrade.com' ||
      url.pathname !== '/e/t/etws/authorize' ||
      url.username ||
      url.password
    ) {
      throw new Error('Unexpected E*TRADE authorization URL');
    }
    const current = await refreshStatus();
    if (!(Date.parse(current?.pending_expires_at ?? '') > Date.now()))
      throw new Error('Authorization not pending');
    authorizeUrl.value = url.href;
    await nextTick();
    link.value?.focus();
  } catch {
    if (!store.actionState.loadEtradeAuthStatus?.error) await refreshStatus();
    problem.value =
      'Authorization could not be started. Check status or start a new authorization.';
    await focusNextAction();
  } finally {
    working.value = null;
  }
}

async function verifyAuthorization() {
  if (!authorizeUrl.value || !verifierValid.value || working.value || statusPending.value) return;
  working.value = 'verify';
  problem.value = '';
  const submittedVerifier = normalizedVerifier.value;
  verifier.value = '';
  try {
    await store.verifyEtradeAuth(submittedVerifier);
    clearVerifier();
    notice.value = props.first
      ? 'E*TRADE is connected. Sync actions are available.'
      : 'Reconnected. Portfolio data is unchanged.';
    await focusNextAction();
  } catch {
    // An exchange may consume the temporary request even when verification fails.
    const result = await refreshStatus();
    if (!result) clearVerifier();
    problem.value = authorizeUrl.value
      ? 'The connection could not be verified. Enter the verifier again or restart authorization.'
      : result?.authenticated
        ? 'Replacement authorization was not verified. Your current session is still active. Start a new authorization to retry.'
        : 'The connection could not be verified. Start a new authorization before retrying.';
    if (authorizeUrl.value) form.value?.querySelector('input')?.focus();
    else await focusNextAction();
  } finally {
    working.value = null;
  }
}

watch(
  () => store.actionState.loadEtradeAuthStatus?.error,
  (error) => {
    if (error) clearVerifier();
  },
);
watch(authorizeUrl, (url, previous) => {
  if (!url && previous && verifierRegion.value?.contains(document.activeElement)) {
    void focusNextAction();
  }
});
watch(connected, (active, previous) => {
  if (!props.first || active === previous) return;
  const lostSync = !active && document.activeElement?.hasAttribute('data-first-sync');
  const lostCheck =
    active && !props.showRecovery && document.activeElement?.hasAttribute('data-check-connection');
  if (lostSync || lostCheck) void focusNextAction();
});
watch(
  () => props.showSyncStatus,
  (visible) => {
    if (!visible && !connected.value && document.activeElement?.hasAttribute('data-first-sync'))
      void focusNextAction();
  },
);
let expiryTimer: ReturnType<typeof setTimeout> | undefined;
onMounted(() => {
  watch(
    () => store.etradeAuthStatus?.pending_expires_at,
    (expiresAt, previous) => {
      if (authorizeUrl.value && expiresAt !== previous) clearVerifier();
      clearTimeout(expiryTimer);
      const remaining = expiresAt ? Date.parse(expiresAt) - Date.now() : NaN;
      pendingExpired.value = Number.isFinite(remaining) && remaining <= 0;
      if (remaining > 0)
        expiryTimer = setTimeout(() => {
          pendingExpired.value = true;
          clearVerifier();
          notice.value = 'The E*TRADE authorization link expired.';
        }, remaining);
    },
    { immediate: true },
  );
  void refreshStatus();
});
onBeforeUnmount(() => clearTimeout(expiryTimer));
</script>

<template>
  <div ref="panel" class="oauth-panel min-w-0" :class="{ entry: first }">
    <h2 :class="first ? 'entry-title' : 'font-semibold'">{{ title }}</h2>
    <p :id="!first ? 'overview-sync-scope' : undefined">{{ connectionHelp }}</p>
    <div v-if="!first || !authorizeUrl || showSyncStatus" class="connection-actions">
      <slot v-if="first && (connected || showSyncStatus)" />
      <Button
        v-if="first && !connected && status?.available && !authorizeUrl"
        type="button"
        data-authorize
        :aria-disabled="statusPending || !!working"
        :aria-busy="working === 'start'"
        @click="startAuthorization"
        >{{ working === 'start' ? 'Starting authorization…' : authorizeLabel }}</Button
      >
      <Button
        v-if="!first || !connected || showRecovery"
        type="button"
        variant="link"
        class="text-action"
        data-check-connection
        :aria-disabled="statusPending || !!working"
        :aria-busy="statusPending"
        @click="!statusPending && !working && refreshStatus(true)"
        >{{ statusPending ? 'Checking status…' : 'Check status' }}</Button
      >
      <Button
        v-if="!first && status?.available && !authorizeUrl"
        type="button"
        variant="link"
        class="text-action"
        data-authorize
        :aria-disabled="statusPending || !!working"
        :aria-busy="working === 'start'"
        @click="startAuthorization"
        >{{ working === 'start' ? 'Starting authorization…' : authorizeLabel
        }}<ArrowRight aria-hidden="true" data-icon="inline-end"
      /></Button>
    </div>
    <div v-if="authorizeUrl" ref="verifierRegion" class="verifier">
      <a
        ref="link"
        :href="authorizeUrl"
        target="_blank"
        rel="noopener noreferrer"
        class="inline-flex min-h-6 w-fit items-center gap-2 text-primary underline underline-offset-4"
        @click="form?.querySelector('input')?.focus()"
        >Open E*TRADE authorization <ArrowRight aria-hidden="true" class="size-3"
      /></a>
      <p class="hint">The link contains a temporary token. Do not share it.</p>
      <form
        ref="form"
        class="flex flex-wrap items-end gap-x-3 gap-y-2"
        @submit.prevent="verifyAuthorization"
      >
        <FieldGroup class="w-45 max-w-full">
          <Field class="gap-1">
            <FieldLabel for="etrade-verifier">E*TRADE verifier</FieldLabel>
            <Input
              id="etrade-verifier"
              v-model="verifier"
              type="text"
              autocomplete="off"
              autocapitalize="none"
              spellcheck="false"
              class="w-full"
              minlength="5"
              maxlength="6"
              required
              aria-describedby="overview-verifier-hint"
            />
          </Field>
        </FieldGroup>
        <Button
          type="submit"
          :aria-disabled="!verifierValid || !!working || statusPending"
          :aria-busy="working === 'verify'"
        >
          {{ working === 'verify' ? 'Verifying…' : 'Verify' }}
        </Button>
      </form>
      <p id="overview-verifier-hint" class="hint">5–6 characters from E*TRADE.</p>
      <Button
        type="button"
        variant="link"
        class="text-action justify-self-start"
        :aria-disabled="!!working || statusPending"
        @click="startAuthorization"
        >Restart authorization</Button
      >
    </div>
    <p v-if="problem" role="alert" class="text-negative">{{ problem }}</p>
    <p
      role="status"
      class="hint empty:sr-only"
      :class="{ 'sr-only': (first && connected) || pendingExpired }"
    >
      {{ notice }}
    </p>
  </div>
</template>

<style scoped>
.entry {
  padding-top: 24px;
  max-width: 68ch;
}
.entry-title {
  margin-top: 14px;
  font-size: 1.75rem;
  line-height: 1.215;
  font-weight: 600;
  letter-spacing: -0.03em;
  text-wrap: pretty;
}
.oauth-panel p {
  line-height: 1.5;
}
.oauth-panel h2 + p {
  margin-top: 4px;
}
.entry h2 + p {
  margin-top: 14px;
}
.connection-actions {
  display: flex;
  flex-wrap: wrap;
  gap: 8px 12px;
  margin-top: 10px;
}
.entry .connection-actions {
  margin-top: 14px;
}
.connection-actions:empty {
  display: none;
}
.text-action {
  padding-inline: 0;
  color: var(--primary);
  min-height: 36px;
  height: auto;
  font-size: 0.8125rem;
}
.entry :is(button, input) {
  min-height: 36px;
}
button[aria-disabled='true'] {
  opacity: 0.5;
  cursor: default;
}
.verifier {
  display: grid;
  gap: 8px;
  margin-top: 12px;
}
.hint {
  font-size: 0.8125rem;
  color: var(--muted-foreground);
}
.oauth-panel > p[role]:not(:empty) {
  margin-top: 8px;
}
@container (width < 1024px) {
  .entry-title {
    font-size: 1.5rem;
    line-height: 1.25;
  }
}
@container (width < 680px) {
  .entry-title {
    font-size: 1.375rem;
    line-height: 1.273;
  }
  .connection-actions > button,
  .entry form > button {
    min-height: 44px;
  }
}
</style>
