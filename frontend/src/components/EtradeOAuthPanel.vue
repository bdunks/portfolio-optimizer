<script setup lang="ts">
import { computed, onMounted, ref } from 'vue';
import { LoaderCircle, RefreshCw } from '@lucide/vue';

import { Alert, AlertDescription, AlertTitle } from '@/components/ui/alert';
import { Button } from '@/components/ui/button';
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from '@/components/ui/card';
import { Field, FieldGroup, FieldLabel } from '@/components/ui/field';
import { Input } from '@/components/ui/input';
import { useWorkspaceStore } from '@/stores/workspace-store';

const store = useWorkspaceStore();
const status = computed(() => store.etradeAuthStatus);
const portfolio = computed(() => store.portfolio);
const authorizeUrl = ref<string | null>(null);
const verifier = ref('');
const statusPending = computed(() => store.actionState.loadEtradeAuthStatus.pending);
const actionPending = computed(() =>
  store.actionState.startEtradeAuth.pending
    ? 'start'
    : store.actionState.verifyEtradeAuth.pending
      ? 'verify'
      : null,
);
const errorMessage = ref<string | null>(null);
const canAuthorize = computed(() => status.value !== null && status.value.available);
const normalizedVerifier = computed(() => verifier.value.trim());
const verifierValid = computed(
  () => normalizedVerifier.value.length >= 5 && normalizedVerifier.value.length <= 6,
);

const snapshotMessage = computed(() => {
  if (!portfolio.value) {
    return store.resourceFreshness.portfolio.status === 'not-loaded'
      ? 'Saved portfolio snapshot: Loading.'
      : 'Saved portfolio snapshot: Unavailable.';
  }
  if (portfolio.value.status === 'not_synced') {
    return 'Saved portfolio snapshot: Not yet synced.';
  }
  return `Saved portfolio snapshot: Synced · generation ${portfolio.value.sync.generation} · as of ${portfolio.value.as_of}.`;
});

const statusMessage = computed(() => {
  if (!status.value) {
    return statusPending.value
      ? 'Checking local E*TRADE connection status.'
      : 'E*TRADE connection status is unavailable.';
  }
  if (!status.value.available) {
    return 'E*TRADE is not configured. Set ETRADE_CONSUMER_KEY and ETRADE_CONSUMER_SECRET in the backend environment, then restart the backend.';
  }
  switch (status.value.status) {
    case 'authenticated':
      return status.value.pending_expires_at
        ? 'Reauthorization is pending; the current E*TRADE session remains active until verification.'
        : 'Connected to E*TRADE. Portfolio sync remains a separate manual action.';
    case 'pending':
      return authorizeUrl.value
        ? 'Open the E*TRADE authorization page, then enter its 5–6 character verifier below.'
        : 'An authorization is pending, but its link is only kept in memory. Start again to get a new link.';
    case 'expired':
      return 'The in-memory authorization expired. Start a new authorization to reconnect.';
    case 'unauthenticated':
      return 'Not connected. Start authorization to link this local session.';
    default:
      return 'E*TRADE authorization is unavailable.';
  }
});

async function refreshStatus(): Promise<void> {
  errorMessage.value = null;
  try {
    const result = await store.loadEtradeAuthStatus();
    if (!result.pending_expires_at) authorizeUrl.value = null;
    if (result.authenticated) verifier.value = '';
  } catch (error) {
    errorMessage.value =
      error instanceof Error ? error.message : 'E*TRADE status could not be loaded.';
  }
}

async function startAuthorization(): Promise<void> {
  if (!canAuthorize.value) return;
  errorMessage.value = null;
  authorizeUrl.value = null;
  verifier.value = '';
  try {
    const result = await store.startEtradeAuth();
    const url = new URL(result.authorize_url);
    if (url.origin !== 'https://us.etrade.com' || url.pathname !== '/e/t/etws/authorize') {
      throw new Error('The local backend returned an unexpected E*TRADE authorization URL.');
    }
    authorizeUrl.value = url.href;
    await refreshStatus();
  } catch (error) {
    const message =
      error instanceof Error ? error.message : 'E*TRADE authorization could not be started.';
    await refreshStatus();
    errorMessage.value = message;
  }
}

