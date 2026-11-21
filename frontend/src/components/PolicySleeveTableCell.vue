<template>
  <div v-if="kind === 'order'" class="tw:flex tw:min-w-max tw:items-center tw:gap-1">
    <div
      class="tw:flex tw:items-center tw:gap-1"
      :style="{ paddingInlineStart: `${hierarchyDepth * 1.25}rem` }"
    >
      <Button
        v-if="hasChildren"
        type="button"
        variant="ghost"
        size="icon-sm"
        :aria-label="`${isExpanded ? 'Collapse' : 'Expand'} children of ${sleeve.display_name || sleeve.sleeve_key}`"
        :aria-expanded="isExpanded"
        @click="emit('toggle-expand', sleeve.sleeve_key)"
      >
        <ChevronRight
          aria-hidden="true"
          class="tw:transition-transform"
          :class="isExpanded ? 'tw:rotate-90' : ''"
        />
      </Button>
      <span v-else aria-hidden="true" class="tw:size-8 tw:shrink-0" />
      <Button
        type="button"
        variant="outline"
        size="icon-sm"
        :aria-label="`Move ${sleeve.display_name || sleeve.sleeve_key} up`"
        :disabled="!canMoveUp"
        @click="emit('move', sleeve.sleeve_key, -1)"
      >
        <ArrowUp aria-hidden="true" />
      </Button>
      <Button
        type="button"
        variant="outline"
        size="icon-sm"
        :aria-label="`Move ${sleeve.display_name || sleeve.sleeve_key} down`"
        :disabled="!canMoveDown"
        @click="emit('move', sleeve.sleeve_key, 1)"
      >
        <ArrowDown aria-hidden="true" />
      </Button>
      <span aria-hidden="true" class="tw:whitespace-nowrap tw:text-muted-foreground">
        {{ rowIndex + 1 }}
      </span>
      <div class="tw:flex tw:min-w-0 tw:flex-col tw:gap-0.5">
        <code class="sleeve-key">{{ sleeve.sleeve_key || 'new sleeve' }}</code>
        <span v-if="hierarchyDepth > 0" class="tw:text-xs tw:text-muted-foreground">
          Sub-sleeve
        </span>
        <FieldError
          v-if="orderErrors.length"
          :id="controlId('order-error')"
          :errors="orderErrors"
        />
      </div>
    </div>
  </div>

  <FieldGroup v-else-if="kind === 'name'" class="tw:min-w-[12rem] tw:gap-1">
    <Field>
      <FieldLabel :for="controlId('name')" class="tw:sr-only">{{
        `Sleeve display name for ${sleeve.display_name || sleeve.sleeve_key}`
      }}</FieldLabel>
      <Input
        :id="controlId('name')"
        :model-value="sleeve.display_name"
        :aria-label="`Sleeve display name for ${sleeve.display_name || sleeve.sleeve_key}`"
        placeholder="Display name"
        @update:model-value="
          emit('edit-text', sleeve.sleeve_key, 'display_name', String($event ?? ''))
        "
      />
    </Field>
  </FieldGroup>

  <FieldGroup v-else-if="kind === 'role'" class="tw:min-w-[14rem] tw:gap-1">
    <Field :data-invalid="visibleRoleErrors.length ? 'true' : undefined">
      <FieldLabel :id="controlId('role-label')" :for="controlId('role')" class="tw:sr-only">
        {{ `Sleeve role for ${sleeve.display_name || sleeve.sleeve_key}` }}
      </FieldLabel>
      <Select :model-value="sleeveRole" @update:model-value="handleRoleSelection">
        <SelectTrigger
          :id="controlId('role')"
          :aria-labelledby="controlId('role-label')"
          class="tw:w-full"
          :aria-invalid="visibleRoleErrors.length ? 'true' : undefined"
          :aria-describedby="visibleRoleErrors.length ? controlId('role-error') : undefined"
        >
          <SelectValue placeholder="Choose role">{{ selectedRoleLabel }}</SelectValue>
        </SelectTrigger>
        <SelectContent>
          <SelectGroup>
            <SelectItem v-if="sleeveRole === 'multiple'" value="multiple" disabled>
              Invalid / Multiple roles
            </SelectItem>
            <SelectItem
              v-for="option in SLEEVE_ROLE_OPTIONS"
              :key="option.value"
              :value="option.value"
            >
              {{ option.label }}
            </SelectItem>
          </SelectGroup>
        </SelectContent>
      </Select>
      <FieldError
        v-if="visibleRoleErrors.length"
        :id="controlId('role-error')"
        :errors="visibleRoleErrors"
      />
    </Field>
  </FieldGroup>

  <FieldGroup v-else-if="kind === 'target'" class="tw:min-w-0 tw:gap-1">
    <Field :data-invalid="targetErrors.length ? 'true' : undefined">
      <FieldLabel :for="controlId('target')" class="tw:sr-only">{{
        `Target percent ${targetBasis} for ${sleeve.display_name || sleeve.sleeve_key}`
      }}</FieldLabel>
      <Input
        :id="controlId('target')"
        :model-value="sleeve.target_pct"
        :aria-label="`Target percent ${targetBasis} for ${sleeve.display_name || sleeve.sleeve_key}`"
        inputmode="decimal"
        placeholder="0"
        :aria-invalid="targetErrors.length ? 'true' : undefined"
        :aria-describedby="targetErrors.length ? controlId('target-error') : undefined"
        @update:model-value="
          emit('edit-text', sleeve.sleeve_key, 'target_pct', String($event ?? ''))
        "
      />
      <span class="tw:text-xs tw:text-muted-foreground">Percent {{ targetBasis }}</span>
      <FieldError
        v-if="targetErrors.length"
        :id="controlId('target-error')"
        :errors="targetErrors"
      />
    </Field>
  </FieldGroup>

  <FieldGroup v-else-if="kind === 'drift'" class="tw:min-w-0 tw:gap-1">
    <Field :data-invalid="driftErrors.length ? 'true' : undefined">
      <FieldLabel :for="controlId('drift')" class="tw:sr-only">
        {{ `Drift band in percentage points for ${sleeve.display_name || sleeve.sleeve_key}` }}
      </FieldLabel>
      <Input
        :id="controlId('drift')"
        :model-value="sleeve.drift_band_pp"
        :aria-label="`Drift band in percentage points for ${sleeve.display_name || sleeve.sleeve_key}`"
        inputmode="decimal"
        placeholder="0"
        :aria-invalid="driftErrors.length ? 'true' : undefined"
        :aria-describedby="driftErrors.length ? controlId('drift-error') : undefined"
        @update:model-value="
          emit('edit-text', sleeve.sleeve_key, 'drift_band_pp', String($event ?? ''))
        "
      />
      <FieldError v-if="driftErrors.length" :id="controlId('drift-error')" :errors="driftErrors" />
    </Field>
  </FieldGroup>

  <FieldGroup v-else-if="kind === 'enabled'" class="tw:min-w-[15rem] tw:gap-2">
    <Field orientation="horizontal" class="tw:items-center tw:gap-2">
      <Checkbox
        :id="controlId('enabled')"
        :model-value="sleeve.enabled !== false"
        :aria-labelledby="controlId('enabled-label')"
        @update:model-value="emit('edit-enabled', sleeve.sleeve_key, $event === true)"
      />
      <FieldLabel :id="controlId('enabled-label')" :for="controlId('enabled')">
        {{
          `${sleeve.enabled !== false ? 'Enabled' : 'Disabled'} ${sleeve.display_name || sleeve.sleeve_key}`
        }}
      </FieldLabel>
    </Field>
    <Field
      v-if="sleeve.enabled === false"
      :data-invalid="reassignmentErrors.length ? 'true' : undefined"
    >
      <span>Reassign held assets to</span>
      <FieldLabel
        :id="controlId('reassignment-label')"
        :for="controlId('reassignment')"
        class="tw:sr-only"
      >
        {{ `Reassign holdings from ${sleeve.display_name || sleeve.sleeve_key}` }}
      </FieldLabel>
      <Select
        :model-value="reassignmentValue"
        @update:model-value="emit('edit-reassignment', sleeve.sleeve_key, String($event ?? ''))"
      >
        <SelectTrigger
          :id="controlId('reassignment')"
          :aria-labelledby="controlId('reassignment-label')"
          class="tw:w-full"
          :aria-invalid="reassignmentErrors.length ? 'true' : undefined"
          :aria-describedby="
            reassignmentErrors.length ? controlId('reassignment-error') : undefined
          "
        >
          <SelectValue placeholder="Choose destination" />
        </SelectTrigger>
        <SelectContent>
          <SelectGroup>
            <SelectItem
              v-for="option in reassignmentOptions"
              :key="option.value"
              :value="option.value"
            >
              {{ option.label }}
            </SelectItem>
          </SelectGroup>
        </SelectContent>
      </Select>
      <FieldError
        v-if="reassignmentErrors.length"
        :id="controlId('reassignment-error')"
        :errors="reassignmentErrors"
      />
    </Field>
    <FieldError
      v-else-if="reassignmentErrors.length"
      :id="controlId('reassignment-error')"
      :errors="reassignmentErrors"
    />
  </FieldGroup>

  <div
    v-else-if="kind === 'replacements'"
    class="tw:flex tw:min-w-[15rem] tw:flex-col tw:items-start tw:gap-2"
  >
    <div v-if="replacementChips.length" class="tw:flex tw:flex-wrap tw:gap-1">
      <span
        v-for="(chip, index) in replacementChips"
        :key="`${index}:${chip}`"
        class="tw:rounded-md tw:border tw:px-2 tw:py-1 tw:text-xs"
      >
        {{ chip }}
      </span>
    </div>
    <span v-else class="tw:text-xs tw:text-muted-foreground">No assigned replacements</span>
    <Button
      :id="controlId('replacements')"
      type="button"
      variant="outline"
      size="sm"
      :aria-label="`Edit replacements for ${sleeve.display_name || sleeve.sleeve_key}`"
      :aria-invalid="replacementErrors.length ? 'true' : undefined"
      :aria-describedby="replacementErrors.length ? controlId('replacements-error') : undefined"
      :data-replacement-trigger-key="sleeve.sleeve_key"
      @click="emit('open-replacements', sleeve.sleeve_key, $event.currentTarget as HTMLElement)"
    >
      Edit replacements
    </Button>
    <FieldError
      v-if="replacementErrors.length"
      :id="controlId('replacements-error')"
      :errors="replacementErrors"
    />
  </div>
  <DropdownMenu v-else>
    <DropdownMenuTrigger as-child>
      <Button
        type="button"
        variant="ghost"
        size="icon-sm"
        :aria-label="`Actions for ${sleeve.display_name || sleeve.sleeve_key}`"
      >
        <MoreHorizontal aria-hidden="true" />
      </Button>
    </DropdownMenuTrigger>
    <DropdownMenuContent align="end">
      <DropdownMenuItem @select="emit('add-child', sleeve.sleeve_key)">
        <Plus aria-hidden="true" />
        Add sub-sleeve
      </DropdownMenuItem>
      <DropdownMenuItem @select="emit('open-settings', sleeve.sleeve_key)">
        <Settings2 aria-hidden="true" />
        Allocation settings
      </DropdownMenuItem>
      <DropdownMenuSeparator />
      <DropdownMenuItem class="tw:text-destructive" @select="emit('delete', sleeve.sleeve_key)">
        <Trash2 aria-hidden="true" />
        Delete allocation
      </DropdownMenuItem>
    </DropdownMenuContent>
  </DropdownMenu>
