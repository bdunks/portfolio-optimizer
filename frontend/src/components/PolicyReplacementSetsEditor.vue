<script setup lang="ts">
import { computed, nextTick, ref } from 'vue';
import { Button } from '@/components/ui/button';
import { Field, FieldError, FieldLabel } from '@/components/ui/field';
import { Input } from '@/components/ui/input';
import {
  normalizePolicyTicker,
  policySleeveControlId,
  type EditableSleeve,
  type PolicyValidationErrorResponse,
} from '@/pages/policy-form';
import type { WashRestrictionResponse } from '@/types/api';
import { formatCalendarDate } from '@/utils/date-display';

const props = defineProps<{
  sleeve: EditableSleeve;
  sleeves: readonly EditableSleeve[];
  washRestrictions: readonly WashRestrictionResponse[];
  issues: readonly PolicyValidationErrorResponse[];
}>();
const emit = defineEmits<{ 'update:tickers': [tickers: string[]] }>();
const tickerInput = ref('');
const inputError = ref('');
const controlId = (field: string) => policySleeveControlId(props.sleeve.sleeve_key, field);
const inputId = computed(() => controlId('etfs'));
const sleeveName = computed(() => props.sleeve.display_name.trim() || 'Unnamed sleeve');

const rows = computed(() =>
  props.sleeve.etfs.map((ticker, index) => ({
    ticker,
    errors: issuesAt(index),
    restrictions: props.washRestrictions
      .filter((row) => normalizePolicyTicker(row.ticker) === normalizePolicyTicker(ticker))
      .map(restrictionDates),
  })),
);

function restrictionDates(row: WashRestrictionResponse) {
  const sale = formatCalendarDate(row.loss_sale_date);
  const next = formatCalendarDate(row.next_eligible_purchase_date);
  const day = 86_400_000;
  const saleTime = Date.parse(`${sale}T00:00:00Z`);
  // Display the inclusive through-day only if both API dates agree with the calendar-day rule.
  const through =
    Date.parse(`${next}T00:00:00Z`) - saleTime === 31 * day
      ? new Date(saleTime + 30 * day).toISOString().slice(0, 10)
      : null;
  return { sale, next, through };
}

function issuesAt(index: number): string[] {
  return props.issues
    .filter(
      ({ ticker }) =>
        props.sleeve.etfs.findIndex(
          (item) => normalizePolicyTicker(item) === normalizePolicyTicker(ticker ?? ''),
        ) === index,
    )
    .map(({ ticker, message }) => (ticker ? `${ticker}: ${message}` : message));
}

const inputIssues = computed(() => [inputError.value, ...issuesAt(-1)].filter(Boolean));

function add(event?: KeyboardEvent): void {
  if (event?.isComposing) return;
  event?.preventDefault();
  const ticker = normalizePolicyTicker(tickerInput.value);
  const existing = props.sleeves.find((sleeve) =>
    sleeve.etfs.some((item) => normalizePolicyTicker(item) === ticker),
  );
  const characters = [...ticker];
  if (
    !ticker ||
    characters.length > 32 ||
    characters.some(
      (char) => char === ',' || /\p{White_Space}/u.test(char) || char.charCodeAt(0) < 32,
    )
  ) {
    inputError.value =
      'Enter an ETF ticker of 1–32 characters without spaces, commas or control characters.';
  } else if (ticker === 'VB' || ticker === 'VXF') {
    inputError.value = `${ticker} is a protected completion fund. Choose another ETF.`;
  } else if (existing) {
    inputError.value = `${ticker} is already listed under ${existing.display_name.trim() || 'Unnamed sleeve'}. Each ticker can appear only once.`;
  } else {
    emit('update:tickers', [...props.sleeve.etfs, ticker]);
    tickerInput.value = '';
    inputError.value = '';
  }
  document.getElementById(inputId.value)?.focus();
}

async function remove(index: number): Promise<void> {
  emit(
    'update:tickers',
    props.sleeve.etfs.filter((_, rank) => rank !== index),
  );
  await nextTick();
  document.getElementById(inputId.value)?.focus();
}

async function move(index: number, amount: -1 | 1): Promise<void> {
  const target = index + amount;
  const next = [...props.sleeve.etfs];
  if (target < 0 || target >= next.length) return;
  [next[index], next[target]] = [next[target]!, next[index]!];
  emit('update:tickers', next);
  await nextTick();
  const repeat = target + amount >= 0 && target + amount < next.length;
  document.getElementById(controlId(`etf-${target}-${repeat ? amount : -amount}`))?.focus();
}
</script>

