<template>
  <section
    class="workspace-foundation tax-settings-root tw:min-w-0"
    data-workspace-foundation
    data-policy-tax-settings-root
    :aria-labelledby="`${sectionId}-title`"
  >
    <Card class="tw:min-w-0">
      <CardHeader>
        <CardTitle :id="`${sectionId}-title`" class="tax-title" role="heading" aria-level="2">
          Tax &amp; Batch Settings
        </CardTitle>
        <CardDescription class="tax-intro tw:m-0">
          Blank nullable values are sent as null; blank required values are never guessed as zero.
          Amounts remain exact API decimal strings. Replacement ETF buys are the default
          reinvestment behavior, and gain sales are governed by the incremental realized-gain
          budget. Any future order still requires individual user approval.
        </CardDescription>
      </CardHeader>
      <CardContent>
        <Alert
          v-if="unmatchedSettingsErrors.length"
          variant="destructive"
          role="alert"
          class="tw:mb-4"
        >
          <AlertDescription>
            <ul class="tw:m-0 tw:list-disc tw:space-y-1 tw:pl-5">
              <li
                v-for="(issue, index) in unmatchedSettingsErrors"
                :key="`${index}:${issue.code}:${issue.field}`"
              >
                {{ issue.message }}
              </li>
            </ul>
          </AlertDescription>
        </Alert>

        <TooltipProvider>
          <form
            :id="`${sectionId}-form`"
            aria-label="Tax and batch settings"
            class="tw:flex tw:flex-col tw:gap-6"
            @submit.prevent
          >
            <div
              v-for="group in visibleFieldGroups"
              :key="group.key"
              class="tax-settings-group tw:flex tw:flex-col tw:gap-3"
            >
              <h3 class="tax-group-title tw:m-0">
                {{ group.title }}
              </h3>
              <FieldDescription v-if="group.helpTop" class="tax-help tw:m-0">
                {{ group.helpTop }}
              </FieldDescription>
              <FieldGroup
                class="tax-fields tw:grid tw:grid-cols-1 tw:gap-4 tw:md:grid-cols-2 tw:xl:grid-cols-3"
              >
                <settingsForm.Field
                  v-for="parameter in group.fields"
                  :key="parameter.name"
                  :name="parameter.name"
                >
                  <template #default="{ field }">
                    <PolicyTaxSettingField
                      :input-id="`${sectionId}-${parameter.idSuffix}`"
                      :error-id="`${sectionId}-${parameter.idSuffix}-error`"
                      :label="parameter.label"
                      :model-value="field.state.value ?? ''"
                      :inputmode="parameter.inputmode"
                      v-bind="fieldAddonProps(parameter)"
                      :help="parameter.help"
                      :errors="fieldErrorMessages(parameter.name, field)"
                      @update:model-value="field.handleChange($event)"
                      @blur="field.handleBlur"
                    />
                  </template>
                </settingsForm.Field>
              </FieldGroup>
              <FieldDescription v-if="group.helpBottom" class="tax-help tw:m-0">
                {{ group.helpBottom }}
              </FieldDescription>
            </div>

            <Collapsible
              v-for="drawer in advancedDrawers"
              :key="drawer.key"
              v-model:open="drawerOpenState[drawer.key]"
              :data-advanced-drawer="drawer.key"
              class="tw:rounded-lg tw:border tw:bg-card tw:p-3"
            >
              <CollapsibleTrigger as-child>
                <Button
                  type="button"
                  variant="ghost"
                  size="sm"
                  class="tw:flex tw:h-auto tw:w-full tw:flex-wrap tw:items-center tw:justify-between tw:gap-2 tw:px-2 tw:py-1.5 tw:text-left"
                  :data-advanced-drawer-trigger="drawer.key"
                >
                  <span class="tw:flex tw:items-center tw:gap-2 tw:font-semibold">
                    <ChevronDown
                      aria-hidden="true"
                      data-icon="inline-start"
                      :class="
                        cn(
                          'tw:transition-transform',
                          drawerOpenState[drawer.key] ? 'tw:rotate-180' : '',
                        )
                      "
                    />
                    <span>{{ drawer.title }}</span>
                  </span>
                  <Badge
                    v-if="drawer.errorCount > 0"
                    variant="destructive"
                    role="status"
                    :data-advanced-drawer-errors="drawer.key"
                  >
                    {{ drawer.errorCount }}
                    {{ drawer.errorCount === 1 ? 'error' : 'errors' }}
                  </Badge>
                </Button>
              </CollapsibleTrigger>
              <CollapsibleContent>
                <div class="tw:flex tw:flex-col tw:gap-3 tw:pt-3">
                  <FieldDescription class="tax-help tw:m-0">
                    {{ drawer.description }}
                  </FieldDescription>
                  <Alert v-if="drawer.sumErrors.length" variant="destructive" role="alert">
                    <AlertDescription>
                      <ul class="tw:m-0 tw:list-disc tw:space-y-1 tw:pl-5">
                        <li v-for="message in drawer.sumErrors" :key="message">{{ message }}</li>
                      </ul>
                    </AlertDescription>
                  </Alert>
                  <FieldGroup :class="drawer.gridClass">
                    <settingsForm.Field
                      v-for="parameter in drawer.fields"
                      :key="parameter.name"
                      :name="parameter.name"
                    >
                      <template #default="{ field }">
                        <PolicyTaxSettingField
                          :input-id="`${sectionId}-${parameter.idSuffix}`"
                          :error-id="`${sectionId}-${parameter.idSuffix}-error`"
                          :label="parameter.label"
                          :model-value="field.state.value ?? ''"
                          :inputmode="parameter.inputmode"
                          v-bind="fieldAddonProps(parameter)"
                          :help="parameter.help"
                          :errors="fieldErrorMessages(parameter.name, field)"
                          @update:model-value="field.handleChange($event)"
                          @blur="field.handleBlur"
                        />
                      </template>
                    </settingsForm.Field>
                  </FieldGroup>
                </div>
              </CollapsibleContent>
            </Collapsible>
          </form>
        </TooltipProvider>
      </CardContent>
    </Card>
  </section>
