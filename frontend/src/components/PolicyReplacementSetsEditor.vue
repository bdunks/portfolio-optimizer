<template>
  <section ref="editorRoot" class="tw:min-w-0" aria-labelledby="replacement-editor-title">
    <Card>
      <CardHeader class="tw:flex tw:flex-row tw:items-center tw:justify-between tw:gap-3"
        ><div>
          <CardTitle id="replacement-editor-title"
            >Replacement ETFs for {{ context.label }}</CardTitle
          ><CardDescription
            >Enabled status and priority are explicit policy data. Distinct investments are a
            user-entered wash-sale assumption, not an automated exposure-equivalence
            check.</CardDescription
          >
        </div>
        <Button type="button" variant="outline" size="sm" @click="addSecurity"
          >Add security</Button
        ></CardHeader
      >
      <CardContent class="tw:grid tw:gap-3">
        <Alert v-if="errors.length" variant="destructive" role="alert"
          ><AlertDescription
            ><ul class="tw:list-disc tw:pl-5">
              <li
                v-for="(error, index) in errors"
                :key="`${index}:${error.ticker ?? ''}:${error.field}`"
              >
                {{ error.ticker ? `${error.ticker} — ` : '' }}{{ error.message }}
              </li>
            </ul></AlertDescription
          ></Alert
        >
        <PolicyReplacementSecurityCell
          v-for="(candidate, index) in candidates"
          :key="candidate.id"
          :security="candidate"
          :row-id="candidate.id"
          :row-index="index"
          :candidate-count="candidates.length"
          :section-id="sectionId"
          @update="set"
          @move="move"
          @remove="remove"
        />
        <p v-if="!candidates.length" class="tw:m-0! tw:text-sm tw:text-muted-foreground">
          No replacement ETF candidates are configured for this sleeve.
        </p>
      </CardContent>
    </Card>
  </section>
</template>
<script setup lang="ts">
import { computed, nextTick, ref, toRaw, useId } from 'vue';
import type { AllowedSecurityInput } from '@/types/api';
import type { EditablePolicyForm, PolicyValidationErrorResponse } from '@/pages/policy-form';
import { compareReplacementCandidates } from '@/pages/policy-form';
import PolicyReplacementSecurityCell from '@/components/PolicyReplacementSecurityCell.vue';
import { Alert, AlertDescription } from '@/components/ui/alert';
import { Button } from '@/components/ui/button';
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from '@/components/ui/card';

const props = defineProps<{
  draft: EditablePolicyForm;
  context: { sleeveKey: string; label: string };
  validationErrors?: readonly PolicyValidationErrorResponse[];
}>();
const sectionId = useId();
const editorRoot = ref<HTMLElement>();
const emit = defineEmits<{ 'update:allowed-securities': [securities: AllowedSecurityInput[]] }>();
type Candidate = AllowedSecurityInput & { id: string };
const rowIds = new WeakMap<AllowedSecurityInput, string>();
let nextRowId = 0;
function rowId(security: AllowedSecurityInput): string {
  const existing = rowIds.get(toRaw(security));
  if (existing) return existing;
  const id = `${sectionId}-row-${nextRowId++}`;
  rowIds.set(toRaw(security), id);
  return id;
}
const candidates = computed(() =>
  props.draft.allowedSecurities
    .filter((security) => security.sleeve_key === props.context.sleeveKey)
    .map((security) => ({ ...security, id: rowId(security) }))
    .sort(compareReplacementCandidates),
);
const errors = computed(
  () =>
    props.validationErrors?.filter(
      (issue) =>
        issue.section === 'allowed_securities' &&
        (!issue.sleeve_key || issue.sleeve_key === props.context.sleeveKey),
    ) ?? [],
);
function emitCandidates(next: Candidate[]): void {
  const others = props.draft.allowedSecurities.filter(
    (security) => security.sleeve_key !== props.context.sleeveKey,
  );
  const securities = next.map(({ id, ...security }) => {
    const clone = { ...security, sub_sleeve_key: null };
    rowIds.set(clone, id);
    return clone;
  });
  emit('update:allowed-securities', [...others, ...securities]);
}
function set(id: string, patch: Partial<AllowedSecurityInput>): void {
  emitCandidates(
    candidates.value.map((candidate) =>
      candidate.id === id ? { ...candidate, ...patch, sub_sleeve_key: null } : { ...candidate },
    ),
  );
}
function addSecurity(): void {
  let existing = candidates.value;
  const maxPriority = Math.max(-1, ...existing.map((candidate) => candidate.priority));
  if (maxPriority >= Number.MAX_SAFE_INTEGER) {
    existing = existing.map((candidate, priority) => ({ ...candidate, priority }));
  }
  const security: AllowedSecurityInput = {
    ticker: '',
    sleeve_key: props.context.sleeveKey,
    sub_sleeve_key: null,
    priority: Math.max(-1, ...existing.map((candidate) => candidate.priority)) + 1,
    enabled: true,
  };
  const id = rowId(security);
  emitCandidates([...existing, { ...security, id }]);
  void nextTick(() => focusTicker(id));
}
function remove(id: string): void {
  const index = candidates.value.findIndex((candidate) => candidate.id === id);
  const focusId = candidates.value[index + 1]?.id ?? candidates.value[index - 1]?.id;
  emitCandidates(
    candidates.value
      .filter((candidate) => candidate.id !== id)
      .map((candidate, priority) => ({ ...candidate, priority })),
  );
  void nextTick(() => {
    if (focusId) focusTicker(focusId);
    else editorRoot.value?.querySelector<HTMLButtonElement>('button')?.focus();
  });
}
function focusTicker(id: string): void {
  editorRoot.value?.querySelector<HTMLInputElement>(`[data-candidate-id="${id}"] input`)?.focus();
}
function move(id: string, direction: -1 | 1): void {
  const next = [...candidates.value];
  const index = next.findIndex((candidate) => candidate.id === id);
  const target = index + direction;
  if (index < 0 || !next[index] || !next[target]) return;
  [next[index], next[target]] = [next[target], next[index]];
  emitCandidates(next.map((candidate, priority) => ({ ...candidate, priority })));
}
</script>
