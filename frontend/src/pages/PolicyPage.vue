<template>
  <section
    class="workspace-page policy-page mx-auto w-full px-4 py-4"
    aria-labelledby="policy-title"
    :inert="saving"
    :aria-busy="saving"
  >
    <WorkspacePageHeader
      eyebrow="Allocation and tax profile"
      title="Allocation Policy"
      title-id="policy-title"
      subtitle="Configure sleeve targets, approved replacement ETFs, sleeve drift bands, and tax facts and transition protections. Target values remain exact decimal strings."
    >
      <template #actions
        ><Button
          type="button"
          size="sm"
          class="primary-button"
          :disabled="!canSave"
          name="save-policy"
          @click="savePolicy"
          >{{ saving ? 'Saving…' : 'Save Policy' }}</Button
        ></template
      >
    </WorkspacePageHeader>
    <Alert v-if="lockedTaxDraftConflict" variant="warning" role="status">
      <AlertDescription>
        Save Policy is paused because your tax draft differs from the saved facts. Your edits are
        preserved.
        {{
          taxFactsLocked
            ? 'Finish the transition before saving tax changes.'
            : 'Refresh local evidence to verify whether tax changes can be saved.'
        }}
      </AlertDescription>
    </Alert>
    <div class="grid gap-2" aria-label="Policy request errors">
      <ApiActionError
        :error="store.actionState.loadPortfolio.error"
        title="Portfolio or allocation policy could not be loaded"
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
          ><ul class="mt-2 list-disc pl-5">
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
    <ResourceFreshnessNotice :resources="['portfolio', 'policy', 'washSales']" />

    <section
      v-if="initialized"
      class="grid min-w-0 grid-cols-1 gap-4 sm:grid-cols-2 xl:grid-cols-4"
      aria-label="Policy summary"
    >
      <Card v-for="kpi in policyKpis" :key="kpi.label" class="min-w-0 bg-muted/20">
        <CardHeader
          ><CardTitle>{{ kpi.label }}</CardTitle></CardHeader
        >
        <CardContent class="min-w-0 wrap-anywhere">{{ kpi.value }}</CardContent>
      </Card>
    </section>
    <div class="grid gap-4 grid-cols-1 xl:grid-cols-[1.2fr_1fr] xl:items-start">
      <div class="grid min-w-0 gap-4">
        <PolicySleevesEditor
          v-if="initialized"
          :draft="editorState.form"
          :validation-errors="validationErrors"
          :current-weights="confirmedCurrentWeights"
          @update:sleeves="updateSleeves"
        />
        <Card v-if="initialized" aria-labelledby="us-transition-policy-title">
          <CardHeader
            ><CardTitle id="us-transition-policy-title">US Equities Transition Policy</CardTitle
            ><CardDescription
              >Full exit means eventually replacing all individual equities, not selling them all in
              one batch.</CardDescription
            ></CardHeader
          >
          <CardContent class="grid gap-4">
            <Field orientation="horizontal">
              <Checkbox
                id="full-stock-exit"
                :model-value="settings.stock_exit === 'full'"
                aria-describedby="stock-exit-terms"
                @update:model-value="
                  updateSettings('stock_exit', $event === true ? 'full' : 'hold')
                "
              />
              <FieldLabel for="full-stock-exit"
                >Recommend a full exit from individual stocks</FieldLabel
              >
            </Field>
            <div v-if="limits" id="stock-exit-terms" class="grid gap-1 text-sm">
              <p>
                IVV guides which stocks to trim alongside tax cost. We warn when a gap widens beyond
                {{ limits.ticker_warning_pp }} percentage point per ticker or
                {{ limits.sector_warning_pp }} per sector. These warnings never block a sale.
              </p>
              <p>
                Gains must retire at least ${{ limits.extra_retirement_usd }} more than loss-first
                or finish the exit. Loss-first considers only sales at a loss or breakeven.
              </p>
              <p>
                Gross gain cap:
                {{ ceilingLabel(settings.gain_budget_usd) }} · Added tax cap:
                {{ ceilingLabel(settings.max_incremental_tax_cost_usd) }}. Review both in Tax &amp;
                transition settings before saving.
              </p>
            </div>
            <p class="m-0! text-sm">
              Current approved ETF share: {{ currentUsEtfShare }} of the US sleeve. Individual
              stocks and completion funds are shown separately in Overview.
            </p>
            <p class="m-0! text-sm">
              US strategic target:
              {{
                usSleeve?.target_pct.trim()
                  ? `${usSleeve.target_pct.trim()}% of the whole portfolio`
                  : 'unavailable'
              }}. Read-only mirror of the US sleeve target above.
            </p>
            <div>
              <h3 class="m-0! text-sm font-semibold">Preferred replacement ETFs</h3>
              <div v-if="usCandidates.length" class="mt-2 flex flex-wrap gap-2">
                <Badge
                  v-for="(candidate, index) in usCandidates"
                  :key="`${index}:${candidate}`"
                  variant="secondary"
                  >{{ candidate.trim() }}</Badge
                >
              </div>
              <p v-else class="m-0! mt-2 text-sm text-muted-foreground">
                No replacement ETF candidates are configured for this US sleeve.
              </p>
            </div>
            <Alert
              ><AlertDescription
                >Completion funds (including VB and VXF) are held. Strategic ETFs at a gain or
                breakeven are held, even outside their bands. A qualifying loss sale needs modeled
                tax value and, for a nonzero sleeve target, a funded ranked
                replacement.</AlertDescription
              ></Alert
            >
          </CardContent>
        </Card>
      </div>
      <div class="grid min-w-0 gap-4">
        <Card
          v-if="initialized"
          id="replacement-sets"
          tabindex="-1"
          aria-labelledby="replacement-sets-title"
          class="min-w-0"
        >
          <CardHeader>
            <CardTitle id="replacement-sets-title">Allowed ETF Replacement Sets</CardTitle>
            <CardDescription
              >Distinct approved ETFs are user-configured candidate substitutes, not automatic
              wash-sale safe harbors; same-ticker acquisitions remain restricted under wash-sale
              rules.</CardDescription
            >
          </CardHeader>
          <CardContent>
            <div
              class="overflow-x-auto rounded-lg border"
              role="region"
              aria-label="Allowed ETF Replacement Sets"
            >
              <Table>
                <TableHeader>
                  <TableRow>
                    <TableHead>Sleeve</TableHead>
                    <TableHead>Strategy</TableHead>
                    <TableHead>Approved ETF candidates</TableHead>
                    <TableHead>Edit</TableHead>
                  </TableRow>
                </TableHeader>
                <TableBody>
                  <TableRow v-for="sleeve in orderedSleeves" :key="sleeve.sleeve_key">
                    <TableHead scope="row">{{
                      sleeve.display_name || sleeve.sleeve_key
                    }}</TableHead>
                    <TableCell>{{ strategy(sleeve.etfs.length) }}</TableCell>
                    <TableCell>
                      <div class="flex flex-wrap items-center gap-2">
                        <template v-for="ticker in sleeve.etfs" :key="ticker">
                          <Badge variant="secondary">{{ ticker }}</Badge>
                          <span
                            v-if="restrictedTickers.has(ticker.trim().toUpperCase())"
                            role="status"
                            class="text-xs text-warning"
                          >
                            Currently wash-sale restricted
                          </span>
                        </template>
                        <span v-if="!sleeve.etfs.length" class="text-sm text-muted-foreground"
                          >No approved candidates</span
                        >
                      </div>
                    </TableCell>
                    <TableCell>
                      <PolicyReplacementSetsEditor
                        :sleeve-name="sleeve.display_name || sleeve.sleeve_key"
                        :tickers="sleeve.etfs"
                        :restricted-tickers="restrictedTickers"
                        @update:tickers="updateSleeveEtfs(sleeve.sleeve_key, $event)"
                      >
                        <Button
                          type="button"
                          variant="outline"
                          size="sm"
                          :aria-label="`Edit replacement ETFs for ${sleeve.display_name || sleeve.sleeve_key}`"
                          >Edit</Button
                        >
                      </PolicyReplacementSetsEditor>
                    </TableCell>
                  </TableRow>
                </TableBody>
              </Table>
            </div>
          </CardContent>
        </Card>
        <Card v-if="initialized" aria-labelledby="validation-notes-title">
          <CardHeader
            ><CardTitle id="validation-notes-title"
              >Validation &amp; Implementation Notes</CardTitle
            ></CardHeader
          >
          <CardContent class="grid gap-3">
            <p class="m-0! text-sm text-muted-foreground">
              Targets are gradual destinations, not immediate liquidation instructions.
              Recommendations remain constrained by tax, wash-sale, gross-gain, added-tax, and
              funding considerations; a 0% target does not mean sell immediately.
            </p>
            <p class="m-0! text-sm">Require individual manual order approval: Always on</p>
          </CardContent>
        </Card>
      </div>
    </div>

    <TransitionLifecycle />
    <PolicyTaxBatchSettings
      v-if="initialized"
      :settings="settings"
      :tax-facts-locked="taxFactsLocked"
      :tax-facts-unverified="taxFactsUnverified"
      :loaded-tax-rates="editorState.form.loadedTaxRates"
      :validation-errors="validationErrors"
      @change-setting="updateSettings"
    />
  </section>