<template>
  <div class="etf-preference">
    <h3>ETF preference</h3>
    <ol v-if="rows.length" role="list" :aria-label="`ETF preference for ${sleeveName}`">
      <li v-for="({ ticker, restrictions, errors }, index) in rows" :key="index">
        <div
          :id="controlId(`etf-${index}`)"
          class="etf-row"
          :tabindex="errors.length ? -1 : undefined"
          :aria-describedby="errors.length ? controlId(`etf-${index}-error`) : undefined"
          :role="errors.length ? 'group' : undefined"
          :aria-label="errors.length ? `${ticker}, rank ${index + 1}` : undefined"
        >
          <div class="etf-name">
            <span class="etf-rank" aria-hidden="true">{{ index + 1 }}</span>
            <span class="sr-only">Rank {{ index + 1 }}: </span>{{ ticker }}
          </div>
          <div class="etf-actions">
            <Button
              v-for="direction in [-1, 1] as const"
              :id="controlId(`etf-${index}-${direction}`)"
              :key="direction"
              type="button"
              variant="outline"
              class="etf-button"
              :aria-label="`Move ${ticker} ${direction < 0 ? 'up' : 'down'}`"
              :disabled="index + direction < 0 || index + direction >= rows.length"
              @click="move(index, direction)"
              >{{ direction < 0 ? 'Up' : 'Down' }}</Button
            >
            <Button
              type="button"
              variant="link"
              class="etf-remove"
              :aria-label="`Remove ${ticker}`"
              @click="remove(index)"
              >Remove</Button
            >
          </div>
        </div>
        <p
          v-for="({ sale, next, through }, restriction) in restrictions"
          :key="restriction"
          class="etf-restriction"
          role="status"
        >
          <b>{{ ticker }} restricted.</b>
          <template v-if="through">
            Do not buy through <time :datetime="through">{{ through }}</time>. Eligible again
            <time :datetime="next">{{ next }}</time>.
          </template>
          <template v-else>
            Loss sale date: {{ sale }}. Reported next eligible date: {{ next }}.
          </template>
        </p>
        <FieldError :id="controlId(`etf-${index}-error`)" :errors="errors" class="etf-error" />
      </li>
    </ol>
    <p v-else class="etf-empty">No ETFs listed.</p>

    <Field class="etf-field" :data-invalid="inputIssues.length > 0 || undefined">
      <FieldLabel :for="inputId" class="etf-label">ETF ticker</FieldLabel>
      <div class="etf-add">
        <Input
          :id="inputId"
          :aria-label="`ETF ticker for ${sleeveName}`"
          :aria-invalid="inputIssues.length > 0 || undefined"
          :aria-describedby="inputIssues.length ? `${inputId}-error` : undefined"
          class="etf-input"
          :model-value="tickerInput"
          autocapitalize="characters"
          autocomplete="off"
          :spellcheck="false"
          @update:model-value="
            (value) => {
              tickerInput = String(value);
              inputError = '';
            }
          "
          @keydown.enter="add"
        />
        <Button type="button" variant="outline" class="etf-button" @click="add()">Add ETF</Button>
      </div>
      <FieldError :id="`${inputId}-error`" :errors="inputIssues" class="etf-error" />
    </Field>
    <p class="hint">
      Only a wash-sale restriction moves a lower-ranked ETF up. A missing price doesn’t change the
      order.
    </p>
    <p class="hint">Listing two ETFs as substitutes doesn’t guarantee a wash sale is avoided.</p>
  </div>
</template>

<style scoped>
.etf-preference {
  min-width: 0;
  overflow-wrap: anywhere;
}
.etf-preference h3 {
  margin: 0;
  font-weight: 600;
}
.etf-preference ol {
  margin: 8px 0 0;
  padding: 0;
  list-style: none;
}
.etf-preference li + li {
  margin-top: 8px;
}
.etf-row,
.etf-actions,
.etf-add {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
}
.etf-row {
  justify-content: space-between;
  gap: 4px 12px;
}
.etf-row:focus-visible {
  outline: 2px solid var(--ring);
  outline-offset: 3px;
}
.etf-actions {
  gap: 6px;
}
.etf-name {
  min-width: 0;
  flex: 1 1 4em;
  font-weight: 500;
}
.etf-rank {
  margin-inline-end: 4px;
  color: var(--muted-foreground);
  font-size: 0.75rem;
}
.etf-button,
.etf-remove {
  min-height: 34px;
  height: auto;
  border-radius: 6px;
  font-weight: 550;
}
.etf-button {
  padding: 5px 10px;
  font-size: 0.8125rem;
  background: var(--card);
}
.etf-button:disabled {
  opacity: 1;
  background: var(--muted);
  border-color: var(--border);
  color: var(--muted-foreground);
}
.etf-remove {
  min-height: 36px;
  color: var(--negative);
  padding: 0;
}
.etf-restriction {
  border-inline-start: 3px solid currentColor;
  padding-inline-start: 10px;
  margin-block: 4px 10px;
  color: var(--warning);
  line-height: 1.45;
  font-size: 0.8125rem;
}
.etf-restriction time {
  white-space: nowrap;
}
.etf-field {
  margin-top: 12px;
  color: var(--foreground);
  gap: 0;
}
.etf-label {
  margin-bottom: 5px;
  font-weight: 550;
  line-height: 1.43;
}
.etf-add {
  gap: 8px;
}
.etf-input {
  flex: 1;
  min-width: 92px;
  height: 36px;
  border-radius: 6px;
  padding-inline: 10px;
  font-size: 0.875rem;
  background: var(--card);
}
.etf-error,
.etf-empty,
.hint {
  font-size: 0.8125rem;
  line-height: 1.385;
}
.etf-error {
  margin-top: 4px;
  color: var(--negative);
}
.etf-empty,
.hint {
  color: var(--muted-foreground);
}
.hint {
  margin-top: 5px;
  max-width: 74ch;
}
@container policy (width <= 705px) {
  .etf-input,
  .etf-button,
  .etf-remove {
    min-height: 44px;
  }
  .etf-input {
    font-size: 1rem;
  }
  .etf-row {
    gap: 4px;
  }
}
@container policy (width <= 372px) {
  .etf-button {
    padding-inline: 7px;
  }
}
</style>
