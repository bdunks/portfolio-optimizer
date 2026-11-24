<template>
  <Card class="tw:min-w-0" aria-labelledby="sleeves-title">
    <CardHeader class="tw:flex tw:flex-row tw:items-center tw:justify-between tw:gap-3">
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
        :variant="sumValid ? 'default' : 'destructive'"
        class="tw:mb-3"
        :role="sumValid ? 'status' : 'alert'"
      >
        <AlertDescription
          >All sleeve targets total {{ sum }}%.
          {{
            sumValid ? 'Targets total exactly 100%.' : 'Targets must total exactly 100%.'
          }}</AlertDescription
        >
      </Alert>
      <Alert v-else class="tw:mb-3" variant="destructive" role="alert">
        <AlertDescription
          >All sleeve targets must be valid exact decimal values before the total can be
          calculated.</AlertDescription
        >
      </Alert>
      <Alert v-if="sleeveErrors.length" variant="destructive" role="alert" class="tw:mb-3">
        <AlertDescription
          ><ul class="tw:list-disc tw:pl-5">
            <li v-for="(error, i) in sleeveErrors" :key="`${i}:${error.field}`">
              {{ error.message }}
            </li>
          </ul></AlertDescription
        >
      </Alert>
      <div class="tw:overflow-x-auto" role="region" aria-label="Top-level allocation targets">
        <Table aria-label="Top-level allocation targets">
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
              <TableHead scope="row" class="tw:min-w-64">
                <div class="tw:grid tw:gap-2">
                  <Input
                    :aria-label="`Name for ${sleeve.display_name || sleeve.sleeve_key}`"
                    :model-value="sleeve.display_name"
                    @update:model-value="
                      update(sleeve.sleeve_key, { display_name: String($event ?? '') })
                    "
                  />
                  <div class="tw:flex tw:flex-wrap tw:items-center tw:gap-1">
                    <Badge v-if="sleeve.is_direct_index_container" variant="secondary"
                      >US equities</Badge
                    >
                    <template v-if="!sleeve.is_direct_index_container">
                      <Checkbox
                        :id="`cash-sleeve-${sleeve.sleeve_key}`"
                        :model-value="sleeve.is_cash_sleeve"
                        :disabled="
                          !sleeve.is_cash_sleeve &&
                          orderedSleeves.some((item) => item.is_cash_sleeve)
                        "
                        :aria-label="`Cash sleeve: ${sleeve.display_name || sleeve.sleeve_key}`"
                        @update:model-value="
                          update(sleeve.sleeve_key, { is_cash_sleeve: $event === true })
                        "
                      />
                      <Label :for="`cash-sleeve-${sleeve.sleeve_key}`">Cash</Label>
                    </template>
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
                      variant="outline"
                      size="sm"
                      :aria-label="`Replacement ETFs for ${sleeve.display_name || sleeve.sleeve_key}`"
                      @click="
                        $emit(
                          'open-replacements',
                          sleeve.sleeve_key,
                          $event.currentTarget as HTMLElement,
                        )
                      "
                      >Replacement ETFs</Button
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
                    class="tw:m-0! tw:text-xs tw:text-muted-foreground"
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
                {{
                  status(sleeve) === null
                    ? 'Unavailable'
                    : status(sleeve)
                      ? 'Within band'
                      : 'Outside band'
                }}
              </TableCell>
            </TableRow>
            <TableEmpty v-if="!orderedSleeves.length" :colspan="5"
              >No sleeves configured.</TableEmpty
            >
          </TableBody>
        </Table>
      </div>
    </CardContent>
  </Card>
</template>

<script setup lang="ts">
import { computed } from 'vue';
import type { AllowedSecurityInput } from '@/types/api';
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
import { Checkbox } from '@/components/ui/checkbox';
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
  'update:allowed-securities': [securities: AllowedSecurityInput[]];
  'open-replacements': [sleeveKey: string, trigger: HTMLElement];
}>();
const orderedSleeves = computed(() => [...props.draft.sleeves].sort(compareSleeves));
const sum = computed(() =>
  sumExactDecimals(orderedSleeves.value.map((sleeve) => sleeve.target_pct)),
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
    },
  ]);
}
function remove(sleeve: EditableSleeve): void {
  if (sleeve.is_direct_index_container && usSleeveCount.value === 1) return;
  const candidates = props.draft.allowedSecurities.filter(
    (s) => s.sleeve_key === sleeve.sleeve_key,
  );
  if (
    !window.confirm(
      `Delete ${sleeve.display_name || sleeve.sleeve_key}?${candidates.length ? ` This also removes ${candidates.length} replacement candidate(s). Any unresolved held securities will prevent the policy save.` : ''}`,
    )
  )
    return;
  emit(
    'update:sleeves',
    props.draft.sleeves.filter((s) => s.sleeve_key !== sleeve.sleeve_key),
  );
  if (candidates.length)
    emit(
      'update:allowed-securities',
      props.draft.allowedSecurities.filter((s) => s.sleeve_key !== sleeve.sleeve_key),
    );
}
function status(sleeve: EditableSleeve): boolean | null {
  const rawCurrent = props.currentWeights?.[sleeve.sleeve_key];
  if (rawCurrent === undefined) return null;
  return decimalWithinBand(rawCurrent, sleeve.target_pct, sleeve.drift_band_pp);
}
</script>