</template>

<script setup lang="ts">
import { ChevronDown } from '@lucide/vue';
import { useForm } from '@tanstack/vue-form';
import { cn } from 'cn';
import { computed, reactive, useId, watch } from 'vue';
import PolicyTaxSettingField from '@/components/PolicyTaxSettingField.vue';
import { Alert, AlertDescription } from '@/components/ui/alert';
import { Badge } from '@/components/ui/badge';
import { Button } from '@/components/ui/button';
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from '@/components/ui/card';
import { Collapsible, CollapsibleContent, CollapsibleTrigger } from '@/components/ui/collapsible';
import { FieldDescription, FieldGroup } from '@/components/ui/field';
import { TooltipProvider } from '@/components/ui/tooltip';
import {
  fractionToPercentString,
  percentToFractionString,
  policyTaxSettingsSchema,
} from '@/forms/policy-tax-settings';
import { isValidDecimalSyntax, type EditablePolicySettings } from '@/pages/policy-form';
import type { PolicyValidationErrorResponse } from '@/types/api';

const props = withDefaults(
  defineProps<{
    settings: EditablePolicySettings;
    sourceRevisionId: string | null;
    validationErrors?: readonly PolicyValidationErrorResponse[];
  }>(),
  {
    validationErrors: () => [],
  },
);
const emit = defineEmits<{
  'update:settings': [settings: EditablePolicySettings];
}>();
const sectionId = useId();

type SettingFieldConfig = {
  name: keyof EditablePolicySettings;
  idSuffix: string;
  label: string;
  inputmode: 'decimal' | 'numeric';
  placeholder?: string;
  prefix?: string;
  suffix?: string;
  help: string;
};

const TAX_RATE_PERCENT_FIELDS = ['short_term_tax_rate', 'long_term_tax_rate'] as const;

