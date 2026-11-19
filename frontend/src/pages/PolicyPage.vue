<template>
  <section
    class="workspace-page policy-page tw:mx-auto tw:w-full tw:max-w-[1800px] tw:px-4 tw:py-4"
    aria-labelledby="policy-title"
    :inert="saving || activating"
    :aria-busy="saving || activating"
  >
    <WorkspacePageHeader
      eyebrow="Allocation and tax profile"
      title="Allocation Policy"
      title-id="policy-title"
      subtitle="Configure versioned sleeve targets, replacement-set securities, holding overrides, and every persisted tax and batch setting. Target values remain exact decimal strings."
    >
      <template #actions>
        <Button
          type="button"
          variant="outline"
          size="sm"
          :disabled="loading"
          @click="refreshPolicy"
        >
          {{ loading ? 'Loading…' : 'Refresh policy list' }}
        </Button>
        <Button
          type="button"
          variant="default"
          size="sm"
          class="primary-button"
          :disabled="!canSave"
          @click="saveDraft"
        >
          {{ saving ? 'Saving…' : 'Save new draft revision' }}
        </Button>
        <Button
          type="button"
          variant="outline"
          size="sm"
          :disabled="!canActivate"
          @click="activateSaved"
        >
          {{ activating ? 'Activating…' : 'Activate saved revision' }}
        </Button>
      </template>
    </WorkspacePageHeader>

    <WorkspaceCapabilityNotice label="Local policy only.">
      This editor makes no broker, OAuth, order-preview, or order submission calls. Tax rates are
      sent in API fraction units (for example, 0.25 means 25%); all money, targets, and percentage
      values are preserved as entered.
    </WorkspaceCapabilityNotice>

    <div class="tw:grid tw:gap-2" aria-label="Policy request errors">
      <ApiActionError
        :error="store.actionState.loadPolicy.error"
        title="Policy could not be loaded"
      />
      <ApiActionError
        :error="store.actionState.loadPortfolio.error"
        title="Holdings for overrides could not be loaded"
      />
      <ApiActionError
        :error="store.actionState.savePolicyDraft.error"
        title="Policy draft could not be saved"
      />
      <ApiActionError
        :error="store.actionState.activatePolicy.error"
        title="Policy revision could not be activated"
      />
    </div>

    <section
      v-if="initialized"
      aria-label="Policy validation summary"
      data-policy-validation-banner
    >
      <Alert v-if="validationRequestError" role="alert" variant="destructive">
        <AlertTitle class="tw:flex tw:flex-wrap tw:items-center tw:justify-between tw:gap-2">
          <span>Policy validation could not be completed</span>
          <Badge as="span" variant="destructive" role="status">Validation unavailable</Badge>
        </AlertTitle>
        <AlertDescription>
          <p class="tw:m-0!">
            <code class="tw:font-bold">{{ validationRequestError.code }}</code>:
            {{ validationRequestError.message }}
          </p>
          <ul v-if="validationRequestDetails.length" class="tw:mt-2 tw:list-disc tw:pl-5">
            <li v-for="detail in validationRequestDetails" :key="detail">{{ detail }}</li>
          </ul>
        </AlertDescription>
      </Alert>
      <Alert
        v-else-if="formIssues.length || validationErrors.length"
        role="alert"
        variant="destructive"
      >
        <AlertTitle class="tw:flex tw:flex-wrap tw:items-center tw:justify-between tw:gap-2">
          <span>
            {{ totalValidationIssueCount }}
            {{ totalValidationIssueCount === 1 ? 'validation issue' : 'validation issues' }}
          </span>
          <Badge as="span" variant="destructive" role="status">Needs attention</Badge>
        </AlertTitle>
        <AlertDescription>
          <p class="tw:m-0!">
            {{
              formIssues.length
                ? 'Complete required wire fields before saving or activating.'
                : 'Drafts without structural conflicts can still be saved; activation is blocked until all validation issues are resolved.'
            }}
          </p>
          <ul class="tw:mt-2 tw:list-disc tw:space-y-1 tw:pl-5">
            <li v-for="issue in formIssues" :key="`syntax:${issue}`">
              <strong>Format</strong> — {{ issue }}
            </li>
            <li
              v-for="(issue, index) in validationErrors"
              :key="`${index}:${issue.code}:${issue.section}:${issue.field}:${issue.sleeve_key ?? ''}:${issue.ticker ?? ''}`"
            >
              <strong>{{ formatValidationContext(issue) }}</strong> — {{ issue.message }}
              <code class="tw:ml-1 tw:text-xs">({{ issue.code }})</code>
            </li>
          </ul>
        </AlertDescription>
      </Alert>
      <Alert v-else-if="validating || !validationCurrent" role="status" class="tw:border-border">
        <AlertDescription class="tw:flex tw:flex-wrap tw:items-center tw:justify-between tw:gap-2">
          <span>Checking policy validation against backend rules…</span>
          <Badge as="span" variant="secondary" role="status">Validating…</Badge>
        </AlertDescription>
      </Alert>
      <Alert
        v-else
        role="status"
        class="tw:border-emerald-200 tw:bg-emerald-50 tw:text-emerald-950"
      >
        <AlertDescription class="tw:flex tw:flex-wrap tw:items-center tw:justify-between tw:gap-2">
          <span>Backend policy validation passed.</span>
          <Badge as="span" variant="secondary" role="status">Valid</Badge>
        </AlertDescription>
      </Alert>
    </section>

    <ResourceFreshnessNotice :resources="['portfolio', 'policy']" />

    <section class="policy-overview" aria-labelledby="policy-overview-title">
      <Card>
        <CardHeader>
          <h2 id="policy-overview-title" class="tw:m-0! tw:text-lg tw:font-semibold">
            Policy at a glance
          </h2>
          <p class="tw:m-0! tw:max-w-prose tw:text-sm tw:text-muted-foreground">
            Values below describe the edited form; they become active only after saving and
            activating this exact revision. Enabled allocation count includes top-level and nested
            sleeves.
          </p>
        </CardHeader>
        <CardContent class="tw:grid tw:gap-4">
          <dl class="tw:grid tw:grid-cols-1 tw:gap-3 tw:sm:grid-cols-2 tw:lg:grid-cols-4">
            <div>
              <dt class="tw:font-medium">Enabled allocations</dt>
              <dd>{{ enabledAllocationCount }} of {{ sleeves.length }} (top-level and nested)</dd>
            </div>
            <div>
              <dt class="tw:font-medium">Configured drift bands</dt>
              <dd>{{ driftBandSummary }}</dd>
            </div>
            <div>
              <dt class="tw:font-medium">Incremental realized-gain budget</dt>
              <dd>
                {{ settings.gain_budget_usd?.trim() ? settings.gain_budget_usd : 'Not configured' }}
                USD
              </dd>
            </div>
            <div>
              <dt class="tw:font-medium">Maximum per-batch SELL tickers / lots / total orders</dt>
              <dd>
                {{ settings.max_sell_tickers_per_batch }} / {{ settings.max_sell_lots_per_batch }} /
                {{ settings.max_total_orders_per_batch }}
              </dd>
            </div>
          </dl>
          <p v-if="activePolicy" class="tw:m-0! tw:text-sm">
            Active policy: revision {{ activePolicy.revision_number }} ({{ activePolicy.id }}).
            {{
              editorMatchesActivePolicy
                ? 'The edited form matches this active revision.'
                : 'Active values differ from or are not confirmed for this edited form.'
            }}
          </p>
          <p v-else class="tw:m-0! tw:text-sm">No active policy revision is confirmed.</p>
        </CardContent>
      </Card>
    </section>
    <section class="revision-panel" aria-labelledby="revision-title">
      <Card>
        <CardHeader
          class="tw:gap-3 tw:md:flex tw:md:flex-row tw:md:items-start tw:md:justify-between"
        >
          <div class="tw:space-y-2">
            <h2 id="revision-title" class="tw:m-0! tw:text-lg tw:font-semibold tw:leading-tight">
              Policy revision
            </h2>
            <p class="tw:m-0! tw:max-w-prose tw:text-sm tw:text-muted-foreground">
              Revisions are immutable after save. Editing a revision always creates a new revision
              from the selected source; unsaved form edits are never replaced by refreshes.
            </p>
          </div>
          <Badge as="span" variant="secondary" role="status">{{ revisionStatus }}</Badge>
        </CardHeader>
        <CardContent class="tw:grid tw:gap-4">
          <div class="tw:grid tw:items-end tw:gap-4 tw:md:grid-cols-[minmax(0,1fr)_auto_auto]">
            <p v-if="activePolicy" class="tw:m-0! tw:text-sm">
              Active revision limits: gain budget
              {{ activePolicy.settings.gain_budget_usd ?? 'not configured' }} USD; SELL tickers /
              lots / total orders {{ activePolicy.settings.max_sell_tickers_per_batch }} /
              {{ activePolicy.settings.max_sell_lots_per_batch }} /
              {{ activePolicy.settings.max_total_orders_per_batch }}.
            </p>
            <revisionForm.Field name="revisionId">
              <template #default="{ field }">
                <Field class="tw:max-w-xl">
                  <FieldLabel for="policy-revision-select">Select source revision</FieldLabel>
                  <Select
                    :model-value="revisionSelectValue"
                    :disabled="saving || activating"
                    @update:model-value="handleRevisionSelection"
                  >
                    <SelectTrigger
                      id="policy-revision-select"
                      aria-label="Select policy source revision"
                      :aria-invalid="field.state.meta.errors.length ? 'true' : undefined"
                      :aria-describedby="
                        field.state.meta.errors.length ? 'policy-revision-select-error' : undefined
                      "
                    >
                      <SelectValue placeholder="Select a policy revision" />
                    </SelectTrigger>
                    <SelectContent>
                      <SelectGroup>
                        <SelectItem :value="NEW_POLICY_SELECT_VALUE">
                          New policy (no source revision)
                        </SelectItem>
                        <SelectItem
                          v-for="revision in revisions"
                          :key="revision.id"
                          :value="revision.id"
                        >
                          Revision {{ revision.revision_number }} · {{ revision.status }} ·
                          {{ revision.id }}
                        </SelectItem>
                      </SelectGroup>
                    </SelectContent>
                  </Select>
                  <FieldError
                    v-if="field.state.meta.errors.length"
                    id="policy-revision-select-error"
                    :errors="field.state.meta.errors"
                  />
                </Field>
              </template>
            </revisionForm.Field>
            <div class="tw:grid tw:gap-1">
              <span class="tw:text-sm tw:font-medium">Source revision ID</span>
              <code class="tw:break-all tw:text-sm">{{
                sourceRevisionId ?? 'None — creating the first policy revision'
              }}</code>
            </div>
            <Button
              type="button"
              variant="ghost"
              size="sm"
              :disabled="loading"
              @click="refreshPolicy"
            >
              Load latest revisions
            </Button>
          </div>

          <Alert
            v-if="pendingRevisionId !== null"
            role="alert"
            class="tw:border-amber-300 tw:bg-amber-50 tw:text-amber-950"
          >
            <AlertDescription class="tw:text-current">
              <p class="tw:m-0!">
                There are unsaved edits. Loading another revision will discard them.
              </p>
            </AlertDescription>
            <div class="tw:flex tw:flex-wrap tw:items-center tw:gap-2">
              <Button
                type="button"
                variant="default"
                size="sm"
                class="primary-button"
                :disabled="!canSave"
                @click="saveAndLoadRevision"
              >
                Save edits and load
              </Button>
              <Button
                type="button"
                variant="outline"
                size="sm"
                :disabled="saving || activating"
                @click="cancelRevisionChange"
              >
                Keep editing
              </Button>
              <Button
                type="button"
                variant="destructive"
                size="sm"
                :disabled="saving || activating"
                @click="discardAndLoadRevision"
              >
                Discard edits and load
              </Button>
            </div>
          </Alert>
          <Alert v-if="dirty" role="status" class="tw:border-sky-200 tw:bg-sky-50">
            <AlertDescription>
              Unsaved changes. This draft stays in memory while the workspace is open; reload would
              discard it. Activation is unavailable until this exact form is saved as a revision.
            </AlertDescription>
          </Alert>
          <Alert
            v-else-if="savedRevisionId"
            role="status"
            class="tw:border-emerald-200 tw:bg-emerald-50"
          >
            <AlertDescription>
              Current form matches saved revision {{ savedRevisionId }}. Only this saved content can
              be activated.
            </AlertDescription>
          </Alert>
          <p
            v-else-if="!loading && initialized"
            class="tw:m-0! tw:text-sm tw:text-muted-foreground"
          >
            Save this configuration to create an immutable revision before activation.
          </p>
        </CardContent>
      </Card>
    </section>

    <PolicyUSTransitionSettings
      :draft="editorState.draft"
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
        It is shown only for a fresh portfolio matching the unchanged active policy; allocation
        status is separate from activation validation.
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
      :draft="editorState.draft"
      :positions="portfolio?.positions ?? null"
      :validation-errors="validationErrors"
      :source-revision-id="sourceRevisionId"
      @update:sleeves="updateSleeves"
      @update:reassignments="updateReassignments"
      @open-replacements="openSleeveReplacements"
    />

    <section
      class="tw:flex tw:flex-col tw:gap-2 tw:rounded-md tw:border tw:p-4 tw:md:flex-row tw:md:items-center tw:md:justify-between"
    >
      <div class="tw:space-y-1">
        <h2 id="replacement-sets" tabindex="-1" class="tw:m-0! tw:text-base tw:font-semibold">
          Replacement sets
        </h2>
        <p class="tw:m-0! tw:text-sm tw:text-muted-foreground">
          Open all configured candidates to reach custom, disabled, unassigned, or otherwise
          unavailable assignments.
        </p>
        <p
          v-if="allowedSecurityErrors.length"
          role="status"
          class="tw:m-0! tw:text-sm tw:text-destructive"
        >
          {{ allowedSecurityErrors.length }}
          {{ allowedSecurityErrors.length === 1 ? 'issue' : 'issues' }} in replacement securities —
          open editor to review inline.
        </p>
      </div>
      <Button
        type="button"
        variant="outline"
        size="sm"
        data-all-replacement-sets-trigger
        @click="openAllReplacementSets"
      >
        All configured replacement sets
      </Button>
    </section>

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
                ? `Replacement sets for ${replacementContext.label}`
                : 'All configured replacement sets'
            }}
          </SheetTitle>
          <SheetDescription>
            Edit the current policy draft's replacement-set securities. Other configured candidates
            remain unchanged.
          </SheetDescription>
        </SheetHeader>
        <PolicyReplacementSetsEditor
          :draft="editorState.draft"
          :context="replacementContext"
          :validation-errors="validationErrors"
          @update:allowed-securities="updateAllowedSecurities"
        />
      </SheetContent>
    </Sheet>
    <PolicyHoldingOverridesEditor
      :draft="editorState.draft"
      :positions="portfolio?.positions ?? null"
      :portfolio-available="store.portfolio !== null"
      :portfolio-loading="store.actionState.loadPortfolio.pending"
      :validation-errors="validationErrors"
      @update:overrides="updateOverrides"
    />

    <PolicyTaxBatchSettings
      :settings="settings"
      :source-revision-id="sourceRevisionId"
      :validation-errors="validationErrors"
      @update:settings="updateSettings"
    />
  </section>
