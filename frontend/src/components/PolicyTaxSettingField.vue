<template>
  <UiField :data-invalid="errors.length ? 'true' : undefined">
    <FieldLabel :for="inputId">
      {{ label }}
    </FieldLabel>
    <InputGroup>
      <InputGroupAddon v-if="prefix" align="inline-start">
        <InputGroupText>{{ prefix }}</InputGroupText>
      </InputGroupAddon>
      <InputGroupInput
        :disabled="disabled"
        class="text-sm tabular-nums"
        :id="inputId"
        :model-value="modelValue"
        :inputmode="inputmode"
        v-bind="placeholder === undefined ? {} : { placeholder }"
        :aria-invalid="errors.length ? 'true' : undefined"
        :aria-describedby="errors.length ? errorId : undefined"
        @update:model-value="$emit('update:modelValue', String($event ?? ''))"
        @blur="$emit('blur')"
      />
      <InputGroupAddon align="inline-end">
        <InputGroupText v-if="suffix">{{ suffix }}</InputGroupText>
        <Tooltip>
          <TooltipTrigger as-child>
            <InputGroupButton size="icon-xs" :aria-label="`Help for ${label}`">
              <CircleHelp aria-hidden="true" />
            </InputGroupButton>
          </TooltipTrigger>
          <TooltipContent>
            {{ help }}
          </TooltipContent>
        </Tooltip>
      </InputGroupAddon>
    </InputGroup>
    <FieldError v-if="errors.length" :id="errorId" :errors="[...errors]" />
  </UiField>
</template>

<script setup lang="ts">
import { CircleHelp } from '@lucide/vue';
import { FieldError, FieldLabel, Field as UiField } from '@/components/ui/field';
import {
  InputGroup,
  InputGroupAddon,
  InputGroupButton,
  InputGroupInput,
  InputGroupText,
} from '@/components/ui/input-group';
import { Tooltip, TooltipContent, TooltipTrigger } from '@/components/ui/tooltip';

defineProps<{
  inputId: string;
  errorId: string;
  label: string;
  modelValue: string;
  inputmode: 'decimal' | 'numeric';
  disabled?: boolean;
  placeholder?: string;
  prefix?: string;
  suffix?: string;
  help: string;
  errors: ReadonlyArray<string | { message: string | undefined }>;
}>();

defineEmits<{
  'update:modelValue': [value: string];
  blur: [];
}>();
</script>
