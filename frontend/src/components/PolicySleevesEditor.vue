<template>
  <Card class="min-w-0" aria-labelledby="sleeves-title">
    <CardHeader class="flex flex-row items-center justify-between gap-3">
      <div>
        <CardTitle id="sleeves-title">Top-Level Allocation Targets</CardTitle>
        <CardDescription
          >Whole-portfolio targets and drift bands use exact decimal percentages.</CardDescription
        >
      </div>
      <Button type="button" variant="outline" size="sm" @click="addSleeve">+ Add Sleeve</Button>
    </CardHeader>
    <CardContent>
      <Alert
        v-if="sum !== null"
        :variant="sumValid ? 'positive' : 'destructive'"
        class="mb-3"
        :role="sumValid ? 'status' : 'alert'"
      >
        <AlertDescription
          >All sleeve targets total {{ sum }}%.
          {{
            sumValid ? 'Targets total exactly 100%.' : 'Targets must total exactly 100%.'
          }}</AlertDescription
        >
      </Alert>
      <Alert v-else class="mb-3" variant="destructive" role="alert">
        <AlertDescription
          >All sleeve targets must be valid exact decimal values before the total can be
          calculated.</AlertDescription
        >
      </Alert>
      <Alert v-if="sleeveErrors.length" variant="destructive" role="alert" class="mb-3">
        <AlertDescription
          ><ul class="list-disc pl-5">
            <li v-for="(error, i) in sleeveErrors" :key="`${i}:${error.field}`">
              {{ error.message }}
            </li>
          </ul></AlertDescription
        >
      </Alert>
      <div
        class="overflow-x-auto rounded-lg border"
        role="region"
        aria-label="Top-level allocation targets"
      >
        <Table class="tabular-nums" aria-label="Top-level allocation targets">
          <TableHeader
            ><TableRow
              ><TableHead>Sleeve</TableHead><TableHead>Current</TableHead
              ><TableHead>Target</TableHead><TableHead>Drift</TableHead
              ><TableHead>Status</TableHead></TableRow
            ></TableHeader
          >
          <TableBody>
            <TableRow
              v-for="(sleeve, index) in orderedSleeves"
              :key="sleeve.sleeve_key"
              :data-sleeve-key="sleeve.sleeve_key"
            >
              <TableHead scope="row" class="min-w-64">
                <div class="grid gap-2">
                  <Input
                    :aria-label="`Name for ${sleeve.display_name || sleeve.sleeve_key}`"
                    :model-value="sleeve.display_name"
                    @update:model-value="
                      update(sleeve.sleeve_key, { display_name: String($event ?? '') })
                    "
                  />
                  <div class="flex flex-wrap items-center gap-1">
                    <Badge v-if="sleeve.is_direct_index_container" variant="secondary"
                      >US equities</Badge
                    >
                    <Badge v-if="sleeve.is_cash_sleeve" variant="secondary">Cash</Badge>
                    <Button
                      type="button"
                      variant="ghost"
                      size="sm"
                      :disabled="index === 0"
                      :aria-label="`Move ${sleeve.display_name || sleeve.sleeve_key} up`"
                      @click="move(index, -1)"
                      >↑</Button
                    >
                    <Button
                      type="button"
                      variant="ghost"
                      size="sm"
                      :disabled="index === orderedSleeves.length - 1"
                      :aria-label="`Move ${sleeve.display_name || sleeve.sleeve_key} down`"
                      @click="move(index, 1)"
                      >↓</Button
                    >
                    <Button
                      type="button"
                      variant="destructive"
                      size="sm"
                      :disabled="sleeve.is_direct_index_container && usSleeveCount === 1"
                      :aria-label="`Delete ${sleeve.display_name || sleeve.sleeve_key}`"
                      @click="remove(sleeve)"
                      >Delete</Button
                    >
                  </div>
                  <p
                    v-if="sleeve.is_direct_index_container && usSleeveCount === 1"
                    class="m-0! text-xs text-muted-foreground"
                  >
                    The sole required US equities sleeve cannot be deleted.
                  </p>
                </div>
              </TableHead>
              <TableCell>{{
                currentWeights?.[sleeve.sleeve_key] === undefined
                  ? 'Unavailable'
                  : `${currentWeights[sleeve.sleeve_key]}%`
              }}</TableCell>
              <TableCell
                ><Input
                  inputmode="decimal"
                  :aria-label="`Target for ${sleeve.display_name || sleeve.sleeve_key}`"
                  :model-value="sleeve.target_pct"
                  @update:model-value="
                    update(sleeve.sleeve_key, { target_pct: String($event ?? '') })
                  "
              /></TableCell>
              <TableCell
                ><Input
                  inputmode="decimal"
                  :aria-label="`Drift band for ${sleeve.display_name || sleeve.sleeve_key}`"
                  :model-value="sleeve.drift_band_pp"
                  @update:model-value="
                    update(sleeve.sleeve_key, { drift_band_pp: String($event ?? '') })
                  "
              /></TableCell>
              <TableCell>
                <Badge
                  :variant="
                    status(sleeve) === null ? 'secondary' : status(sleeve) ? 'info' : 'warning'
                  "
                >
                  {{
                    status(sleeve) === null
                      ? 'Unavailable'
                      : status(sleeve)
                        ? 'Within band'
                        : 'Outside band'
                  }}
                </Badge>
              </TableCell>
            </TableRow>
            <TableEmpty v-if="!orderedSleeves.length" :colspan="5"
              >No sleeves configured.</TableEmpty
            >
          </TableBody>
        </Table>
      </div>
      <section class="mt-4 grid gap-3" aria-labelledby="sleeve-roles-title">
        <h3 id="sleeve-roles-title" class="m-0! text-sm font-semibold">Sleeve roles</h3>
        <div class="grid gap-3 sm:grid-cols-2">
          <div class="grid gap-1.5">
            <Label for="us-equities-sleeve">US equities sleeve (required)</Label>
            <Select :model-value="usRoleValue" @update:model-value="setUsRole">
              <SelectTrigger
                id="us-equities-sleeve"
                class="w-full"
                :aria-describedby="!usRoleValue ? 'us-equities-sleeve-help' : undefined"
              >
                <SelectValue v-if="usRoleValue">{{ selectedUsRoleName }}</SelectValue>
                <SelectValue v-else placeholder="Select a sleeve" />
              </SelectTrigger>
              <SelectContent>
                <SelectGroup>
                  <SelectItem
                    v-for="sleeve in orderedSleeves"
                    :key="sleeve.sleeve_key"
                    :value="sleeve.sleeve_key"
                    :disabled="sleeve.is_cash_sleeve"
                  >
                    {{ sleeve.display_name || sleeve.sleeve_key }}
                  </SelectItem>
                </SelectGroup>
              </SelectContent>
            </Select>
            <p
              id="us-equities-sleeve-help"
              v-if="!usRoleValue"
              class="m-0! text-xs text-muted-foreground"
            >
              Select a US equities sleeve before saving the policy.
            </p>
          </div>
          <div class="grid gap-1.5">
            <Label for="cash-sleeve">Cash sleeve (optional)</Label>
            <Select :model-value="cashRoleValue" @update:model-value="setCashRole">
              <SelectTrigger id="cash-sleeve" class="w-full">
                <SelectValue>{{ selectedCashRoleName }}</SelectValue>
              </SelectTrigger>
              <SelectContent>
                <SelectGroup>
                  <SelectItem :value="0">None</SelectItem>
                  <SelectItem
                    v-for="sleeve in orderedSleeves"
                    :key="sleeve.sleeve_key"
                    :value="sleeve.sleeve_key"
                    :disabled="sleeve.is_direct_index_container"
                  >
                    {{ sleeve.display_name || sleeve.sleeve_key }}
                  </SelectItem>
                </SelectGroup>
              </SelectContent>
            </Select>
          </div>
        </div>
      </section>
    </CardContent>
  </Card>