</template>

<script setup lang="ts">
import { computed, nextTick, onMounted, ref, toRef, watch } from 'vue';
import { useForm } from '@tanstack/vue-form';
import type {
  AllowedSecurityInput,
  OverrideInput,
  PolicyValidationErrorResponse,
  USTransitionResponse,
} from '@/types/api';
import ApiActionError from '@/components/ApiActionError.vue';
import WorkspacePageHeader from '@/components/WorkspacePageHeader.vue';
import WorkspaceCapabilityNotice from '@/components/WorkspaceCapabilityNotice.vue';

import ResourceFreshnessNotice from '@/components/ResourceFreshnessNotice.vue';
import PolicyHoldingOverridesEditor from '@/components/PolicyHoldingOverridesEditor.vue';
import PolicyReplacementSetsEditor from '@/components/PolicyReplacementSetsEditor.vue';
import USAllocationTransition from '@/components/USAllocationTransition.vue';
import PolicyUSTransitionSettings from '@/components/PolicyUSTransitionSettings.vue';
import PolicySleevesEditor from '@/components/PolicySleevesEditor.vue';
import PolicyTaxBatchSettings from '@/components/PolicyTaxBatchSettings.vue';
import { Alert, AlertDescription, AlertTitle } from '@/components/ui/alert';
import { Badge } from '@/components/ui/badge';
import { Button } from '@/components/ui/button';
import { Card, CardContent, CardHeader } from '@/components/ui/card';
import { Field, FieldError, FieldLabel } from '@/components/ui/field';
import {
  Select,
  SelectContent,
  SelectGroup,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from '@/components/ui/select';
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
import type { EditablePolicyDraft, EditablePolicySettings, EditableSleeve } from './policy-form';
import {
  createPolicyRevisionSelectionSchema,
  type PolicyRevisionFormValues,
} from '@/forms/policy-revision';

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
const settings = editorState.draft.settings;
const sleeves = computed(() => editorState.draft.sleeves);

const enabledAllocationCount = computed(
  () => sleeves.value.filter((sleeve) => sleeve.enabled !== false).length,
);
const driftBandSummary = computed(() => {
  const bands = [
    ...new Set(
      sleeves.value
        .filter((sleeve) => sleeve.enabled !== false)
        .map((sleeve) => sleeve.drift_band_pp),
    ),
  ];
  if (!bands.length) return 'No enabled allocations';
  return bands.length === 1
    ? `${bands[0]} percentage points per enabled allocation`
    : `${bands.join(', ')} percentage points by allocation (no single global band)`;
});
const replacementEditorOpen = ref(false);
const replacementContext = ref<ReplacementSetsContext | null>(null);
const replacementTrigger = ref<HTMLElement | null>(null);
const sourceRevisionId = toRef(editorState, 'sourceRevisionId');
const selectedRevisionId = toRef(editorState, 'selectedRevisionId');
const revisionChoice = toRef(editorState, 'revisionChoice');
const savedRevisionId = toRef(editorState, 'savedRevisionId');
const lastSavedRevision = toRef(editorState, 'lastSavedRevision');
const pendingRevisionId = toRef(editorState, 'pendingRevisionId');
const initialized = toRef(editorState, 'initialized');
const validating = toRef(editorState, 'validating');
const validationRequestError = toRef(editorState, 'validationRequestError');
const dirty = computed(() => editor.dirty);
const formIssues = computed(() => editor.syntaxIssues);
const validationErrors = computed(() => editor.validationErrors);
const validationCurrent = computed(() => editor.validationCurrent);
const allowedSecurityErrors = computed(() =>
  validationErrors.value.filter((error) => error.section === 'allowed_securities'),
);
const totalValidationIssueCount = computed(
  () => formIssues.value.length + validationErrors.value.length,
);
const validationRequestDetails = computed(() => {
  const details = validationRequestError.value?.details;
  if (!Array.isArray(details)) return [];
  return details.flatMap((item) => {
    if (typeof item !== 'object' || item === null) return [];
    const record = item as Record<string, unknown>;
    const message = typeof record.message === 'string' ? record.message : null;
    if (!message) return [];
    const loc = Array.isArray(record.location)
      ? record.location.map((part) => String(part)).join('.')
      : '';
    return [loc ? `${loc}: ${message}` : message];
  });
});
const canActivate = computed(() => editor.canActivate);

const sectionLabels: Record<PolicyValidationErrorResponse['section'], string> = {
  sleeves: 'Sleeves',
  allowed_securities: 'Replacement ETFs',
  overrides: 'Holding overrides',
  settings: 'Tax & batch settings',
  sector_drift: 'Sector drift',
  reassignments: 'Reassignments',
};

function formatValidationContext(issue: PolicyValidationErrorResponse): string {
  const parts: string[] = [sectionLabels[issue.section]];
  if (issue.sleeve_key) parts.push(issue.sleeve_key);
  if (issue.ticker) parts.push(issue.ticker);
  if (issue.field && issue.field !== issue.section) parts.push(issue.field);
  return parts.join(' · ');
}

const revisions = computed(() => {
  const policy = store.policy;
  if (!policy) return [];
  const all = [...policy.superseded, ...(policy.active ? [policy.active] : []), ...policy.drafts];
  return all
    .filter(
      (revision, index) => all.findIndex((candidate) => candidate.id === revision.id) === index,
    )
    .sort((left, right) => left.revision_number - right.revision_number);
});
const NEW_POLICY_SELECT_VALUE = '__new_policy__';
const revisionSelectionSchema = createPolicyRevisionSelectionSchema(() =>
  revisions.value.map((revision) => revision.id),
);
const revisionForm = useForm({
  defaultValues: { revisionId: revisionChoice.value } satisfies PolicyRevisionFormValues,
  validators: { onChange: revisionSelectionSchema },
});
const revisionFormValues = revisionForm.useSelector((state) => state.values);
const revisionSelectValue = computed(() =>
  revisionFormValues.value.revisionId === ''
    ? NEW_POLICY_SELECT_VALUE
    : revisionFormValues.value.revisionId,
);

watch(revisionChoice, (revisionId) => revisionForm.reset({ revisionId }), { flush: 'sync' });
const portfolio = computed(() => (store.portfolio?.status === 'ready' ? store.portfolio : null));
const revisionStatus = computed(() => {
  if (lastSavedRevision.value?.status === 'ACTIVE')
    return `ACTIVE · revision ${lastSavedRevision.value.revision_number}`;
  if (savedRevisionId.value)
    return `Saved · revision ${lastSavedRevision.value?.revision_number ?? savedRevisionId.value}`;
  if (sourceRevisionId.value)
    return `Editing source ${selectedRevisionId.value ?? sourceRevisionId.value}`;
  return initialized.value ? 'New unsaved policy' : 'Loading policy';
});
const loading = computed(
  () => store.actionState.loadPolicy.pending || store.actionState.loadPortfolio.pending,
);
const saving = computed(() => editorState.pendingSave);
const activating = computed(() => editorState.pendingActivation);

const activePolicy = computed(() => store.policy?.active ?? null);
const editorMatchesActivePolicy = computed(() => {
  const active = activePolicy.value;
  return Boolean(
    initialized.value &&
    active &&
    !dirty.value &&
    !saving.value &&
    !activating.value &&
    sourceRevisionId.value === active.id &&
    selectedRevisionId.value === active.id,
  );
});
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
  if (!initialized.value) return 'pending';
  if (!editorMatchesActivePolicy.value) return 'unverified';
  if (store.workspaceResourceLoadPending) return 'pending';
  const freshness = store.resourceFreshness;
  if (
    freshness.health.status === 'stale' ||
    freshness.portfolio.status === 'stale' ||
    freshness.policy.status === 'stale'
  ) {
    return 'stale';
  }
  if (!portfolio.value) return 'unavailable';
  if (
    !portfolio.value.sync.complete ||
    store.health?.status !== 'ok' ||
    !store.health.schema_ready ||
    freshness.health.status !== 'fresh' ||
    freshness.portfolio.status !== 'fresh' ||
    freshness.policy.status !== 'fresh' ||
    !activePolicy.value ||
    !portfolioLabelContext.value.revisionsMatch
  ) {
    return 'unverified';
  }
  return 'confirmed';
});

