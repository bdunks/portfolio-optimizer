<template>
  <section id="policy-allocation-targets" aria-labelledby="sleeves-title" tabindex="-1">
    <header id="replacement-sets" class="allocation-heading" tabindex="-1">
      <div class="flex flex-wrap items-baseline gap-x-3 gap-y-1">
        <h2 id="sleeves-title">Allocation targets</h2>
        <span v-if="rows.length" class="allocation-caption">
          {{ rows.length }} {{ rows.length === 1 ? 'sleeve' : 'sleeves' }}
        </span>
      </div>
      <div class="allocation-actions">
        <Button
          v-if="rows.length"
          id="policy-sleeve-roles"
          type="button"
          variant="link"
          class="text-action"
          :aria-expanded="rolesOpen"
          aria-controls="policy-role-panel"
          @click="rolesOpen = !rolesOpen"
          ><span class="chevron" aria-hidden="true" />Sleeve roles</Button
        >
        <Button id="policy-add-sleeve" type="button" variant="outline" @click="addSleeve">
          <Plus aria-hidden="true" data-icon="inline-start" />Add sleeve
        </Button>
      </div>
    </header>

    <div v-if="!rows.length" class="allocation-empty">
      <h3>Set your first allocation</h3>
      <p>
        Add a US equities sleeve, then any other investments and cash. Targets must total exactly
        100%.
      </p>
      <p v-if="firstUse" class="hint">Defaults apply only after you save.</p>
    </div>
    <template v-else>
      <div v-show="rolesOpen" id="policy-role-panel" class="sleeve-detail">
        <FieldGroup class="detail-grid">
          <Field
            v-for="role in roles"
            :key="role.id"
            class="detail-field"
            :data-invalid="messages(role.field).length > 0 || undefined"
          >
            <FieldLabel :for="role.id">{{ role.label }}</FieldLabel>
            <Select
              :model-value="role.selected?.sleeve_key ?? (role.required ? '' : 0)"
              @update:model-value="setRole(role.field, $event)"
            >
              <SelectTrigger
                :id="role.id"
                class="detail-entry"
                :aria-invalid="messages(role.field).length > 0 || undefined"
                :aria-describedby="
                  messages(role.field).length ? `${role.id}-error` : 'policy-role-hint'
                "
              >
                <SelectValue v-if="role.selected">{{ nameOf(role.selected) }}</SelectValue>
                <SelectValue v-else-if="!role.required">None</SelectValue>
                <SelectValue v-else placeholder="Select a sleeve" />
              </SelectTrigger>
              <SelectContent>
                <SelectGroup>
                  <SelectItem v-if="!role.required" :value="0">None</SelectItem>
                  <SelectItem
                    v-for="{ sleeve } in rows"
                    :key="sleeve.sleeve_key"
                    :value="sleeve.sleeve_key"
                    :disabled="
                      role.required ? sleeve.is_cash_sleeve : sleeve.is_direct_index_container
                    "
                    >{{ nameOf(sleeve) }}</SelectItem
                  >
                </SelectGroup>
              </SelectContent>
            </Select>
            <FieldError :id="`${role.id}-error`" :errors="messages(role.field)" />
          </Field>
        </FieldGroup>
        <p id="policy-role-hint" class="hint">
          Individual US stocks and completion funds belong to the US sleeve. Cash can use a separate
          sleeve.
        </p>
      </div>

      <div class="allocation-book" role="region" aria-label="Top-level allocation targets">
        <div class="allocation-columns" aria-hidden="true">
          <span v-for="heading in headings" :key="heading">{{ heading }}</span>
        </div>
        <div
          v-for="({ sleeve, name, weight, range, status }, index) in rows"
          :key="sleeve.sleeve_key"
          :data-sleeve-key="sleeve.sleeve_key"
          class="min-w-0"
        >
          <div
            class="sleeve-record"
            :class="{ 'sleeve-open': openKey === sleeve.sleeve_key }"
            role="group"
            :aria-label="name"
          >
            <div class="sleeve-identity">
              <Button
                :id="policySleeveControlId(sleeve.sleeve_key, 'toggle')"
                type="button"
                variant="link"
                class="text-action sleeve-subject"
                :aria-expanded="openKey === sleeve.sleeve_key"
                :aria-controls="
                  openKey === sleeve.sleeve_key
                    ? policySleeveControlId(sleeve.sleeve_key, 'detail')
                    : undefined
                "
                :aria-label="`Edit ${name} and ETF preference`"
                @click="openKey = openKey === sleeve.sleeve_key ? null : sleeve.sleeve_key"
                ><span class="chevron" aria-hidden="true" /><span>{{ name }}</span></Button
              >
            </div>
            <div class="sleeve-weight">
              <span class="sr-only">Current weight: </span>
              <span class="record-label" aria-hidden="true">Current</span><span>{{ weight }}</span>
            </div>
            <Field
              v-for="input in numericInputs"
              :key="input.key"
              class="sleeve-number"
              :data-invalid="messages(input.key, sleeve.sleeve_key).length > 0 || undefined"
            >
              <FieldLabel
                :for="policySleeveControlId(sleeve.sleeve_key, input.key)"
                class="record-label"
              >
                {{ input.label }}
              </FieldLabel>
              <InputGroup class="allocation-input">
                <InputGroupInput
                  v-bind="controlAttrs(sleeve.sleeve_key, input.key)"
                  :aria-label="`${input.name} for ${name} (${input.unit})`"
                  inputmode="decimal"
                  autocomplete="off"
                  :model-value="
                    focusedInput === policySleeveControlId(sleeve.sleeve_key, input.key)
                      ? sleeve[input.key]
                      : formatPolicyDecimal(sleeve[input.key])
                  "
                  @focus="focusNumber($event, sleeve, input.key)"
                  @blur="focusedInput = null"
                  @update:model-value="updateNumber(sleeve.sleeve_key, input.key, $event)"
                />
                <InputGroupAddon align="inline-end" class="allocation-unit" aria-hidden="true">{{
                  input.unit
                }}</InputGroupAddon>
              </InputGroup>
              <FieldError
                :id="`${policySleeveControlId(sleeve.sleeve_key, input.key)}-error`"
                :errors="messages(input.key, sleeve.sleeve_key)"
              />
            </Field>
            <div class="sleeve-range">
              <span class="sr-only">Inclusive range: </span>
              <span class="record-label" aria-hidden="true">Range</span>
              <span>{{ range }}</span>
            </div>
            <div
              class="sleeve-status"
              :class="{ 'is-outside': status === 'Above' || status === 'Below' }"
            >
              <span class="sr-only">Range status: </span>{{ status }}
            </div>
            <div class="sleeve-preference" aria-label="ETF preference" role="group">
              <span class="preference-label">ETF preference</span>
              <span v-if="!sleeve.etfs.length" class="allocation-caption">None</span>
              <span v-for="(ticker, rank) in sleeve.etfs" :key="rank" class="sleeve-ticker">
                <span class="sr-only">Rank {{ rank + 1 }}: </span>
                <span class="sleeve-rank" aria-hidden="true">{{ rank + 1 }}</span>{{ ticker }}
              </span>
              <span v-for="ticker in restrictedFor(sleeve)" :key="ticker" class="restricted-ticker"
                >{{ ticker }} restricted</span
              >
            </div>
          </div>

          <div
            v-if="openKey === sleeve.sleeve_key"
            :id="policySleeveControlId(sleeve.sleeve_key, 'detail')"
            class="sleeve-detail detail-grid"
            @keydown.esc.prevent="closeSleeve(sleeve.sleeve_key)"
          >
            <div>
              <Field
                class="detail-field"
                :data-invalid="messages('display_name', sleeve.sleeve_key).length > 0 || undefined"
              >
                <FieldLabel :for="policySleeveControlId(sleeve.sleeve_key, 'display_name')"
                  >Sleeve name</FieldLabel
                >
                <Input
                  v-bind="controlAttrs(sleeve.sleeve_key, 'display_name')"
                  class="detail-entry"
                  :model-value="sleeve.display_name"
                  @update:model-value="
                    update(sleeve.sleeve_key, { display_name: String($event ?? '') })
                  "
                />
                <FieldError
                  :id="`${policySleeveControlId(sleeve.sleeve_key, 'display_name')}-error`"
                  :errors="messages('display_name', sleeve.sleeve_key)"
                />
              </Field>
              <div class="detail-actions">
                <Button
                  v-for="direction in directions"
                  :id="policySleeveControlId(sleeve.sleeve_key, direction.name)"
                  :key="direction.name"
                  type="button"
                  variant="outline"
                  :disabled="index + direction.delta < 0 || index + direction.delta >= rows.length"
                  :aria-label="`Move ${name} ${direction.name}`"
                  @click="move(index, direction.delta)"
                  >Move {{ direction.name }}</Button
                >
                <Button
                  v-if="!sleeve.is_direct_index_container"
                  :id="policySleeveControlId(sleeve.sleeve_key, 'remove')"
                  type="button"
                  variant="link"
                  class="text-action remove-sleeve"
                  :aria-label="`Remove sleeve: ${name}`"
                  @click="askToRemove(sleeve)"
                  >Remove sleeve</Button
                >
              </div>
              <p v-if="sleeve.is_direct_index_container" class="hint">
                Required US sleeve. Assign the role to another sleeve before removing this one.
              </p>
              <p v-if="sleeve.is_direct_index_container && usEtfShare" class="hint">
                Approved ETFs make up {{ usEtfShare }} of US equities.
              </p>
              <p v-if="sleeve.is_cash_sleeve" class="hint">This sleeve includes cash.</p>
            </div>
            <PolicyReplacementSetsEditor
              :sleeve="sleeve"
              :sleeves="orderedSleeves"
              :wash-restrictions="washRestrictions"
              :issues="
                validationErrors.filter(
                  (issue) =>
                    issue.section === 'allowed_securities' &&
                    issue.sleeve_key === sleeve.sleeve_key,
                )
              "
              @update:tickers="update(sleeve.sleeve_key, { etfs: $event })"
            />
          </div>
        </div>
      </div>
      <div class="allocation-total">
        <div id="policy-target-total" class="target-total" tabindex="-1" aria-live="polite">
          <b>Total target</b>
          <strong>{{
            targetSum == null ? 'Unavailable' : `${formatPolicyDecimal(targetSum)}%`
          }}</strong>
          <span v-if="targetCorrection" class="target-correction">{{ targetCorrection }}</span>
        </div>
        <span class="allocation-caption"
          >Bands use percentage points. Being outside a range doesn’t authorize a sale.</span
        >
      </div>
      <p v-if="assignmentsEdited" class="allocation-note" role="status">
        Current weights are unavailable until the new assignments are saved and checked.
      </p>
    </template>
    <slot />

    <AlertDialog v-model:open="removeOpen">
      <AlertDialogPortal>
        <AlertDialogOverlay class="fixed inset-0 z-50 bg-overlay-scrim/50" />
        <AlertDialogContent
          class="fixed top-1/2 left-1/2 z-50 grid max-h-[calc(100dvh-2rem)] w-[calc(100%-2rem)] max-w-[440px] -translate-x-1/2 -translate-y-1/2 grid-cols-1 gap-4 overflow-y-auto wrap-anywhere rounded-lg border bg-card p-6 text-sm text-card-foreground shadow-lg"
          @close-auto-focus="restoreRemovalFocus"
        >
          <div class="grid gap-2">
            <AlertDialogTitle class="text-lg font-[650] max-[705px]:text-base"
              >Remove {{ removal && nameOf(removal) }}?</AlertDialogTitle
            >
            <AlertDialogDescription>
              This also removes its ETF list. The change takes effect only when you save. Every
              noncash holding must still have a sleeve.
            </AlertDialogDescription>
          </div>
          <div class="flex flex-wrap justify-end gap-2">
            <AlertDialogCancel as-child
              ><Button
                type="button"
                variant="outline"
                class="min-h-9 rounded-md max-[705px]:min-h-11"
                >Keep sleeve</Button
              ></AlertDialogCancel
            >
            <AlertDialogAction as-child
              ><Button
                type="button"
                variant="destructive"
                class="min-h-9 rounded-md max-[705px]:min-h-11"
                @click="removeSleeve"
                >Remove sleeve</Button
              ></AlertDialogAction
            >
          </div>
        </AlertDialogContent>
      </AlertDialogPortal>
    </AlertDialog>
  </section>
