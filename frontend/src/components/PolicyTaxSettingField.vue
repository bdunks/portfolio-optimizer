<template>
  <div class="setting-field">
    <component
      :is="readOnly ? 'span' : 'label'"
      :for="readOnly ? undefined : inputId"
      :class="term ? 'sr-only' : 'setting-label'"
    >
      {{ label
      }}<span v-if="!term && !readOnly" class="sr-only"> ({{ unit === '$' ? 'USD' : '%' }})</span>
    </component>
    <span v-if="term" class="term-label" aria-hidden="true">{{ term }}</span>
    <div v-if="readOnly" :id="inputId" class="read-value" tabindex="-1">
      {{
        modelValue == null
          ? 'Unavailable'
          : formatted
            ? `${formatted}${unit === '%' ? '%' : ''}`
            : placeholder
      }}
    </div>
    <div v-else class="setting-input" :class="{ invalid: errors.length }">
      <span v-if="unit === '$'" class="unit focus-unit" aria-hidden="true">$</span>
      <div class="setting-value" :class="{ 'has-display': formatted }">
        <input
          :id="inputId"
          type="text"
          inputmode="decimal"
          autocomplete="off"
          :value="modelValue?.trim() ? modelValue : ''"
          :placeholder="placeholder"
          :aria-invalid="errors.length ? 'true' : undefined"
          :aria-describedby="
            [errors.length ? errorId : '', describedBy].filter(Boolean).join(' ') || undefined
          "
          @input="updateValue"
        />
        <!-- Keep the native input exact even while its presentation is formatted. -->
        <span v-if="formatted" class="formatted-value" aria-hidden="true">{{ formatted }}</span>
      </div>
      <span
        v-if="unit === '%'"
        class="unit"
        :class="{ 'focus-unit': !formatted }"
        aria-hidden="true"
        >%</span
      >
    </div>
    <p v-if="errors.length" :id="errorId" class="field-error">
      {{ errors.join(' ') }}
    </p>
  </div>
</template>

<script setup lang="ts">
import { computed } from 'vue';
import { formatPolicySettingValue } from '@/pages/policy-form';

const props = defineProps<{
  inputId: string;
  label: string;
  modelValue: string | null;
  unit: '$' | '%';
  signed?: boolean;
  term?: string;
  readOnly?: boolean;
  placeholder?: string | undefined;
  describedBy?: string;
  errors: readonly string[];
}>();

const emit = defineEmits<{ 'update:modelValue': [value: string] }>();
const errorId = computed(() => `${props.inputId}-error`);
const formatted = computed(() =>
  formatPolicySettingValue(props.modelValue ?? '', props.unit, props.signed),
);

function updateValue(event: Event) {
  const input = event.target as HTMLInputElement;
  // The draft may already be blank, so Vue may not patch the native value.
  if (input.value && !input.value.trim()) input.value = '';
  emit('update:modelValue', input.value);
}
</script>

<style scoped>
.setting-field {
  min-width: 0;
}
.setting-label {
  display: block;
  margin-bottom: 5px;
  font-weight: 550;
}
.term-label {
  display: none;
}
.setting-input {
  display: flex;
  align-items: center;
  gap: 5px;
  min-width: 0;
  border: 1px solid var(--input);
  border-radius: 6px;
  padding-inline: 10px;
}
.setting-input:focus-within {
  outline: 2px solid var(--ring);
  outline-offset: 2px;
}
.setting-input.invalid {
  border-color: var(--negative);
}
.setting-input input {
  display: block;
  width: 100%;
  min-width: 0;
  height: 34px;
  padding-block: 4px;
  text-align: right;
  font-variant-numeric: tabular-nums;
  outline: none;
}
.setting-value {
  flex: 1;
  min-width: 0;
  position: relative;
}
.formatted-value {
  position: absolute;
  inset: 0;
  align-content: center;
  text-align: right;
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
  pointer-events: none;
  font-variant-numeric: tabular-nums;
}
.setting-input:not(:focus-within) .has-display input {
  opacity: 0;
}
.setting-input:not(:focus-within) .focus-unit,
.setting-input:focus-within .formatted-value {
  display: none;
}
.unit,
.term-label,
.field-error {
  color: var(--muted-foreground);
  font-size: 0.8125rem;
  line-height: 18px;
}
.setting-input input::placeholder {
  color: var(--muted-foreground);
  opacity: 1;
}
.field-error {
  margin-top: 4px;
  color: var(--negative);
}
.read-value {
  border-bottom: 1px solid var(--border);
  padding-block: 7px;
  text-align: right;
  font-weight: 550;
  font-variant-numeric: tabular-nums;
}
.term-label + .read-value {
  border: none;
  padding-block: 0;
}
@container policy (width <= 705px) {
  .term-label {
    display: block;
    margin-bottom: 4px;
  }
  .setting-input input {
    height: 42px;
  }
  .setting-input input,
  .formatted-value {
    font-size: 1rem;
  }
  .term-label + .setting-input input::placeholder {
    font-size: 0.8125rem;
  }
}
@container policy (width <= 370px) {
  .term-label + .setting-input {
    padding-inline: 5px;
  }
}
</style>
