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
        'rounded-none border-0 bg-transparent py-2 shadow-none ring-0 focus-visible:ring-0 disabled:bg-transparent aria-invalid:ring-0 dark:bg-transparent dark:disabled:bg-transparent flex-1 resize-none',
        props.class,
      )
    "
    @update:model-value="emits('update:modelValue', $event)"
  />
</template>
