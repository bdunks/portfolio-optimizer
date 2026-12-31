<script setup lang="ts">
import { useTemplateRef } from 'vue';
import { ChevronDown } from '@lucide/vue';
import { Button } from '@/components/ui/button';
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuGroup,
  DropdownMenuItem,
  DropdownMenuTrigger,
} from '@/components/ui/dropdown-menu';
import { syncChoices, type SyncChoice } from './overview-sync-choice';

const props = defineProps<{
  choice: SyncChoice;
  label: string;
  pending: boolean;
  checking: boolean;
  first?: boolean;
}>();

defineEmits<{ run: [choice: SyncChoice]; select: [choice: SyncChoice] }>();

const group = useTemplateRef<HTMLElement>('group');

function restoreFocus(event: Event): void {
  if (!props.pending && !props.checking) return;
  // The menu trigger cannot receive focus while the requested update is running.
  event.preventDefault();
  group.value?.querySelector('button')?.focus();
}
</script>

<template>
  <div ref="group" role="group" aria-label="Portfolio updates" class="inline-flex shrink-0">
    <Button
      type="button"
      variant="outline"
      class="rounded-e-none @max-[680px]:min-h-11"
      :data-first-sync="first || undefined"
      :aria-disabled="pending"
      :aria-busy="pending"
      @click="$emit('run', choice)"
    >
      {{ label }}
    </Button>
    <DropdownMenu>
      <DropdownMenuTrigger as-child :disabled="pending || checking">
        <Button
          type="button"
          variant="outline"
          size="icon"
          class="rounded-s-none border-s-0 @max-[680px]:min-h-11"
          aria-label="Choose sync action"
        >
          <ChevronDown aria-hidden="true" data-icon="inline-end" />
        </Button>
      </DropdownMenuTrigger>
      <DropdownMenuContent align="end" @close-auto-focus="restoreFocus">
        <DropdownMenuGroup>
          <DropdownMenuItem
            v-for="(name, value) in syncChoices"
            :key="value"
            @select="$emit('select', value)"
          >
            {{ name }}
          </DropdownMenuItem>
        </DropdownMenuGroup>
      </DropdownMenuContent>
    </DropdownMenu>
  </div>
</template>