</template>

<script setup lang="ts">
import { computed } from 'vue';

import type {
  EditablePolicyForm,
  EditableSleeve,
  PolicyValidationErrorResponse,
} from '@/pages/policy-form';
import {
  compareSleeves,
  decimalWithinBand,
  exactHundredComplement,
  sumExactDecimals,
} from '@/pages/policy-form';
import { Badge } from '@/components/ui/badge';
import { Button } from '@/components/ui/button';
import {
  Select,
  SelectContent,
  SelectGroup,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from '@/components/ui/select';
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from '@/components/ui/card';
import { Alert, AlertDescription } from '@/components/ui/alert';
import { Input } from '@/components/ui/input';
import { Label } from '@/components/ui/label';
import {
  Table,
  TableBody,
  TableCell,
  TableEmpty,
  TableHead,
  TableHeader,
  TableRow,
} from '@/components/ui/table';

const props = withDefaults(
  defineProps<{
    draft: EditablePolicyForm;
    validationErrors?: readonly PolicyValidationErrorResponse[];
    currentWeights?: Record<string, string> | null;
  }>(),
  { validationErrors: () => [], currentWeights: null },
);
const emit = defineEmits<{
  'update:sleeves': [sleeves: EditableSleeve[]];
}>();
const orderedSleeves = computed(() => [...props.draft.sleeves].sort(compareSleeves));
const sum = computed(() =>
  sumExactDecimals(orderedSleeves.value.map((sleeve) => sleeve.target_pct)),
);
const selectedUsRole = computed(() =>
  props.draft.sleeves.find((item) => item.is_direct_index_container),
);
const usRoleValue = computed(() => selectedUsRole.value?.sleeve_key ?? '');
const selectedUsRoleName = computed(
  () => selectedUsRole.value?.display_name || selectedUsRole.value?.sleeve_key || '',
);
const selectedCashRole = computed(() => props.draft.sleeves.find((item) => item.is_cash_sleeve));
const cashRoleValue = computed(() => selectedCashRole.value?.sleeve_key ?? 0);
const selectedCashRoleName = computed(
  () => selectedCashRole.value?.display_name || selectedCashRole.value?.sleeve_key || 'None',
);
const sumValid = computed(
  () => sum.value !== null && /^0(?:\.0*)?$/.test(exactHundredComplement(sum.value) ?? 'invalid'),
);
const usSleeveCount = computed(
  () => orderedSleeves.value.filter((s) => s.is_direct_index_container).length,
);
const sleeveErrors = computed(() =>
  props.validationErrors.filter((error) => error.section === 'sleeves'),
);
function update(key: string, patch: Partial<EditableSleeve>): void {
  emit(
    'update:sleeves',
    props.draft.sleeves.map((s) => (s.sleeve_key === key ? { ...s, ...patch } : s)),
  );
}
function setUsRole(value: unknown): void {
  if (typeof value !== 'string') return;
  const selected = props.draft.sleeves.find((sleeve) => sleeve.sleeve_key === value);
  if (!selected || selected.is_cash_sleeve) return;
  emit(
    'update:sleeves',
    props.draft.sleeves.map((sleeve) => ({
      ...sleeve,
      is_direct_index_container: sleeve.sleeve_key === value,
    })),
  );
}
function setCashRole(value: unknown): void {
  if (value === 0) {
    emit(
      'update:sleeves',
      props.draft.sleeves.map((sleeve) => ({ ...sleeve, is_cash_sleeve: false })),
    );
    return;
  }
  if (typeof value !== 'string') return;
  const selected = props.draft.sleeves.find((sleeve) => sleeve.sleeve_key === value);
  if (!selected || selected.is_direct_index_container) return;
  emit(
    'update:sleeves',
    props.draft.sleeves.map((sleeve) => ({
      ...sleeve,
      is_cash_sleeve: sleeve.sleeve_key === value,
    })),
  );
}
function move(index: number, delta: -1 | 1): void {
  const next = [...orderedSleeves.value];
  const to = index + delta;
  if (!next[index] || !next[to]) return;
  [next[index], next[to]] = [next[to], next[index]];
  emit(
    'update:sleeves',
    next.map((s, i) => ({ ...s, sort_order: i })),
  );
}
function addSleeve(): void {
  const n = props.draft.sleeves.length + 1;
  const key = `sleeve-${crypto.randomUUID()}`;
  const sortOrder = Math.max(-1, ...props.draft.sleeves.map((sleeve) => sleeve.sort_order)) + 1;
  emit('update:sleeves', [
    ...props.draft.sleeves,
    {
      sleeve_key: key,
      display_name: `New Sleeve ${n}`,
      sort_order: sortOrder,
      target_pct: '',
      drift_band_pp: '',
      is_direct_index_container: false,
      is_cash_sleeve: false,
      etfs: [],
    },
  ]);
}
function remove(sleeve: EditableSleeve): void {
  if (sleeve.is_direct_index_container && usSleeveCount.value === 1) return;
  if (
    !window.confirm(
      `Delete ${sleeve.display_name || sleeve.sleeve_key}?${sleeve.etfs.length ? ` This also removes ${sleeve.etfs.length} replacement candidate(s). Any unresolved held securities will prevent the policy save.` : ''}`,
    )
  )
    return;
  emit(
    'update:sleeves',
    props.draft.sleeves.filter((s) => s.sleeve_key !== sleeve.sleeve_key),
  );
}
function status(sleeve: EditableSleeve): boolean | null {
  const rawCurrent = props.currentWeights?.[sleeve.sleeve_key];
  if (rawCurrent === undefined) return null;
  return decimalWithinBand(rawCurrent, sleeve.target_pct, sleeve.drift_band_pp);
}
</script>
