<template>
  <div class="policy-settings">
    <section class="settings-block" aria-labelledby="policy-stock-title">
      <div class="settings-heading">
        <h2 id="policy-stock-title">Stock sales and limits</h2>
        <a
          href="#policy-transition"
          class="text-action transition-jump"
          @click.prevent="emit('jump-transition')"
        >
          {{ transitionStatus }} <span aria-hidden="true">↓</span>
        </a>
      </div>
      <div class="settings-grid stock-grid">
        <fieldset>
          <legend>Individual stocks</legend>
          <div class="stock-options">
            <label v-for="choice in exitChoices" :key="choice.value">
              <input
                :id="
                  choice.value === 'hold'
                    ? 'policy-setting-stock_exit'
                    : 'policy-setting-stock-exit-full'
                "
                type="radio"
                class="dark:[color-scheme:dark]"
                name="stock_exit"
                :value="choice.value"
                :checked="(settings.stock_exit ?? 'hold') === choice.value"
                :aria-invalid="fieldErrors('stock_exit').length ? 'true' : undefined"
                :aria-describedby="
                  fieldErrors('stock_exit').length
                    ? 'stock-exit-hint stock-exit-error'
                    : 'stock-exit-hint'
                "
                @change="emit('change-setting', 'stock_exit', choice.value)"
              />
              {{ choice.label }}
            </label>
          </div>
          <p id="stock-exit-hint" class="hint">
            {{
              settings.stock_exit === 'full'
                ? 'Target zero stocks over time, not necessarily in one plan.'
                : 'No individual stock sales. ETF targets don’t change this.'
            }}
          </p>
          <p
            v-if="fieldErrors('stock_exit').length"
            id="stock-exit-error"
            class="hint text-negative!"
          >
            {{ fieldErrors('stock_exit').join(' ') }}
          </p>
        </fieldset>
        <div v-for="field in ceilingFields" :key="field.name">
          <PolicyTaxSettingField
            v-bind="fieldProps(field.name)"
            :label="field.label"
            unit="$"
            placeholder="Uncapped"
            :described-by="`${field.name}-hint`"
            :model-value="settings[field.name] ?? ''"
            @update:model-value="emit('change-setting', field.name, $event)"
          />
          <p :id="`${field.name}-hint`" class="hint">{{ field.hint }}</p>
        </div>
      </div>
      <dl class="sale-rules">
        <div>
          <dt>Plan limits</dt>
          <dd>
            Leave either field blank for no cap. A $0.00 gross gain limit rules out sales at a gain.
            {{ verifiedLock ? 'Shared limits also apply across plans.' : '' }}
          </dd>
        </div>
        <div v-if="settings.stock_exit === 'full'">
          <dt>Stock sales at a gain</dt>
          <dd>
            {{
              retirementMinimum
                ? `Sell at least ${retirementMinimum} more stock than the best validated no-gain plan on the same inputs. A positive smaller increase qualifies only if it finishes the exit.`
                : 'The minimum extra stock retirement is unavailable.'
            }}
            No valid comparison means no stock sales at a gain.
          </dd>
        </div>
        <div>
          <dt>{{ limits?.benchmark ? `${limits.benchmark} comparison` : 'Stock comparison' }}</dt>
          <dd>
            {{ limits?.benchmark ? 'Guides which stocks to trim. ' : ''
            }}{{
              limits?.benchmark && tickerWarning && sectorWarning
                ? `An absolute gap that widens beyond ${tickerWarning} pp per stock or ${sectorWarning} pp per sector triggers a warning, not a block.`
                : 'Benchmark or warning thresholds unavailable. These warnings do not block sales.'
            }}
          </dd>
        </div>
        <div>
          <dt>Always held</dt>
          <dd>
            Completion funds such as VB and VXF, and strategic ETF lots at a gain or breakeven, even
            at a zero target.
          </dd>
        </div>
      </dl>
      <details>
        <summary class="text-action">
          <ChevronRight aria-hidden="true" /> How do the two limits interact?
        </summary>
        <p>
          A $500.00 gain and a $500.00 loss still use $500.00 of the gross gain limit. If modeled
          tax is unchanged, they use $0.00 of the added tax limit. Both limits must be met.
        </p>
      </details>
    </section>

    <section
      id="policy-tax-settings"
      tabindex="-1"
      class="settings-block"
      aria-labelledby="policy-tax-title"
    >
      <div class="settings-heading">
        <h2 id="policy-tax-title">Tax facts</h2>
        <span v-if="verifiedLock" class="small"
          >Locked{{ lockedYear == null ? '' : ` · ${lockedYear} transition` }}</span
        >
      </div>
      <p v-if="unmatchedErrors.length" class="lock-note text-negative!" role="alert">
        {{ unmatchedErrors.join(' ') }}
      </p>
      <p v-if="taxFactsUnverified" class="lock-note" role="status">
        Tax facts are not editable until transition status is confirmed. Other policy settings
        remain editable.
      </p>
      <p v-else-if="verifiedLock" class="lock-note">
        Finish the transition to edit these facts. Pausing keeps them locked.
      </p>
      <p v-if="lockedDraftConflict" class="lock-note draft-warning" role="status">
        Your unsaved tax edits are kept and are not shown below.
        {{
          verifiedLock
            ? 'Finish the transition before saving tax changes.'
            : 'Refresh local evidence to check whether tax changes can be saved.'
        }}
      </p>
      <div class="tax-facts" :class="{ locked: readOnly }">
        <span class="fact-column">Actual amounts and rates</span>
        <span class="fact-column">Short-term</span>
        <span class="fact-column">Long-term</span>
        <template v-for="fact in facts" :key="fact.label">
          <span class="fact-label">{{ fact.label }}</span>
          <PolicyTaxSettingField
            v-for="{ name, term } in fact.terms"
            :key="name"
            v-bind="fieldProps(name)"
            :term="term"
            :label="`${term} ${fact.label.toLowerCase()} (${fact.unit === '%' ? '%' : 'USD'})`"
            :unit="fact.unit"
            :signed="fact.signed"
            :read-only="readOnly"
            :model-value="factValue(name)"
            :placeholder="fact.unit === '%' ? 'Not provided' : undefined"
            @update:model-value="emit('change-setting', name, $event)"
          />
        </template>
      </div>
      <p
        v-if="
          !readOnly ||
          (opening && (opening.short_term_tax_rate === null || opening.long_term_tax_rate === null))
        "
        class="small fact-help"
      >
        <template v-if="!readOnly">Enter rates from 0 to 100%. </template>
        Missing rates make tax estimates unavailable.<template v-if="!readOnly">
          Use a minus sign for realized losses.</template
        >
      </p>
      <div class="settings-grid retained">
        <PolicyTaxSettingField
          v-bind="fieldProps('target_retained_net_loss_usd')"
          label="Retained-loss target"
          unit="$"
          :read-only="readOnly"
          :model-value="factValue('target_retained_net_loss_usd')"
          @update:model-value="emit('change-setting', 'target_retained_net_loss_usd', $event)"
        />
        <p class="small">
          Limits how much loss earns discounted credit, not how much you can harvest. The model
          allows up to $3,000.00 against ordinary income and values carryforwards at half the
          long-term tax rate.
        </p>
      </div>
    </section>

    <section class="settings-block" aria-labelledby="policy-harvesting-title">
      <div class="settings-heading"><h2 id="policy-harvesting-title">ETF loss harvesting</h2></div>
      <div class="settings-grid">
        <PolicyTaxSettingField
          v-for="field in harvestFields"
          :key="field.name"
          v-bind="fieldProps(field.name)"
          :label="field.label"
          :unit="field.unit"
          :model-value="settings[field.name]"
          @update:model-value="emit('change-setting', field.name, $event)"
        />
      </div>
      <p class="small fact-help">
        Each ETF lot must meet both enabled minimums on the shares sold. Zero turns off only that
        minimum. Neither applies to individual stock exits.
      </p>
      <details>
        <summary class="text-action">
          <ChevronRight aria-hidden="true" /> When can an ETF be sold?
        </summary>
        <p>
          The loss must reduce modeled tax and pass wash-sale checks. A nonzero target also requires
          a funded replacement in the same sleeve using the highest eligible saved rank. At a zero
          target, a qualifying loss sale needs no replacement.
        </p>
      </details>
    </section>
  </div>