</template>

<script setup lang="ts">
import { computed } from 'vue';
import {
  ArrowDown,
  ArrowUp,
  ChevronRight,
  MoreHorizontal,
  Plus,
  Settings2,
  Trash2,
} from '@lucide/vue';
import { Button } from '@/components/ui/button';
import { Checkbox } from '@/components/ui/checkbox';
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuSeparator,
  DropdownMenuTrigger,
} from '@/components/ui/dropdown-menu';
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
  getSleeveRole,
  SLEEVE_ROLE_OPTIONS,
  type EditableSleeve,
  type EditableSleeveRole,
} from '@/pages/policy-form';
import type { PolicyValidationErrorResponse } from '@/types/api';

export type PolicySleeveColumnKind =
  | 'order'
  | 'name'
  | 'role'
  | 'target'
  | 'drift'
  | 'enabled'
  | 'replacements'
  | 'actions';

export type PolicySleeveSelectOption = { value: string; label: string };

const props = withDefaults(
  defineProps<{
    kind: PolicySleeveColumnKind;
    sleeve: EditableSleeve;
    rowIndex: number;
    sectionId: string;
    targetBasis: string;
    hierarchyDepth: number;
    hasChildren: boolean;
    isExpanded: boolean;
    reassignmentOptions: readonly PolicySleeveSelectOption[];
    reassignmentValue: string;
    replacementChips: readonly string[];
    validationErrors?: readonly PolicyValidationErrorResponse[];
    canMoveUp: boolean;
    canMoveDown: boolean;
  }>(),
  {
    validationErrors: () => [],
  },
);