</template>

<script setup lang="ts">
import { computed, nextTick, onMounted, watch } from 'vue';
import ApiActionError from '@/components/ApiActionError.vue';
import WorkspacePageHeader from '@/components/WorkspacePageHeader.vue';
import ResourceFreshnessNotice from '@/components/ResourceFreshnessNotice.vue';
import PolicyReplacementSetsEditor from '@/components/PolicyReplacementSetsEditor.vue';
import PolicySleevesEditor from '@/components/PolicySleevesEditor.vue';
import PolicyTaxBatchSettings from '@/components/PolicyTaxBatchSettings.vue';
import TransitionLifecycle from '@/components/TransitionLifecycle.vue';
import { equalPolicyDecimals } from '@/utils/exact-usd';
import { lockedTaxSettings } from '@/utils/transition-display';
import { Alert, AlertDescription, AlertTitle } from '@/components/ui/alert';
import { Badge } from '@/components/ui/badge';
import { Button } from '@/components/ui/button';
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from '@/components/ui/card';
import { Field, FieldLabel } from '@/components/ui/field';
import { Checkbox } from '@/components/ui/checkbox';
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from '@/components/ui/table';
import { useWorkspaceStore } from '@/stores/workspace-store';
import {
  compareSleeves,
  decimalWithinBand,
  isValidDecimalSyntax,
  exactHundredComplement,
  editableSettingsFromDocument,
  policyFormToPayload,
  sumExactDecimals,
  type EditablePolicySettings,
  type EditableSleeve,
  type PolicyValidationErrorResponse,
} from './policy-form';