const taxAndCarryforwardFields: readonly SettingFieldConfig[] = [
  {
    name: 'short_term_tax_rate',
    idSuffix: 'short-term-tax-rate',
    label: 'Short-term marginal tax rate (%, nullable)',
    inputmode: 'decimal',
    placeholder: 'Leave blank if unknown',
    suffix: '%',
    help: 'Combined federal/state/NIIT marginal rate on short-term gains (0–100%, entered as % and stored as a decimal fraction). Blank leaves tax-benefit estimates unavailable.',
  },
  {
    name: 'long_term_tax_rate',
    idSuffix: 'long-term-tax-rate',
    label: 'Long-term marginal tax rate (%, nullable)',
    inputmode: 'decimal',
    placeholder: 'Leave blank if unknown',
    suffix: '%',
    help: 'Combined marginal rate on long-term capital gains (0–100%, must not exceed the short-term rate). Blank leaves tax-benefit estimates unavailable.',
  },
  {
    name: 'st_loss_carryforward_usd',
    idSuffix: 'st-loss-carryforward',
    label: 'ST loss carryforward (USD)',
    inputmode: 'decimal',
    prefix: '$',
    help: 'Prior-year unused short-term capital loss carryforward entering this year’s IRS ST/LT tax netting.',
  },
  {
    name: 'lt_loss_carryforward_usd',
    idSuffix: 'lt-loss-carryforward',
    label: 'LT loss carryforward (USD)',
    inputmode: 'decimal',
    prefix: '$',
    help: 'Prior-year unused long-term capital loss carryforward entering this year’s IRS ST/LT tax netting.',
  },
  {
    name: 'ytd_realized_st_usd',
    idSuffix: 'ytd-realized-st',
    label: 'YTD realized ST gain / loss (USD)',
    inputmode: 'decimal',
    prefix: '$',
    help: 'Year-to-date net short-term realized gain (positive) or loss (negative) already booked outside this batch.',
  },
  {
    name: 'ytd_realized_lt_usd',
    idSuffix: 'ytd-realized-lt',
    label: 'YTD realized LT gain / loss (USD)',
    inputmode: 'decimal',
    prefix: '$',
    help: 'Year-to-date net long-term realized gain (positive) or loss (negative) already booked outside this batch.',
  },
];

const tlhAndBudgetFields: readonly SettingFieldConfig[] = [
  {
    name: 'target_retained_net_loss_usd',
    idSuffix: 'target-retained-net-loss',
    label: 'Target retained net loss (USD)',
    inputmode: 'decimal',
    prefix: '$',
    help: 'Desired year-end net capital loss target (for example $3,000 for IRC §1211(b) ordinary-income deduction); harvesting stops once reached.',
  },
  {
    name: 'min_tlh_loss_pct',
    idSuffix: 'min-tlh-loss-pct',
    label: 'Minimum TLH loss (%)',
    inputmode: 'decimal',
    suffix: '%',
    help: 'Minimum unrealized loss as a percentage of lot market value for tax-loss harvesting screening (0–100; 0 disables). Does not block DI small-lot cleanup or band rebalancing.',
  },
  {
    name: 'min_tlh_loss_usd',
    idSuffix: 'min-tlh-loss-usd',
    label: 'Minimum TLH loss (USD)',
    inputmode: 'decimal',
    prefix: '$',
    help: 'Minimum unrealized dollar loss per lot for tax-loss harvesting screening (0 disables). Does not block DI small-lot cleanup or band rebalancing.',
  },
  {
    name: 'gain_budget_usd',
    idSuffix: 'gain-budget',
    label: 'Incremental realized-gain budget (USD, nullable)',
    inputmode: 'decimal',
    placeholder: 'No limit',
    prefix: '$',
    help: 'Sole cap on incremental realized gains from appreciated-lot sales (0 blocks positive-gain sales; positive caps them; blank allows uncapped gain sales).',
  },
  {
    name: 'max_incremental_tax_cost_usd',
    idSuffix: 'max-incremental-tax-cost',
    label: 'Maximum incremental estimated tax cost (USD, nullable)',
    inputmode: 'decimal',
    placeholder: 'No limit',
    prefix: '$',
    help: 'Optional cap on net incremental estimated tax liability generated by the recommended trade batch. Blank removes this cap.',
  },
  {
    name: 'st_gain_limit_usd',
    idSuffix: 'st-gain-limit',
    label: 'ST gain limit (USD, nullable)',
    inputmode: 'decimal',
    placeholder: 'No separate limit',
    prefix: '$',
    help: 'Optional separate cap on incremental short-term realized gains in the batch. Blank uses only the overall gain budget.',
  },
  {
    name: 'lt_gain_limit_usd',
    idSuffix: 'lt-gain-limit',
    label: 'LT gain limit (USD, nullable)',
    inputmode: 'decimal',
    placeholder: 'No separate limit',
    prefix: '$',
    help: 'Optional separate cap on incremental long-term realized gains in the batch. Blank uses only the overall gain budget.',
  },
];

