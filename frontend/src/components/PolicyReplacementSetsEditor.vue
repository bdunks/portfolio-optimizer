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

const tickerInput = ref('');
const title = computed(() => `Replacement ETFs for ${props.sleeveName}`);
watch(open, (value) => {
  if (value) tickerInput.value = '';
});
function add(): void {
  const ticker = tickerInput.value.trim().toUpperCase();
  if (!ticker || props.tickers.includes(ticker)) return;
  emit('update:tickers', [...props.tickers, ticker]);
  tickerInput.value = '';
}
function remove(index: number): void {
  emit(
    'update:tickers',
    props.tickers.filter((_, itemIndex) => itemIndex !== index),
  );
  form.value?.querySelector<HTMLInputElement>('input')?.focus();
}
function move(index: number, amount: -1 | 1): void {
  const target = index + amount;
  if (target < 0 || target >= props.tickers.length) return;
  const next = [...props.tickers];
  [next[index], next[target]] = [next[target]!, next[index]!];
  emit('update:tickers', next);
}
</script>

<template>
  <Dialog v-model:open="open">
    <DialogTrigger as-child><slot /></DialogTrigger>
    <DialogPortal>
      <DialogOverlay class="fixed inset-0 z-50 bg-overlay-scrim/50" />
      <DialogContent
        class="fixed left-1/2 top-1/2 z-50 flex max-h-[85vh] w-[min(92vw,34rem)] -translate-x-1/2 -translate-y-1/2 flex-col gap-4 overflow-y-auto rounded-lg border bg-background p-6 shadow-lg"
      >
        <header class="grid gap-1">
          <DialogTitle class="text-lg font-semibold">{{ title }}</DialogTitle>
          <DialogDescription class="text-sm text-muted-foreground">
            Distinct approved ETFs are user-configured candidate substitutes, not automatic
            wash-sale safe harbors; same-ticker acquisitions remain restricted under wash-sale
            rules.
          </DialogDescription>
        </header>
        <form ref="form" class="flex flex-wrap gap-2" @submit.prevent="add">
          <Input
            class="min-w-0 flex-1"
            v-model="tickerInput"
            :aria-label="`ETF ticker for ${sleeveName}`"
            autocomplete="off"
          />
          <Button type="submit">Add ETF ticker</Button>
        </form>
        <ul class="grid gap-2" :aria-label="`Candidates for ${sleeveName}`">
          <li
            v-for="(ticker, index) in props.tickers"
            :key="ticker"
            class="flex flex-wrap items-center gap-2 rounded-md border bg-muted/20 p-2"
          >
            <span class="flex-1">{{ ticker }}</span>
            <span
              v-if="restrictedTickers.has(ticker.trim().toUpperCase())"
              role="status"
              class="text-sm text-warning"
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
              :disabled="index === props.tickers.length - 1"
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
        <footer class="flex justify-end">
          <DialogClose as-child><Button type="button" variant="outline">Close</Button></DialogClose>
        </footer>
      </DialogContent>
    </DialogPortal>
  </Dialog>
</template>
