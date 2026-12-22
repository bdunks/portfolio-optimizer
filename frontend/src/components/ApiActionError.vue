<template>
  <Alert
    v-if="error"
    class="api-error workspace-foundation"
    data-workspace-foundation
    variant="destructive"
    role="alert"
    aria-live="assertive"
  >
    <AlertTitle>{{ title }}</AlertTitle>
    <AlertDescription>
      <template v-if="recovery">
        <p class="m-0">{{ recovery }}</p>
        <details class="mt-2">
          <summary class="cursor-pointer font-medium">Request technical details</summary>
          <dl class="my-1">
            <div>
              <dt class="inline font-medium">Error code:</dt>
              <dd class="inline">{{ error.code }}</dd>
            </div>
            <div>
              <dt class="inline font-medium">API message:</dt>
              <dd class="inline">{{ error.message }}</dd>
            </div>
            <div v-if="error.correlationId">
              <dt class="inline font-medium">Correlation ID:</dt>
              <dd class="inline">{{ error.correlationId }}</dd>
            </div>
          </dl>
          <pre v-if="error.details != null" class="m-0 whitespace-pre-wrap break-words">{{
            JSON.stringify(error.details, null, 2)
          }}</pre>
        </details>
      </template>
      <template v-else>
        <code class="font-bold">{{ error.code }}</code>: {{ error.message }}
        <small v-if="error.correlationId" class="block">
          Correlation ID: {{ error.correlationId }}
        </small>
      </template>
    </AlertDescription>
  </Alert>
</template>

<script setup lang="ts">
import { Alert, AlertDescription, AlertTitle } from '@/components/ui/alert';
import type { ApiError } from '@/services/api';

withDefaults(
  defineProps<{
    error: ApiError | null;
    title: string;
    recovery?: string;
  }>(),
  { title: 'Request failed' },
);
</script>

<style scoped>
.api-error {
  overflow-wrap: anywhere;
}
</style>
