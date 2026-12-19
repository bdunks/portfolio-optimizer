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
      subtitle="Configure sleeve targets, approved replacement ETFs, sleeve drift bands, and persisted tax and batch settings. Target values remain exact decimal strings."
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
                {{ settings.gain_budget_usd ? '$' + settings.gain_budget_usd : 'Uncapped' }} · Added
                tax cap:
                {{
                  settings.max_incremental_tax_cost_usd
                    ? '$' + settings.max_incremental_tax_cost_usd
                    : 'Uncapped'
                }}. Review both in Tax &amp; batch settings before saving.
              </p>
            </div>
            <div class="grid gap-3 md:grid-cols-2">
              <div class="rounded-md border bg-muted/20 p-3">
                <h3 class="m-0! text-sm font-semibold">Current mix</h3>
                <p class="m-0! mt-2 text-sm">
                  Approved ETFs: {{ currentUsMix.etf }} · Stocks and completion funds:
                  {{ currentUsMix.directIndex }}
                </p>
              </div>
              <div class="rounded-md border bg-info-surface/30 p-3">
                <h3 class="m-0! text-sm font-semibold">Proposed target mix</h3>
                <p class="m-0! mt-2 text-sm">
                  Approved ETFs:
                  {{
                    directIndexTarget === null
                      ? 'unavailable'
                      : `${settings.us_etf_target_pct.trim()}%`
                  }}
                  · Stocks and completion funds:
                  {{ directIndexTargetDisplay }}
                </p>
              </div>
            </div>
            <p class="m-0! text-sm">
              US strategic target:
              {{
                usSleeve?.target_pct.trim()
                  ? `${usSleeve.target_pct.trim()}% of the whole portfolio`
                  : 'unavailable'
              }}. Read-only mirror of the US sleeve target above.
            </p>
            <FieldGroup class="max-w-xl"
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
                  >Enter an exact decimal from 0 to 100. The remainder includes both individual
                  stocks and completion funds.</FieldDescription
                ><FieldError
                  v-if="etfTargetErrors.length"
                  id="us-etf-target-error"
                  :errors="etfTargetErrors" /></Field
            ></FieldGroup>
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
                >VB and VXF are protected completion funds, not individual stocks or replacement
                purchase candidates.</AlertDescription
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
              Recommendations remain constrained by tax, wash-sale, gain-budget, batch, and risk
              considerations; a 0% target does not mean sell immediately.
            </p>
            <p class="m-0! text-sm">Require individual manual order approval: Always on</p>
          </CardContent>
        </Card>
      </div>
    </div>

    <PolicyTaxBatchSettings
      v-if="initialized"
      :settings="settings"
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
import { Alert, AlertDescription, AlertTitle } from '@/components/ui/alert';
import { Badge } from '@/components/ui/badge';
import { Button } from '@/components/ui/button';
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from '@/components/ui/card';
import { Field, FieldDescription, FieldError, FieldGroup, FieldLabel } from '@/components/ui/field';
import { Checkbox } from '@/components/ui/checkbox';
import { Input } from '@/components/ui/input';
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
  parseSafeWholeInteger,
  exactHundredComplement,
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
const settings = computed(() => editorState.form.settings);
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
const policyKpis = computed(() => {
  const rawGainBudget = settings.value.gain_budget_usd
    ?.trim()
    .replace(/^-(?=0+(?:\.0*)?$|\.0+$)/, '');
  const gainBudget = !rawGainBudget
    ? 'Uncapped'
    : isValidDecimalSyntax(rawGainBudget) && !rawGainBudget.startsWith('-')
      ? `$${rawGainBudget}`
      : 'Unavailable';
  const batchCap = parseSafeWholeInteger(settings.value.max_sell_tickers_per_batch);
  return [
    { label: 'Total Sleeves', value: String(sleeves.value.length) },
    { label: 'Default Drift Band', value: driftBandKpi.value },
    { label: 'Gain Budget', value: gainBudget },
    {
      label: 'Batch Cap',
      value:
        batchCap !== null && batchCap > 0
          ? `${batchCap} ticker${batchCap === 1 ? '' : 's'}`
          : 'Unavailable',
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
  () => initialized.value && !formIssues.value.length && targetSumMatches.value && !saving.value,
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
const currentUsMix = computed(() => ({
  etf:
    currentUsTransition.value?.current.etf_pct == null
      ? 'Unavailable'
      : `${currentUsTransition.value.current.etf_pct}%`,
  directIndex:
    currentUsTransition.value?.current.direct_index_pct == null
      ? 'Unavailable'
      : `${currentUsTransition.value.current.direct_index_pct}%`,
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
  settings: 'Tax & batch settings',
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
function updateSleeveEtfs(key: string, etfs: string[]): void {
  updateSleeves(
    sleeves.value.map((sleeve) => (sleeve.sleeve_key === key ? { ...sleeve, etfs } : sleeve)),
  );
}
function strategy(count: number): string {
  return count === 2 ? 'Pair' : count === 3 ? 'Triplet' : `${count} ETF${count === 1 ? '' : 's'}`;
}
function updateSettings(key: keyof EditablePolicySettings, value: string): void {
  editorState.form.settings[key] = value;
  markDirty();
}
function updateEtfTarget(value: string): void {
  editorState.form.settings.us_etf_target_pct = value;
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
