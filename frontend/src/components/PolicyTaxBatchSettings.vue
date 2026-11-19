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

        <form :id="`${sectionId}-form`" aria-label="Tax and batch settings" @submit.prevent>
          <div class="tax-settings-group tw:flex tw:flex-col tw:gap-3">
            <h3 class="tax-group-title tw:m-0">
              Tax rates, carryforwards, and YTD realized amounts
            </h3>
            <FieldDescription class="tax-help tw:m-0">
              ST/LT tax rates use fraction units (0–1); 0.25 means 25%. Missing rate stays null and
              makes tax estimates unavailable.
            </FieldDescription>
            <FieldGroup
              class="tax-fields tw:grid tw:grid-cols-1 tw:gap-4 tw:md:grid-cols-2 tw:xl:grid-cols-3"
            >
              <settingsForm.Field
                v-for="parameter in taxAndCarryforwardFields"
                :key="parameter.name"
                :name="parameter.name"
              >
                <template #default="{ field }">
                  <UiField
                    :data-invalid="hasVisibleError(parameter.name, field) ? 'true' : undefined"
                  >
                    <FieldLabel :for="`${sectionId}-${parameter.idSuffix}`">
                      {{ parameter.label }}
                    </FieldLabel>
                    <Input
                      :id="`${sectionId}-${parameter.idSuffix}`"
                      :model-value="field.state.value ?? ''"
                      :inputmode="parameter.inputmode"
                      :placeholder="parameter.placeholder"
                      :aria-invalid="hasVisibleError(parameter.name, field) ? 'true' : undefined"
                      :aria-describedby="
                        fieldErrorId(
                          parameter.name,
                          field,
                          `${sectionId}-${parameter.idSuffix}-error`,
                        )
                      "
                      @update:model-value="field.handleChange(String($event ?? ''))"
                      @blur="field.handleBlur"
                    />
                    <FieldError
                      v-if="fieldErrorMessages(parameter.name, field).length"
                      :id="`${sectionId}-${parameter.idSuffix}-error`"
                      :errors="fieldErrorMessages(parameter.name, field)"
                    />
                  </UiField>
                </template>
              </settingsForm.Field>
            </FieldGroup>
          </div>

          <div class="tax-settings-group tw:flex tw:flex-col tw:gap-3">
            <h3 class="tax-group-title tw:m-0">
              Retained loss, TLH thresholds, and gain / tax budgets
            </h3>
            <FieldGroup
              class="tax-fields tw:grid tw:grid-cols-1 tw:gap-4 tw:md:grid-cols-2 tw:xl:grid-cols-3"
            >
              <settingsForm.Field
                v-for="parameter in tlhAndBudgetFields"
                :key="parameter.name"
                :name="parameter.name"
              >
                <template #default="{ field }">
                  <UiField
                    :data-invalid="hasVisibleError(parameter.name, field) ? 'true' : undefined"
                  >
                    <FieldLabel :for="`${sectionId}-${parameter.idSuffix}`">
                      {{ parameter.label }}
                    </FieldLabel>
                    <Input
                      :id="`${sectionId}-${parameter.idSuffix}`"
                      :model-value="field.state.value ?? ''"
                      :inputmode="parameter.inputmode"
                      :placeholder="parameter.placeholder"
                      :aria-invalid="hasVisibleError(parameter.name, field) ? 'true' : undefined"
                      :aria-describedby="
                        fieldErrorId(
                          parameter.name,
                          field,
                          `${sectionId}-${parameter.idSuffix}-error`,
                        )
                      "
                      @update:model-value="field.handleChange(String($event ?? ''))"
                      @blur="field.handleBlur"
                    />
                    <FieldError
                      v-if="fieldErrorMessages(parameter.name, field).length"
                      :id="`${sectionId}-${parameter.idSuffix}-error`"
                      :errors="fieldErrorMessages(parameter.name, field)"
                    />
                  </UiField>
                </template>
              </settingsForm.Field>
            </FieldGroup>
          </div>

          <div class="tax-settings-group tw:flex tw:flex-col tw:gap-3">
            <h3 class="tax-group-title tw:m-0">Core optimizer objective weights</h3>
            <FieldDescription class="tax-help tw:m-0">
              Required nonnegative relative objective weights with a positive sum. DEMO or default
              seed values are configurable policy inputs, not optimal portfolio advice.
            </FieldDescription>
            <Alert v-if="objectiveWeightsSumErrors.length" variant="destructive" role="alert">
              <AlertDescription>
                <ul class="tw:m-0 tw:list-disc tw:space-y-1 tw:pl-5">
                  <li v-for="message in objectiveWeightsSumErrors" :key="message">{{ message }}</li>
                </ul>
              </AlertDescription>
            </Alert>
            <FieldGroup
              class="tax-fields tw:grid tw:grid-cols-1 tw:gap-4 tw:md:grid-cols-2 tw:xl:grid-cols-4"
            >
              <settingsForm.Field
                v-for="parameter in objectiveParameters"
                :key="parameter.name"
                :name="parameter.name"
              >
                <template #default="{ field }">
                  <UiField
                    :data-invalid="hasVisibleError(parameter.name, field) ? 'true' : undefined"
                  >
                    <FieldLabel :for="`${sectionId}-${parameter.idSuffix}`">
                      {{ parameter.label }}
                    </FieldLabel>
                    <Input
                      :id="`${sectionId}-${parameter.idSuffix}`"
                      :model-value="field.state.value ?? ''"
                      inputmode="decimal"
                      :aria-invalid="hasVisibleError(parameter.name, field) ? 'true' : undefined"
                      :aria-describedby="
                        fieldErrorId(
                          parameter.name,
                          field,
                          `${sectionId}-${parameter.idSuffix}-error`,
                        )
                      "
                      @update:model-value="field.handleChange(String($event ?? ''))"
                      @blur="field.handleBlur"
                    />
                    <FieldError
                      v-if="fieldErrorMessages(parameter.name, field).length"
                      :id="`${sectionId}-${parameter.idSuffix}-error`"
                      :errors="fieldErrorMessages(parameter.name, field)"
                    />
                  </UiField>
                </template>
              </settingsForm.Field>
            </FieldGroup>
          </div>

          <div class="tax-settings-group tw:flex tw:flex-col tw:gap-3">
            <h3 class="tax-group-title tw:m-0">Small-batch and sector drift limits</h3>
            <FieldGroup
              class="tax-fields tw:grid tw:grid-cols-1 tw:gap-4 tw:md:grid-cols-2 tw:xl:grid-cols-3"
            >
              <settingsForm.Field
                v-for="parameter in batchAndDriftFields"
                :key="parameter.name"
                :name="parameter.name"
              >
                <template #default="{ field }">
                  <UiField
                    :data-invalid="hasVisibleError(parameter.name, field) ? 'true' : undefined"
                  >
                    <FieldLabel :for="`${sectionId}-${parameter.idSuffix}`">
                      {{ parameter.label }}
                    </FieldLabel>
                    <Input
                      :id="`${sectionId}-${parameter.idSuffix}`"
                      :model-value="field.state.value ?? ''"
                      :inputmode="parameter.inputmode"
                      :placeholder="parameter.placeholder"
                      :aria-invalid="hasVisibleError(parameter.name, field) ? 'true' : undefined"
                      :aria-describedby="
                        fieldErrorId(
                          parameter.name,
                          field,
                          `${sectionId}-${parameter.idSuffix}-error`,
                        )
                      "
                      @update:model-value="field.handleChange(String($event ?? ''))"
                      @blur="field.handleBlur"
                    />
                    <FieldError
                      v-if="fieldErrorMessages(parameter.name, field).length"
                      :id="`${sectionId}-${parameter.idSuffix}-error`"
                      :errors="fieldErrorMessages(parameter.name, field)"
                    />
                  </UiField>
                </template>
              </settingsForm.Field>
            </FieldGroup>
            <FieldDescription class="tax-help tw:m-0">
              No minimum SELL notional is configured here. Small legacy and DRIP lot cleanup is
              never blocked by a minimum sell size.
            </FieldDescription>
          </div>
        </form>
      </CardContent>
    </Card>
  </section>
