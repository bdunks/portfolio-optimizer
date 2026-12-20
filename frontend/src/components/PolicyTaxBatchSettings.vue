<template>
  <section
    class="workspace-foundation tax-settings-root min-w-0"
    data-workspace-foundation
    data-policy-tax-settings-root
    :aria-labelledby="`${sectionId}-title`"
  >
    <Card class="min-w-0">
      <CardHeader>
        <CardTitle
          :id="`${sectionId}-title`"
          class="text-lg font-semibold tracking-tight leading-7"
          role="heading"
          aria-level="2"
        >
          Tax &amp; Transition Settings
        </CardTitle>
        <CardDescription class="m-0 text-sm text-muted-foreground">
          Set the tax facts and protections used to estimate and review proposed trades.
        </CardDescription>
      </CardHeader>
      <CardContent>
        <Alert
          v-if="unmatchedSettingsErrors.length"
          variant="destructive"
          role="alert"
          class="mb-4"
        >
          <AlertDescription>
            <ul class="m-0 list-disc space-y-1 pl-5">
              <li
                v-for="(issue, index) in unmatchedSettingsErrors"
                :key="`${index}:${issue.code}:${issue.field}`"
              >
                {{ issue.message }}
              </li>
            </ul>
          </AlertDescription>
        </Alert>

        <p v-if="taxFactsLocked || taxFactsUnverified" class="mb-4 text-sm" role="status">
          {{
            taxFactsLocked
              ? 'Actual YTD, rates, carryforwards and retained-loss assumptions are locked until you finish the transition.'
              : 'Tax facts are not editable until transition status is confirmed.'
          }}
          Other policy settings remain editable.
        </p>
        <TooltipProvider>
          <form
            :id="`${sectionId}-form`"
            aria-label="Tax and transition settings"
            class="flex flex-col gap-6"
            @submit.prevent
          >
            <div
              v-for="group in visibleFieldGroups"
              :key="group.key"
              class="tax-settings-group flex flex-col gap-3 rounded-lg border bg-muted/20 p-3"
            >
              <h3 class="m-0 text-sm font-semibold">
                {{ group.title }}
              </h3>
              <FieldDescription v-if="group.helpTop" class="text-sm text-muted-foreground m-0">
                {{ group.helpTop }}
              </FieldDescription>
              <FieldGroup class="tax-fields grid grid-cols-1 gap-4 md:grid-cols-2">
                <PolicyTaxSettingField
                  v-for="parameter in group.fields"
                  :key="parameter.name"
                  :input-id="`${sectionId}-${parameter.idSuffix}`"
                  :error-id="`${sectionId}-${parameter.idSuffix}-error`"
                  :label="parameter.label"
                  :model-value="settings[parameter.name] ?? ''"
                  :inputmode="parameter.inputmode"
                  v-bind="fieldAddonProps(parameter)"
                  :help="parameter.help"
                  :disabled="
                    (taxFactsLocked || taxFactsUnverified) &&
                    lockedTaxSettings.some((key) => key === parameter.name)
                  "
                  :errors="fieldErrorMessages(parameter.name)"
                  @update:model-value="emit('change-setting', parameter.name, $event)"
                  @blur="touchedFields.add(parameter.name)"
                />
              </FieldGroup>
            </div>
          </form>
        </TooltipProvider>
      </CardContent>
    </Card>
  </section>
</template>

<script setup lang="ts">
import { computed, reactive, useId } from 'vue';
import PolicyTaxSettingField from '@/components/PolicyTaxSettingField.vue';
import { Alert, AlertDescription } from '@/components/ui/alert';
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from '@/components/ui/card';
import { FieldDescription, FieldGroup } from '@/components/ui/field';
import { TooltipProvider } from '@/components/ui/tooltip';
import { policySettingErrors } from '@/pages/policy-form';
import type { EditablePolicySettings, LoadedTaxRates } from '@/pages/policy-form';
import type { PolicyValidationErrorResponse } from '@/pages/policy-form';
import { lockedTaxSettings } from '@/utils/transition-display';

