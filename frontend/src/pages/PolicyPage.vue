<template>
  <section
    class="workspace-page policy-page tw:mx-auto tw:w-full tw:max-w-[1800px] tw:px-4 tw:py-4"
    aria-labelledby="policy-title"
    :inert="saving"
    :aria-busy="saving"
  >
    <WorkspacePageHeader
      eyebrow="Allocation and tax profile"
      title="Allocation Policy"
      title-id="policy-title"
      subtitle="Configure sleeve targets, approved replacement ETFs, sector drift, and persisted tax and batch settings. Target values remain exact decimal strings."
    >
      <template #actions
        ><Button
          type="button"
          size="sm"
          class="primary-button"
          :disabled="!canSave"
          @click="savePolicy"
          >{{ saving ? 'Saving…' : 'Save Policy' }}</Button
        ></template
      >
    </WorkspacePageHeader>
    <div class="tw:grid tw:gap-2" aria-label="Policy request errors">
      <ApiActionError
        :error="store.actionState.loadPolicy.error"
        title="Policy could not be loaded"
      />
      <ApiActionError
        :error="store.actionState.loadPortfolio.error"
        title="Portfolio data could not be loaded"
      />
      <ApiActionError
        :error="store.actionState.savePolicy.error"
        title="Policy could not be saved"
      />
    </div>
    <section
      v-if="initialized && (formIssues.length || validationErrors.length)"
      aria-label="Policy validation summary"
    >
      <Alert role="alert" variant="destructive"
        ><AlertTitle>Policy needs attention</AlertTitle
        ><AlertDescription
          ><ul class="tw:mt-2 tw:list-disc tw:pl-5">
            <li v-for="issue in formIssues" :key="`format:${issue}`">{{ issue }}</li>
            <li
              v-for="(issue, index) in validationErrors"
              :key="`${index}:${issue.code ?? ''}:${issue.field ?? ''}`"
            >
              <strong>{{ formatValidationContext(issue) }}</strong> — {{ issue.message }}
            </li>
          </ul></AlertDescription
        ></Alert
      >
    </section>
    <ResourceFreshnessNotice :resources="['portfolio', 'policy']" />

    <div id="replacement-sets" ref="replacementSetsMount" tabindex="-1">
      <PolicySleevesEditor
        v-if="initialized"
        :draft="editorState.form"
        :validation-errors="validationErrors"
        :current-weights="confirmedCurrentWeights"
        @update:sleeves="updateSleeves"
        @update:allowed-securities="updateAllowedSecurities"
        @open-replacements="openSleeveReplacements"
      />
    </div>
    <Card v-if="initialized" aria-labelledby="us-transition-policy-title">
      <CardHeader
        ><CardTitle id="us-transition-policy-title">US Equities Transition Policy</CardTitle
        ><CardDescription
          >Target mix within the US sleeve; these strategic targets guide gradual, tax-constrained
          recommendations and are not immediate liquidation instructions.</CardDescription
        ></CardHeader
      >
      <CardContent class="tw:grid tw:gap-4">
        <div class="tw:grid tw:gap-3 tw:md:grid-cols-2">
          <div class="tw:rounded-md tw:border tw:p-3">
            <h3 class="tw:m-0! tw:text-sm tw:font-semibold">Current mix</h3>
            <p class="tw:m-0! tw:mt-2 tw:text-sm">
              ETF: {{ currentUsMix.etf }} · Direct index: {{ currentUsMix.directIndex }}
            </p>
          </div>
          <div class="tw:rounded-md tw:border tw:p-3">
            <h3 class="tw:m-0! tw:text-sm tw:font-semibold">Proposed target mix</h3>
            <p class="tw:m-0! tw:mt-2 tw:text-sm">
              ETF:
              {{
                directIndexTarget === null ? 'unavailable' : `${settings.us_etf_target_pct.trim()}%`
              }}
              · Direct index:
              {{ directIndexTargetDisplay }}
            </p>
          </div>
        </div>
        <p class="tw:m-0! tw:text-sm">
          US strategic target:
          {{
            usSleeve?.target_pct.trim()
              ? `${usSleeve.target_pct.trim()}% of the whole portfolio`
              : 'unavailable'
          }}. Read-only mirror of the US sleeve target above.
        </p>
        <FieldGroup class="tw:max-w-xl"
          ><Field :data-invalid="etfTargetErrors.length ? 'true' : undefined"
            ><FieldLabel for="us-etf-target">ETF target within US sleeve (%)</FieldLabel
            ><Input
              id="us-etf-target"
              inputmode="decimal"
              aria-label="ETF target within US sleeve"
              :aria-invalid="etfTargetErrors.length ? 'true' : undefined"
              :aria-describedby="etfTargetErrors.length ? 'us-etf-target-error' : undefined"
              :model-value="settings.us_etf_target_pct"
              @update:model-value="updateEtfTarget(String($event ?? ''))" /><FieldDescription
              >Enter an exact decimal from 0 to 100. Direct index is its exact 100%
              complement.</FieldDescription
            ><FieldError
              v-if="etfTargetErrors.length"
              id="us-etf-target-error"
              :errors="etfTargetErrors" /></Field
        ></FieldGroup>
        <p class="tw:m-0! tw:text-sm">
          Direct index target: <strong>{{ directIndexTargetDisplay }}</strong>
        </p>
        <div>
          <h3 class="tw:m-0! tw:text-sm tw:font-semibold">Preferred replacement ETFs</h3>
          <div v-if="usCandidates.length" class="tw:mt-2 tw:flex tw:flex-wrap tw:gap-2">
            <Badge
              v-for="(candidate, index) in usCandidates"
              :key="`${index}:${candidate.ticker}`"
              variant="secondary"
              >{{ candidate.ticker.trim() }}</Badge
            >
          </div>
          <p v-else class="tw:m-0! tw:mt-2 tw:text-sm tw:text-muted-foreground">
            No enabled replacement ETF candidates are configured for this US sleeve.
          </p>
        </div>
        <Alert
          ><AlertDescription
            >ETF membership is resolved before routing. Existing individual US equities and VB/VXF
            positions route to direct indexing if no configured ETF membership matches. VB/VXF are
            reserved direct-index holdings, not replacement purchase candidates.</AlertDescription
          ></Alert
        >
      </CardContent>
    </Card>

    <p class="tw:m-0! tw:text-sm tw:text-muted-foreground">
      Targets are gradual destinations, not immediate liquidation instructions. Recommendations
      remain constrained by tax, wash-sale, gain-budget, batch, and risk considerations; a 0% target
      does not mean sell immediately. Every order still requires individual user approval.
    </p>
    <Sheet :open="replacementEditorOpen" @update:open="setReplacementEditorOpen"
      ><SheetContent
        side="right"
        class="tw:w-full tw:max-w-[96vw] tw:gap-4 tw:overflow-y-auto tw:sm:max-w-[96vw]"
        @close-auto-focus="restoreReplacementFocus"
        ><SheetHeader class="tw:sr-only"
          ><SheetTitle>{{
            replacementContext
              ? `Replacement ETFs for ${replacementContext.label}`
              : 'Replacement ETF candidates'
          }}</SheetTitle
          ><SheetDescription
            >Edit approved replacement ETF candidates for this sleeve. Candidates assigned to other
            sleeves remain unchanged.</SheetDescription
          ></SheetHeader
        ><PolicyReplacementSetsEditor
          v-if="replacementContext"
          data-replacement-editor-root
          :draft="editorState.form"
          :context="replacementContext"
          :validation-errors="validationErrors"
          @update:allowed-securities="updateAllowedSecurities" /></SheetContent
    ></Sheet>
    <PolicySectorDriftSettings
      v-if="initialized"
      :max-sector-drift-pp="settings.max_sector_drift_pp"
      :validation-errors="validationErrors"
      @update:max-sector-drift-pp="updateMaxSectorDriftPp"
    />
    <PolicyTaxBatchSettings
      v-if="initialized"
      :settings="settings"
      :validation-errors="validationErrors"
      @update:settings="updateSettings"
    />
  </section>