</template>

<script setup lang="ts">
import { useForm } from '@tanstack/vue-form';
import { computed, useId, watch } from 'vue';
import { Alert, AlertDescription } from '@/components/ui/alert';
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from '@/components/ui/card';
import {
  FieldDescription,
  FieldError,
  FieldGroup,
  FieldLabel,
  Field as UiField,
} from '@/components/ui/field';
import { Input } from '@/components/ui/input';
import type { EditablePolicySettings } from '@/pages/policy-form';
import { policyTaxSettingsSchema } from '@/forms/policy-tax-settings';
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
};

const taxAndCarryforwardFields: readonly SettingFieldConfig[] = [
  {
    name: 'short_term_tax_rate',
    idSuffix: 'short-term-tax-rate',
    label: 'Short-term marginal tax rate (fraction, nullable)',
    inputmode: 'decimal',
    placeholder: 'Leave blank if unknown',
  },
  {
    name: 'long_term_tax_rate',
    idSuffix: 'long-term-tax-rate',
    label: 'Long-term marginal tax rate (fraction, nullable)',
    inputmode: 'decimal',
    placeholder: 'Leave blank if unknown',
  },
  {
    name: 'st_loss_carryforward_usd',
    idSuffix: 'st-loss-carryforward',
    label: 'ST loss carryforward (USD)',
    inputmode: 'decimal',
  },
  {
    name: 'lt_loss_carryforward_usd',
    idSuffix: 'lt-loss-carryforward',
    label: 'LT loss carryforward (USD)',
    inputmode: 'decimal',
  },
  {
    name: 'ytd_realized_st_usd',
    idSuffix: 'ytd-realized-st',
    label: 'YTD realized ST gain / loss (USD)',
    inputmode: 'decimal',
  },
  {
    name: 'ytd_realized_lt_usd',
    idSuffix: 'ytd-realized-lt',
    label: 'YTD realized LT gain / loss (USD)',
    inputmode: 'decimal',
  },
];

