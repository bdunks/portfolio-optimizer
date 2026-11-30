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
        'rounded-none border-0 bg-transparent py-2 shadow-none focus-visible:outline-none disabled:bg-transparent dark:disabled:bg-transparent flex-1 resize-none',
        props.class,
      )
    "
    @update:model-value="emits('update:modelValue', $event)"
  />
</template>