const store = useWorkspaceStore();
const limits = computed(() => store.policy?.stock_exit_limits);
const editor = store.policyEditor;
const editorState = editor.state;
const taxFactsLocked = computed(() => store.transition.state.value?.tax_facts_locked === true);
const taxFactsUnverified = computed(
  () => !store.transition.state.ready || store.transition.state.loading,
);
const taxEditingBlocked = computed(() => taxFactsLocked.value || taxFactsUnverified.value);
const settings = computed(() => editorState.form.settings);
const lockedTaxDraftConflict = computed(() => {
  if (!taxEditingBlocked.value) return false;
  const saved = store.policy?.policy ?? store.policy?.defaults;
  if (!saved) return editorState.dirty;
  const baseline = editableSettingsFromDocument(saved.settings);
  return lockedTaxSettings.some((key) => !equalPolicyDecimals(settings.value[key], baseline[key]));
});
const sleeves = computed(() => editorState.form.sleeves);
const orderedSleeves = computed(() => [...sleeves.value].sort(compareSleeves));
const driftBandKpi = computed(() => {
  if (!sleeves.value.length) return 'Unavailable';
  const first = sleeves.value[0]?.drift_band_pp ?? '';
  const comparisons = sleeves.value.map((sleeve) =>
    decimalWithinBand(first, sleeve.drift_band_pp, '0'),
  );
  if (comparisons.some((comparison) => comparison === null)) return 'Unavailable';
  if (comparisons.some((comparison) => comparison === false)) return 'Mixed';
  return `±${first.trim().replace(/^[+-]/, '')} pp`;
});
function ceilingLabel(value: string | null): string {
  const raw = value?.trim().replace(/^-(?=0+(?:\.0*)?$|\.0+$)/, '');
  return !raw
    ? 'Uncapped'
    : isValidDecimalSyntax(raw) && !raw.startsWith('-')
      ? `${raw}`
      : 'Unavailable';
}
const policyKpis = computed(() => {
  return [
    { label: 'Total Sleeves', value: String(sleeves.value.length) },
    { label: 'Default Drift Band', value: driftBandKpi.value },
    { label: 'Gross Gains Allowed', value: ceilingLabel(settings.value.gain_budget_usd) },
    {
      label: 'Maximum Added Tax',
      value: ceilingLabel(settings.value.max_incremental_tax_cost_usd),
    },
  ];
});
const initialized = computed(() => editorState.initialized);
const saving = computed(() => store.actionState.savePolicy.pending);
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
  () =>
    initialized.value &&
    !formIssues.value.length &&
    targetSumMatches.value &&
    !saving.value &&
    !lockedTaxDraftConflict.value &&
    !store.transition.state.writing,
);
const portfolio = computed(() => (store.portfolio?.status === 'ready' ? store.portfolio : null));
const activePolicy = computed(() => store.activePolicy);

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
const currentUsEtfShare = computed(() => {
  const share = currentUsTransition.value?.current.etf_pct;
  return share == null ? 'Unavailable' : `${share}%`;
});
const usCandidates = computed(() => usSleeve.value?.etfs ?? []);
const restrictedTickers = computed(() => {
  const freshness = store.resourceFreshness.washSales;
  if (
    freshness.status !== 'fresh' ||
    store.actionState.loadWashSales.pending ||
    store.workspaceResourceLoadPending ||
    saving.value
  )
    return new Set<string>();
  return new Set(
    (store.washSales?.current_restrictions ?? []).map((row) => row.ticker.trim().toUpperCase()),
  );
});
const sectionLabels: Record<string, string> = {
  sleeves: 'Sleeves',
  allowed_securities: 'Replacement ETFs',
  settings: 'Tax & transition settings',
};
function formatValidationContext(issue: PolicyValidationErrorResponse): string {
  return [
    sectionLabels[issue.section] ?? issue.section,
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
function updateSleeveEtfs(key: string, etfs: string[]): void {
  updateSleeves(
    sleeves.value.map((sleeve) => (sleeve.sleeve_key === key ? { ...sleeve, etfs } : sleeve)),
  );
}
function strategy(count: number): string {
  return count === 2 ? 'Pair' : count === 3 ? 'Triplet' : `${count} ETF${count === 1 ? '' : 's'}`;
}
function updateSettings(key: keyof EditablePolicySettings, value: string): void {
  if (taxEditingBlocked.value && lockedTaxSettings.some((name) => name === key)) return;
  editorState.form.settings[key] = value;
  markDirty();
}
async function savePolicy(): Promise<void> {
  if (!canSave.value || !conversion.value.payload) return;
  await editor.savePolicy(conversion.value.payload);
}
async function loadInitial(): Promise<void> {
  await store.ensureInitialWorkspace();
  void store.loadWashSales().catch(() => undefined);
  editor.initialize(store.policy);
}
watch(
  () => store.policy,
  (value) => editor.initialize(value),
  { immediate: true },
);
onMounted(() => {
  void loadInitial().then(async () => {
    if (!window.location.hash.includes('#replacement-sets')) return;
    await nextTick();
    const target = document.getElementById('replacement-sets');
    if (!target) return;
    target.focus();
    target.scrollIntoView();
  });
});
</script>

<style scoped>
.policy-page :deep(.page-actions) {
  flex-wrap: wrap;
}
</style>