const tlhAndBudgetFields: readonly SettingFieldConfig[] = [
  {
    name: 'target_retained_net_loss_usd',
    idSuffix: 'target-retained-net-loss',
    label: 'Target retained net loss (USD)',
    inputmode: 'decimal',
  },
  {
    name: 'ordinary_income_deduction_limit_usd',
    idSuffix: 'ordinary-income-deduction-limit',
    label: 'Ordinary-income deduction limit (USD)',
    inputmode: 'decimal',
  },
  {
    name: 'carryforward_loss_discount_factor',
    idSuffix: 'carryforward-loss-discount-factor',
    label: 'Carryforward loss discount factor (fraction, 0–1)',
    inputmode: 'decimal',
  },
  {
    name: 'min_tlh_loss_pct',
    idSuffix: 'min-tlh-loss-pct',
    label: 'Minimum TLH loss (%)',
    inputmode: 'decimal',
  },
  {
    name: 'min_tlh_loss_usd',
    idSuffix: 'min-tlh-loss-usd',
    label: 'Minimum TLH loss (USD)',
    inputmode: 'decimal',
  },
  {
    name: 'gain_budget_usd',
    idSuffix: 'gain-budget',
    label: 'Incremental realized-gain budget (USD, nullable)',
    inputmode: 'decimal',
    placeholder: 'No limit',
  },
  {
    name: 'max_incremental_tax_cost_usd',
    idSuffix: 'max-incremental-tax-cost',
    label: 'Maximum incremental estimated tax cost (USD, nullable)',
    inputmode: 'decimal',
    placeholder: 'No limit',
  },
  {
    name: 'st_gain_limit_usd',
    idSuffix: 'st-gain-limit',
    label: 'ST gain limit (USD, nullable)',
    inputmode: 'decimal',
    placeholder: 'No separate limit',
  },
  {
    name: 'lt_gain_limit_usd',
    idSuffix: 'lt-gain-limit',
    label: 'LT gain limit (USD, nullable)',
    inputmode: 'decimal',
    placeholder: 'No separate limit',
  },
];

