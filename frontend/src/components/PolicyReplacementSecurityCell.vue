<template>
  <div
    class="tw:grid tw:gap-2 tw:rounded-md tw:border tw:p-3 tw:sm:grid-cols-[minmax(8rem,1fr)_8rem_auto_auto_auto_auto] tw:sm:items-end"
    :data-candidate-id="rowId"
  >
    <Field
      ><FieldLabel :for="controlId('ticker')">Ticker</FieldLabel
      ><Input
        :id="controlId('ticker')"
        :model-value="tickerDraft"
        @update:model-value="updateTickerDraft"
        @blur="commitTicker"
        @keydown.enter.prevent="blurTickerOnEnter"
    /></Field>
    <Field>
      <FieldLabel :for="controlId('priority')">Priority</FieldLabel>
      <Input
        :id="controlId('priority')"
        type="text"
        inputmode="numeric"
        :model-value="priorityDraft"
        :aria-invalid="priorityError ? 'true' : undefined"
        :aria-describedby="priorityError ? controlId('priority-error') : undefined"
        @update:model-value="updatePriorityDraft"
        @blur="commitPriority"
        @keydown.enter.prevent="blurPriorityOnEnter"
      />
      <p
        v-if="priorityError"
        :id="controlId('priority-error')"
        role="alert"
        class="tw:m-0! tw:text-sm tw:text-destructive"
      >
        {{ priorityError }}
      </p>
    </Field>
    <Field orientation="horizontal"
      ><Checkbox
        :id="controlId('enabled')"
        :model-value="security.enabled"
        @update:model-value="emit('update', rowId, { enabled: $event === true })"
      /><FieldLabel :for="controlId('enabled')">Enabled</FieldLabel></Field
    >
    <Button
      type="button"
      variant="outline"
      size="sm"
      :disabled="rowIndex === 0"
      :aria-label="`Move ${tickerDraft || 'candidate'} up`"
      @click="emit('move', rowId, -1)"
      >↑</Button
    >
    <Button
      type="button"
      variant="outline"
      size="sm"
      :disabled="rowIndex === candidateCount - 1"
      :aria-label="`Move ${tickerDraft || 'candidate'} down`"
      @click="emit('move', rowId, 1)"
      >↓</Button
    >
    <Button
      type="button"
      variant="destructive"
      size="sm"
      :aria-label="`Remove ${tickerDraft || 'candidate'}`"
      @click="emit('remove', rowId)"
      >Remove</Button
    >
  </div>
</template>
<script setup lang="ts">
import { ref, watch } from 'vue';
import type { AllowedSecurityInput } from '@/types/api';
import { parseSafeWholeInteger } from '@/pages/policy-form';
import { Button } from '@/components/ui/button';
import { Checkbox } from '@/components/ui/checkbox';
import { Field, FieldLabel } from '@/components/ui/field';
import { Input } from '@/components/ui/input';
const props = defineProps<{
  security: AllowedSecurityInput;
  rowId: string;
  rowIndex: number;
  candidateCount: number;
  sectionId: string;
}>();
const emit = defineEmits<{
  update: [id: string, patch: Partial<AllowedSecurityInput>];
  move: [id: string, direction: -1 | 1];
  remove: [id: string];
}>();
const priorityDraft = ref(String(props.security.priority));
const tickerDraft = ref(props.security.ticker);
watch(
  () => props.security.ticker,
  (ticker) => {
    tickerDraft.value = ticker;
  },
);
const priorityError = ref('');
watch(
  () => props.security.priority,
  (priority) => {
    priorityDraft.value = String(priority);
    priorityError.value = '';
  },
);
function controlId(field: string): string {
  return `${props.sectionId}-candidate-${props.rowIndex}-${field}`;
}
function updateTickerDraft(value: unknown): void {
  tickerDraft.value = (
    typeof value === 'string' || typeof value === 'number' ? String(value) : ''
  ).toUpperCase();
}
function commitTicker(): void {
  if (tickerDraft.value !== props.security.ticker) {
    emit('update', props.rowId, { ticker: tickerDraft.value });
  }
}
function blurTickerOnEnter(event: KeyboardEvent): void {
  (event.currentTarget as HTMLInputElement).blur();
}
function updatePriorityDraft(value: unknown): void {
  priorityDraft.value = typeof value === 'string' || typeof value === 'number' ? String(value) : '';
  priorityError.value = '';
}
function commitPriority(): void {
  const priority = parseSafeWholeInteger(priorityDraft.value);
  if (priority === null || priority < 0) {
    priorityDraft.value = String(props.security.priority);
    priorityError.value = 'Enter a nonnegative whole-number priority.';
    return;
  }
  priorityError.value = '';
  if (priority !== props.security.priority) emit('update', props.rowId, { priority });
}
function blurPriorityOnEnter(event: KeyboardEvent): void {
  (event.currentTarget as HTMLInputElement).blur();
}
</script>