</template>

<script setup lang="ts">
import { computed, nextTick, onMounted, ref, watch } from 'vue';
import type { AllowedSecurityInput } from '@/types/api';
import ApiActionError from '@/components/ApiActionError.vue';
import WorkspacePageHeader from '@/components/WorkspacePageHeader.vue';
import ResourceFreshnessNotice from '@/components/ResourceFreshnessNotice.vue';
import PolicyReplacementSetsEditor from '@/components/PolicyReplacementSetsEditor.vue';
import PolicySectorDriftSettings from '@/components/PolicySectorDriftSettings.vue';
import PolicySleevesEditor from '@/components/PolicySleevesEditor.vue';
import PolicyTaxBatchSettings from '@/components/PolicyTaxBatchSettings.vue';
import { Alert, AlertDescription, AlertTitle } from '@/components/ui/alert';
import { Badge } from '@/components/ui/badge';
import { Button } from '@/components/ui/button';
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from '@/components/ui/card';
import { Field, FieldDescription, FieldError, FieldGroup, FieldLabel } from '@/components/ui/field';
import { Input } from '@/components/ui/input';
import {
  Sheet,
  SheetContent,
  SheetDescription,
  SheetHeader,
  SheetTitle,
} from '@/components/ui/sheet';
import { useWorkspace } from '@/composables/use-workspace';
import {
  compareReplacementCandidates,
  exactHundredComplement,
  policyFormToPayload,
  sumExactDecimals,
  type EditablePolicySettings,
  type EditableSleeve,
  type PolicyValidationErrorResponse,
} from './policy-form';

