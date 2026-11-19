<script setup lang="ts">
import type { HTMLAttributes } from 'vue';
import { cn } from 'cn';
import { omitUndefinedProps } from '@/components/ui/props';
import { Textarea } from '@/components/ui/textarea';

const props = defineProps<{
  defaultValue?: string | number;
  modelValue?: string | number;
  class?: HTMLAttributes['class'];
}>();

const emits = defineEmits<{
  (e: 'update:modelValue', payload: string | number): void;
}>();
</script>

<template>
  <Textarea
    data-slot="input-group-control"
    v-bind="omitUndefinedProps({ defaultValue: props.defaultValue, modelValue: props.modelValue })"
    :class="
      cn(
        'tw:rounded-none tw:border-0 tw:bg-transparent tw:py-2 tw:shadow-none tw:ring-0 tw:focus-visible:ring-0 tw:disabled:bg-transparent tw:aria-invalid:ring-0 tw:dark:bg-transparent tw:dark:disabled:bg-transparent tw:flex-1 tw:resize-none',
        props.class,
      )
    "
    @update:model-value="emits('update:modelValue', $event)"
  />
</template>
