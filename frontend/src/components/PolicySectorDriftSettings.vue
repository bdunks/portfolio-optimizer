<template>
  <section
    class="workspace-foundation sector-drift-root tw:min-w-0"
    data-workspace-foundation
    data-policy-sector-drift-root
    :aria-labelledby="`${sectionId}-title`"
  >
    <Card class="tw:min-w-0">
      <CardHeader>
        <CardTitle
          :id="`${sectionId}-title`"
          class="sector-drift-title"
          role="heading"
          aria-level="2"
        >
          Sector Drift
        </CardTitle>
        <CardDescription class="sector-drift-intro tw:m-0">
          Sector exposure is automatically benchmarked against cached ITOT ETF look-through
          holdings, so no manual sector targets are needed. Leave the limit blank to disable the
          sector drift cap (sent as null).
        </CardDescription>
      </CardHeader>
      <CardContent>
        <Alert
          v-if="unmatchedSectorDriftErrors.length"
          variant="destructive"
          role="alert"
          class="tw:mb-4"
        >
          <AlertDescription>
            <ul class="tw:m-0 tw:list-disc tw:space-y-1 tw:pl-5">
              <li
                v-for="(issue, index) in unmatchedSectorDriftErrors"
                :key="`${index}:${issue.code}:${issue.field}`"
              >
                {{ issue.message }}
              </li>
            </ul>
          </AlertDescription>
        </Alert>

        <form :id="`${sectionId}-form`" aria-label="Sector drift settings" @submit.prevent>
          <FieldGroup class="tw:max-w-md">
            <driftForm.Field name="max_sector_drift_pp">
              <template #default="{ field }">
                <UiField :data-invalid="hasVisibleError(field) ? 'true' : undefined">
                  <FieldLabel :for="`${sectionId}-max-sector-drift-pp`">
                    Max Sector Drift (± pp, vs. ITOT)
                  </FieldLabel>
                  <Input
                    :id="`${sectionId}-max-sector-drift-pp`"
                    :model-value="field.state.value ?? ''"
                    inputmode="decimal"
                    placeholder="Leave blank to disable"
                    :aria-invalid="hasVisibleError(field) ? 'true' : undefined"
                    :aria-describedby="describedById(field)"
                    @update:model-value="handleDriftInput(field, String($event ?? ''))"
                    @blur="field.handleBlur"
                  />
                  <FieldDescription :id="`${sectionId}-max-sector-drift-pp-help`" class="tw:m-0">
                    Percentage-point tolerance relative to ITOT sector weights; blank disables the
                    cap. Non-blank decimal strings are preserved without rounding.
                  </FieldDescription>
                  <FieldError
                    v-if="errorMessages(field).length"
                    :id="`${sectionId}-max-sector-drift-pp-error`"
                    :errors="errorMessages(field)"
                  />
                </UiField>
              </template>
            </driftForm.Field>
          </FieldGroup>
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
import { policySectorDriftSchema } from '@/forms/policy-sector-drift';
import type { PolicyValidationErrorResponse } from '@/types/api';

const props = withDefaults(
  defineProps<{
    maxSectorDriftPp: string | null;
    sourceRevisionId: string | null;
    validationErrors?: readonly PolicyValidationErrorResponse[];
  }>(),
  {
    validationErrors: () => [],
  },
);

const emit = defineEmits<{
  'update:max-sector-drift-pp': [value: string | null];
}>();

const sectionId = useId();

const sectorDriftErrors = computed(() =>
  props.validationErrors.filter(
    (error) => error.section === 'sector_drift' || error.field === 'max_sector_drift_pp',
  ),
);

const fieldBackendErrors = computed(() =>
  sectorDriftErrors.value
    .filter((error) => error.field === 'max_sector_drift_pp')
    .map((error) => error.message),
);

const unmatchedSectorDriftErrors = computed(() =>
  sectorDriftErrors.value.filter((error) => error.field !== 'max_sector_drift_pp'),
);

const driftForm = useForm({
  formId: `${sectionId}-form`,
  defaultValues: { max_sector_drift_pp: props.maxSectorDriftPp },
  validators: { onChange: policySectorDriftSchema },
});

const formValues = driftForm.useSelector((state) => state.values);

type DriftFieldState = {
  state: { meta: { isTouched: boolean; errors: readonly unknown[] } };
  handleChange: (value: string | null) => void;
};

function handleDriftInput(field: DriftFieldState, rawValue: string): void {
  field.handleChange(rawValue.trim() === '' ? null : rawValue);
}

function errorMessages(field: DriftFieldState): Array<string | { message: string | undefined }> {
  const localErrors = field.state.meta.isTouched
    ? (field.state.meta.errors as Array<string | { message: string | undefined }>)
    : [];
  return [...localErrors, ...fieldBackendErrors.value];
}

function hasVisibleError(field: DriftFieldState): boolean {
  return errorMessages(field).length > 0;
}

function describedById(field: DriftFieldState): string {
  const helpId = `${sectionId}-max-sector-drift-pp-help`;
  return hasVisibleError(field) ? `${helpId} ${sectionId}-max-sector-drift-pp-error` : helpId;
}

watch(
  formValues,
  (values) => {
    if (values.max_sector_drift_pp !== props.maxSectorDriftPp) {
      emit('update:max-sector-drift-pp', values.max_sector_drift_pp);
    }
  },
  { deep: true, flush: 'sync' },
);

watch(
  () => props.sourceRevisionId,
  () => driftForm.reset({ max_sector_drift_pp: props.maxSectorDriftPp }),
  { flush: 'sync' },
);

watch(
  () => props.maxSectorDriftPp,
  (value) => {
    if (formValues.value.max_sector_drift_pp !== value) {
      driftForm.reset({ max_sector_drift_pp: value });
    }
  },
  { flush: 'sync' },
);
</script>

<style scoped>
:global([data-policy-sector-drift-root]) {
  color: var(--foreground);
}

:global([data-policy-sector-drift-root] .sector-drift-title) {
  color: var(--foreground);
  font-size: var(--tw-text-lg);
  font-weight: var(--tw-font-weight-semibold);
  letter-spacing: var(--tw-tracking-tight);
  line-height: var(--tw-text-lg--line-height);
}

:global([data-policy-sector-drift-root] .sector-drift-intro) {
  color: var(--muted-foreground);
  font-size: var(--tw-text-sm);
  font-weight: var(--tw-font-weight-normal);
  line-height: var(--tw-text-sm--line-height);
}

:global([data-policy-sector-drift-root] input[data-slot='input']) {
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