const objectiveParameters: readonly SettingFieldConfig[] = [
  {
    name: 'objective_band_weight',
    idSuffix: 'objective_band_weight',
    label: 'Band objective weight',
    inputmode: 'decimal',
  },
  {
    name: 'objective_allocation_weight',
    idSuffix: 'objective_allocation_weight',
    label: 'Allocation objective weight',
    inputmode: 'decimal',
  },
  {
    name: 'objective_tax_weight',
    idSuffix: 'objective_tax_weight',
    label: 'Tax objective weight',
    inputmode: 'decimal',
  },
  {
    name: 'objective_cleanup_weight',
    idSuffix: 'objective_cleanup_weight',
    label: 'Cleanup objective weight',
    inputmode: 'decimal',
  },
];

const batchAndDriftFields: readonly SettingFieldConfig[] = [
  {
    name: 'max_sell_tickers_per_batch',
    idSuffix: 'max-sell-tickers',
    label: 'Maximum sell tickers per batch',
    inputmode: 'numeric',
  },
  {
    name: 'max_sell_lots_per_batch',
    idSuffix: 'max-sell-lots',
    label: 'Maximum sell lots per batch',
    inputmode: 'numeric',
  },
  {
    name: 'max_total_orders_per_batch',
    idSuffix: 'max-total-orders',
    label: 'Maximum total orders per batch',
    inputmode: 'numeric',
  },
  {
    name: 'max_batch_turnover_pct',
    idSuffix: 'max-batch-turnover',
    label: 'Maximum batch turnover (%)',
    inputmode: 'decimal',
  },
  {
    name: 'max_sector_drift_pp',
    idSuffix: 'max-sector-drift-pp',
    label: 'Maximum sector drift tolerance (pp, nullable)',
    inputmode: 'decimal',
    placeholder: 'Leave blank to disable',
  },
];

const renderedFieldNames = new Set<string>([
  ...taxAndCarryforwardFields.map((field) => field.name),
  ...tlhAndBudgetFields.map((field) => field.name),
  ...objectiveParameters.map((field) => field.name),
  ...batchAndDriftFields.map((field) => field.name),
]);

const settingsSectionErrors = computed(() =>
  props.validationErrors.filter(
    (error) => error.section === 'settings' || error.section === 'sector_drift',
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

const settingsForm = useForm({
  formId: `${sectionId}-form`,
  defaultValues: { ...props.settings },
  validators: { onChange: policyTaxSettingsSchema },
});
const formValues = settingsForm.useSelector((state) => state.values);

function sameSettings(left: EditablePolicySettings, right: EditablePolicySettings): boolean {
  return (Object.keys(left) as Array<keyof EditablePolicySettings>).every(
    (key) => left[key] === right[key],
  );
}

type FieldErrorState = {
  state: { meta: { isTouched: boolean; errors: readonly unknown[] } };
};

function fieldErrorMessages(
  fieldName: keyof EditablePolicySettings,
  field: FieldErrorState,
): Array<string | { message: string | undefined }> {
  const localErrors = field.state.meta.isTouched
    ? (field.state.meta.errors as Array<string | { message: string | undefined }>)
    : [];
  const backendErrors = settingsSectionErrors.value
    .filter((error) => error.field === fieldName)
    .map((error) => error.message);
  return [...localErrors, ...backendErrors];
}

function hasVisibleError(fieldName: keyof EditablePolicySettings, field: FieldErrorState): boolean {
  return fieldErrorMessages(fieldName, field).length > 0;
}

function fieldErrorId(
  fieldName: keyof EditablePolicySettings,
  field: FieldErrorState,
  id: string,
): string | undefined {
  return hasVisibleError(fieldName, field) ? id : undefined;
}

watch(
  formValues,
  (settings) => {
    if (!sameSettings(settings, props.settings)) emit('update:settings', { ...settings });
  },
  { deep: true, flush: 'sync' },
);

watch(
  () => props.sourceRevisionId,
  () => settingsForm.reset({ ...props.settings }),
  { flush: 'sync' },
);

watch(
  () => props.settings,
  (settings) => {
    if (!sameSettings(formValues.value, settings)) settingsForm.reset({ ...settings });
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

:global([data-policy-tax-settings-root] input[data-slot='input']) {
  appearance: none;
  border: 1px solid var(--input);
  border-radius: var(--radius-md);
  background-color: transparent;
  color: var(--foreground);
  font-family: inherit;
  font-size: var(--tw-text-sm);
  line-height: var(--tw-text-sm--line-height);
}
</style>