const batchLimitFields: readonly SettingFieldConfig[] = [
  {
    name: 'max_sell_tickers_per_batch',
    idSuffix: 'max-sell-tickers',
    label: 'Maximum sell tickers per batch',
    inputmode: 'numeric',
    help: 'Maximum number of distinct tickers with SELL legs in a single batch, keeping manual order review manageable.',
  },
  {
    name: 'max_sell_lots_per_batch',
    idSuffix: 'max-sell-lots',
    label: 'Maximum sell lots per batch',
    inputmode: 'numeric',
    help: 'Maximum number of individual tax lots sold in one batch. Multiple sold lots of the same ticker consolidate into one SELL order.',
  },
  {
    name: 'max_total_orders_per_batch',
    idSuffix: 'max-total-orders',
    label: 'Maximum total orders per batch',
    inputmode: 'numeric',
    help: 'Maximum combined count of consolidated SELL orders and replacement BUY orders in a single batch.',
  },
  {
    name: 'max_batch_turnover_pct',
    idSuffix: 'max-batch-turnover',
    label: 'Maximum batch turnover (%)',
    inputmode: 'decimal',
    suffix: '%',
    help: 'Maximum total trade volume for the batch as a percentage of total portfolio value (0–100).',
  },
];

const advancedTaxFields: readonly SettingFieldConfig[] = [
  {
    name: 'ordinary_income_deduction_limit_usd',
    idSuffix: 'ordinary-income-deduction-limit',
    label: 'Ordinary-income deduction limit (USD)',
    inputmode: 'decimal',
    prefix: '$',
    help: 'Annual cap on net capital loss deductible against ordinary income (IRC §1211(b), typically $3,000).',
  },
  {
    name: 'carryforward_loss_discount_factor',
    idSuffix: 'carryforward-loss-discount-factor',
    label: 'Carryforward loss discount factor (fraction, 0–1)',
    inputmode: 'decimal',
    help: 'Time-value discount factor (0–1 fraction, not a percentage; default 0.50) applied to excess capital losses carried forward beyond this year.',
  },
];

const objectiveParameters: readonly SettingFieldConfig[] = [
  {
    name: 'objective_band_weight',
    idSuffix: 'objective_band_weight',
    label: 'Band objective weight',
    inputmode: 'decimal',
    help: 'Relative solver penalty for sleeve drift outside configured ± pp tolerance bands (must be >= 0).',
  },
  {
    name: 'objective_allocation_weight',
    idSuffix: 'objective_allocation_weight',
    label: 'Allocation objective weight',
    inputmode: 'decimal',
    help: 'Relative solver weight on moving sleeve weights toward configured targets, including US transition progress (must be >= 0).',
  },
  {
    name: 'objective_tax_weight',
    idSuffix: 'objective_tax_weight',
    label: 'Tax objective weight',
    inputmode: 'decimal',
    help: 'Relative solver weight on net tax-benefit / tax-cost impact computed from IRS ST/LT netting (must be >= 0).',
  },
  {
    name: 'objective_cleanup_weight',
    idSuffix: 'objective_cleanup_weight',
    label: 'Cleanup objective weight',
    inputmode: 'decimal',
    help: 'Relative solver bonus for reducing total open tax-lot and individual-stock position count (must be >= 0).',
  },
];

type VisibleFieldGroup = {
  key: string;
  title: string;
  helpTop?: string;
  helpBottom?: string;
  fields: readonly SettingFieldConfig[];
};

const visibleFieldGroups: readonly VisibleFieldGroup[] = [
  {
    key: 'tax-carryforwards',
    title: 'Tax rates, carryforwards, and YTD realized amounts',
    helpTop:
      'Enter ST/LT marginal tax rates as percentages (0–100; e.g., 37 means 37% and is saved on the API as 0.37). Blank rates stay null and make tax estimates unavailable.',
    fields: taxAndCarryforwardFields,
  },
  {
    key: 'tlh-budgets',
    title: 'Retained loss, TLH thresholds, and gain / tax budgets',
    fields: tlhAndBudgetFields,
  },
  {
    key: 'batch-limits',
    title: 'Small-batch limits',
    fields: batchLimitFields,
    helpBottom:
      'No minimum SELL notional is configured here. Small legacy and DRIP lot cleanup is never blocked by a minimum sell size.',
  },
];

