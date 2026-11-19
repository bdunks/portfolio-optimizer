<template>
  <section
    class="holding-overrides-root workspace-foundation tw:min-w-0"
    data-workspace-foundation
    data-policy-holding-overrides-root
    :aria-labelledby="`${sectionId}-title`"
  >
    <Card class="tw:min-w-0">
      <CardHeader>
        <CardTitle
          :id="`${sectionId}-title`"
          class="holding-overrides-title"
          role="heading"
          aria-level="2"
        >
          Explicit holding overrides
        </CardTitle>
        <CardDescription class="holding-overrides-description">
          Approved replacement ETFs resolve automatically to their configured sleeve and sub-sleeve.
          Individual US equities and VB / VXF resolve automatically to your US Equities
          direct-indexing container sleeve. Add an explicit override only when a specific ticker
          needs to live in a different sleeve.
        </CardDescription>
      </CardHeader>
      <CardContent class="tw:space-y-4 tw:min-w-0">
        <Alert v-if="portfolioLoading && !portfolioAvailable" role="status" aria-live="polite">
          <AlertDescription>Loading the current single-account holding list…</AlertDescription>
        </Alert>
        <Alert v-else-if="!portfolioAvailable" role="status" aria-live="polite">
          <AlertDescription>
            Current holdings are unavailable. Existing saved overrides remain editable below, and
            you can still enter a ticker manually.
          </AlertDescription>
        </Alert>

        <Alert v-if="unmatchedOverrideErrors.length" variant="destructive" role="alert">
          <AlertDescription>
            <ul class="tw:m-0 tw:list-disc tw:space-y-1 tw:pl-5">
              <li
                v-for="(issue, index) in unmatchedOverrideErrors"
                :key="`${index}:${issue.code}:${issue.ticker ?? ''}:${issue.field}`"
              >
                <template v-if="issue.ticker"
                  ><strong>{{ issue.ticker }}</strong> —
                </template>
                {{ issue.message }}
              </li>
            </ul>
          </AlertDescription>
        </Alert>

        <section
          :aria-labelledby="`${sectionId}-add-title`"
          data-add-override-panel
          class="tw:space-y-3 tw:rounded-md tw:border tw:p-4"
        >
          <h3 :id="`${sectionId}-add-title`" class="tw:m-0! tw:text-sm tw:font-semibold">
            Add override
          </h3>
          <div
            class="tw:grid tw:gap-3 tw:md:grid-cols-2 tw:xl:grid-cols-[minmax(12rem,1fr)_minmax(10rem,0.8fr)_minmax(12rem,1fr)_minmax(12rem,1fr)_auto] tw:xl:items-end"
          >
            <Field>
              <FieldLabel :id="`${sectionId}-add-holding-label`" :for="`${sectionId}-add-holding`">
                Pick held ticker
              </FieldLabel>
              <Select
                :model-value="selectedHeldPickerValue"
                :disabled="unoverriddenPositions.length === 0"
                @update:model-value="selectHeldTicker(String($event ?? ''))"
              >
                <SelectTrigger
                  :id="`${sectionId}-add-holding`"
                  :aria-labelledby="`${sectionId}-add-holding-label`"
                  class="tw:w-full"
                >
                  <SelectValue
                    :placeholder="
                      unoverriddenPositions.length
                        ? 'Select a holding'
                        : 'No un-overridden holdings'
                    "
                  />
                </SelectTrigger>
                <SelectContent>
                  <SelectGroup>
                    <SelectItem
                      v-for="item in addHoldingOptions"
                      :key="item.value"
                      :value="item.value"
                    >
                      {{ item.label }}
                    </SelectItem>
                  </SelectGroup>
                </SelectContent>
              </Select>
            </Field>

            <Field :data-invalid="addError ? 'true' : undefined">
              <FieldLabel :for="`${sectionId}-add-ticker`">Ticker</FieldLabel>
              <Input
                :id="`${sectionId}-add-ticker`"
                :model-value="addTicker"
                placeholder="Or enter ticker (e.g. AAPL)"
                :aria-invalid="addError ? 'true' : undefined"
                :aria-describedby="addError ? `${sectionId}-add-error` : undefined"
                @update:model-value="updateAddTicker(String($event ?? ''))"
              />
            </Field>

            <Field :data-invalid="addError && !addSleeveKey ? 'true' : undefined">
              <FieldLabel :id="`${sectionId}-add-sleeve-label`" :for="`${sectionId}-add-sleeve`">
                Destination sleeve
              </FieldLabel>
              <Select
                :model-value="selectedAddSleeveValue"
                :disabled="enabledTopLevelSleeves.length === 0"
                @update:model-value="selectAddSleeve(String($event ?? ''))"
              >
                <SelectTrigger
                  :id="`${sectionId}-add-sleeve`"
                  :aria-labelledby="`${sectionId}-add-sleeve-label`"
                  class="tw:w-full"
                >
                  <SelectValue placeholder="Choose sleeve" />
                </SelectTrigger>
                <SelectContent>
                  <SelectGroup>
                    <SelectItem
                      v-for="option in addSleeveOptions"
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

            <Field>
              <FieldLabel
                :id="`${sectionId}-add-sub-sleeve-label`"
                :for="`${sectionId}-add-sub-sleeve`"
              >
                Destination sub-sleeve
              </FieldLabel>
              <Select
                :model-value="selectedAddSubSleeveValue"
                :disabled="!addSleeveKey || addSubSleeveChildren.length === 0"
                @update:model-value="selectAddSubSleeve(String($event ?? ''))"
              >
                <SelectTrigger
                  :id="`${sectionId}-add-sub-sleeve`"
                  :aria-labelledby="`${sectionId}-add-sub-sleeve-label`"
                  class="tw:w-full"
                >
                  <SelectValue placeholder="None" />
                </SelectTrigger>
                <SelectContent>
                  <SelectGroup>
                    <SelectItem
                      v-for="option in addSubSleeveOptions"
                      :key="option.value"
                      :value="option.value"
                    >
                      {{ option.label }}
                    </SelectItem>
                  </SelectGroup>
                </SelectContent>
              </Select>
            </Field>

            <div>
              <Button
                :id="`${sectionId}-add-button`"
                type="button"
                variant="outline"
                size="sm"
                @click="addOverride"
              >
                <Plus aria-hidden="true" />
                Add override
              </Button>
            </div>
          </div>
          <FieldError v-if="addError" :id="`${sectionId}-add-error`" :errors="[addError]" />
        </section>

        <WorkspaceTableFrame label="Holding sleeve overrides">
          <Table class="tw:min-w-[56rem]">
            <TableCaption class="tw:sr-only">
              Active explicit holding overrides by ticker
            </TableCaption>
            <TableHeader>
              <TableRow v-for="headerGroup in table.getHeaderGroups()" :key="headerGroup.id">
                <TableHead v-for="header in headerGroup.headers" :key="header.id" scope="col">
                  <FlexRender v-if="!header.isPlaceholder" :header="header" />
                </TableHead>
              </TableRow>
            </TableHeader>
            <TableBody>
              <TableRow
                v-for="row in tableRows"
                :key="row.original.index"
                :data-override-ticker="row.original.ticker"
              >
                <TableHead scope="row" class="tw:text-left tw:align-top tw:font-medium">
                  <div class="tw:space-y-1">
                    <div>{{ row.original.ticker }}</div>
                    <div class="tw:text-xs tw:font-normal tw:text-muted-foreground">
                      {{ row.original.statusLabel }}
                    </div>
                    <FieldError
                      v-if="rowTickerErrors(row.original.ticker).length"
                      :id="rowControlId(row.original.index, row.original.ticker, 'ticker-error')"
                      :errors="rowTickerErrors(row.original.ticker)"
                    />
                  </div>
                </TableHead>

                <TableCell class="tw:align-top">
                  <FieldGroup class="tw:min-w-[14rem] tw:gap-1">
                    <Field
                      :data-invalid="
                        rowSleeveErrors(row.original.ticker).length ? 'true' : undefined
                      "
                    >
                      <FieldLabel
                        :id="rowControlId(row.original.index, row.original.ticker, 'sleeve-label')"
                        :for="rowControlId(row.original.index, row.original.ticker, 'sleeve')"
                        class="tw:sr-only"
                      >
                        Destination sleeve for {{ row.original.ticker }}
                      </FieldLabel>
                      <Select
                        :model-value="
                          selectedChoiceValue(
                            rowSleeveOptions(row.original.override),
                            row.original.override.sleeve_key,
                          )
                        "
                        @update:model-value="
                          updateOverrideParent(
                            row.original.index,
                            row.original.override,
                            String($event ?? ''),
                          )
                        "
                      >
                        <SelectTrigger
                          :id="rowControlId(row.original.index, row.original.ticker, 'sleeve')"
                          :aria-labelledby="
                            rowControlId(row.original.index, row.original.ticker, 'sleeve-label')
                          "
                          class="tw:w-full"
                          :aria-invalid="
                            rowSleeveErrors(row.original.ticker).length ? 'true' : undefined
                          "
                          :aria-describedby="
                            rowSleeveErrors(row.original.ticker).length
                              ? rowControlId(
                                  row.original.index,
                                  row.original.ticker,
                                  'sleeve-error',
                                )
                              : undefined
                          "
                        >
                          <SelectValue placeholder="Choose sleeve">{{
                            selectedChoiceLabel(
                              rowSleeveOptions(row.original.override),
                              row.original.override.sleeve_key,
                            )
                          }}</SelectValue>
                        </SelectTrigger>
                        <SelectContent>
                          <SelectGroup>
                            <SelectItem
                              v-for="option in rowSleeveOptions(row.original.override)"
                              :key="option.value"
                              :value="option.value"
                              :disabled="option.disabled ?? false"
                            >
                              {{ option.label }}
                            </SelectItem>
                          </SelectGroup>
                        </SelectContent>
                      </Select>
                      <FieldError
                        v-if="rowSleeveErrors(row.original.ticker).length"
                        :id="rowControlId(row.original.index, row.original.ticker, 'sleeve-error')"
                        :errors="rowSleeveErrors(row.original.ticker)"
                      />
                    </Field>
                  </FieldGroup>
                </TableCell>

                <TableCell class="tw:align-top">
                  <FieldGroup class="tw:min-w-[14rem] tw:gap-1">
                    <Field
                      :data-invalid="
                        rowSubSleeveErrors(row.original.ticker).length ? 'true' : undefined
                      "
                    >
                      <FieldLabel
                        :id="
                          rowControlId(row.original.index, row.original.ticker, 'sub-sleeve-label')
                        "
                        :for="rowControlId(row.original.index, row.original.ticker, 'sub-sleeve')"
                        class="tw:sr-only"
                      >
                        Destination sub-sleeve for {{ row.original.ticker }}
                      </FieldLabel>
                      <Select
                        :model-value="
                          selectedChoiceValue(
                            rowSubSleeveOptions(row.original.override),
                            row.original.override.sub_sleeve_key ?? null,
                          )
                        "
                        :disabled="rowSubSleeveOptions(row.original.override).length <= 1"
                        @update:model-value="
                          updateOverrideSubSleeve(
                            row.original.index,
                            row.original.override,
                            String($event ?? ''),
                          )
                        "
                      >
                        <SelectTrigger
                          :id="rowControlId(row.original.index, row.original.ticker, 'sub-sleeve')"
                          :aria-labelledby="
                            rowControlId(
                              row.original.index,
                              row.original.ticker,
                              'sub-sleeve-label',
                            )
                          "
                          class="tw:w-full"
                          :aria-invalid="
                            rowSubSleeveErrors(row.original.ticker).length ? 'true' : undefined
                          "
                          :aria-describedby="
                            rowSubSleeveErrors(row.original.ticker).length
                              ? rowControlId(
                                  row.original.index,
                                  row.original.ticker,
                                  'sub-sleeve-error',
                                )
                              : undefined
                          "
                        >
                          <SelectValue placeholder="None">{{
                            selectedChoiceLabel(
                              rowSubSleeveOptions(row.original.override),
                              row.original.override.sub_sleeve_key ?? null,
                            )
                          }}</SelectValue>
                        </SelectTrigger>
                        <SelectContent>
                          <SelectGroup>
                            <SelectItem
                              v-for="option in rowSubSleeveOptions(row.original.override)"
                              :key="option.value"
                              :value="option.value"
                              :disabled="option.disabled ?? false"
                            >
                              {{ option.label }}
                            </SelectItem>
                          </SelectGroup>
                        </SelectContent>
                      </Select>
                      <FieldError
                        v-if="rowSubSleeveErrors(row.original.ticker).length"
                        :id="
                          rowControlId(row.original.index, row.original.ticker, 'sub-sleeve-error')
                        "
                        :errors="rowSubSleeveErrors(row.original.ticker)"
                      />
                    </Field>
                  </FieldGroup>
                </TableCell>

                <TableCell class="tw:align-top">
                  <Button
                    type="button"
                    variant="destructive"
                    size="sm"
                    :aria-label="`Remove override for ${row.original.ticker}`"
                    @click="removeOverride(row.original.index)"
                  >
                    <Trash2 aria-hidden="true" />
                    Remove
                  </Button>
                </TableCell>
              </TableRow>
              <TableEmpty v-if="tableRows.length === 0" :colspan="4" class="tw:whitespace-normal">
                <Empty class="tw:gap-2 tw:border-0 tw:p-2">
                  <EmptyHeader>
                    <EmptyTitle>No explicit holding overrides</EmptyTitle>
                    <EmptyDescription>
                      All holdings follow automatic sleeve resolution. Use Add override above only
                      when a specific ticker needs a custom sleeve assignment.
                    </EmptyDescription>
                  </EmptyHeader>
                </Empty>
              </TableEmpty>
            </TableBody>
          </Table>
        </WorkspaceTableFrame>
      </CardContent>
    </Card>
  </section>
