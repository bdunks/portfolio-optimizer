<script setup lang="ts">
import type { InputGroupButtonProps } from '.';
import { cn } from 'cn';
import { Button } from '@/components/ui/button';
import { omitUndefinedProps } from '@/components/ui/props';
import { inputGroupButtonVariants } from '.';

const props = withDefaults(defineProps<InputGroupButtonProps>(), {
  size: 'xs',
  variant: 'ghost',
});
</script>

<template>
  <Button
    type="button"
    v-bind="omitUndefinedProps({ variant: props.variant, size: props.size })"
    :data-size="props.size"
    :class="cn(inputGroupButtonVariants({ size: props.size }), props.class)"
  >
    <slot />
  </Button>
</template>