const renderedFieldNames = new Set<string>([
  ...taxAndCarryforwardFields.map((field) => field.name),
  ...tlhAndBudgetFields.map((field) => field.name),
  ...batchLimitFields.map((field) => field.name),
  ...advancedTaxFields.map((field) => field.name),
  ...objectiveParameters.map((field) => field.name),
]);

const drawerOpenState = reactive({
  tax: false,
  optimizer: false,
});

const settingsSectionErrors = computed(() =>
  props.validationErrors.filter(
    (error) => error.section === 'settings' && error.field !== 'max_sector_drift_pp',
  ),
);
const objectiveWeightsSumErrors = computed(() =>
  settingsSectionErrors.value
    .filter((error) => error.section === 'settings' && error.field === 'objective_weights')
    .map((error) => error.message),
);
const unmatchedSettingsErrors = computed(() =>
  settingsSectionErrors.value.filter(
    (error) => error.field !== 'objective_weights' && !renderedFieldNames.has(error.field),
  ),
);

function uiSettingsFromWire(wire: EditablePolicySettings): EditablePolicySettings {
  return {
    ...wire,
    short_term_tax_rate: fractionToPercentString(wire.short_term_tax_rate),
    long_term_tax_rate: fractionToPercentString(wire.long_term_tax_rate),
  };
}

function toWireTaxRate(uiValue: string | null, currentWireValue: string | null): string | null {
  const rawUi = uiValue ?? '';
  const trimmedUi = rawUi.trim();
  if (rawUi === fractionToPercentString(currentWireValue)) {
    return currentWireValue;
  }
  if (!trimmedUi) return null;
  if (!isValidDecimalSyntax(trimmedUi)) return rawUi;
  return percentToFractionString(trimmedUi);
}

function wireSettingsFromForm(
  uiValues: EditablePolicySettings,
  currentWire: EditablePolicySettings,
): EditablePolicySettings {
  return {
    ...uiValues,
    short_term_tax_rate: toWireTaxRate(
      uiValues.short_term_tax_rate,
      currentWire.short_term_tax_rate,
    ),
    long_term_tax_rate: toWireTaxRate(uiValues.long_term_tax_rate, currentWire.long_term_tax_rate),
  };
}

const settingsForm = useForm({
  formId: `${sectionId}-form`,
  defaultValues: uiSettingsFromWire(props.settings),
  validators: { onChange: policyTaxSettingsSchema },
});
const formValues = settingsForm.useSelector((state) => state.values);
const formFieldMeta = settingsForm.useSelector((state) => state.fieldMeta);

function sameSettings(left: EditablePolicySettings, right: EditablePolicySettings): boolean {
  return (Object.keys(left) as Array<keyof EditablePolicySettings>).every(
    (key) => key === 'max_sector_drift_pp' || left[key] === right[key],
  );
}

type FieldErrorState = {
  state: { meta: { isTouched: boolean; errors: readonly unknown[] } };
};

function fieldErrorMessages(
  fieldName: keyof EditablePolicySettings,
  field?: FieldErrorState,
): Array<string | { message: string | undefined }> {
  const isTouched = field?.state.meta.isTouched ?? formFieldMeta.value[fieldName]?.isTouched;
  let localErrors: Array<string | { message: string | undefined }> = [];
  if (isTouched) {
    if (field && field.state.meta.errors.length > 0) {
      localErrors = field.state.meta.errors as Array<string | { message: string | undefined }>;
    } else {
      const parsed = policyTaxSettingsSchema.shape[fieldName].safeParse(
        formValues.value[fieldName],
      );
      if (!parsed.success) {
        localErrors = parsed.error.issues.map((issue) => issue.message);
      }
    }
  }
  const backendErrors = settingsSectionErrors.value
    .filter((error) => error.field === fieldName)
    .map((error) => error.message);
  return [...localErrors, ...backendErrors];
}