</template>

<script setup lang="ts">
import { FlexRender, tableFeatures, useTable } from '@tanstack/vue-table';
import type { ColumnDef } from '@tanstack/vue-table';
import { Plus, Trash2 } from '@lucide/vue';
import { computed, ref, shallowRef, useId, watch } from 'vue';
import { Alert, AlertDescription } from '@/components/ui/alert';
import { Button } from '@/components/ui/button';
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from '@/components/ui/card';
import { Empty, EmptyDescription, EmptyHeader, EmptyTitle } from '@/components/ui/empty';
import { Field, FieldError, FieldGroup, FieldLabel } from '@/components/ui/field';
import { Input } from '@/components/ui/input';
import {
  Select,
  SelectContent,
  SelectGroup,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from '@/components/ui/select';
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
import WorkspaceTableFrame from '@/components/WorkspaceTableFrame.vue';
import type { OverrideInput, PolicyValidationErrorResponse, PositionResponse } from '@/types/api';
import type { EditablePolicyDraft, EditableSleeve } from '@/pages/policy-form';

const props = withDefaults(
  defineProps<{
    draft: EditablePolicyDraft;
    positions: readonly PositionResponse[] | null;
    portfolioAvailable: boolean;
    portfolioLoading: boolean;
    validationErrors?: readonly PolicyValidationErrorResponse[];
  }>(),
  {
    validationErrors: () => [],
  },
);
const emit = defineEmits<{
  'update:overrides': [overrides: OverrideInput[]];
}>();

const sectionId = useId();
const overrides = computed(() => props.draft.overrides);
const sleeves = computed(() => props.draft.sleeves);

const enabledSleeves = computed(() => {
  const seen = new Set<string>();
  return sleeves.value.filter((sleeve) => {
    if (sleeve.enabled === false || seen.has(sleeve.sleeve_key)) return false;
    seen.add(sleeve.sleeve_key);
    return true;
  });
});

const enabledTopLevelSleeves = computed(() =>
  enabledSleeves.value.filter((sleeve) => !sleeve.parent_sleeve_key),
);

function enabledChildren(parentKey: string): EditableSleeve[] {
  return enabledSleeves.value.filter((sleeve) => sleeve.parent_sleeve_key === parentKey);
}

type SelectChoice = {
  value: string;
  label: string;
  domainValue: string | null;
  disabled?: boolean;
};

function optionToken(kind: string, domainValue: string | null): string {
  return `${sectionId}-${kind}-${domainValue === null ? 'none' : `value-${encodeURIComponent(domainValue)}`}`;
}

function positionResolutionLabel(position: PositionResponse): string {
  return position.sub_sleeve_key
    ? `${position.sleeve_key} → ${position.sub_sleeve_key}`
    : (position.sleeve_key ?? 'Unresolved');
}

const positionsByUpperTicker = computed(() => {
  const map = new Map<string, PositionResponse>();
  for (const position of props.positions ?? []) {
    const key = position.ticker.toUpperCase();
    if (!map.has(key)) map.set(key, position);
  }
  return map;
});

const overriddenUpperTickers = computed(
  () => new Set(overrides.value.map((override) => override.ticker.trim().toUpperCase())),
);

const unoverriddenPositions = computed(() => {
  const items: PositionResponse[] = [];
  for (const [upperTicker, position] of positionsByUpperTicker.value.entries()) {
    if (!overriddenUpperTickers.value.has(upperTicker)) items.push(position);
  }
  return items;
});

const addTicker = ref('');
const addSleeveKey = ref('');
const addSubSleeveKey = ref<string | null>(null);
const addError = ref('');

const addHoldingOptions = computed<SelectChoice[]>(() =>
  unoverriddenPositions.value.map((position) => ({
    value: optionToken('add-holding', position.ticker),
    domainValue: position.ticker,
    label: `${position.ticker} (${positionResolutionLabel(position)})`,
  })),
);

const selectedHeldPickerValue = computed(() => {
  const normalized = addTicker.value.trim().toUpperCase();
  const match = unoverriddenPositions.value.find(
    (position) => position.ticker.toUpperCase() === normalized,
  );
  return match ? optionToken('add-holding', match.ticker) : null;
});

const addSleeveOptions = computed<SelectChoice[]>(() => [
  {
    value: optionToken('add-sleeve', ''),
    domainValue: '',
    label: 'Choose sleeve',
    disabled: true,
  },
  ...enabledTopLevelSleeves.value.map((sleeve) => ({
    value: optionToken('add-sleeve', sleeve.sleeve_key),
    domainValue: sleeve.sleeve_key,
    label: sleeve.display_name || sleeve.sleeve_key,
  })),
]);

const selectedAddSleeveValue = computed(() =>
  addSleeveKey.value
    ? optionToken('add-sleeve', addSleeveKey.value)
    : optionToken('add-sleeve', ''),
);

const addSubSleeveChildren = computed(() =>
  addSleeveKey.value ? enabledChildren(addSleeveKey.value) : [],
);

const addSubSleeveOptions = computed<SelectChoice[]>(() => [
  {
    value: optionToken('add-sub', null),
    domainValue: null,
    label: 'None (parent sleeve)',
  },
  ...addSubSleeveChildren.value.map((sleeve) => ({
    value: optionToken('add-sub', sleeve.sleeve_key),
    domainValue: sleeve.sleeve_key,
    label: sleeve.display_name || sleeve.sleeve_key,
  })),
]);

const selectedAddSubSleeveValue = computed(() => optionToken('add-sub', addSubSleeveKey.value));

watch(
  () => props.draft.sleeves,
  () => {
    if (
      addSleeveKey.value &&
      !enabledTopLevelSleeves.value.some((sleeve) => sleeve.sleeve_key === addSleeveKey.value)
    ) {
      addSleeveKey.value = '';
      addSubSleeveKey.value = null;
    } else if (
      addSubSleeveKey.value &&
      !addSubSleeveChildren.value.some((child) => child.sleeve_key === addSubSleeveKey.value)
    ) {
      addSubSleeveKey.value = null;
    }
  },
  { deep: true, flush: 'sync' },
);

function selectHeldTicker(token: string): void {
  const match = addHoldingOptions.value.find((option) => option.value === token);
  if (!match || !match.domainValue) return;
  addTicker.value = match.domainValue;
  addError.value = '';
}

function updateAddTicker(value: string): void {
  addTicker.value = value;
  addError.value = '';
}

function selectAddSleeve(token: string): void {
  const match = addSleeveOptions.value.find((option) => option.value === token && !option.disabled);
  if (!match || typeof match.domainValue !== 'string') return;
  addSleeveKey.value = match.domainValue;
  if (
    addSubSleeveKey.value &&
    !enabledChildren(match.domainValue).some((child) => child.sleeve_key === addSubSleeveKey.value)
  ) {
    addSubSleeveKey.value = null;
  }
  addError.value = '';
}

function selectAddSubSleeve(token: string): void {
  const match = addSubSleeveOptions.value.find((option) => option.value === token);
  if (!match) return;
  addSubSleeveKey.value = match.domainValue;
}

function addOverride(): void {
  const ticker = addTicker.value.trim().toUpperCase();
  if (!ticker) {
    addError.value = 'Enter or select a ticker.';
    return;
  }
  if (overriddenUpperTickers.value.has(ticker)) {
    addError.value = `${ticker} already has an explicit override.`;
    return;
  }
  if (
    !addSleeveKey.value ||
    !enabledTopLevelSleeves.value.some((sleeve) => sleeve.sleeve_key === addSleeveKey.value)
  ) {
    addError.value = 'Choose an enabled destination sleeve.';
    return;
  }
  const subSleeveKey =
    addSubSleeveKey.value &&
    addSubSleeveChildren.value.some((child) => child.sleeve_key === addSubSleeveKey.value)
      ? addSubSleeveKey.value
      : null;

  const next = [
    ...overrides.value.map((item) => ({ ...item })),
    {
      ticker,
      sleeve_key: addSleeveKey.value,
      sub_sleeve_key: subSleeveKey,
    },
  ];
  emit('update:overrides', next);
  addTicker.value = '';
  addSleeveKey.value = '';
  addSubSleeveKey.value = null;
  addError.value = '';
}

type ActiveOverrideRow = {
  index: number;
  ticker: string;
  statusLabel: string;
  override: OverrideInput;
};

const activeOverrideRows = computed<ActiveOverrideRow[]>(() =>
  overrides.value.map((override, index) => {
    const held = positionsByUpperTicker.value.get(override.ticker.trim().toUpperCase());
    const statusLabel = held
      ? `Held · current API: ${positionResolutionLabel(held)}`
      : props.portfolioAvailable
        ? 'Not in current holdings'
        : 'Saved override';
    return {
      index,
      ticker: override.ticker,
      statusLabel,
      override,
    };
  }),
);

const overrideValidationErrors = computed(() =>
  props.validationErrors.filter((error) => error.section === 'overrides'),
);

const unmatchedOverrideErrors = computed(() =>
  overrideValidationErrors.value.filter((error) => {
    const normalized = (error.ticker ?? '').trim().toUpperCase();
    return !normalized || !overriddenUpperTickers.value.has(normalized);
  }),
);

function rowOverrideErrors(ticker: string): PolicyValidationErrorResponse[] {
  const normalized = ticker.trim().toUpperCase();
  if (!normalized) return [];
  return overrideValidationErrors.value.filter(
    (error) => (error.ticker ?? '').trim().toUpperCase() === normalized,
  );
}

function rowTickerErrors(ticker: string): string[] {
  return rowOverrideErrors(ticker)
    .filter((error) => error.field === 'ticker')
    .map((error) => error.message);
}

function rowSleeveErrors(ticker: string): string[] {
  return rowOverrideErrors(ticker)
    .filter((error) => error.field !== 'ticker' && error.field !== 'sub_sleeve_key')
    .map((error) => error.message);
}

function rowSubSleeveErrors(ticker: string): string[] {
  return rowOverrideErrors(ticker)
    .filter((error) => error.field === 'sub_sleeve_key')
    .map((error) => error.message);
}

function rowControlId(index: number, ticker: string, suffix: string): string {
  return `${sectionId}-override-${index}-${encodeURIComponent(ticker.trim() || 'blank')}-${suffix}`;
}

function rowSleeveOptions(override: OverrideInput): SelectChoice[] {
  const options: SelectChoice[] = enabledTopLevelSleeves.value.map((sleeve) => ({
    value: optionToken('row-sleeve', sleeve.sleeve_key),
    domainValue: sleeve.sleeve_key,
    label: sleeve.display_name || sleeve.sleeve_key,
  }));
  if (!options.some((option) => option.domainValue === override.sleeve_key)) {
    const saved = sleeves.value.find((sleeve) => sleeve.sleeve_key === override.sleeve_key);
    const status = !saved
      ? 'missing target'
      : saved.enabled === false
        ? 'disabled'
        : 'not a top-level sleeve';
    options.unshift({
      value: optionToken('row-sleeve', override.sleeve_key),
      domainValue: override.sleeve_key,
      label: `Current sleeve — ${status} (${saved?.display_name || override.sleeve_key})`,
      disabled: true,
    });
  }
  return options;
}

function rowSubSleeveOptions(override: OverrideInput): SelectChoice[] {
  const options: SelectChoice[] = [
    {
      value: optionToken('row-sub', null),
      domainValue: null,
      label: 'None (parent sleeve)',
    },
    ...enabledChildren(override.sleeve_key).map((sleeve) => ({
      value: optionToken('row-sub', sleeve.sleeve_key),
      domainValue: sleeve.sleeve_key,
      label: sleeve.display_name || sleeve.sleeve_key,
    })),
  ];
  const currentSub = override.sub_sleeve_key ?? null;
  if (currentSub !== null && !options.some((option) => option.domainValue === currentSub)) {
    const saved = sleeves.value.find((sleeve) => sleeve.sleeve_key === currentSub);
    const status = !currentSub
      ? 'empty value'
      : !saved
        ? 'missing target'
        : saved.enabled === false
          ? 'disabled'
          : 'not under selected sleeve';
    options.push({
      value: optionToken('row-sub', currentSub),
      domainValue: currentSub,
      label: `Current sub-sleeve — ${status} (${saved?.display_name || currentSub})`,
      disabled: true,
    });
  }
  return options;
}

function selectedChoiceValue(options: readonly SelectChoice[], domainValue: string | null): string {
  return (
    options.find((option) => option.domainValue === domainValue)?.value ?? options[0]?.value ?? ''
  );
}

function selectedChoiceLabel(options: readonly SelectChoice[], domainValue: string | null): string {
  return options.find((option) => option.domainValue === domainValue)?.label ?? '';
}

function replaceOverride(index: number, nextOverride: OverrideInput): void {
  const next = overrides.value.map((existing, currentIndex) =>
    currentIndex === index ? nextOverride : { ...existing },
  );
  emit('update:overrides', next);
}

function updateOverrideParent(index: number, override: OverrideInput, token: string): void {
  const choice = rowSleeveOptions(override).find(
    (option) => option.value === token && !option.disabled,
  );
  if (!choice || typeof choice.domainValue !== 'string') return;
  const nextParent = choice.domainValue;
  const subIsValidChild =
    override.sub_sleeve_key != null &&
    enabledChildren(nextParent).some((child) => child.sleeve_key === override.sub_sleeve_key);
  replaceOverride(index, {
    ticker: override.ticker,
    sleeve_key: nextParent,
    sub_sleeve_key: subIsValidChild ? (override.sub_sleeve_key ?? null) : null,
  });
}

function updateOverrideSubSleeve(index: number, override: OverrideInput, token: string): void {
  const choice = rowSubSleeveOptions(override).find(
    (option) => option.value === token && !option.disabled,
  );
  if (!choice) return;
  replaceOverride(index, {
    ticker: override.ticker,
    sleeve_key: override.sleeve_key,
    sub_sleeve_key: choice.domainValue,
  });
}

function removeOverride(index: number): void {
  const next = overrides.value
    .filter((_, currentIndex) => currentIndex !== index)
    .map((override) => ({ ...override }));
  emit('update:overrides', next);
}

const overrideTableFeatures = tableFeatures({});
const columns: Array<ColumnDef<typeof overrideTableFeatures, ActiveOverrideRow>> = [
  { id: 'ticker', accessorKey: 'ticker', header: 'Ticker' },
  { id: 'sleeve', accessorFn: (row) => row.override.sleeve_key, header: 'Destination sleeve' },
  { id: 'subSleeve', accessorFn: (row) => row.override.sub_sleeve_key, header: 'Sub-sleeve' },
  { id: 'actions', accessorFn: () => '', header: 'Actions' },
];
const tableData = shallowRef(activeOverrideRows.value);
const table = useTable({
  features: overrideTableFeatures,
  columns,
  data: tableData,
  getRowId: (row: ActiveOverrideRow) => String(row.index),
});
watch(
  activeOverrideRows,
  (rows) => {
    tableData.value = rows;
    table.setOptions((previous) => ({ ...previous, data: rows }));
  },
  { flush: 'sync' },
);
const tableRows = computed(() => (tableData.value.length === 0 ? [] : table.getRowModel().rows));
</script>

<style scoped>
.holding-overrides-root {
  color: var(--foreground);
}

.holding-overrides-root :deep(p) {
  all: initial;
  display: block;
  color: inherit;
  font-family: inherit;
  font-size: inherit;
  font-weight: inherit;
  line-height: inherit;
}

.holding-overrides-root :deep(.holding-overrides-title) {
  all: initial;
  display: block;
  color: var(--foreground);
  font-family: inherit;
  font-size: var(--tw-text-lg);
  font-weight: var(--tw-font-weight-semibold);
  letter-spacing: var(--tw-tracking-tight);
  line-height: var(--tw-text-lg--line-height);
}

.holding-overrides-root :deep(.holding-overrides-description) {
  all: initial;
  display: block;
  color: var(--muted-foreground);
  font-family: inherit;
  font-size: var(--tw-text-sm);
  font-weight: var(--tw-font-weight-normal);
  line-height: var(--tw-text-sm--line-height);
}

.holding-overrides-root :deep(button[data-slot='select-trigger']) {
  appearance: none;
  border: 1px solid var(--input);
  background-color: transparent;
  color: var(--foreground);
  font-family: inherit;
  font-size: var(--tw-text-sm);
  line-height: var(--tw-text-sm--line-height);
  text-transform: none;
}

.holding-overrides-root :deep([data-slot='table-container']) {
  width: max-content;
  min-width: 100%;
  overflow: visible;
}
</style>
