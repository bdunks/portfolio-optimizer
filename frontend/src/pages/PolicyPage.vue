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
      <template #actions>
        <Button
          type="button"
          variant="default"
          size="sm"
          class="primary-button"
          :disabled="!canSave"
          @click="savePolicy"
        >
          {{ saving ? 'Saving…' : 'Save Policy' }}
        </Button>
      </template>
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
      <Alert role="alert" variant="destructive">
        <AlertTitle>Policy needs attention</AlertTitle>
        <AlertDescription>
          <ul class="tw:mt-2 tw:list-disc tw:pl-5">
            <li v-for="issue in formIssues" :key="`format:${issue}`">{{ issue }}</li>
            <li
              v-for="(issue, index) in validationErrors"
              :key="`${index}:${issue.code ?? ''}:${issue.field ?? ''}`"
            >
              <strong>{{ formatValidationContext(issue) }}</strong> — {{ issue.message }}
            </li>
          </ul>
        </AlertDescription>
      </Alert>
    </section>

    <ResourceFreshnessNotice :resources="['portfolio', 'policy']" />
    <p v-if="initialized" class="tw:m-0! tw:text-sm tw:text-muted-foreground" role="status">
      Enabled top-level sleeve target total:
      {{ targetSum === null ? 'unavailable.' : `${targetSum}%.` }}
      {{ targetSumMatches ? 'Targets total exactly 100%.' : 'Targets must total exactly 100%.' }}
    </p>

    <PolicyUSTransitionSettings
      v-if="initialized"
      :draft="editorState.form"
      :validation-errors="validationErrors"
      @update:sleeves="updateSleeves"
      @open-replacements="openUSReplacements"
    >
      <template #transition-status>
        <Alert
          v-if="policyTransitionContextNotice"
          role="status"
          class="tw:border-amber-600/40 tw:bg-amber-50"
        >
          <AlertDescription>{{ policyTransitionContextNotice }}</AlertDescription>
        </Alert>
        <USAllocationTransition
          :transition="policyTransition.transition"
          :labels="policyTransition.labels"
          :snapshot-status="policyTransition.snapshotStatus"
          :basket-status="policyTransition.basketStatus"
          :role-identity="policyTransition.roleIdentity"
          :provenance="policyTransition.provenance"
          :show-heading="false"
        />
      </template>
    </PolicyUSTransitionSettings>

    <section aria-labelledby="current-allocation-title" class="tw:rounded-md tw:border tw:p-4">
      <h2 id="current-allocation-title" class="tw:m-0! tw:text-base tw:font-semibold">
        Current allocation vs. active targets
      </h2>
      <p v-if="currentAllocationRows.length" class="tw:my-2! tw:text-sm tw:text-muted-foreground">
        Current and target values below are percentages of the whole portfolio for top-level sleeves
        only; nested targets are percentages of their parent and are not inferred from these totals.
      </p>
      <p v-else class="tw:my-2! tw:text-sm tw:text-muted-foreground">
        {{
          currentPortfolioTransitionStatus === 'confirmed'
            ? 'Current allocation weights are unavailable.'
            : `Current allocation status is ${currentPortfolioTransitionStatus} for this configuration.`
        }}
        Current allocation is shown only when the fresh portfolio matches the saved policy. Unsaved
        edits are not reflected here.
      </p>
      <ul v-if="currentAllocationRows.length" class="tw:grid tw:gap-1 tw:pl-5">
        <li v-for="row in currentAllocationRows" :key="row.key">
          {{ row.name }}: current {{ row.current ?? 'unavailable' }}% of portfolio; target
          {{ row.target }}% ± {{ row.band }} percentage points —
          {{
            row.current === undefined || row.withinBand === null
              ? 'status unavailable'
              : row.withinBand
                ? 'within band'
                : 'outside band'
          }}.
        </li>
      </ul>
      <p v-if="currentAllocationRows.length" class="tw:m-0! tw:text-xs tw:text-muted-foreground">
        Nested allocation weights are not supplied as comparable whole-portfolio values here; use
        the explicitly reported transition context above where available. Missing weights are
        unavailable, never assumed zero.
      </p>
    </section>
    <p class="tw:m-0! tw:text-sm tw:text-muted-foreground">
      Targets are gradual destinations, not immediate liquidation instructions. Recommendations
      remain constrained by tax, wash-sale, gain-budget, batch, and risk considerations; a 0% target
      does not mean sell immediately. Every order still requires individual user approval.
    </p>
    <PolicySleevesEditor
      v-if="initialized"
      id="replacement-sets"
      tabindex="-1"
      :draft="editorState.form"
      :validation-errors="validationErrors"
      @update:sleeves="updateSleeves"
      @update:allowed-securities="updateAllowedSecurities"
      @open-replacements="openSleeveReplacements"
    />

    <Sheet v-model:open="replacementEditorOpen">
      <SheetContent
        side="right"
        class="tw:w-full tw:max-w-[96vw] tw:gap-4 tw:overflow-y-auto tw:sm:max-w-[96vw]"
        @close-auto-focus="restoreReplacementFocus"
      >
        <SheetHeader class="tw:sr-only">
          <SheetTitle>
            {{
              replacementContext
                ? `Replacement ETFs for ${replacementContext.label}`
                : 'Replacement ETF candidates'
            }}
          </SheetTitle>
          <SheetDescription>
            Edit approved replacement ETF candidates for this sleeve. Candidates assigned to other
            sleeves remain unchanged.
          </SheetDescription>
        </SheetHeader>
        <PolicyReplacementSetsEditor
          v-if="replacementContext"
          :draft="editorState.form"
          :context="replacementContext"
          :validation-errors="validationErrors"
          @update:allowed-securities="updateAllowedSecurities"
        />
      </SheetContent>
    </Sheet>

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
import type { AllowedSecurityInput, USTransitionResponse } from '@/types/api';
import ApiActionError from '@/components/ApiActionError.vue';
import WorkspacePageHeader from '@/components/WorkspacePageHeader.vue';
import ResourceFreshnessNotice from '@/components/ResourceFreshnessNotice.vue';
import PolicyReplacementSetsEditor from '@/components/PolicyReplacementSetsEditor.vue';
import PolicySectorDriftSettings from '@/components/PolicySectorDriftSettings.vue';
import USAllocationTransition from '@/components/USAllocationTransition.vue';
import PolicyUSTransitionSettings from '@/components/PolicyUSTransitionSettings.vue';
import PolicySleevesEditor from '@/components/PolicySleevesEditor.vue';
import PolicyTaxBatchSettings from '@/components/PolicyTaxBatchSettings.vue';
import { Alert, AlertDescription, AlertTitle } from '@/components/ui/alert';
import { Button } from '@/components/ui/button';
import {
  Sheet,
  SheetContent,
  SheetDescription,
  SheetHeader,
  SheetTitle,
} from '@/components/ui/sheet';
import { useWorkspace } from '@/composables/use-workspace';
import { selectPortfolioLabelContext, selectRunPresentation } from '@/stores/workspace-selectors';
import { selectionFromRun } from './recommendations-state';
import {
  exactHundredComplement,
  normalizeServerDecimalNotation,
  policyFormToPayload,
  sumExactDecimals,
  type EditablePolicySettings,
  type EditableSleeve,
  type PolicyValidationErrorResponse,
} from './policy-form';