const sleeveRole = computed(() => getSleeveRole(props.sleeve));
const selectedRoleLabel = computed(() =>
  sleeveRole.value === 'multiple'
    ? 'Invalid / Multiple roles'
    : (SLEEVE_ROLE_OPTIONS.find((option) => option.value === sleeveRole.value)?.label ?? ''),
);
const orderErrors = computed(() =>
  props.validationErrors
    .filter(
      (error) =>
        error.section === 'sleeves' &&
        (error.field === 'sleeve_key' || error.field === 'parent_sleeve_key'),
    )
    .map((error) => error.message),
);
const roleErrors = computed(() =>
  props.validationErrors
    .filter((error) => error.section === 'sleeves' && error.field === 'role')
    .map((error) => error.message),
);
const visibleRoleErrors = computed(() => [
  ...(sleeveRole.value === 'multiple'
    ? ['Multiple role flags are active; select a single Sleeve Role to normalize.']
    : []),
  ...roleErrors.value,
]);
const targetErrors = computed(() =>
  props.validationErrors
    .filter((error) => error.section === 'sleeves' && error.field === 'target_pct')
    .map((error) => error.message),
);
const driftErrors = computed(() =>
  props.validationErrors
    .filter((error) => error.section === 'sleeves' && error.field === 'drift_band_pp')
    .map((error) => error.message),
);
const reassignmentErrors = computed(() =>
  props.validationErrors
    .filter((error) => error.section === 'reassignments' || error.field === 'reassignments')
    .map((error) => error.message),
);
const replacementErrors = computed(() =>
  props.validationErrors
    .filter((error) => error.section === 'allowed_securities')
    .map((error) => (error.ticker ? `${error.ticker}: ${error.message}` : error.message)),
);

const emit = defineEmits<{
  'edit-text': [
    sleeveKey: string,
    field: 'display_name' | 'target_pct' | 'drift_band_pp',
    value: string,
  ];
  'edit-role': [sleeveKey: string, role: EditableSleeveRole];
  'edit-enabled': [sleeveKey: string, enabled: boolean];
  'edit-reassignment': [sleeveKey: string, optionValue: string];
  move: [sleeveKey: string, direction: -1 | 1];
  delete: [sleeveKey: string];
  'add-child': [parentKey: string];
  'open-settings': [sleeveKey: string];
  'open-replacements': [sleeveKey: string, trigger: HTMLElement];
  'toggle-expand': [sleeveKey: string];
}>();

function handleRoleSelection(value: unknown): void {
  if (typeof value !== 'string' || value === 'multiple') return;
  if (SLEEVE_ROLE_OPTIONS.some((option) => option.value === value)) {
    emit('edit-role', props.sleeve.sleeve_key, value as EditableSleeveRole);
  }
}

function controlId(field: string): string {
  return `${props.sectionId}-sleeve-${encodeURIComponent(props.sleeve.sleeve_key)}-${field}`;
}
</script>
