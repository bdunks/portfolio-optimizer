<script setup lang="ts">
import { computed, ref, watch } from 'vue';
import {
  DialogRoot as Dialog,
  DialogTrigger,
  DialogClose,
  DialogContent,
  DialogDescription,
  DialogOverlay,
  DialogPortal,
  DialogTitle,
} from 'reka-ui';
import { Button } from '@/components/ui/button';
import { Input } from '@/components/ui/input';

const props = defineProps<{
  sleeveName: string;
  tickers: string[];
  restrictedTickers: ReadonlySet<string>;
}>();
const emit = defineEmits<{ 'update:tickers': [tickers: string[]] }>();
const open = ref(false);
const form = ref<HTMLFormElement>();
const draft = ref<string[]>([]);
const tickerInput = ref('');
const title = computed(() => `Replacement ETFs for ${props.sleeveName}`);
watch(open, (value) => {
  if (value) {
    draft.value = [...props.tickers];
    tickerInput.value = '';
  }
});
function add(): void {
  const ticker = tickerInput.value.trim().toUpperCase();
  if (!ticker || draft.value.includes(ticker)) return;
  draft.value.push(ticker);
  emit('update:tickers', [...draft.value]);
  tickerInput.value = '';
}
function remove(index: number): void {
  draft.value.splice(index, 1);
  emit('update:tickers', [...draft.value]);
  form.value?.querySelector<HTMLInputElement>('input')?.focus();
}
function move(index: number, amount: -1 | 1): void {
  const target = index + amount;
  if (target < 0 || target >= draft.value.length) return;
  const current = draft.value[index];
  const next = draft.value[target];
  if (current === undefined || next === undefined) return;
  draft.value[index] = next;
  draft.value[target] = current;
  emit('update:tickers', [...draft.value]);
}
</script>

<template>
  <Dialog v-model:open="open">
    <DialogTrigger as-child><slot /></DialogTrigger>
    <DialogPortal>
      <DialogOverlay class="tw:fixed tw:inset-0 tw:z-50 tw:bg-black/50" />
      <DialogContent
        class="tw:fixed tw:left-1/2 tw:top-1/2 tw:z-50 tw:flex tw:max-h-[85vh] tw:w-[min(92vw,34rem)] tw:-translate-x-1/2 tw:-translate-y-1/2 tw:flex-col tw:gap-4 tw:overflow-y-auto tw:rounded-lg tw:border tw:bg-background tw:p-6 tw:shadow-lg"
      >
        <header class="tw:grid tw:gap-1">
          <DialogTitle class="tw:text-lg tw:font-semibold">{{ title }}</DialogTitle>
          <DialogDescription class="tw:text-sm tw:text-muted-foreground">
            Distinct approved ETFs are user-configured candidate substitutes, not automatic
            wash-sale safe harbors; same-ticker acquisitions remain restricted under wash-sale
            rules.
          </DialogDescription>
        </header>
        <form ref="form" class="tw:flex tw:gap-2" @submit.prevent="add">
          <Input
            v-model="tickerInput"
            :aria-label="`ETF ticker for ${sleeveName}`"
            autocomplete="off"
          />
          <Button type="submit">Add ETF ticker</Button>
        </form>
        <ul class="tw:grid tw:gap-2" :aria-label="`Candidates for ${sleeveName}`">
          <li
            v-for="(ticker, index) in draft"
            :key="ticker"
            class="tw:flex tw:items-center tw:gap-2"
          >
            <span class="tw:flex-1">{{ ticker }}</span>
            <span
              v-if="restrictedTickers.has(ticker.trim().toUpperCase())"
              role="status"
              class="tw:text-sm tw:text-destructive"
            >
              Currently wash-sale restricted
            </span>
            <Button
              type="button"
              variant="outline"
              :aria-label="`Move ${ticker} up`"
              :disabled="index === 0"
              @click="move(index, -1)"
              >Up</Button
            >
            <Button
              type="button"
              variant="outline"
              :aria-label="`Move ${ticker} down`"
              :disabled="index === draft.length - 1"
              @click="move(index, 1)"
              >Down</Button
            >
            <Button
              type="button"
              variant="outline"
              :aria-label="`Remove ${ticker}`"
              @click="remove(index)"
              >Remove</Button
            >
          </li>
        </ul>
        <footer class="tw:flex tw:justify-end">
          <DialogClose as-child><Button type="button" variant="outline">Close</Button></DialogClose>
        </footer>
      </DialogContent>
    </DialogPortal>
  </Dialog>
</template>
