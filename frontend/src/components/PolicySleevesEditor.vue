<template>
  <section
    class="policy-sleeves-editor-root workspace-foundation tw:min-w-0"
    data-workspace-foundation
    data-policy-sleeves-root
    ref="sleeveEditorRoot"
    :aria-labelledby="`${sectionId}-title`"
  >
    <Card class="tw:min-w-0">
      <CardHeader>
        <div
          class="tw:flex tw:flex-col tw:gap-4 tw:md:flex-row tw:md:items-start tw:md:justify-between"
        >
          <div class="tw:min-w-0 tw:flex-1">
            <h2 :id="`${sectionId}-title`" class="policy-sleeves-title">
              Sleeves and allocation targets
            </h2>
            <CardDescription class="policy-sleeves-description">
              Top-level targets and every populated nested allocation must total exactly 100%. Drift
              bands use percentage points. No tolerance, implicit cash sleeve, or normalization is
              applied. Transition progress uses an explicitly designated destination sub-sleeve and
              all descendants regardless of security type; it remains unavailable when no
              destination is configured.
            </CardDescription>
          </div>
          <Button type="button" variant="outline" size="sm" @click="addSleeve(null)">
            <Plus aria-hidden="true" />
            Add allocation
          </Button>
        </div>
      </CardHeader>

      <CardContent class="tw:min-w-0">
        <Alert
          v-if="sleeveSectionErrors.length"
          role="status"
          aria-live="polite"
          variant="destructive"
          class="tw:mb-4"
        >
          <AlertTitle>Sleeve and target validation issues</AlertTitle>
          <AlertDescription>
            <ul class="tw:list-disc tw:pl-5">
              <li
                v-for="(issue, index) in sleeveSectionErrors"
                :key="`${index}:${issue.code}:${issue.sleeve_key ?? ''}:${issue.field}`"
              >
                <template v-if="issue.sleeve_key"
                  ><strong>{{ issue.sleeve_key }}</strong> — </template
                >{{ issue.message }}
              </li>
            </ul>
          </AlertDescription>
        </Alert>

        <Alert
          v-if="deleteError && !pendingDeleteSleeve"
          variant="destructive"
          role="alert"
          class="tw:mb-4"
        >
          <AlertDescription>{{ deleteError }}</AlertDescription>
        </Alert>

        <Table
          role="region"
          aria-label="Sleeve allocation policy settings"
          tabindex="0"
          class="tw:min-w-[96rem]"
        >
          <TableCaption class="tw:sr-only">
            Configured sleeves and their allocation policy settings
          </TableCaption>
          <TableHeader>
            <TableRow v-for="headerGroup in table.getHeaderGroups()" :key="headerGroup.id">
              <TableHead v-for="header in headerGroup.headers" :key="header.id" scope="col">
                <FlexRender v-if="!header.isPlaceholder" :header="header" />
              </TableHead>
            </TableRow>
          </TableHeader>
          <sleeveForm.Field name="sleeves">
            <template #default>
              <TableBody>
                <TableRow
                  v-for="row in tableRows"
                  :key="row.id"
                  :data-sleeve-key="row.original.sleeve_key"
                  :data-parent-sleeve-key="row.original.parent_sleeve_key ?? ''"
                  :data-hierarchy-depth="displayRowByKey.get(row.original.sleeve_key)?.depth ?? 0"
                >
                  <template v-for="cell in row.getAllCells()" :key="cell.id">
                    <TableHead
                      v-if="cell.column.id === 'order'"
                      scope="row"
                      class="tw:text-left tw:font-medium"
                    >
                      <FlexRender :cell="cell" />
                    </TableHead>
                    <TableCell v-else>
                      <FlexRender :cell="cell" />
                    </TableCell>
                  </template>
                </TableRow>
                <TableEmpty v-if="tableRows.length === 0" :colspan="columns.length">
                  <Empty class="tw:border-0 tw:bg-transparent">
                    <EmptyHeader>
                      <EmptyTitle>No sleeves configured</EmptyTitle>
                      <EmptyDescription>
                        No allocations configured. Add an allocation and enter its policy values.
                      </EmptyDescription>
                    </EmptyHeader>
                  </Empty>
                </TableEmpty>
              </TableBody>
            </template>
          </sleeveForm.Field>
        </Table>

        <div
          v-if="flaggedAllowedSecurities.length || unmatchedAllowedSecurityErrors.length"
          role="region"
          data-orphaned-etf-cleanup
          :aria-labelledby="`${sectionId}-orphaned-etf-title`"
          class="tw:mt-4 tw:space-y-3 tw:rounded-md tw:border tw:border-destructive/40 tw:bg-destructive/5 tw:p-4"
        >
          <div class="tw:space-y-1">
            <h3 :id="`${sectionId}-orphaned-etf-title`" class="tw:text-base tw:font-semibold">
              Orphaned or invalid replacement ETF candidates
            </h3>
            <p class="tw:text-sm tw:text-muted-foreground">
              Assign each candidate below to an enabled sleeve (and valid child sub-sleeve if
              needed), or remove it directly.
            </p>
          </div>

          <Alert v-if="unmatchedAllowedSecurityErrors.length" variant="destructive" role="alert">
            <AlertDescription>
              <ul class="tw:m-0 tw:list-disc tw:space-y-1 tw:pl-5">
                <li
                  v-for="(issue, index) in unmatchedAllowedSecurityErrors"
                  :key="`${index}:${issue.code}:${issue.sleeve_key ?? ''}:${issue.ticker ?? ''}`"
                >
                  <template v-if="issue.ticker"
                    ><strong>{{ issue.ticker }}</strong> — </template
                  >{{ issue.message }}
                </li>
              </ul>
            </AlertDescription>
          </Alert>

          <div v-if="flaggedAllowedSecurities.length" class="tw:grid tw:gap-3">
            <div
              v-for="item in flaggedAllowedSecurities"
              :key="`${item.index}:${item.security.ticker}:${item.security.sleeve_key}`"
              :data-orphaned-candidate-index="item.index"
              class="tw:grid tw:gap-3 tw:rounded-md tw:border tw:bg-background tw:p-3 tw:lg:grid-cols-[minmax(12rem,1.2fr)_minmax(13rem,1fr)_minmax(13rem,1fr)_auto] tw:lg:items-start"
            >
              <div class="tw:space-y-1">
                <div class="tw:font-medium">
                  {{ item.security.ticker.trim() || 'Missing ticker' }}
                </div>
                <div class="tw:text-xs tw:text-muted-foreground">
                  {{ item.reasons.join(' ') || 'Requires attention' }}
                </div>
                <FieldError
                  v-if="item.backendErrors.length"
                  :id="orphanedControlId(item.index, 'error')"
                  :errors="item.backendErrors"
                />
              </div>

              <Field :data-invalid="item.parentInvalid ? 'true' : undefined">
                <FieldLabel
                  :id="orphanedControlId(item.index, 'parent-label')"
                  :for="orphanedControlId(item.index, 'parent')"
                >
                  Reassign sleeve for
                  {{ item.security.ticker.trim() || `candidate ${item.index + 1}` }}
                </FieldLabel>
                <Select
                  :model-value="
                    selectedOrphanedOptionValue(
                      orphanedParentOptions(item.security),
                      item.security.sleeve_key,
                    )
                  "
                  @update:model-value="reassignOrphanedParent(item.index, String($event ?? ''))"
                >
                  <SelectTrigger
                    :id="orphanedControlId(item.index, 'parent')"
                    :aria-labelledby="orphanedControlId(item.index, 'parent-label')"
                    class="tw:w-full"
                    :aria-invalid="item.parentInvalid ? 'true' : undefined"
                  >
                    <SelectValue placeholder="Choose sleeve" />
                  </SelectTrigger>
                  <SelectContent>
                    <SelectGroup>
                      <SelectItem
                        v-for="option in orphanedParentOptions(item.security)"
                        :key="option.value"
                        :value="option.value"
                        :disabled="option.disabled ?? false"
                      >
                        {{ option.label }}
                      </SelectItem>
                    </SelectGroup>
                  </SelectContent>
                </Select>
              </Field>

              <Field
                v-if="
                  enabledChildren(item.security.sleeve_key).length > 0 ||
                  item.security.sub_sleeve_key != null
                "
                :data-invalid="item.subInvalid ? 'true' : undefined"
              >
                <FieldLabel
                  :id="orphanedControlId(item.index, 'sub-label')"
                  :for="orphanedControlId(item.index, 'sub')"
                >
                  Reassign sub-sleeve for
                  {{ item.security.ticker.trim() || `candidate ${item.index + 1}` }}
                </FieldLabel>
                <Select
                  :model-value="
                    selectedOrphanedOptionValue(
                      orphanedSubSleeveOptions(item.security),
                      item.security.sub_sleeve_key ?? null,
                    )
                  "
                  @update:model-value="reassignOrphanedSubSleeve(item.index, String($event ?? ''))"
                >
                  <SelectTrigger
                    :id="orphanedControlId(item.index, 'sub')"
                    :aria-labelledby="orphanedControlId(item.index, 'sub-label')"
                    class="tw:w-full"
                    :aria-invalid="item.subInvalid ? 'true' : undefined"
                  >
                    <SelectValue placeholder="None (parent sleeve)" />
                  </SelectTrigger>
                  <SelectContent>
                    <SelectGroup>
                      <SelectItem
                        v-for="option in orphanedSubSleeveOptions(item.security)"
                        :key="option.value"
                        :value="option.value"
                        :disabled="option.disabled ?? false"
                      >
                        {{ option.label }}
                      </SelectItem>
                    </SelectGroup>
                  </SelectContent>
                </Select>
              </Field>
              <div v-else class="tw:hidden tw:lg:block" />

              <div class="tw:flex tw:items-end tw:lg:pt-6">
                <Button
                  type="button"
                  variant="destructive"
                  size="sm"
                  :aria-label="`Remove orphaned candidate ${item.security.ticker.trim() || `entry ${item.index + 1}`}`"
                  @click="removeOrphanedSecurity(item.index)"
                >
                  <Trash2 aria-hidden="true" />
                  Remove
                </Button>
              </div>
            </div>
          </div>
        </div>

        <Sheet v-model:open="contextualSettingsOpen">
          <SheetContent
            v-if="contextualSettingsSleeve"
            side="right"
            class="tw:gap-6"
            @close-auto-focus="restoreSettingsFocus"
          >
            <SheetHeader>
              <SheetTitle>
                Settings for
                {{ contextualSettingsSleeve.display_name || contextualSettingsSleeve.sleeve_key }}
              </SheetTitle>
              <SheetDescription>
                Choose where this allocation sits in the hierarchy. Top-level targets are
                percentages of the portfolio; nested targets are percentages of their parent. Use
                the Sleeve Role column to choose the allocation's role.
              </SheetDescription>
            </SheetHeader>

            <FieldGroup class="tw:gap-4">
              <Field :data-invalid="contextualParentErrors.length ? 'true' : undefined">
                <FieldLabel
                  :id="contextualControlId('parent-label')"
                  :for="contextualControlId('parent')"
                >
                  Parent sleeve for
                  {{ contextualSettingsSleeve.display_name || contextualSettingsSleeve.sleeve_key }}
                </FieldLabel>
                <Select
                  :model-value="contextualParentValue"
                  @update:model-value="
                    setSleeveParent(contextualSettingsSleeve.sleeve_key, String($event ?? ''))
                  "
                >
                  <SelectTrigger
                    :id="contextualControlId('parent')"
                    :aria-labelledby="contextualControlId('parent-label')"
                    class="tw:w-full"
                    :aria-invalid="contextualParentErrors.length ? 'true' : undefined"
                    :aria-describedby="
                      contextualParentErrors.length
                        ? contextualControlId('parent-error')
                        : undefined
                    "
                  >
                    <SelectValue placeholder="Choose parent" />
                  </SelectTrigger>
                  <SelectContent>
                    <SelectGroup>
                      <SelectItem
                        v-for="option in contextualParentOptions"
                        :key="option.value"
                        :value="option.value"
                      >
                        {{ option.label }}
                      </SelectItem>
                    </SelectGroup>
                  </SelectContent>
                </Select>
                <FieldError
                  v-if="contextualParentErrors.length"
                  :id="contextualControlId('parent-error')"
                  :errors="contextualParentErrors"
                />
              </Field>
            </FieldGroup>
          </SheetContent>
        </Sheet>

        <sleeveForm.Field name="deletion">
          <template #default="{ field }">
            <Card
              v-if="pendingDeleteSleeve"
              role="group"
              class="tw:mt-4 tw:min-w-0"
              :aria-labelledby="`${sectionId}-delete-title`"
            >
              <CardHeader>
                <h3 :id="`${sectionId}-delete-title`" class="policy-sleeves-delete-title">
                  Delete {{ pendingDeleteSleeve.display_name || pendingDeleteSleeve.sleeve_key }}
                </h3>
                <CardDescription>
                  Choose an enabled destination for any holdings currently assigned here.
                  Reassignments are explicit; no holdings are silently orphaned.
                </CardDescription>
              </CardHeader>
              <CardContent class="tw:min-w-0 tw:gap-3">
                <FieldGroup class="tw:gap-3">
                  <Field v-if="heldInSleeve(pendingDeleteSleeve.sleeve_key).length">
                    <FieldLabel
                      :id="`${sectionId}-delete-holdings-label`"
                      :for="`${sectionId}-delete-holdings`"
                    >
                      Holding reassignment destination
                    </FieldLabel>
                    <Select
                      :model-value="
                        selectedOptionValue(
                          deletionTargetOptions,
                          'delete-holdings',
                          field.state.value.targetKey,
                        )
                      "
                      @update:model-value="
                        setDeletionTarget(field.state.value, String($event ?? ''))
                      "
                    >
                      <SelectTrigger
                        :id="`${sectionId}-delete-holdings`"
                        :aria-labelledby="`${sectionId}-delete-holdings-label`"
                        class="tw:w-full"
                      >
                        <SelectValue placeholder="Choose destination" />
                      </SelectTrigger>
                      <SelectContent>
                        <SelectGroup>
                          <SelectItem
                            v-for="option in deletionTargetOptions"
                            :key="option.value"
                            :value="option.value"
                          >
                            {{ option.label }}
                          </SelectItem>
                        </SelectGroup>
                      </SelectContent>
                    </Select>
                  </Field>

                  <FieldGroup
                    v-for="child in childrenOf(pendingDeleteSleeve.sleeve_key)"
                    :key="child.sleeve_key"
                    class="tw:min-w-0"
                  >
                    <Field>
                      <FieldLabel
                        :id="`${sectionId}-delete-parent-${encodeURIComponent(child.sleeve_key)}-label`"
                        :for="`${sectionId}-delete-parent-${encodeURIComponent(child.sleeve_key)}`"
                      >
                        Move child “{{ child.display_name || child.sleeve_key }}” under
                      </FieldLabel>
                      <Select
                        :model-value="
                          selectedOptionValue(
                            deletionParentOptions(pendingDeleteSleeve.sleeve_key, child.sleeve_key),
                            `delete-parent-${child.sleeve_key}`,
                            field.state.value.childReparents[child.sleeve_key],
                          )
                        "
                        @update:model-value="
                          setDeletionParent(
                            field.state.value,
                            child.sleeve_key,

                            String($event ?? ''),
                          )
                        "
                      >
                        <SelectTrigger
                          :id="`${sectionId}-delete-parent-${encodeURIComponent(child.sleeve_key)}`"
                          :aria-labelledby="`${sectionId}-delete-parent-${encodeURIComponent(child.sleeve_key)}-label`"
                          class="tw:w-full"
                        >
                          <SelectValue placeholder="Choose new parent" />
                        </SelectTrigger>
                        <SelectContent>
                          <SelectGroup>
                            <SelectItem
                              v-for="option in deletionParentOptions(
                                pendingDeleteSleeve.sleeve_key,
                                child.sleeve_key,
                              )"
                              :key="option.value"
                              :value="option.value"
                            >
                              {{ option.label }}
                            </SelectItem>
                          </SelectGroup>
                        </SelectContent>
                      </Select>
                    </Field>
                  </FieldGroup>
                </FieldGroup>

                <Alert v-if="deleteError" variant="destructive" role="alert">
                  <AlertDescription>{{ deleteError }}</AlertDescription>
                </Alert>
                <div class="tw:flex tw:flex-wrap tw:items-center tw:gap-2">
                  <Button
                    type="button"
                    variant="destructive"
                    size="sm"
                    @click="confirmDeleteSleeve"
                  >
                    <Trash2 aria-hidden="true" />
                    Confirm delete
                  </Button>
                  <Button type="button" variant="ghost" size="sm" @click="cancelDeleteSleeve">
                    Cancel
                  </Button>
                </div>
              </CardContent>
            </Card>
          </template>
        </sleeveForm.Field>
      </CardContent>
    </Card>
  </section>