</template>

<script setup lang="ts">
import { computed } from 'vue';
import { ChevronRight } from '@lucide/vue';
import PolicyTaxSettingField from '@/components/PolicyTaxSettingField.vue';
import { formatPolicySettingValue } from '@/pages/policy-form';
import type { EditablePolicySettings, PolicyValidationErrorResponse } from '@/pages/policy-form';
import type { ManagedTransitionResponse, StockExitLimits } from '@/types/api';
import { lockedTaxSettings } from '@/utils/transition-display';
import {
  fractionToPercentString,
  isNonnegativePolicyDecimal,
  normalizeServerDecimalNotation,
} from '@/utils/exact-usd';

const props = defineProps<{
  settings: EditablePolicySettings;
  limits?: StockExitLimits | undefined;
  transition: ManagedTransitionResponse | null;
  taxFactsLocked: boolean;
  taxFactsUnverified: boolean;
  lockedDraftConflict: boolean;
  validationErrors: readonly PolicyValidationErrorResponse[];
}>();
const emit = defineEmits<{
  'change-setting': [key: keyof EditablePolicySettings, value: string];
  'jump-transition': [];
}>();
const verifiedLock = computed(() => props.transition?.tax_facts_locked === true);
const lockedYear = computed(() => props.transition?.provisional?.budget.tax_year);
const readOnly = computed(() => props.taxFactsLocked || props.taxFactsUnverified);
const opening = computed(() =>
  verifiedLock.value ? props.transition?.provisional?.budget.opening.tax : undefined,
);
const transitionStatus = computed(() => {
  switch (props.transition?.status) {
    case 'not_started':
      return 'Transition not started';
    case 'active':
      return 'Transition active';
    case 'paused':
      return 'Transition paused';
    case 'finished':
      return 'Transition finished';
    default:
      return 'Transition status unavailable';
  }
});
const exitChoices = [
  { value: 'hold', label: 'Hold' },
  { value: 'full', label: 'Exit all over time' },
] as const;
const ceilingFields = [
  {
    name: 'gain_budget_usd',
    label: 'Gross gains allowed',
    hint: 'Sum of positive gains by lot. Losses don’t reduce this amount.',
  },
  {
    name: 'max_incremental_tax_cost_usd',
    label: 'Maximum added tax',
    hint: 'At $0.00, gains can still qualify if modeled tax doesn’t rise.',
  },
] as const;
const harvestFields = [
  { name: 'min_tlh_loss_pct', label: 'Minimum loss as a share of sale value', unit: '%' },
  { name: 'min_tlh_loss_usd', label: 'Minimum loss per lot', unit: '$' },
] as const;
type TaxFact = (typeof lockedTaxSettings)[number];
const facts = [
  {
    label: 'Marginal tax rate',
    unit: '%',
    signed: false,
    terms: [
      { name: 'short_term_tax_rate', term: 'Short-term' },
      { name: 'long_term_tax_rate', term: 'Long-term' },
    ],
  },
  {
    label: 'Loss carryforward',
    unit: '$',
    signed: false,
    terms: [
      { name: 'st_loss_carryforward_usd', term: 'Short-term' },
      { name: 'lt_loss_carryforward_usd', term: 'Long-term' },
    ],
  },
  {
    label: 'Realized gain or loss this year',
    unit: '$',
    signed: true,
    terms: [
      { name: 'ytd_realized_st_usd', term: 'Short-term' },
      { name: 'ytd_realized_lt_usd', term: 'Long-term' },
    ],
  },
] as const;