const store = useWorkspace();
const editor = store.policyEditor;
const editorState = editor.state;
const settings = computed(() => editorState.form.settings);
const sleeves = computed(() => editorState.form.sleeves);
const initialized = computed(() => editorState.initialized);
const saving = computed(() => editorState.saving);
const validationErrors = computed(() => editorState.fieldErrors);
const conversion = computed(() => policyFormToPayload(editorState.form));
const formIssues = computed(() => conversion.value.issues);
const targetSum = computed(() =>
  sumExactDecimals(sleeves.value.map((sleeve) => sleeve.target_pct)),
);
const targetSumMatches = computed(
  () =>
    targetSum.value !== null &&
    /^0(?:\.0*)?$/.test(exactHundredComplement(targetSum.value) ?? 'invalid'),
);
const canSave = computed(
  () => initialized.value && !formIssues.value.length && targetSumMatches.value && !saving.value,
);
const portfolio = computed(() => (store.portfolio?.status === 'ready' ? store.portfolio : null));
const activePolicy = computed(() => store.activePolicy);
const replacementEditorOpen = ref(false);
const replacementContext = ref<{ sleeveKey: string; label: string } | null>(null);
const replacementTrigger = ref<HTMLElement | null>(null);
const replacementSetsMount = ref<HTMLElement | null>(null);
const confirmedCurrentWeights = computed(() => {
  const freshness = store.resourceFreshness;
  const current = portfolio.value;
  if (
    !current ||
    !activePolicy.value ||
    store.workspaceResourceLoadPending ||
    saving.value ||
    store.actionState.syncPortfolio.pending ||
    store.health?.status !== 'ok' ||
    !store.health.schema_ready ||
    freshness.health.status !== 'fresh' ||
    freshness.portfolio.status !== 'fresh' ||
    freshness.policy.status !== 'fresh' ||
    current.active_policy_revision_id !== activePolicy.value.id ||
    !current.sync.complete
  )
    return null;
  return current.allocation.current?.sleeve_weights_pct ?? null;
});
const usSleeve = computed(() => sleeves.value.find((sleeve) => sleeve.is_direct_index_container));
const currentUsTransition = computed(() => {
  const transition = portfolio.value?.us_transition;
  return confirmedCurrentWeights.value && transition?.sleeve_key === usSleeve.value?.sleeve_key
    ? transition
    : null;
});
const currentUsMix = computed(() => ({
  etf:
    currentUsTransition.value?.current.etf.within_us_sleeve_pct == null
      ? 'Unavailable'
      : `${currentUsTransition.value.current.etf.within_us_sleeve_pct}%`,
  directIndex:
    currentUsTransition.value?.current.direct_index.within_us_sleeve_pct == null
      ? 'Unavailable'
      : `${currentUsTransition.value.current.direct_index.within_us_sleeve_pct}%`,
}));
const directIndexTarget = computed(() => exactHundredComplement(settings.value.us_etf_target_pct));
const directIndexTargetDisplay = computed(() =>
  directIndexTarget.value === null ? 'unavailable' : `${directIndexTarget.value}%`,
);
const etfTargetErrors = computed(() => [
  ...(directIndexTarget.value === null ? ['Enter an exact decimal percentage from 0 to 100.'] : []),
  ...validationErrors.value
    .filter((issue) => issue.section === 'settings' && issue.field === 'us_etf_target_pct')
    .map((issue) => issue.message),
]);
const usCandidates = computed(() =>
  editorState.form.allowedSecurities
    .filter(
      (security) =>
        security.sleeve_key === usSleeve.value?.sleeve_key &&
        security.enabled !== false &&
        security.ticker.trim(),
    )
    .sort(compareReplacementCandidates),
);
const sectionLabels: Record<string, string> = {
  sleeves: 'Sleeves',
  allowed_securities: 'Replacement ETFs',
  settings: 'Tax & batch settings',
  sector_drift: 'Sector drift',
};
function formatValidationContext(issue: PolicyValidationErrorResponse): string {
  return [
    issue.section === 'settings' && issue.field === 'us_etf_target_pct'
      ? 'US Equities Transition Policy'
      : (sectionLabels[issue.section] ?? issue.section),
    issue.sleeve_key,
    issue.ticker,
    issue.field,
  ]
    .filter(Boolean)
    .join(' · ');
}
function markDirty(): void {
  editor.markDirty();
}
function updateSleeves(value: EditableSleeve[]): void {
  editorState.form.sleeves = value;
  markDirty();
}
function updateAllowedSecurities(value: AllowedSecurityInput[]): void {
  editorState.form.allowedSecurities = value;
  markDirty();
}
function updateSettings(value: EditablePolicySettings): void {
  Object.assign(editorState.form.settings, value);
  markDirty();
}
function updateEtfTarget(value: string): void {
  editorState.form.settings.us_etf_target_pct = value;
  markDirty();
}
function updateMaxSectorDriftPp(value: string | null): void {
  editorState.form.settings.max_sector_drift_pp = value;
  markDirty();
}
function openSleeveReplacements(sleeveKey: string, trigger: HTMLElement): void {
  const sleeve = sleeves.value.find((item) => item.sleeve_key === sleeveKey);
  if (!sleeve) return;
  replacementContext.value = { sleeveKey, label: sleeve.display_name.trim() || sleeve.sleeve_key };
  replacementTrigger.value = trigger;
  replacementEditorOpen.value = true;
}
function restoreReplacementFocus(event: Event): void {
  event.preventDefault();
  void nextTick(() => replacementTrigger.value?.isConnected && replacementTrigger.value.focus());
}
function setReplacementEditorOpen(open: boolean): void {
  if (!open) {
    const active = document.activeElement;
    const editorRoot = document.querySelector<HTMLElement>('[data-replacement-editor-root]');
    if (
      active instanceof HTMLInputElement &&
      active.type === 'text' &&
      editorRoot?.contains(active)
    )
      active.blur();
  }
  replacementEditorOpen.value = open;
}
async function savePolicy(): Promise<void> {
  if (!canSave.value || !conversion.value.payload) return;
  await editor.savePolicy(conversion.value.payload);
}
async function loadInitial(): Promise<void> {
  await store.ensureInitialWorkspace();
  editor.initialize(store.policy);
}
watch(
  () => store.policy,
  (value) => editor.initialize(value),
  { immediate: true },
);
onMounted(() => {
  void loadInitial();
  if (window.location.hash.includes('#replacement-sets')) {
    void nextTick(() => {
      const target = replacementSetsMount.value;
      if (!target) return;
      target.focus();
      target.scrollIntoView();
    });
  }
});
</script>

<style scoped>
.policy-page :deep(.page-actions) {
  flex-wrap: wrap;
}
</style>