</template>

<script setup lang="ts">
import { useForm } from '@tanstack/vue-form';
import { FlexRender, tableFeatures as createTableFeatures, useTable } from '@tanstack/vue-table';
import type { ColumnDef } from '@tanstack/vue-table';
import { Plus, Trash2 } from '@lucide/vue';
import type { Component } from 'vue';
import { computed, h, nextTick, ref, shallowRef, useId, watch } from 'vue';
import PolicySleeveTableCell from '@/components/PolicySleeveTableCell.vue';
import type { PolicySleeveColumnKind } from '@/components/PolicySleeveTableCell.vue';
import { Alert, AlertDescription, AlertTitle } from '@/components/ui/alert';
import { Button } from '@/components/ui/button';
import { Card, CardContent, CardDescription, CardHeader } from '@/components/ui/card';
import { Empty, EmptyDescription, EmptyHeader, EmptyTitle } from '@/components/ui/empty';
import { Field, FieldError, FieldGroup, FieldLabel } from '@/components/ui/field';
import {
  Select,
  SelectContent,
  SelectGroup,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from '@/components/ui/select';

import {
  Sheet,
  SheetContent,
  SheetDescription,
  SheetHeader,
  SheetTitle,
} from '@/components/ui/sheet';
import {
  Table,
  TableBody,
  TableCaption,
  TableCell,
  TableEmpty,
  TableHead,
  TableHeader,
  TableRow,
} from '@/components/ui/table';
import { policySleevesFormSchema } from '@/forms/policy-sleeves';
import type { PolicySleeveFormRow, PolicySleevesFormValues } from '@/forms/policy-sleeves';
import {
  getSleeveRole,
  sleeveRoleFlags,
  type EditablePolicyDraft,
  type EditableSleeve,
  type EditableSleeveRole,
} from '@/pages/policy-form';
import type {
  AllowedSecurityInput,
  PolicyValidationErrorResponse,
  PositionResponse,
} from '@/types/api';

const props = withDefaults(
  defineProps<{
    draft: EditablePolicyDraft;
    positions: readonly PositionResponse[] | null;
    validationErrors?: readonly PolicyValidationErrorResponse[];
    sourceRevisionId: string | null;
  }>(),
  {
    validationErrors: () => [],
  },
);
const emit = defineEmits<{
  'update:sleeves': [sleeves: EditableSleeve[]];
  'update:allowed-securities': [securities: AllowedSecurityInput[]];
  'update:reassignments': [
    reassignments: Record<string, string>,
    reassignmentHoldings: Record<string, string[]>,
  ];
  'open-replacements': [sleeveKey: string, trigger: HTMLElement];
}>();

const sectionId = useId();
const sleeveEditorRoot = ref<HTMLElement | null>(null);
let nextSleeveNumber = 1;

function copySleeves(sleeves: readonly PolicySleeveFormRow[]): PolicySleeveFormRow[] {
  return sleeves.map((sleeve) => ({ ...sleeve }));
}

function toFormSleeve(sleeve: EditableSleeve, index: number): PolicySleeveFormRow {
  return {
    sleeve_key: sleeve.sleeve_key,
    display_name: sleeve.display_name,
    sort_order: sleeve.sort_order ?? index,
    parent_sleeve_key: sleeve.parent_sleeve_key ?? null,
    target_pct: sleeve.target_pct,
    drift_band_pp: sleeve.drift_band_pp,
    is_direct_index_container: sleeve.is_direct_index_container ?? false,
    is_direct_index_sleeve: sleeve.is_direct_index_sleeve ?? false,
    is_transition_destination: sleeve.is_transition_destination ?? false,
    is_cash_sleeve: sleeve.is_cash_sleeve ?? false,
    enabled: sleeve.enabled ?? true,
  };
}

function toEditableSleeve(sleeve: PolicySleeveFormRow): EditableSleeve {
  return { ...sleeve };
}

function sameSleeves(left: readonly EditableSleeve[], right: readonly EditableSleeve[]): boolean {
  return (
    left.length === right.length &&
    left.every((sleeve, index) => {
      const other = right[index];
      if (!other) return false;
      const keys = new Set([...Object.keys(sleeve), ...Object.keys(other)]);
      return Array.from(keys).every(
        (key) =>
          Object.prototype.hasOwnProperty.call(sleeve, key) ===
            Object.prototype.hasOwnProperty.call(other, key) &&
          Object.is(sleeve[key as keyof EditableSleeve], other[key as keyof EditableSleeve]),
      );
    })
  );
}

const initialFormValues: PolicySleevesFormValues = {
  sleeves: props.draft.sleeves.map(toFormSleeve),
  deletion: { sleeveKey: '', targetKey: '', childReparents: {} },
};
const sleeveForm = useForm({
  defaultValues: initialFormValues,
  validators: { onChange: policySleevesFormSchema },
});
const formValues = sleeveForm.useSelector((state) => state.values);
const sleeves = computed(() => formValues.value.sleeves);

const contextualSettingsKey = shallowRef('');
const contextualSettingsOpen = ref(false);
const collapsedSleeveKeys = shallowRef(new Set<string>());
const contextualSettingsSleeve = computed(
  () => sleeves.value.find((sleeve) => sleeve.sleeve_key === contextualSettingsKey.value) ?? null,
);
const contextualParentOptions = computed(() =>
  contextualSettingsSleeve.value ? parentOptions(contextualSettingsSleeve.value) : [],
);
const contextualParentValue = computed(() =>
  contextualSettingsSleeve.value
    ? selectedOptionValue(
        contextualParentOptions.value,
        'parent',
        contextualSettingsSleeve.value.parent_sleeve_key,
      )
    : optionToken('parent', ''),
);
const deletion = computed(() => formValues.value.deletion);
const sleeveSectionErrors = computed(() =>
  props.validationErrors.filter(
    (error) => error.section === 'sleeves' || error.section === 'reassignments',
  ),
);
const contextualParentErrors = computed(() => {
  const key = contextualSettingsSleeve.value?.sleeve_key;
  if (!key) return [];
  return sleeveSectionErrors.value
    .filter((error) => error.sleeve_key === key && error.field === 'parent_sleeve_key')
    .map((error) => error.message);
});
const allowedSecurityErrors = computed(() =>
  props.validationErrors.filter((error) => error.section === 'allowed_securities'),
);
const reassignments = computed(() => props.draft.reassignments);
const enabledSleeves = computed(() => sleeves.value.filter((sleeve) => sleeve.enabled !== false));
const enabledTopLevelSleeves = computed(() =>
  enabledSleeves.value.filter((sleeve) => !sleeve.parent_sleeve_key),
);
const pendingDeleteSleeve = computed(
  () => sleeves.value.find((sleeve) => sleeve.sleeve_key === deletion.value.sleeveKey) ?? null,
);

watch(
  formValues,
  (values) => {
    const nextSleeves = values.sleeves.map(toEditableSleeve);
    if (!sameSleeves(nextSleeves, props.draft.sleeves)) {
      emit('update:sleeves', nextSleeves);
    }
  },
  { deep: true, flush: 'sync' },
);

watch(
  () => props.draft.sleeves,
  (nextSleeves) => {
    if (!sameSleeves(sleeves.value.map(toEditableSleeve), nextSleeves)) {
      sleeveForm.setFieldValue('sleeves', nextSleeves.map(toFormSleeve));
    }
  },
  { deep: true, flush: 'sync' },
);

watch(
  () =>
    `${props.sourceRevisionId ?? ''}:${JSON.stringify(props.draft.sleeves.map((sleeve) => sleeve.sleeve_key))}`,
  cancelDeleteSleeve,
);

function setSleeves(next: PolicySleeveFormRow[]): void {
  sleeveForm.setFieldValue('sleeves', copySleeves(next));
}

function updateSleeve(key: string, patch: Partial<PolicySleeveFormRow>): void {
  if (!sleeves.value.some((sleeve) => sleeve.sleeve_key === key)) return;
  setSleeves(
    sleeves.value.map((sleeve) => (sleeve.sleeve_key === key ? { ...sleeve, ...patch } : sleeve)),
  );
}

function setSleeveText(
  key: string,
  field: 'display_name' | 'target_pct' | 'drift_band_pp',
  value: string,
): void {
  if (field === 'display_name') updateSleeve(key, { display_name: value });
  else if (field === 'target_pct') updateSleeve(key, { target_pct: value });
  else updateSleeve(key, { drift_band_pp: value });
}

type PolicySleeveSelectOption = { value: string; label: string };

function optionToken(kind: string, domainValue: string | null): string {
  return `${sectionId}-${kind}-${domainValue === null ? 'none' : `value-${encodeURIComponent(domainValue)}`}`;
}

function choice(
  kind: string,
  domainValue: string | null,
  label: string,
): PolicySleeveSelectOption & { domainValue: string | null } {
  return { value: optionToken(kind, domainValue), label, domainValue };
}

function selectedOptionValue(
  options: readonly (PolicySleeveSelectOption & { domainValue: string | null })[],
  kind: string,
  domainValue: string | null | undefined,
): string {
  return (
    options.find((option) => option.domainValue === domainValue)?.value ?? optionToken(kind, '')
  );
}

function selectedDomainValue(
  options: readonly (PolicySleeveSelectOption & { domainValue: string | null })[],
  value: string,
): string | null | undefined {
  return options.find((option) => option.value === value)?.domainValue;
}

function parentOptions(sleeve: PolicySleeveFormRow) {
  return [
    choice('parent', null, 'Top level'),
    ...enabledSleeves.value
      .filter(
        (candidate) =>
          candidate.sleeve_key !== sleeve.sleeve_key &&
          !isDescendant(candidate.sleeve_key, sleeve.sleeve_key),
      )
      .map((parent) =>
        choice('parent', parent.sleeve_key, parent.display_name || parent.sleeve_key),
      ),
  ];
}

function contextualControlId(field: string): string {
  const key = contextualSettingsSleeve.value?.sleeve_key ?? 'none';
  return `${sectionId}-sleeve-${encodeURIComponent(key)}-settings-${field}`;
}

function openSleeveSettings(key: string): void {
  contextualSettingsKey.value = key;
  contextualSettingsOpen.value = true;
}

function restoreSettingsFocus(event: Event): void {
  event.preventDefault();
  const key = contextualSettingsKey.value;
  void nextTick(() => {
    const root = sleeveEditorRoot.value;
    if (!root) return;
    const row = Array.from(root.querySelectorAll<HTMLElement>('tr[data-sleeve-key]')).find(
      (candidate) => candidate.dataset.sleeveKey === key,
    );
    const actionsButton = row?.querySelector<HTMLButtonElement>(
      'button[aria-label^="Actions for "]',
    );
    (
      actionsButton ??
      root.querySelector<HTMLElement>(
        '[role="region"][aria-label="Sleeve allocation policy settings"]',
      )
    )?.focus();
  });
}

function toggleSleeveExpansion(key: string): void {
  if (childrenOf(key).length === 0) return;
  const next = new Set(collapsedSleeveKeys.value);
  if (next.has(key)) next.delete(key);
  else next.add(key);
  collapsedSleeveKeys.value = next;
}

function expandSleevePath(key: string): void {
  const next = new Set(collapsedSleeveKeys.value);
  let current = sleeves.value.find((sleeve) => sleeve.sleeve_key === key);
  while (current) {
    next.delete(current.sleeve_key);
    if (!current.parent_sleeve_key) break;
    current = sleeves.value.find((sleeve) => sleeve.sleeve_key === current?.parent_sleeve_key);
  }
  collapsedSleeveKeys.value = next;
}

function reassignmentOptions(excludedKey: string) {
  return [
    choice('reassignment', '', 'Choose destination'),
    ...enabledSleeves.value
      .filter((sleeve) => sleeve.sleeve_key !== excludedKey)
      .map((sleeve) =>
        choice('reassignment', sleeve.sleeve_key, sleeve.display_name || sleeve.sleeve_key),
      ),
  ];
}

function deletionTargetOptionsFor(key: string) {
  return reassignmentOptions(key);
}

const deletionTargetOptions = computed(() =>
  pendingDeleteSleeve.value ? deletionTargetOptionsFor(pendingDeleteSleeve.value.sleeve_key) : [],
);

function deletionParentOptions(deletingKey: string, childKey: string) {
  return [
    choice(`delete-parent-${childKey}`, '', 'Choose new parent'),
    choice(`delete-parent-${childKey}`, null, 'Top level'),
    ...enabledTopLevelSleeves.value
      .filter(
        (sleeve) =>
          sleeve.sleeve_key !== deletingKey &&
          sleeve.sleeve_key !== childKey &&
          !isDescendant(sleeve.sleeve_key, childKey),
      )
      .map((parent) =>
        choice(
          `delete-parent-${childKey}`,
          parent.sleeve_key,
          parent.display_name || parent.sleeve_key,
        ),
      ),
  ];
}

function setSleeveParent(key: string, value: string): void {
  const sleeve = sleeves.value.find((candidate) => candidate.sleeve_key === key);
  if (!sleeve) return;
  const nextParent = selectedDomainValue(parentOptions(sleeve), value);
  if (nextParent !== undefined) {
    updateSleeve(key, { parent_sleeve_key: nextParent });
    if (nextParent) expandSleevePath(nextParent);
  }
}

function addSleeve(parentKey: string | null = null): void {
  let key: string;
  do {
    key = `sleeve-new-${nextSleeveNumber++}`;
  } while (sleeves.value.some((sleeve) => sleeve.sleeve_key === key));

  setSleeves([
    ...sleeves.value,
    {
      sleeve_key: key,
      display_name: '',
      sort_order: sleeves.value.length,
      parent_sleeve_key: parentKey,
      target_pct: '',
      drift_band_pp: '',
      is_direct_index_container: false,
      is_direct_index_sleeve: false,
      is_transition_destination: false,
      is_cash_sleeve: false,
      enabled: true,
    },
  ]);
  if (parentKey) expandSleevePath(parentKey);
}

function hasEnabledChild(key: string): boolean {
  return sleeves.value.some(
    (sleeve) => sleeve.enabled !== false && sleeve.parent_sleeve_key === key,
  );
}

function heldInSleeve(key: string): Array<{ ticker: string }> {
  return (
    props.positions?.filter(
      (position) => position.sleeve_key === key || position.sub_sleeve_key === key,
    ) ?? []
  );
}

function emitReassignments(next: Record<string, string>, holdings: Record<string, string[]>): void {
  emit('update:reassignments', next, holdings);
}

function updateReassignment(sourceKey: string, targetKey: string | null): void {
  const next = { ...reassignments.value };
  const holdings = { ...props.draft.reassignmentHoldings };
  if (targetKey) {
    next[sourceKey] = targetKey;
    holdings[sourceKey] = heldInSleeve(sourceKey).map((position) => position.ticker);
  } else {
    delete next[sourceKey];
    delete holdings[sourceKey];
  }
  emitReassignments(next, holdings);
}

function setReassignment(sourceKey: string, value: string): void {
  const domainValue = selectedDomainValue(reassignmentOptions(sourceKey), value);
  updateReassignment(sourceKey, domainValue || null);
}

const deleteError = shallowRef('');

function setSleeveEnabled(key: string, enabled: boolean): void {
  if (!enabled && hasEnabledChild(key)) {
    deleteError.value = 'Disable or reparent enabled child sleeves before disabling this parent.';
    return;
  }
  updateSleeve(key, { enabled });
  if (enabled) updateReassignment(key, null);
  deleteError.value = '';
}

function setSleeveRole(key: string, role: EditableSleeveRole): void {
  updateSleeve(key, sleeveRoleFlags(role));
}

function enabledChildren(parentKey: string): PolicySleeveFormRow[] {
  return enabledSleeves.value.filter((sleeve) => sleeve.parent_sleeve_key === parentKey);
}

type OrphanedSelectOption = PolicySleeveSelectOption & {
  domainValue: string | null;
  disabled?: boolean;
};

type FlaggedAllowedSecurity = {
  index: number;
  security: AllowedSecurityInput;
  reasons: string[];
  backendErrors: string[];
  parentInvalid: boolean;
  subInvalid: boolean;
};

function matchingAllowedSecurityErrors(
  security: AllowedSecurityInput,
): PolicyValidationErrorResponse[] {
  const ticker = security.ticker.trim().toUpperCase();
  if (!ticker) return [];
  return allowedSecurityErrors.value.filter(
    (error) =>
      (error.ticker ?? '').trim().toUpperCase() === ticker &&
      (!error.sleeve_key || error.sleeve_key === security.sleeve_key),
  );
}

const flaggedAllowedSecurities = computed<FlaggedAllowedSecurity[]>(() => {
  const byKey = new Map(sleeves.value.map((sleeve) => [sleeve.sleeve_key, sleeve]));
  const duplicateCounts = new Map<string, number>();
  for (const security of props.draft.allowedSecurities) {
    const ticker = security.ticker.trim().toUpperCase();
    if (!ticker) continue;
    const key = `${security.sleeve_key.trim()}\u0000${(security.sub_sleeve_key ?? '').trim()}\u0000${ticker}`;
    duplicateCounts.set(key, (duplicateCounts.get(key) ?? 0) + 1);
  }

  const flagged: FlaggedAllowedSecurity[] = [];
  props.draft.allowedSecurities.forEach((security, index) => {
    const reasons: string[] = [];
    const trimmedTicker = security.ticker.trim();
    const trimmedSleeve = security.sleeve_key.trim();
    const parentSleeve = trimmedSleeve ? byKey.get(trimmedSleeve) : undefined;
    const subKey = security.sub_sleeve_key ?? null;
    const trimmedSub = typeof subKey === 'string' ? subKey.trim() : '';
    const subSleeve = trimmedSub ? byKey.get(trimmedSub) : undefined;
    let parentInvalid = false;
    let subInvalid = false;

    if (!trimmedTicker) {
      reasons.push('Ticker is blank.');
    }
    if (!trimmedSleeve) {
      parentInvalid = true;
      reasons.push('No parent sleeve assigned.');
    } else if (!parentSleeve) {
      parentInvalid = true;
      reasons.push(`Assigned sleeve "${security.sleeve_key}" does not exist.`);
    } else if (parentSleeve.enabled === false) {
      parentInvalid = true;
      reasons.push(
        `Assigned sleeve "${parentSleeve.display_name || parentSleeve.sleeve_key}" is disabled.`,
      );
    }

    if (subKey !== null) {
      if (!trimmedSub) {
        subInvalid = true;
        reasons.push('Sub-sleeve is blank.');
      } else if (!subSleeve) {
        subInvalid = true;
        reasons.push(`Assigned sub-sleeve "${subKey}" does not exist.`);
      } else if (subSleeve.enabled === false) {
        subInvalid = true;
        reasons.push(
          `Assigned sub-sleeve "${subSleeve.display_name || subSleeve.sleeve_key}" is disabled.`,
        );
      } else if (parentSleeve && subSleeve.parent_sleeve_key !== parentSleeve.sleeve_key) {
        subInvalid = true;
        reasons.push(
          `Sub-sleeve "${subSleeve.display_name || subSleeve.sleeve_key}" is not a child of "${parentSleeve.display_name || parentSleeve.sleeve_key}".`,
        );
      }
    }

    if (trimmedTicker) {
      const dupKey = `${trimmedSleeve}\u0000${trimmedSub}\u0000${trimmedTicker.toUpperCase()}`;
      if ((duplicateCounts.get(dupKey) ?? 0) > 1) {
        reasons.push('Duplicate candidate for this sleeve and ticker.');
      }
    }

    const matchedErrors = matchingAllowedSecurityErrors(security);
    for (const err of matchedErrors) {
      if (err.field === 'sleeve_key') parentInvalid = true;
      if (err.field === 'sub_sleeve_key') subInvalid = true;
    }

    if (reasons.length > 0 || matchedErrors.length > 0) {
      flagged.push({
        index,
        security,
        reasons,
        backendErrors: matchedErrors.map((err) => err.message),
        parentInvalid,
        subInvalid,
      });
    }
  });
  return flagged;
});

const unmatchedAllowedSecurityErrors = computed(() => {
  const matchedSet = new Set<PolicyValidationErrorResponse>();
  for (const item of flaggedAllowedSecurities.value) {
    for (const err of matchingAllowedSecurityErrors(item.security)) {
      matchedSet.add(err);
    }
  }
  const sleeveKeys = new Set(sleeves.value.map((sleeve) => sleeve.sleeve_key));
  return allowedSecurityErrors.value.filter(
    (err) => !matchedSet.has(err) && (!err.sleeve_key || !sleeveKeys.has(err.sleeve_key)),
  );
});

function orphanedControlId(index: number, field: string): string {
  return `${sectionId}-orphaned-${index}-${field}`;
}

function orphanedParentOptions(security: AllowedSecurityInput): OrphanedSelectOption[] {
  const options: OrphanedSelectOption[] = [
    ...enabledTopLevelSleeves.value
      .filter((sleeve) => Boolean(sleeve.sleeve_key))
      .map((sleeve) => ({
        value: optionToken('orphan-parent', sleeve.sleeve_key),
        domainValue: sleeve.sleeve_key,
        label: sleeve.display_name || sleeve.sleeve_key,
      })),
  ];
  if (!options.some((opt) => opt.domainValue === security.sleeve_key)) {
    const saved = sleeves.value.find((sleeve) => sleeve.sleeve_key === security.sleeve_key);
    const label = !security.sleeve_key.trim()
      ? 'Unassigned — choose sleeve'
      : `Current — ${!saved ? 'missing' : saved.enabled === false ? 'disabled' : 'unavailable'} (${saved?.display_name || security.sleeve_key})`;
    options.unshift({
      value: optionToken('orphan-parent', security.sleeve_key || '__empty__'),
      domainValue: security.sleeve_key,
      label,
      disabled: true,
    });
  }
  return options;
}

function orphanedSubSleeveOptions(security: AllowedSecurityInput): OrphanedSelectOption[] {
  const options: OrphanedSelectOption[] = [
    {
      value: optionToken('orphan-sub', null),
      domainValue: null,
      label: 'None (parent sleeve)',
    },
    ...enabledChildren(security.sleeve_key).map((sleeve) => ({
      value: optionToken('orphan-sub', sleeve.sleeve_key),
      domainValue: sleeve.sleeve_key,
      label: sleeve.display_name || sleeve.sleeve_key,
    })),
  ];
  const currentSub = security.sub_sleeve_key;
  if (currentSub != null && !options.some((opt) => opt.domainValue === currentSub)) {
    const saved = sleeves.value.find((sleeve) => sleeve.sleeve_key === currentSub);
    const status = !currentSub.trim()
      ? 'empty'
      : !saved
        ? 'missing'
        : saved.enabled === false
          ? 'disabled'
          : 'not under selected sleeve';
    options.push({
      value: optionToken('orphan-sub', currentSub || '__empty__'),
      domainValue: currentSub,
      label: `Current sub-sleeve — ${status} (${saved?.display_name || currentSub || 'blank'})`,
      disabled: true,
    });
  }
  return options;
}

function selectedOrphanedOptionValue(
  options: readonly OrphanedSelectOption[],
  domainValue: string | null,
): string {
  return options.find((opt) => opt.domainValue === domainValue)?.value ?? options[0]?.value ?? '';
}

function cloneAllowedSecurities(): AllowedSecurityInput[] {
  return props.draft.allowedSecurities.map((item) => ({ ...item }));
}

function reassignOrphanedParent(index: number, token: string): void {
  const current = props.draft.allowedSecurities[index];
  if (!current) return;
  const chosen = orphanedParentOptions(current).find((opt) => opt.value === token && !opt.disabled);
  if (!chosen || typeof chosen.domainValue !== 'string' || !chosen.domainValue) return;
  const nextParent = chosen.domainValue;
  const children = enabledChildren(nextParent);
  const subIsChild =
    current.sub_sleeve_key != null &&
    children.some((child) => child.sleeve_key === current.sub_sleeve_key);
  const nextSub =
    current.sub_sleeve_key == null
      ? null
      : subIsChild
        ? current.sub_sleeve_key
        : children.length === 0
          ? null
          : current.sub_sleeve_key;
  const next = cloneAllowedSecurities();
  next[index] = {
    ...current,
    sleeve_key: nextParent,
    sub_sleeve_key: nextSub,
  };
  emit('update:allowed-securities', next);
}

function reassignOrphanedSubSleeve(index: number, token: string): void {
  const current = props.draft.allowedSecurities[index];
  if (!current) return;
  const chosen = orphanedSubSleeveOptions(current).find(
    (opt) => opt.value === token && !opt.disabled,
  );
  if (!chosen) return;
  const next = cloneAllowedSecurities();
  next[index] = {
    ...current,
    sub_sleeve_key: chosen.domainValue,
  };
  emit('update:allowed-securities', next);
}

function removeOrphanedSecurity(index: number): void {
  if (index < 0 || index >= props.draft.allowedSecurities.length) return;
  const next = cloneAllowedSecurities().filter((_, idx) => idx !== index);
  emit('update:allowed-securities', next);
}

function childrenOf(key: string): PolicySleeveFormRow[] {
  return sleeves.value.filter((sleeve) => sleeve.parent_sleeve_key === key);
}

function targetBasis(sleeve: PolicySleeveFormRow): string {
  if (!sleeve.parent_sleeve_key) return 'of portfolio';
  const parent = sleeves.value.find(
    (candidate) => candidate.sleeve_key === sleeve.parent_sleeve_key,
  );
  return `within ${parent?.display_name || sleeve.parent_sleeve_key}`;
}

function isDescendant(candidateKey: string, ancestorKey: string): boolean {
  let current = sleeves.value.find((sleeve) => sleeve.sleeve_key === candidateKey);
  while (current?.parent_sleeve_key) {
    if (current.parent_sleeve_key === ancestorKey) return true;
    current = sleeves.value.find((sleeve) => sleeve.sleeve_key === current?.parent_sleeve_key);
  }
  return false;
}

function sleeveSiblingTargetIndex(index: number, direction: -1 | 1): number | null {
  const sleeve = sleeves.value[index];
  if (!sleeve) return null;
  const siblings = sleeves.value
    .map((candidate, candidateIndex) => ({ candidate, candidateIndex }))
    .filter(({ candidate }) => candidate.parent_sleeve_key === sleeve.parent_sleeve_key);
  const siblingPosition = siblings.findIndex(({ candidateIndex }) => candidateIndex === index);
  return siblings[siblingPosition + direction]?.candidateIndex ?? null;
}

function canMoveSleeve(key: string, direction: -1 | 1): boolean {
  const index = sleeves.value.findIndex((sleeve) => sleeve.sleeve_key === key);
  return index >= 0 && sleeveSiblingTargetIndex(index, direction) !== null;
}

function moveSleeve(key: string, direction: -1 | 1): void {
  const index = sleeves.value.findIndex((sleeve) => sleeve.sleeve_key === key);
  if (index < 0) return;
  const targetIndex = sleeveSiblingTargetIndex(index, direction);
  if (targetIndex === null) return;
  const next = copySleeves(sleeves.value);
  [next[index], next[targetIndex]] = [next[targetIndex]!, next[index]!];
  setSleeves(next);
}

function beginDeleteSleeve(key: string): void {
  const childReparents: Record<string, string | null> = {};
  for (const child of childrenOf(key)) childReparents[child.sleeve_key] = '';
  sleeveForm.setFieldValue('deletion', { sleeveKey: key, targetKey: '', childReparents });
  deleteError.value = '';
}

function setDeletionTarget(current: PolicySleevesFormValues['deletion'], value: string): void {
  const domainValue = selectedDomainValue(deletionTargetOptions.value, value);
  if (typeof domainValue === 'string') {
    sleeveForm.setFieldValue('deletion', { ...current, targetKey: domainValue });
  }
}

function setDeletionParent(
  current: PolicySleevesFormValues['deletion'],
  childKey: string,
  value: string,
): void {
  const options = pendingDeleteSleeve.value
    ? deletionParentOptions(pendingDeleteSleeve.value.sleeve_key, childKey)
    : [];
  const domainValue = selectedDomainValue(options, value);
  if (domainValue !== undefined) {
    sleeveForm.setFieldValue('deletion', {
      ...current,
      childReparents: { ...current.childReparents, [childKey]: domainValue },
    });
  }
}

function confirmDeleteSleeve(): void {
  const key = deletion.value.sleeveKey;
  if (!key) return;
  const children = childrenOf(key);
  if (children.some((child) => deletion.value.childReparents[child.sleeve_key] === '')) {
    deleteError.value = 'Choose a new parent or top-level placement for every child sleeve.';
    return;
  }
  const holdings = heldInSleeve(key);
  if (holdings.length && !deletion.value.targetKey) {
    deleteError.value =
      'Choose an enabled holding reassignment destination before deleting this sleeve.';
    return;
  }
  updateReassignment(key, holdings.length ? deletion.value.targetKey : null);
  const next = sleeves.value
    .filter((sleeve) => sleeve.sleeve_key !== key)
    .map((sleeve) =>
      sleeve.parent_sleeve_key === key
        ? { ...sleeve, parent_sleeve_key: deletion.value.childReparents[sleeve.sleeve_key] || null }
        : sleeve,
    );
  setSleeves(next);
  if (contextualSettingsKey.value === key) {
    contextualSettingsKey.value = '';
    contextualSettingsOpen.value = false;
  }
  sleeveForm.setFieldValue('deletion', { sleeveKey: '', targetKey: '', childReparents: {} });
  deleteError.value = '';
}

function cancelDeleteSleeve(): void {
  sleeveForm.setFieldValue('deletion', { sleeveKey: '', targetKey: '', childReparents: {} });
  deleteError.value = '';
}
function replacementChipsForSleeve(sleeveKey: string): string[] {
  const transitionDestinations = props.draft.sleeves.filter(
    (sleeve) => sleeve.is_transition_destination === true,
  );
  const directIndexContainers = props.draft.sleeves.filter(
    (sleeve) => sleeve.is_direct_index_container === true,
  );
  const newDestination =
    transitionDestinations.length === 1 &&
    directIndexContainers.length === 1 &&
    transitionDestinations[0]?.parent_sleeve_key === directIndexContainers[0]?.sleeve_key
      ? transitionDestinations[0]
      : undefined;
  return props.draft.allowedSecurities.flatMap((security: AllowedSecurityInput) => {
    if (security.sleeve_key !== sleeveKey && security.sub_sleeve_key !== sleeveKey) return [];

    let destination = 'Parent allocation';
    if (security.sub_sleeve_key === undefined) destination = 'Sub-sleeve unset';
    else if (security.sub_sleeve_key === '') destination = 'Empty sub-sleeve';
    else if (security.sub_sleeve_key !== null) {
      const child = props.draft.sleeves.find(
        (sleeve) => sleeve.sleeve_key === security.sub_sleeve_key,
      );
      if (!child) destination = `Missing destination (${security.sub_sleeve_key})`;
      else if (
        newDestination?.sleeve_key === child.sleeve_key &&
        security.sleeve_key === newDestination.parent_sleeve_key
      ) {
        destination = `New holdings (${child.display_name || child.sleeve_key})`;
      } else destination = child.display_name || child.sleeve_key;
    }

    const ticker = security.ticker.trim() || 'Missing ticker';
    const enabled =
      security.enabled === true
        ? 'Enabled'
        : security.enabled === false
          ? 'Disabled'
          : 'Enabled state unset';
    return [`${ticker} · ${enabled} · ${destination}`];
  });
}

function cellProps(kind: PolicySleeveColumnKind, sleeve: PolicySleeveFormRow, rowIndex: number) {
  const reassignments = kind === 'enabled' ? reassignmentOptions(sleeve.sleeve_key) : [];
  const displayRow = displayRowByKey.value.get(sleeve.sleeve_key);
  const rowErrors =
    kind === 'replacements'
      ? allowedSecurityErrors.value.filter((error) => error.sleeve_key === sleeve.sleeve_key)
      : sleeveSectionErrors.value.filter((error) => error.sleeve_key === sleeve.sleeve_key);
  return {
    kind,
    sleeve,
    rowIndex,
    sectionId,
    targetBasis: targetBasis(sleeve),
    hierarchyDepth: displayRow?.depth ?? 0,
    hasChildren: displayRow?.hasChildren ?? false,
    isExpanded: displayRow ? !collapsedSleeveKeys.value.has(sleeve.sleeve_key) : false,
    reassignmentOptions: reassignments,
    replacementChips: kind === 'replacements' ? replacementChipsForSleeve(sleeve.sleeve_key) : [],
    validationErrors: rowErrors,
    reassignmentValue: selectedOptionValue(
      reassignments,
      'reassignment',
      props.draft.reassignments[sleeve.sleeve_key] ?? '',
    ),
    canMoveUp: kind === 'order' && canMoveSleeve(sleeve.sleeve_key, -1),
    canMoveDown: kind === 'order' && canMoveSleeve(sleeve.sleeve_key, 1),
  };
}

function renderSleeveCell(
  kind: PolicySleeveColumnKind,
  sleeve: PolicySleeveFormRow,
  rowIndex: number,
) {
  return h(PolicySleeveTableCell as Component, {
    ...cellProps(kind, sleeve, rowIndex),
    onEditText: setSleeveText,
    onEditRole: setSleeveRole,
    onEditEnabled: setSleeveEnabled,
    onEditReassignment: setReassignment,
    onMove: moveSleeve,
    onDelete: beginDeleteSleeve,
    onAddChild: addSleeve,
    onOpenSettings: openSleeveSettings,
    onOpenReplacements: (sleeveKey: string, trigger: HTMLElement) =>
      emit('open-replacements', sleeveKey, trigger),
    onToggleExpand: toggleSleeveExpansion,
  });
}

const sleeveTableFeatures = createTableFeatures({});
const makeColumn = (
  kind: PolicySleeveColumnKind,
  header: string,
  accessor: (sleeve: PolicySleeveFormRow) => unknown,
): ColumnDef<typeof sleeveTableFeatures, PolicySleeveFormRow> => ({
  id: kind,
  header,
  accessorFn: accessor,
  cell: ({ row }) => renderSleeveCell(kind, row.original, row.index),
});
type SleeveDisplayRow = {
  sleeve: PolicySleeveFormRow;
  depth: number;
  hasChildren: boolean;
};

const visibleSleeveRows = computed<SleeveDisplayRow[]>(() => {
  const rows: SleeveDisplayRow[] = [];
  const visitedKeys = new Set<string>();

  function visit(sleeve: PolicySleeveFormRow, depth: number): void {
    if (visitedKeys.has(sleeve.sleeve_key)) return;
    visitedKeys.add(sleeve.sleeve_key);
    const children = sleeves.value.filter(
      (candidate) => candidate.parent_sleeve_key === sleeve.sleeve_key,
    );
    rows.push({ sleeve, depth, hasChildren: children.length > 0 });
    if (!collapsedSleeveKeys.value.has(sleeve.sleeve_key)) {
      for (const child of children) visit(child, depth + 1);
    } else {
      markHiddenDescendants(sleeve.sleeve_key);
    }
  }

  function markHiddenDescendants(parentKey: string): void {
    const descendants = sleeves.value.filter(
      (candidate) => candidate.parent_sleeve_key === parentKey,
    );
    for (const descendant of descendants) {
      if (visitedKeys.has(descendant.sleeve_key)) continue;
      visitedKeys.add(descendant.sleeve_key);
      markHiddenDescendants(descendant.sleeve_key);
    }
  }

  const roots = sleeves.value.filter(
    (sleeve) =>
      !sleeve.parent_sleeve_key ||
      !sleeves.value.some((candidate) => candidate.sleeve_key === sleeve.parent_sleeve_key),
  );
  for (const root of roots) visit(root, 0);
  // Keep orphaned or cyclic legacy data visible instead of silently dropping an allocation.
  for (const sleeve of sleeves.value) visit(sleeve, 0);
  return rows;
});
const displayRowByKey = computed(
  () => new Map(visibleSleeveRows.value.map((row) => [row.sleeve.sleeve_key, row])),
);
const columns: Array<ColumnDef<typeof sleeveTableFeatures, PolicySleeveFormRow>> = [
  makeColumn('order', 'Allocation', (sleeve) => sleeve.sleeve_key),
  makeColumn('name', 'Name', (sleeve) => sleeve.display_name),
  makeColumn('role', 'Sleeve Role', (sleeve) => getSleeveRole(sleeve)),
  makeColumn('target', 'Target (% of portfolio / parent)', (sleeve) => sleeve.target_pct),
  makeColumn('drift', 'Drift band (pp)', (sleeve) => sleeve.drift_band_pp),
  makeColumn('enabled', 'Enabled', (sleeve) => sleeve.enabled),
  makeColumn('replacements', 'Replacement ETFs', (sleeve) => sleeve.sleeve_key),
  makeColumn('actions', 'Actions', (sleeve) => sleeve.sleeve_key),
];
const tableData = shallowRef(visibleSleeveRows.value.map((row) => row.sleeve));
const table = useTable({
  features: sleeveTableFeatures,
  columns,
  data: tableData,
  getRowId: (sleeve: PolicySleeveFormRow) => sleeve.sleeve_key,
});
watch(
  [sleeves, visibleSleeveRows],
  () => {
    const nextSleeves = visibleSleeveRows.value.map((row) => row.sleeve);
    tableData.value = nextSleeves;
    table.setOptions((previous) => ({ ...previous, data: nextSleeves }));
  },
  { deep: true, flush: 'sync' },
);
const tableRows = computed(() => (tableData.value.length === 0 ? [] : table.getRowModel().rows));
</script>

<style scoped>
.policy-sleeves-editor-root {
  color: var(--foreground);
}

.policy-sleeves-editor-root :deep(h2),
.policy-sleeves-editor-root :deep(h3) {
  all: initial;
  display: block;
  color: var(--foreground);
  font-family: inherit;
  font-size: var(--tw-text-lg);
  font-weight: var(--tw-font-weight-semibold);
  letter-spacing: var(--tw-tracking-tight);
  line-height: var(--tw-text-lg--line-height);
}

.policy-sleeves-editor-root :deep(p) {
  all: initial;
  display: block;
  color: var(--muted-foreground);
  font-family: inherit;
  font-size: var(--tw-text-sm);
  font-weight: var(--tw-font-weight-normal);
  line-height: var(--tw-text-sm--line-height);
}

.policy-sleeves-editor-root :deep(button[data-slot='button']),
.policy-sleeves-editor-root :deep(button[data-slot='checkbox']) {
  font-family: inherit;
  text-transform: none;
}

.policy-sleeves-editor-root :deep(button[data-slot='select-trigger']) {
  appearance: none;
  border: 1px solid var(--input);
  background-color: transparent;
  color: var(--foreground);
  font-family: inherit;
  font-size: var(--tw-text-sm);
  line-height: var(--tw-text-sm--line-height);
  text-transform: none;
}

.policy-sleeves-editor-root :deep([data-slot='table-container']:focus-visible) {
  outline: 2px solid var(--ring);
  outline-offset: 2px;
}
</style>