function factValue(key: TaxFact): string | null {
  if (!readOnly.value) return props.settings[key] ?? '';
  if (!opening.value) return null;
  const value = opening.value[key];
  return key === 'short_term_tax_rate' || key === 'long_term_tax_rate'
    ? fractionToPercentString(value)
    : normalizeServerDecimalNotation(value ?? '');
}

const settingsErrors = computed(() =>
  props.validationErrors.filter((issue) => issue.section === 'settings'),
);
const knownFields = new Set<string>([
  'stock_exit',
  ...lockedTaxSettings,
  ...ceilingFields.map(({ name }) => name),
  ...harvestFields.map(({ name }) => name),
]);
const unmatchedErrors = computed(() =>
  settingsErrors.value
    .filter((issue) => !knownFields.has(issue.field))
    .map(({ message }) => message),
);
function fieldErrors(name: keyof EditablePolicySettings) {
  return [
    ...new Set(
      settingsErrors.value.filter((issue) => issue.field === name).map(({ message }) => message),
    ),
  ];
}
function fieldProps(name: keyof EditablePolicySettings) {
  return { inputId: `policy-setting-${name}`, errors: fieldErrors(name) };
}

function policyTerm(value: string | undefined): string {
  const raw = normalizeServerDecimalNotation(value ?? '').trim();
  return isNonnegativePolicyDecimal(raw) ? raw : '';
}
const retirementMinimum = computed(() =>
  formatPolicySettingValue(policyTerm(props.limits?.extra_retirement_usd), '$'),
);
const tickerWarning = computed(() => policyTerm(props.limits?.ticker_warning_pp));
const sectorWarning = computed(() => policyTerm(props.limits?.sector_warning_pp));
</script>