function fieldAddonProps(parameter: SettingFieldConfig): {
  placeholder?: string;
  prefix?: string;
  suffix?: string;
} {
  return {
    ...(parameter.placeholder === undefined ? {} : { placeholder: parameter.placeholder }),
    ...(parameter.prefix === undefined ? {} : { prefix: parameter.prefix }),
    ...(parameter.suffix === undefined ? {} : { suffix: parameter.suffix }),
  };
}

const advancedTaxErrorCount = computed(() =>
  advancedTaxFields.reduce(
    (total, parameter) => total + fieldErrorMessages(parameter.name).length,
    0,
  ),
);

const advancedOptimizerErrorCount = computed(
  () =>
    objectiveParameters.reduce(
      (total, parameter) => total + fieldErrorMessages(parameter.name).length,
      0,
    ) + objectiveWeightsSumErrors.value.length,
);

const advancedDrawers = computed(() => [
  {
    key: 'tax' as const,
    title: 'Advanced Tax Settings',
    description:
      'Annual ordinary-income loss deduction cap and time-value discount factor (0–1 fraction, not a percentage) for excess carryforwards.',
    fields: advancedTaxFields,
    gridClass: 'tax-fields tw:grid tw:grid-cols-1 tw:gap-4 tw:md:grid-cols-2',
    sumErrors: [] as readonly string[],
    errorCount: advancedTaxErrorCount.value,
  },
  {
    key: 'optimizer' as const,
    title: 'Advanced Optimizer Tuning',
    description:
      'Required nonnegative relative objective weights with a positive sum. DEMO or default seed values are configurable policy inputs, not optimal portfolio advice.',
    fields: objectiveParameters,
    gridClass: 'tax-fields tw:grid tw:grid-cols-1 tw:gap-4 tw:md:grid-cols-2 tw:xl:grid-cols-4',
    sumErrors: objectiveWeightsSumErrors.value,
    errorCount: advancedOptimizerErrorCount.value,
  },
]);

watch(
  formValues,
  (uiValues) => {
    const nextWire = wireSettingsFromForm(uiValues, props.settings);
    if (!sameSettings(nextWire, props.settings)) {
      emit('update:settings', {
        ...nextWire,
        max_sector_drift_pp: props.settings.max_sector_drift_pp,
      });
    }
  },
  { deep: true, flush: 'sync' },
);

watch(
  () => props.sourceRevisionId,
  () => settingsForm.reset(uiSettingsFromWire(props.settings)),
  { flush: 'sync' },
);

watch(
  () => props.settings,
  (settings) => {
    const currentWire = wireSettingsFromForm(formValues.value, settings);
    if (!sameSettings(currentWire, settings)) {
      const nextUi = uiSettingsFromWire(settings);
      for (const rateKey of TAX_RATE_PERCENT_FIELDS) {
        if (currentWire[rateKey] === settings[rateKey]) {
          nextUi[rateKey] = formValues.value[rateKey];
        }
      }
      settingsForm.reset(nextUi);
    }
  },
  { deep: true, flush: 'sync' },
);
</script>

<style scoped>
:global([data-policy-tax-settings-root]) {
  color: var(--foreground);
}

:global([data-policy-tax-settings-root] .tax-title) {
  color: var(--foreground);
  font-size: var(--tw-text-lg);
  font-weight: var(--tw-font-weight-semibold);
  letter-spacing: var(--tw-tracking-tight);
  line-height: var(--tw-text-lg--line-height);
}

:global([data-policy-tax-settings-root] .tax-group-title) {
  color: var(--foreground);
  font-size: var(--tw-text-sm);
  font-weight: var(--tw-font-weight-semibold);
  line-height: var(--tw-text-sm--line-height);
}

:global([data-policy-tax-settings-root] .tax-intro),
:global([data-policy-tax-settings-root] .tax-help) {
  color: var(--muted-foreground);
  font-size: var(--tw-text-sm);
  font-weight: var(--tw-font-weight-normal);
  line-height: var(--tw-text-sm--line-height);
}

:global([data-policy-tax-settings-root] input[data-slot='input-group-control']) {
  appearance: none;
  border: 0;
  background-color: transparent;
  color: var(--foreground);
  font-family: inherit;
  font-size: var(--tw-text-sm);
  line-height: var(--tw-text-sm--line-height);
}
</style>