</template>

<script setup lang="ts">
import { computed, nextTick, ref } from 'vue';
import { Plus } from '@lucide/vue';
import {
  AlertDialogAction,
  AlertDialogContent,
  AlertDialogOverlay,
  AlertDialogPortal,
} from 'reka-ui';
import type {
  CurrentSleeveResponse,
  PolicySleeveResponse,
  WashRestrictionResponse,
} from '@/types/api';
import PolicyReplacementSetsEditor from '@/components/PolicyReplacementSetsEditor.vue';
import {
  equalPolicyDecimals,
  exactPolicyRange,
  exactUsdRatio,
  formatPolicyDecimal,
} from '@/utils/exact-usd';
import { formatPercent } from '@/utils/display-values';
import {
  compareSleeves,
  normalizePolicyTicker,
  policySleeveControlId,
  type EditablePolicyForm,
  type EditableSleeve,
  type PolicyValidationErrorResponse,
} from '@/pages/policy-form';
import {
  AlertDialog,
  AlertDialogCancel,
  AlertDialogDescription,
  AlertDialogTitle,
} from '@/components/ui/alert-dialog';
import { Button } from '@/components/ui/button';
import { Field, FieldError, FieldGroup, FieldLabel } from '@/components/ui/field';
import { Input } from '@/components/ui/input';
import { InputGroup, InputGroupAddon, InputGroupInput } from '@/components/ui/input-group';
import {
  Select,
  SelectContent,
  SelectGroup,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from '@/components/ui/select';

const props = withDefaults(
  defineProps<{
    draft: EditablePolicyForm;
    validationErrors?: readonly PolicyValidationErrorResponse[];
    currentSleeves?: CurrentSleeveResponse[] | null;
    savedSleeves?: PolicySleeveResponse[];
    assignmentsEdited?: boolean;
    washRestrictions: readonly WashRestrictionResponse[];
    targetSum: string | null;
    targetCorrection?: string;
    firstUse?: boolean;
    usEtfShare?: string;
  }>(),
  { validationErrors: () => [], savedSleeves: () => [] },
);
const emit = defineEmits<{ 'update:sleeves': [sleeves: EditableSleeve[]] }>();
const openKey = ref<string | null>(null);
const rolesOpen = ref(false);
const focusedInput = ref<string | null>(null);
const removeOpen = ref(false);
const removal = ref<EditableSleeve | null>(null);
const nameOf = (sleeve: EditableSleeve) => sleeve.display_name.trim() || 'Unnamed sleeve';
const headings = ['Sleeve', 'Current', 'Target', 'Band (±)', 'Range', 'Status', 'ETF preference'];
const directions = [
  { name: 'up', delta: -1 },
  { name: 'down', delta: 1 },
] as const;
const numericInputs = [
  { key: 'target_pct', label: 'Target', name: 'Target', unit: '%' },
  { key: 'drift_band_pp', label: 'Band (±)', name: 'Drift band', unit: 'pp' },
] as const;
const roleOptions = [
  {
    id: 'us-equities-sleeve',
    field: 'is_direct_index_container',
    required: true,
    label: 'US equities · Required',
  },
  { id: 'cash-sleeve', field: 'is_cash_sleeve', required: false, label: 'Cash · Optional' },
] as const;
const roles = computed(() =>
  roleOptions.map((option) => ({
    ...option,
    selected: props.draft.sleeves.find((sleeve) => sleeve[option.field]),
  })),
);
const orderedSleeves = computed(() => [...props.draft.sleeves].sort(compareSleeves));
const rows = computed(() => {
  const saved = new Map(props.savedSleeves.map((sleeve) => [sleeve.sleeve_key, sleeve]));
  const current = new Map(props.currentSleeves?.map((sleeve) => [sleeve.sleeve_key, sleeve]));
  return orderedSleeves.value.map((sleeve) => {
    const previous = saved.get(sleeve.sleeve_key);
    const range = exactPolicyRange(sleeve.target_pct, sleeve.drift_band_pp);
    const changed =
      previous &&
      (!equalPolicyDecimals(previous.target_pct, sleeve.target_pct) ||
        !equalPolicyDecimals(previous.drift_band_pp, sleeve.drift_band_pp));
    const evidence = props.assignmentsEdited ? undefined : current.get(sleeve.sleeve_key);
    const matchesRange =
      range &&
      evidence &&
      equalPolicyDecimals(evidence.target_pct, sleeve.target_pct) &&
      equalPolicyDecimals(evidence.lower_pct, range[0]) &&
      equalPolicyDecimals(evidence.upper_pct, range[1]);
    const departure =
      matchesRange && evidence.weight_pct != null && evidence.outside_band_usd != null
        ? exactUsdRatio(evidence.outside_band_usd)?.numerator
        : undefined;
    const status =
      range && !props.assignmentsEdited && changed
        ? 'Edited'
        : departure == null
          ? '—'
          : departure < 0n
            ? 'Below'
            : departure > 0n
              ? 'Above'
              : 'Within';
    return {
      sleeve,
      name: nameOf(sleeve),
      weight: formatPercent(evidence?.weight_pct),
      range: range
        ? `${range.map((value) => formatPolicyDecimal(value).replace(/^-/, '−')).join('–')}%`
        : 'Unavailable',
      status,
    };
  });
});

function messages(field: string, sleeveKey?: string): string[] {
  return props.validationErrors
    .filter(
      (error) =>
        error.section === 'sleeves' &&
        error.field === field &&
        (sleeveKey === undefined || error.sleeve_key === sleeveKey),
    )
    .map((error) => error.message);
}
function controlAttrs(key: string, field: string) {
  const id = policySleeveControlId(key, field);
  const invalid = messages(field, key).length > 0;
  return {
    id,
    'aria-invalid': invalid || undefined,
    'aria-describedby': invalid ? `${id}-error` : undefined,
  };
}
const restrictedTickers = computed(
  () => new Set(props.washRestrictions.map((row) => normalizePolicyTicker(row.ticker))),
);
function restrictedFor(sleeve: EditableSleeve): string[] {
  return [
    ...new Set(
      sleeve.etfs.filter((ticker) => restrictedTickers.value.has(normalizePolicyTicker(ticker))),
    ),
  ];
}
function revealControl(id: string): void {
  if (roleOptions.some((role) => role.id === id)) rolesOpen.value = true;
  const sleeve = props.draft.sleeves.find(
    (item) =>
      ['display_name', 'etfs'].some(
        (field) => policySleeveControlId(item.sleeve_key, field) === id,
      ) ||
      item.etfs.some((_, index) => policySleeveControlId(item.sleeve_key, `etf-${index}`) === id),
  );
  if (sleeve) openKey.value = sleeve.sleeve_key;
}
defineExpose({ revealControl });

function focusControl(id: string): void {
  document.getElementById(id)?.focus();
}
async function closeSleeve(key: string): Promise<void> {
  openKey.value = null;
  await nextTick();
  focusControl(policySleeveControlId(key, 'toggle'));
}
function update(key: string, patch: Partial<EditableSleeve>): void {
  emit(
    'update:sleeves',
    props.draft.sleeves.map((s) => (s.sleeve_key === key ? { ...s, ...patch } : s)),
  );
}
function focusNumber(
  event: FocusEvent,
  sleeve: EditableSleeve,
  field: (typeof numericInputs)[number]['key'],
): void {
  const input = event.currentTarget as HTMLInputElement;
  const raw = sleeve[field];
  // Swap text synchronously so the passive model cannot move the selection after focus.
  if (input.value !== raw) {
    input.value = raw;
    input.select();
  }
  focusedInput.value = policySleeveControlId(sleeve.sleeve_key, field);
}
function updateNumber(
  key: string,
  field: (typeof numericInputs)[number]['key'],
  value: string | number,
): void {
  update(key, { [field]: String(value) });
}
function setRole(field: (typeof roleOptions)[number]['field'], value: unknown): void {
  const required = field === 'is_direct_index_container';
  const selected = props.draft.sleeves.find((sleeve) => sleeve.sleeve_key === value);
  if (
    selected
      ? required
        ? selected.is_cash_sleeve
        : selected.is_direct_index_container
      : required || value !== 0
  )
    return;
  emit(
    'update:sleeves',
    props.draft.sleeves.map((sleeve) => ({ ...sleeve, [field]: sleeve === selected })),
  );
}
async function move(index: number, delta: -1 | 1): Promise<void> {
  const next = [...orderedSleeves.value];
  const to = index + delta;
  const moved = next[index];
  if (!moved || !next[to]) return;
  [next[index], next[to]] = [next[to], moved];
  emit(
    'update:sleeves',
    next.map((s, i) => ({ ...s, sort_order: i })),
  );
  await nextTick();
  const canRepeat = to + delta >= 0 && to + delta < next.length;
  focusControl(
    policySleeveControlId(moved.sleeve_key, (canRepeat ? delta : -delta) < 0 ? 'up' : 'down'),
  );
}
async function addSleeve(): Promise<void> {
  const key = `sleeve-${crypto.randomUUID()}`;
  const sortOrder = Math.max(-1, ...props.draft.sleeves.map((sleeve) => sleeve.sort_order)) + 1;
  if (!roles.value[0]?.selected) rolesOpen.value = true;
  openKey.value = key;
  emit('update:sleeves', [
    ...props.draft.sleeves,
    {
      sleeve_key: key,
      display_name: 'New sleeve',
      sort_order: sortOrder,
      target_pct: '',
      drift_band_pp: '',
      is_direct_index_container: false,
      is_cash_sleeve: false,
      etfs: [],
    },
  ]);
  await nextTick();
  const input = document.getElementById(policySleeveControlId(key, 'display_name'));
  if (input instanceof HTMLInputElement) {
    input.focus();
    input.select();
  }
}
function askToRemove(sleeve: EditableSleeve): void {
  removal.value = sleeve;
  removeOpen.value = true;
}
function removeSleeve(): void {
  const key = removal.value?.sleeve_key;
  const current = props.draft.sleeves.find((sleeve) => sleeve.sleeve_key === key);
  if (!current || current.is_direct_index_container) return;
  openKey.value = null;
  emit(
    'update:sleeves',
    props.draft.sleeves.filter((sleeve) => sleeve.sleeve_key !== key),
  );
}
async function restoreRemovalFocus(event: Event): Promise<void> {
  event.preventDefault();
  const key = removal.value?.sleeve_key;
  removal.value = null;
  await nextTick();
  const trigger = key ? policySleeveControlId(key, 'remove') : '';
  focusControl(document.getElementById(trigger) ? trigger : 'policy-add-sleeve');
}
</script>

<style scoped>
#policy-allocation-targets {
  min-width: 0;
  padding-block-end: 8px;
  font-variant-numeric: tabular-nums;
  font-size: 0.875rem;
  line-height: 1.43;
}
#policy-allocation-targets :is(h2, h3) {
  margin: 0;
}
#sleeves-title {
  font-size: 1.125rem;
  line-height: 1.33;
  font-weight: 650;
  letter-spacing: -0.018em;
}
#policy-allocation-targets h3 {
  font-weight: 600;
}
.allocation-heading,
.allocation-actions,
.allocation-total {
  display: flex;
  align-items: center;
  justify-content: space-between;
  flex-wrap: wrap;
  gap: 8px 14px;
}
.allocation-actions {
  gap: 4px 12px;
}
#policy-add-sleeve {
  min-height: 36px;
  border-radius: 6px;
  padding: 6px 12px;
  font-weight: 550;
}
#policy-add-sleeve svg {
  width: 15px;
  height: 15px;
}
.text-action {
  min-height: 36px;
  height: auto;
  gap: 6px;
  padding: 0;
  font-weight: 550;
  color: var(--primary);
}
.chevron {
  width: 7px;
  height: 7px;
  flex: none;
  border: solid var(--primary);
  border-width: 0 1.5px 1.5px 0;
  transform: rotate(-45deg);
  margin: 0 5px 0 2px;
}
[aria-expanded='true'] > .chevron {
  transform: rotate(45deg);
  margin-bottom: 4px;
}
.allocation-caption,
.hint,
.record-label,
.preference-label,
.allocation-unit,
.allocation-columns {
  font-size: 0.8125rem;
  line-height: 18px;
  color: var(--muted-foreground);
}
#policy-allocation-targets .hint {
  margin-top: 5px;
  max-width: 74ch;
}
.allocation-empty {
  padding-top: 16px;
}
#policy-allocation-targets .allocation-empty p {
  margin-top: 4px;
}
.allocation-book {
  margin-top: 8px;
}
.allocation-columns,
.sleeve-record {
  display: grid;
  grid-template-columns:
    minmax(165px, 1.65fr) minmax(80px, 0.82fr) minmax(102px, 0.88fr) minmax(98px, 0.83fr)
    minmax(133px, 1.21fr) minmax(68px, 0.7fr) minmax(192px, 1.75fr);
  gap: 8px 16px;
  align-items: center;
  border-bottom: 1px solid var(--border);
}
.allocation-columns {
  position: sticky;
  top: var(--policy-sticky-top, 0px);
  z-index: 2;
  padding: 7px 0 9px;
  background: var(--card);
  font-weight: 500;
}
.allocation-columns > :not(:first-child, :last-child),
.sleeve-weight,
.sleeve-range,
.sleeve-status {
  text-align: right;
}
.allocation-columns > :last-child,
.sleeve-preference {
  padding-left: 12px;
}
.sleeve-record {
  min-height: 54px;
  padding: 8px 0;
}
.sleeve-record > * {
  min-width: 0;
}
.sleeve-record:hover {
  background: color-mix(in oklab, var(--muted) 45%, var(--card));
}
.sleeve-open {
  position: relative;
  isolation: isolate;
}
.sleeve-open::before {
  content: '';
  position: absolute;
  inset: 0 -8px;
  background: var(--accent);
  z-index: -1;
}
.record-label,
.preference-label {
  display: none;
  font-weight: 500;
}
.sleeve-subject {
  justify-content: flex-start;
  text-align: left;
  white-space: normal;
  color: var(--foreground);
  font-weight: 600;
  gap: 8px;
  width: 100%;
}
.sleeve-subject .chevron {
  margin-left: 3px;
}
.sleeve-weight {
  font-weight: 500;
}
.sleeve-number,
.detail-field {
  gap: 4px;
}
.allocation-input {
  height: 36px;
  border-radius: 6px;
  gap: 4px;
  padding-inline: 8px;
}
.allocation-input :deep(input) {
  height: 34px;
  padding: 4px 0;
  text-align: right;
  font-size: 0.875rem;
}
.allocation-input .allocation-unit {
  flex: none;
  padding: 0;
}
.sleeve-status {
  font-size: 0.8125rem;
  line-height: 18px;
  color: var(--muted-foreground);
}
.sleeve-status.is-outside {
  color: var(--warning);
  font-weight: 600;
}
.sleeve-preference {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 3px 14px;
}
.sleeve-ticker {
  font-weight: 500;
}
.sleeve-rank {
  color: var(--muted-foreground);
  font-size: 0.75rem;
  margin-right: 4px;
  font-weight: 400;
}
.restricted-ticker {
  color: var(--warning);
  font-size: 0.8125rem;
  flex-basis: 100%;
}
.allocation-total {
  padding-top: 12px;
  align-items: baseline;
}
.target-total {
  display: flex;
  flex-wrap: wrap;
  gap: 8px 20px;
  align-items: baseline;
  min-width: 0;
}
.target-total:focus-visible {
  outline: 2px solid var(--ring);
  outline-offset: 3px;
}
.target-total b {
  font-weight: 600;
}
.target-total strong {
  font-weight: 600;
  font-size: 1rem;
}
.target-correction {
  color: var(--negative);
  font-weight: 500;
}
#policy-allocation-targets .allocation-note {
  margin-top: 12px;
  padding-inline-start: 10px;
  border-inline-start: 3px solid currentColor;
  color: var(--warning);
}
.sleeve-detail {
  padding: 16px 20px;
  background: color-mix(in oklab, var(--muted) 52%, var(--card));
  border-bottom: 1px solid var(--border);
}
.detail-grid {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 16px 28px;
  align-items: start;
}
.detail-entry {
  height: 36px;
  width: 100%;
  font-size: 0.875rem;
  border-radius: 6px;
}
.detail-entry[data-slot='select-trigger'] {
  padding-block: 0;
}
.detail-field :deep(label) {
  line-height: 1.43;
  font-weight: 550;
}
.detail-actions {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 8px;
  margin-top: 12px;
}
.detail-actions button {
  font-size: 0.8125rem;
  min-height: 34px;
  border-radius: 6px;
}
.detail-actions button:disabled {
  opacity: 1;
  background: var(--muted);
  border-color: var(--border);
  color: var(--muted-foreground);
}
.detail-actions .remove-sleeve {
  color: var(--negative);
  margin-inline-start: auto;
}
@container policy (width <= 1075px) {
  .allocation-columns,
  .sleeve-record {
    grid-template-columns: minmax(168px, 1.6fr) 86px 102px 94px minmax(135px, 1fr) 72px minmax(
        150px,
        1.5fr
      );
    column-gap: 12px;
  }
  .allocation-columns > :last-child,
  .sleeve-preference {
    padding-left: 0;
  }
}
@container policy (width <= 1023px) {
  .allocation-columns,
  .sleeve-record {
    grid-template-columns: minmax(158px, 1.6fr) 85px 99px 95px minmax(134px, 1fr) 74px;
  }
  .allocation-columns > :last-child {
    display: none;
  }
  .sleeve-preference {
    grid-column: 1/-1;
    padding-left: 23px;
    gap: 2px 12px;
  }
  .preference-label {
    display: inline;
  }
  .restricted-ticker {
    flex-basis: auto;
  }
  .sleeve-record {
    padding-block: 10px;
    row-gap: 4px;
  }
  .detail-grid {
    column-gap: 20px;
  }
}
@container policy (width <= 800px) {
  .allocation-columns,
  .sleeve-record {
    grid-template-columns: minmax(160px, 1.45fr) 88px 100px 96px minmax(130px, 1fr);
    gap: 4px 10px;
  }
  .allocation-columns > :nth-child(6) {
    display: none;
  }
  .sleeve-status {
    grid-column: 5;
    grid-row: 2;
  }
  .sleeve-preference {
    grid-column: 1/5;
  }
}
@container policy (width <= 705px) {
  #policy-allocation-targets {
    padding-block-end: 4px;
  }
  #sleeves-title {
    font-size: 1rem;
    line-height: 1.375;
  }
  .allocation-actions button {
    font-size: 0.8125rem;
  }
  #policy-add-sleeve {
    min-height: 44px;
    padding-inline: 10px;
  }
  .text-action {
    min-height: 40px;
  }
  .allocation-columns {
    display: none;
  }
  .allocation-book {
    margin-top: 12px;
    border-top: 1px solid var(--border);
  }
  .sleeve-record {
    grid-template-columns: repeat(2, minmax(0, 1fr));
    gap: 8px 16px;
    padding: 12px 0 14px;
  }
  .record-label {
    display: block;
  }
  .sleeve-identity {
    grid-column: 1/-1;
    grid-row: 1;
    padding-right: 40%;
  }
  .sleeve-subject {
    gap: 5px;
  }
  .sleeve-weight {
    grid-column: 2;
    grid-row: 1;
    max-width: 100%;
    justify-self: end;
    display: flex;
    flex-wrap: wrap;
    align-items: baseline;
    justify-content: end;
    gap: 2px 6px;
    font-weight: 550;
  }
  .sleeve-weight .record-label {
    font-weight: 400;
    font-size: 0.75rem;
  }
  .sleeve-range {
    grid-column: 1/-1;
    grid-row: 3;
    min-height: 20px;
    padding-right: 68px;
    text-align: left;
    display: flex;
    flex-wrap: wrap;
    gap: 6px;
    align-items: center;
  }
  .sleeve-status {
    grid-column: 2;
    grid-row: 3;
    justify-self: end;
    max-width: 66px;
  }
  .sleeve-preference {
    grid-column: 1/-1;
    grid-row: 4;
    padding: 0;
    gap: 4px 10px;
  }
  .allocation-input,
  .detail-entry {
    min-height: 44px;
  }
  .allocation-input :deep(input) {
    height: 42px;
    font-size: 1rem;
  }
  .sleeve-detail {
    padding: 16px 10px;
  }
  .detail-grid {
    grid-template-columns: minmax(0, 1fr);
    gap: 20px;
  }
  .detail-actions .remove-sleeve {
    margin-inline-start: 0;
  }
  .detail-actions button {
    min-height: 44px;
  }
  .target-total {
    flex: 1;
    justify-content: space-between;
  }
  .allocation-total > .allocation-caption,
  .target-correction {
    flex-basis: 100%;
  }
}
@container policy (width <= 520px) {
  .allocation-actions {
    flex-basis: 100%;
  }
  .target-total {
    flex-basis: 100%;
  }
}
@container policy (width <= 372px) {
  .sleeve-record {
    column-gap: 10px;
  }
  .sleeve-preference {
    gap: 3px 8px;
  }
  .sleeve-weight {
    flex-direction: column;
    align-items: end;
    line-height: 1.3;
    max-width: 100%;
  }
  .sleeve-identity {
    padding-right: 35%;
  }
  .sleeve-range {
    font-size: 0.8125rem;
  }
  .target-total {
    gap: 4px 8px;
  }
}
</style>