function decimalWithinBand(current: string, target: string, band: string): boolean | null {
  const values = [current, target, band].map((value) =>
    /^-?\d+(?:\.\d+)?$/.test(value) ? value : null,
  );
  if (values.some((value) => value === null)) return null;
  const scale = Math.max(...values.map((value) => value!.split('.')[1]?.length ?? 0));
  const toScaled = (value: string): bigint => {
    const negative = value.startsWith('-');
    const unsigned = negative ? value.slice(1) : value;
    const [whole = '0', fraction = ''] = unsigned.split('.');
    const scaled = BigInt(`${whole}${fraction.padEnd(scale, '0')}`);
    return negative ? -scaled : scaled;
  };
  const difference = toScaled(current) - toScaled(target);
  return (difference < 0n ? -difference : difference) <= toScaled(band);
}
const currentAllocationRows = computed(() => {
  const weights = portfolio.value?.allocation.current?.sleeve_weights_pct;
  if (
    !weights ||
    !editorMatchesActivePolicy.value ||
    currentPortfolioTransitionStatus.value !== 'confirmed'
  )
    return [];
  return sleeves.value
    .filter((sleeve) => sleeve.enabled !== false && !sleeve.parent_sleeve_key)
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
const portfolioLabelContext = computed(() => {
  const transition = portfolio.value?.us_transition;
  const sleeveKeys = transition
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
  return selectPortfolioLabelContext({
    portfolio: store.portfolio,
    activePolicy: activePolicy.value,
    sleeveKeys,
  });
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
  let transition = portfolio.value?.us_transition ?? null;
  let basketStatus: TransitionBasketStatus = 'no-selection';
  let provenance: PolicyTransitionPresentation['provenance'] = 'current_portfolio';

  if (!editorMatchesActivePolicy.value) {
    return {
      transition: null,
      labels: {},
      snapshotStatus: 'unverified',
      basketStatus: 'unverified',
      roleIdentity: null,
      provenance,
    };
  }

  const presentation = policyRunPresentation.value;
  if (presentation.currentRunMatches) {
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
  if (!initialized.value) return 'Loading Policy context; transition status is not yet confirmed.';
  if (saving.value || activating.value) {
    return 'Policy revision change in progress; status remains withheld.';
  }
  const active = activePolicy.value;
  if (!active) return 'No active policy revision is confirmed; transition status is withheld.';
  if (!editorMatchesActivePolicy.value) {
    const draftContext =
      sourceRevisionId.value === null && selectedRevisionId.value === null
        ? 'new policy draft'
        : sourceRevisionId.value !== active.id || selectedRevisionId.value !== active.id
          ? 'inactive or differently sourced policy revision'
          : 'unsaved policy draft';
    return (
      `This ${draftContext} differs from observed active revision ${active.id}. ` +
      'Backend current, target, and selected-trade status is withheld for this configuration. ' +
      'Exact draft targets and mappings remain in the allocation editor.'
    );
  }
  if (policyRunPresentation.value.state === 'saved')
    return 'A saved optimizer run is frozen context, not current Policy effects.';
  return null;
});
const canSave = computed(
  () => initialized.value && formIssues.value.length === 0 && !saving.value && !activating.value,
);

function updateSleeves(sleeves: EditableSleeve[]): void {
  editorState.draft.sleeves = sleeves;
}

function updateAllowedSecurities(securities: AllowedSecurityInput[]): void {
  editorState.draft.allowedSecurities = securities;
}

function openAllReplacementSets(event: MouseEvent): void {
  replacementContext.value = null;
  replacementTrigger.value = event.currentTarget as HTMLElement;
  replacementEditorOpen.value = true;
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
  void nextTick(() => {
    if (replacementTrigger.value?.isConnected) replacementTrigger.value.focus();
    else document.querySelector<HTMLButtonElement>('[data-all-replacement-sets-trigger]')?.focus();
  });
}

function updateOverrides(overrides: OverrideInput[]): void {
  editorState.draft.overrides = overrides;
}

function updateReassignments(
  reassignments: EditablePolicyDraft['reassignments'],
  reassignmentHoldings: EditablePolicyDraft['reassignmentHoldings'],
): void {
  editorState.draft.reassignments = reassignments;
  editorState.draft.reassignmentHoldings = reassignmentHoldings;
}

function updateSettings(settings: EditablePolicySettings): void {
  Object.assign(editorState.draft.settings, settings);
}

watch(
  () => store.policy?.defaults?.settings,
  (defaults) => {
    editor.syncDefaults(defaults);
  },
);

function initializeFromWorkspace(): void {
  editor.initializeFromWorkspace(store.policy);
}

async function loadInitial(): Promise<void> {
  await store.ensureInitialWorkspace();
  initializeFromWorkspace();
}

async function refreshPolicy(): Promise<void> {
  await store.loadPolicy().catch(() => undefined);
  // Refresh only the revision list; the controller deliberately retains the in-memory form.
}

function requestRevisionChange(value: string): void {
  editor.requestRevisionChange(value, revisions.value);
}

function handleRevisionSelection(value: unknown): void {
  if (typeof value !== 'string') return;
  const revisionId = value === NEW_POLICY_SELECT_VALUE ? '' : value;
  revisionForm.setFieldValue('revisionId', revisionId);
  if (!revisionSelectionSchema.safeParse({ revisionId }).success) return;
  requestRevisionChange(revisionId);
  revisionForm.reset({ revisionId: revisionChoice.value });
}
function cancelRevisionChange(): void {
  editor.cancelRevisionChange();
}

function discardAndLoadRevision(): void {
  editor.discardAndLoadRevision(revisions.value);
}

async function saveDraft(): Promise<void> {
  if (canSave.value) await editor.saveDraft(canSave.value);
}

async function saveAndLoadRevision(): Promise<void> {
  await editor.saveAndLoadRevision(revisions.value, canSave.value);
}

async function activateSaved(): Promise<void> {
  await editor.activateSaved();
}

onMounted(() => {
  void loadInitial();
});
</script>

<style scoped>
.policy-page :deep(.page-actions) {
  flex-wrap: wrap;
}

.policy-page > .revision-panel h2 {
  color: var(--foreground);
  font-size: 1.125rem;
  font-weight: 600;
  line-height: 1.25;
}
</style>