const props = withDefaults(
  defineProps<{
    settings: EditablePolicySettings;
    loadedTaxRates: LoadedTaxRates | undefined;
    taxFactsLocked?: boolean;
    taxFactsUnverified?: boolean;

    validationErrors?: readonly PolicyValidationErrorResponse[];
  }>(),
  {
    validationErrors: () => [],
  },
);
const emit = defineEmits<{
  'change-setting': [key: keyof EditablePolicySettings, value: string];
}>();
const sectionId = useId();
const touchedFields = reactive(new Set<keyof EditablePolicySettings>());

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
    label: 'Retained-loss credit cap (USD)',
    inputmode: 'decimal',
    prefix: '$',
    help: 'Caps the net loss eligible for discounted carryforward credit, not the losses you can realize. The modeled ordinary deduction is still capped at $3,000; carryforward credit is discounted by 50%.',
  },
  {
    name: 'gain_budget_usd',
    idSuffix: 'gain-budget',
    label: 'Gross gains allowed (USD)',
    inputmode: 'decimal',
    placeholder: 'No limit',
    prefix: '$',
    help: 'Sum of all positive realized lot gains, without loss offsets. Zero bars appreciated-lot sales.',
  },
  {
    name: 'max_incremental_tax_cost_usd',
    idSuffix: 'max-incremental-tax-cost',
    label: 'Maximum added tax (USD)',
    inputmode: 'decimal',
    placeholder: 'No limit',
    prefix: '$',
    help: 'Limits the modeled tax increase after netting. A zero tax cap can still allow gains offset by losses.',
  },
];

const harvestFields: readonly SettingFieldConfig[] = [
  {
    name: 'min_tlh_loss_pct',
    idSuffix: 'min-tlh-loss-pct',
    label: 'Minimum loss per lot (%)',
    inputmode: 'decimal',
    suffix: '%',
    help: 'Minimum ETF loss as a percentage of the amount recommended for sale (0–100; 0 disables). Does not apply to individual stock exits.',
  },
  {
    name: 'min_tlh_loss_usd',
    idSuffix: 'min-tlh-loss-usd',
    label: 'Minimum loss per lot (USD)',
    inputmode: 'decimal',
    prefix: '$',
    help: 'Minimum dollar loss on the proposed ETF lot quantity (0 disables). Does not apply to individual stock exits.',
  },
];

type VisibleFieldGroup = {
  key: string;
  title: string;
  helpTop?: string;
  fields: readonly SettingFieldConfig[];
};

const visibleFieldGroups: readonly VisibleFieldGroup[] = [
  {
    key: 'tax-carryforwards',
    title: 'Tax facts',
    helpTop:
      'Enter ST/LT marginal tax rates as percentages (0–100; e.g., 37 means 37% and is saved on the API as 0.37). Blank rates stay null and make tax estimates unavailable.',
    fields: taxAndCarryforwardFields,
  },
  {
    key: 'ceilings',
    title: 'Independent ceilings',
    helpTop:
      'Blank means uncapped for a proposed basket; zero is binding. An open transition also uses the tighter opening and current ceiling, without resetting prior estimates.',
    fields: tlhAndBudgetFields.slice(1),
  },
  {
    key: 'retained-loss',
    title: 'Retained-loss credit',
    fields: tlhAndBudgetFields.slice(0, 1),
  },
  {
    key: 'harvest',
    title: 'What counts as a harvest?',
    helpTop: 'Each ETF lot sale must pass both enabled tests. Zero disables only that test.',
    fields: harvestFields,
  },
];

const renderedFieldNames = new Set<string>(
  visibleFieldGroups.flatMap((group) => group.fields.map((field) => field.name)),
);
const settingsSectionErrors = computed(() =>
  props.validationErrors.filter((error) => error.section === 'settings'),
);
const unmatchedSettingsErrors = computed(() =>
  settingsSectionErrors.value.filter((error) => !renderedFieldNames.has(error.field)),
);

const localSettingErrors = computed(() =>
  policySettingErrors(props.settings, props.loadedTaxRates),
);

function fieldErrorMessages(fieldName: keyof EditablePolicySettings): string[] {
  const localError = touchedFields.has(fieldName) ? localSettingErrors.value[fieldName] : undefined;
  const backendErrors = settingsSectionErrors.value
    .filter((error) => error.field === fieldName)
    .map((error) => error.message);
  return [...(localError === undefined ? [] : [localError]), ...backendErrors];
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
</script>