async function verifyAuthorization(): Promise<void> {
  if (!verifierValid.value) return;
  errorMessage.value = null;
  const submittedVerifier = normalizedVerifier.value;
  verifier.value = '';
  try {
    await store.verifyEtradeAuth(submittedVerifier);
    authorizeUrl.value = null;
  } catch (error) {
    const message =
      error instanceof Error ? error.message : 'E*TRADE authorization could not be verified.';
    await refreshStatus();
    const retryHint =
      status.value?.status === 'unauthenticated'
        ? ' The request token was consumed; start a new authorization before retrying.'
        : '';
    errorMessage.value = `${message}${retryHint}`;
  }
}

onMounted(() => void refreshStatus());
</script>

<template>
  <Card aria-labelledby="etrade-connection-title" class="workspace-card min-w-0">
    <CardHeader class="gap-1 pb-2">
      <CardTitle id="etrade-connection-title" role="heading" aria-level="2" class="text-base">
        E*TRADE connection
      </CardTitle>
      <CardDescription>
        The E*TRADE authorization link contains the consumer identifier and temporary request token.
        The consumer secret, request-token secret, and access credentials stay backend-only.
      </CardDescription>
    </CardHeader>
    <CardContent class="grid gap-3">
      <p role="status" class="m-0 text-sm text-muted-foreground">{{ statusMessage }}</p>
      <p class="m-0 text-sm text-muted-foreground">{{ snapshotMessage }}</p>
      <Alert v-if="errorMessage" variant="destructive">
        <AlertTitle>Connection request failed</AlertTitle>
        <AlertDescription>{{ errorMessage }}</AlertDescription>
      </Alert>
      <div class="flex flex-wrap items-center gap-2">
        <Button
          type="button"
          variant="outline"
          :disabled="statusPending || actionPending !== null"
          :aria-busy="statusPending"
          @click="refreshStatus"
        >
          <LoaderCircle
            v-if="statusPending"
            aria-hidden="true"
            data-icon="inline-start"
            class="animate-spin"
          />
          <RefreshCw v-else aria-hidden="true" data-icon="inline-start" />
          {{ statusPending ? 'Checking status…' : 'Refresh status' }}
        </Button>
        <Button
          v-if="canAuthorize"
          type="button"
          :disabled="statusPending || actionPending !== null"
          :aria-busy="actionPending === 'start'"
          @click="startAuthorization"
        >
          <LoaderCircle
            v-if="actionPending === 'start'"
            aria-hidden="true"
            data-icon="inline-start"
            class="animate-spin"
          />
          {{
            status?.authenticated
              ? 'Reconnect authorization'
              : status?.status === 'pending'
                ? 'Restart authorization'
                : 'Start authorization'
          }}
        </Button>
      </div>
      <div v-if="authorizeUrl" class="grid gap-3">
        <a
          :href="authorizeUrl"
          target="_blank"
          rel="noopener noreferrer"
          class="w-fit underline underline-offset-4"
        >
          Open E*TRADE authorization
        </a>
        <form class="grid gap-3" @submit.prevent="verifyAuthorization">
          <FieldGroup class="gap-2">
            <Field>
              <FieldLabel for="etrade-verifier">E*TRADE verifier</FieldLabel>
              <Input
                id="etrade-verifier"
                v-model="verifier"
                type="text"
                autocomplete="one-time-code"
                maxlength="6"
                required
                :disabled="actionPending !== null"
              />
            </Field>
          </FieldGroup>
          <Button type="submit" :disabled="!verifierValid || actionPending !== null">
            <LoaderCircle
              v-if="actionPending === 'verify'"
              aria-hidden="true"
              data-icon="inline-start"
              class="animate-spin"
            />
            Verify authorization
          </Button>
        </form>
      </div>
    </CardContent>
  </Card>
</template>
