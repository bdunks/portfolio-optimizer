<script setup lang="ts">
import type { HTMLAttributes } from 'vue';
import { cn } from 'cn';
import { Input } from '@/components/ui/input';
import { omitUndefinedProps } from '@/components/ui/props';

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
  <Input
    data-slot="input-group-control"
    v-bind="omitUndefinedProps({ defaultValue: props.defaultValue, modelValue: props.modelValue })"
    :class="
      cn(
        'rounded-none border-0 bg-transparent shadow-none focus-visible:outline-none disabled:bg-transparent dark:disabled:bg-transparent flex-1',
        props.class,
      )
    "
    @update:model-value="emits('update:modelValue', $event)"
  />
</template>