<style scoped>
.settings-block {
  border-top: 1px solid var(--border);
  padding-block: 24px;
  font-size: 0.875rem;
  line-height: 20px;
}
.settings-block:last-child {
  border-bottom: 1px solid var(--border);
}
.settings-heading {
  display: flex;
  align-items: center;
  justify-content: space-between;
  flex-wrap: wrap;
  gap: 8px 16px;
  margin-bottom: 16px;
}
.settings-heading h2 {
  font-size: 1.125rem;
  line-height: 24px;
  font-weight: 650;
  letter-spacing: -0.018em;
}
.settings-grid,
.tax-facts {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  align-items: start;
  gap: 16px 28px;
}
.stock-grid,
.tax-facts {
  grid-template-columns: repeat(3, minmax(0, 1fr));
}
.stock-grid legend {
  font-weight: 550;
  margin-bottom: 5px;
}
.stock-options {
  display: flex;
  gap: 4px 12px;
  flex-wrap: wrap;
}
.stock-options label,
.text-action {
  display: flex;
  align-items: center;
  gap: 8px;
  min-height: 36px;
  cursor: pointer;
}
.stock-options input {
  width: 17px;
  height: 17px;
  accent-color: var(--primary);
}
.text-action {
  width: fit-content;
  color: var(--primary);
  font-weight: 550;
}
.text-action:hover {
  text-decoration: underline;
  text-underline-offset: 3px;
}
.text-action:focus-visible,
.stock-options input:focus-visible {
  outline: 2px solid var(--ring);
  outline-offset: 3px;
}
.small,
.hint,
.sale-rules,
.transition-jump {
  color: var(--muted-foreground);
  font-size: 0.8125rem;
  line-height: 18px;
}
.transition-jump {
  color: var(--primary);
}
.hint {
  margin-top: 5px;
  max-width: 74ch;
}
.sale-rules {
  display: grid;
  gap: 8px;
  margin-top: 20px;
}
.sale-rules > div {
  display: grid;
  grid-template-columns: 11.5em minmax(0, 84ch);
  gap: 4px 16px;
}
.sale-rules dt {
  color: var(--foreground);
  font-weight: 600;
}
details {
  margin-top: 12px;
}
summary {
  list-style: none;
}
summary::-webkit-details-marker {
  display: none;
}
summary svg {
  width: 14px;
  height: 14px;
  flex: none;
}
details[open] svg {
  transform: rotate(90deg);
}
details p {
  max-width: 74ch;
}
.tax-facts {
  align-items: start;
  row-gap: 12px;
}
.fact-column {
  color: var(--muted-foreground);
  font-size: 0.8125rem;
  font-weight: 500;
  text-align: right;
}
.fact-column:first-child {
  text-align: left;
}
.fact-label {
  font-weight: 500;
}
.fact-help,
.lock-note {
  margin-block: 12px;
}
.fact-help {
  max-width: 74ch;
}
@container policy (width > 705px) {
  .tax-facts:not(.locked) .fact-label {
    padding-top: 8px;
  }
}
.draft-warning {
  border-inline-start: 3px solid currentColor;
  padding-inline-start: 10px;
  color: var(--warning);
}
.retained {
  border-top: 1px solid var(--border);
  margin-top: 16px;
  padding-top: 16px;
}
@container policy (width <= 1023px) {
  .settings-grid,
  .tax-facts {
    column-gap: 20px;
  }
  .stock-grid {
    grid-template-columns: repeat(2, minmax(0, 1fr));
    row-gap: 12px;
  }
  .stock-grid fieldset {
    grid-column: 1 / -1;
  }
}
@container policy (width <= 705px) {
  .sale-rules {
    gap: 10px;
  }
  .sale-rules > div {
    display: block;
    max-width: 72ch;
  }
  .sale-rules dt,
  .sale-rules dd {
    display: inline;
  }
  .sale-rules dt::after {
    content: '. ';
  }
  .settings-block {
    padding-block: 20px;
  }
  .settings-heading {
    margin-bottom: 12px;
    gap: 8px 12px;
  }
  .settings-heading h2 {
    font-size: 1rem;
    line-height: 22px;
  }
  .stock-options label,
  .text-action {
    min-height: 44px;
  }
  .tax-facts {
    grid-template-columns: repeat(2, minmax(0, 1fr));
    align-items: start;
    gap: 8px 12px;
  }
  .fact-label {
    grid-column: 1 / -1;
    margin-top: 6px;
  }
  .fact-column {
    display: none;
  }
  .fact-help {
    margin-top: 16px;
  }
  .settings-grid {
    gap: 12px 16px;
  }
}
@container policy (width <= 520px) {
  .settings-grid {
    grid-template-columns: minmax(0, 1fr);
    gap: 16px;
  }
}
</style>
