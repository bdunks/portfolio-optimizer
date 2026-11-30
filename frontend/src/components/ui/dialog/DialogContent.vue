<script setup lang="ts">
import type { DialogContentEmits, DialogContentProps } from 'reka-ui';
import type { HTMLAttributes } from 'vue';
import { reactiveOmit } from '@vueuse/core';
import { cn } from 'cn';
import {
  DialogClose,
  DialogContent as RekaDialogContent,
  DialogOverlay,
  DialogPortal,
  useForwardPropsEmits,
} from 'reka-ui';
import { Button } from '@/components/ui/button';
import { omitUndefinedProps } from '@/components/ui/props';

interface Props extends DialogContentProps {
  class?: HTMLAttributes['class'];
  showCloseButton?: boolean;
}

const props = withDefaults(defineProps<Props>(), { showCloseButton: true });
const emits = defineEmits<DialogContentEmits>();
const delegatedProps = reactiveOmit(props, 'class', 'showCloseButton');
const forwarded = useForwardPropsEmits(delegatedProps, emits);
</script>

<template>
  <DialogPortal>
    <DialogOverlay
      class="fixed inset-0 z-50 bg-overlay-scrim/50 data-open:animate-in data-open:fade-in-0 data-closed:animate-out data-closed:fade-out-0"
    />
    <RekaDialogContent
      data-slot="dialog-content"
      :class="
        cn(
          'bg-popover text-popover-foreground fixed top-1/2 left-1/2 z-50 grid w-[calc(100%-2rem)] max-w-2xl -translate-x-1/2 -translate-y-1/2 gap-4 rounded-lg border p-6 shadow-lg duration-200 data-open:animate-in data-open:fade-in-0 data-open:zoom-in-95 data-closed:animate-out data-closed:fade-out-0 data-closed:zoom-out-95 max-h-[calc(100dvh-2rem)] overflow-y-auto',
          props.class,
        )
      "
      v-bind="omitUndefinedProps({ ...$attrs, ...forwarded })"
    >
      <slot />
      <DialogClose v-if="showCloseButton" data-slot="dialog-close" as-child>
        <Button
          variant="ghost"
          size="icon-sm"
          class="absolute top-3 right-3"
          aria-label="Close dialog"
          >×</Button
        >
      </DialogClose>
    </RekaDialogContent>
  </DialogPortal>
</template>
