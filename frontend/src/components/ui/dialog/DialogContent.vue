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
      class="tw:fixed tw:inset-0 tw:z-50 tw:bg-black/50 tw:data-open:animate-in tw:data-open:fade-in-0 tw:data-closed:animate-out tw:data-closed:fade-out-0"
    />
    <RekaDialogContent
      data-slot="dialog-content"
      :class="
        cn(
          'tw:bg-popover tw:text-popover-foreground tw:fixed tw:top-1/2 tw:left-1/2 tw:z-50 tw:grid tw:w-[calc(100%-2rem)] tw:max-w-2xl tw:-translate-x-1/2 tw:-translate-y-1/2 tw:gap-4 tw:rounded-lg tw:border tw:p-6 tw:shadow-lg tw:duration-200 tw:data-open:animate-in tw:data-open:fade-in-0 tw:data-open:zoom-in-95 tw:data-closed:animate-out tw:data-closed:fade-out-0 tw:data-closed:zoom-out-95 tw:max-h-[calc(100dvh-2rem)] tw:overflow-y-auto',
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
          class="tw:absolute tw:top-3 tw:right-3"
          aria-label="Close dialog"
          >×</Button
        >
      </DialogClose>
    </RekaDialogContent>
  </DialogPortal>
</template>