type TransitionSnapshotStatus = 'confirmed' | 'pending' | 'stale' | 'unverified' | 'unavailable';
type TransitionBasketStatus =
  'confirmed' | 'no-selection' | 'pending' | 'stale' | 'unverified' | 'unavailable';
type TransitionRoleIdentity = {
  containerKey: string | null;
  legacyKey: string | null;
  destinationKey: string | null;
};
type PolicyTransitionPresentation = {
  transition: USTransitionResponse | null;
  labels: Record<string, string>;
  snapshotStatus: TransitionSnapshotStatus;
  basketStatus: TransitionBasketStatus;
  roleIdentity: TransitionRoleIdentity | null;
  provenance: 'current_portfolio' | 'current_run';
};

type ReplacementSetsContext = {
  sleeveKey: string;
  label: string;
  requireSubSleeve?: boolean;
  newSubSleeveKey?: string;
};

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
const canSave = computed(
  () =>
    initialized.value && formIssues.value.length === 0 && targetSumMatches.value && !saving.value,
);
const activePolicy = computed(() => store.activePolicy);
const portfolio = computed(() => (store.portfolio?.status === 'ready' ? store.portfolio : null));
const replacementEditorOpen = ref(false);
const replacementContext = ref<ReplacementSetsContext | null>(null);
const replacementTrigger = ref<HTMLElement | null>(null);
const sectionLabels: Record<string, string> = {
  sleeves: 'Sleeves',
  allowed_securities: 'Replacement ETFs',
  settings: 'Tax & batch settings',
  sector_drift: 'Sector drift',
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
const policyRunPresentation = computed(() =>
  selectRunPresentation({
    run: store.currentRun,
    summary: store.currentRunSummary,
    view: store.currentRunView,
    proposedRunIsStale: store.proposedRunIsStale,
    health: store.health,
    portfolio: store.portfolio,
    activePolicy: activePolicy.value,
    resourceFreshness: store.resourceFreshness,
    resourceReadsPending: store.workspaceResourceLoadPending,
    reviewMutationPending: store.reviewMutationPending,
  }),
);
const currentPortfolioTransitionStatus = computed<TransitionSnapshotStatus>(() => {
  if (saving.value || store.workspaceResourceLoadPending || store.actionState.syncPortfolio.pending)
    return 'pending';
  const freshness = store.resourceFreshness;
  if (
    freshness.health.status === 'stale' ||
    freshness.portfolio.status === 'stale' ||
    freshness.policy.status === 'stale'
  )
    return 'stale';
  if (!portfolio.value) return 'unavailable';
  if (
    !activePolicy.value ||
    portfolio.value.active_policy_revision_id !== activePolicy.value.id ||
    !portfolio.value.sync.complete ||
    store.health?.status !== 'ok' ||
    !store.health.schema_ready ||
    freshness.health.status !== 'fresh' ||
    freshness.portfolio.status !== 'fresh' ||
    freshness.policy.status !== 'fresh'
  )
    return 'unverified';
  return 'confirmed';
});
function selectedTradeBasket(run: NonNullable<typeof store.currentRun>): boolean | null {
  if (!Array.isArray(run.groups) || !Array.isArray(run.consolidated_legs)) return null;
  try {
    return (selectionFromRun(run).selected_group_ids?.length ?? 0) > 0;
  } catch {
    return null;
  }
}
const policyTransition = computed<PolicyTransitionPresentation>(() => {
  const snapshotStatus = currentPortfolioTransitionStatus.value;
  let transition = snapshotStatus === 'confirmed' ? (portfolio.value?.us_transition ?? null) : null;
  let basketStatus: TransitionBasketStatus = 'no-selection';
  let provenance: PolicyTransitionPresentation['provenance'] = 'current_portfolio';

  const presentation = policyRunPresentation.value;
  if (snapshotStatus === 'pending') {
    basketStatus = 'pending';
  } else if (snapshotStatus === 'confirmed' && presentation.currentRunMatches) {
    const run = store.currentRun;
    if (!run) {
      basketStatus = 'unverified';
    } else {
      const hasSelectedTrades = selectedTradeBasket(run);
      if (hasSelectedTrades === null) {
        basketStatus = 'unverified';
      } else if (!hasSelectedTrades) {
        basketStatus = 'no-selection';
      } else if (run.portfolio_effects?.us_transition) {
        transition = run.portfolio_effects.us_transition;
        basketStatus = 'confirmed';
        provenance = 'current_run';
      } else {
        basketStatus = 'unavailable';
      }
    }
  } else if (presentation.state === 'pending') {
    basketStatus = 'pending';
  } else if (presentation.state === 'stale') {
    basketStatus = 'stale';
  } else if (presentation.state === 'unverified') {
    basketStatus = 'unverified';
  } else if (snapshotStatus !== 'confirmed') {
    basketStatus = snapshotStatus;
  }

  const confirmedPolicyContext = snapshotStatus === 'confirmed' && activePolicy.value;
  const transitionKeys = transition
    ? [
        transition.sleeve_key,
        ...(transition.transition_destination_sleeve_key
          ? [transition.transition_destination_sleeve_key]
          : []),
        ...Object.keys(transition.current.children),
        ...Object.keys(transition.proposed_basket.children),
        ...Object.keys(transition.target.children),
      ]
    : [];
  const labelContext = confirmedPolicyContext
    ? selectPortfolioLabelContext({
        portfolio: store.portfolio,
        activePolicy: activePolicy.value,
        sleeveKeys: transitionKeys,
      })
    : null;
  const sleeves = confirmedPolicyContext ? (activePolicy.value?.sleeves ?? null) : null;
  const containers = sleeves?.filter((sleeve) => sleeve.is_direct_index_container) ?? [];
  const containerKey = containers.length === 1 ? (containers[0]?.sleeve_key ?? null) : null;
  const children = sleeves?.filter((sleeve) => sleeve.parent_sleeve_key === containerKey) ?? [];
  const legacy = children.filter((sleeve) => sleeve.is_direct_index_sleeve);
  const destinations = children.filter((sleeve) => sleeve.is_transition_destination);

  return {
    transition,
    labels: labelContext?.revisionsMatch ? labelContext.labels : {},
    snapshotStatus,
    basketStatus,
    roleIdentity: containerKey
      ? {
          containerKey,
          legacyKey: legacy.length === 1 ? (legacy[0]?.sleeve_key ?? null) : null,
          destinationKey: destinations.length === 1 ? (destinations[0]?.sleeve_key ?? null) : null,
        }
      : null,
    provenance,
  };
});
const policyTransitionContextNotice = computed(() => {
  if (saving.value) return 'Policy save in progress; transition status is withheld.';
  if (!activePolicy.value) return 'No saved policy is confirmed; transition status is withheld.';
  if (policyRunPresentation.value.state === 'saved')
    return 'A saved optimizer run is frozen context, not current Policy effects.';
  if (currentPortfolioTransitionStatus.value !== 'confirmed')
    return 'Current policy and transition status is withheld until saved policy and portfolio freshness match.';
  return null;
});
const targetSum = computed(() => {
  const total = sumExactDecimals(
    sleeves.value
      .filter((item) => item.enabled && !item.parent_sleeve_key)
      .map((item) => item.target_pct),
  );
  return total;
});
const targetSumMatches = computed(() => {
  const complement = targetSum.value === null ? null : exactHundredComplement(targetSum.value);
  return complement !== null && /^0(?:\.0*)?$/.test(complement);
});
function decimalWithinBand(current: string, target: string, band: string): boolean | null {
  const values = [current, target, band]
    .map(normalizeServerDecimalNotation)
    .map((value) => (/^-?\d+(?:\.\d+)?$/.test(value) ? value : null));
  const [normalizedCurrent, normalizedTarget, normalizedBand] = values;
  if (normalizedCurrent == null || normalizedTarget == null || normalizedBand == null) return null;
  const scale = Math.max(...values.map((value) => value!.split('.')[1]?.length ?? 0));
  const toScaled = (value: string): bigint => {
    const negative = value.startsWith('-');
    const unsigned = negative ? value.slice(1) : value;
    const [whole = '0', fraction = ''] = unsigned.split('.');
    const scaled = BigInt(`${whole}${fraction.padEnd(scale, '0')}`);
    return negative ? -scaled : scaled;
  };
  const difference = toScaled(normalizedCurrent) - toScaled(normalizedTarget);
  return (difference < 0n ? -difference : difference) <= toScaled(normalizedBand);
}
const currentAllocationRows = computed(() => {
  const weights = portfolio.value?.allocation.current?.sleeve_weights_pct;
  if (!weights || currentPortfolioTransitionStatus.value !== 'confirmed') return [];
  return (activePolicy.value?.sleeves ?? [])
    .filter((item) => item.enabled && !item.parent_sleeve_key)
    .map((sleeve) => ({
      key: sleeve.sleeve_key,
      name: sleeve.display_name || sleeve.sleeve_key,
      current: weights[sleeve.sleeve_key],
      target: sleeve.target_pct,
      band: sleeve.drift_band_pp,
      withinBand:
        weights[sleeve.sleeve_key] === undefined
          ? null
          : decimalWithinBand(weights[sleeve.sleeve_key]!, sleeve.target_pct, sleeve.drift_band_pp),
    }));
});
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
function updateMaxSectorDriftPp(value: string | null): void {
  editorState.form.settings.max_sector_drift_pp = value;
  markDirty();
}
function openSleeveReplacements(sleeveKey: string, trigger: HTMLElement): void {
  const sleeve = sleeves.value.find((item) => item.sleeve_key === sleeveKey);
  if (!sleeve) return;
  const destinations = sleeves.value.filter((item) => item.is_transition_destination === true);
  const newDestination =
    destinations.length === 1 && destinations[0]?.parent_sleeve_key === sleeveKey
      ? destinations[0].sleeve_key
      : undefined;
  replacementContext.value = {
    sleeveKey,
    label: sleeve.display_name.trim() || sleeve.sleeve_key,
    ...(sleeve.is_direct_index_container === true ? { requireSubSleeve: true } : {}),
    ...(newDestination ? { newSubSleeveKey: newDestination } : {}),
  };
  replacementTrigger.value = trigger;
  replacementEditorOpen.value = true;
}

function openUSReplacements(
  sleeveKey: string,
  newSubSleeveKey: string | null,
  trigger: HTMLElement,
): void {
  const sleeve = sleeves.value.find((item) => item.sleeve_key === sleeveKey);
  if (!sleeve) return;
  const destination = newSubSleeveKey
    ? sleeves.value.find((item) => item.sleeve_key === newSubSleeveKey)
    : undefined;
  replacementContext.value = {
    sleeveKey,
    label: `${sleeve.display_name.trim() || sleeve.sleeve_key} (US allocation)`,
    requireSubSleeve: true,
    ...(newSubSleeveKey && destination?.parent_sleeve_key === sleeveKey ? { newSubSleeveKey } : {}),
  };
  replacementTrigger.value = trigger;
  replacementEditorOpen.value = true;
}
function restoreReplacementFocus(event: Event): void {
  event.preventDefault();
  void nextTick(() => replacementTrigger.value?.isConnected && replacementTrigger.value.focus());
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
});
</script>

<style scoped>
.policy-page :deep(.page-actions) {
  flex-wrap: wrap;
}
</style>
