<template>
  <div class="@container/policy">
    <section
      ref="report"
      class="workspace-report policy-report"
      aria-labelledby="policy-title"
      :style="{ '--policy-sticky-top': `${editorState.dirty || saving ? headerHeight : 0}px` }"
      @focusin="keepFocusVisible($event.target)"
    >
      <header
        ref="header"
        class="policy-heading"
        :class="{ 'is-editing': editorState.dirty || saving, 'is-clean': clean }"
      >
        <h1 id="policy-title" tabindex="-1" class="workspace-report-title">Allocation policy</h1>
        <div class="policy-status">
          <span
            id="policy-save-status"
            role="status"
            aria-atomic="true"
            :class="{ 'sr-only': !statusText }"
          >
            <Check v-if="clean" aria-hidden="true" class="size-4 text-primary" />
            <span v-if="announceSaved && clean" class="sr-only">Policy saved.</span>
            <span :aria-hidden="(announceSaved && clean) || undefined">
              {{ statusText || statusLinkText }}
            </span>
          </span>
          <a
            v-if="statusLink"
            :href="`#${statusLink}`"
            @click.prevent="focusCorrection(statusLink, statusFallback)"
          >
            {{ statusLinkText }} <span aria-hidden="true">↓</span>
          </a>
        </div>
        <Button
          type="submit"
          form="allocation-policy-form"
          name="save-policy"
          class="policy-save"
          :aria-disabled="!canSave"
          aria-describedby="policy-save-status"
          >Save policy</Button
        >
      </header>

      <form id="allocation-policy-form" @submit.prevent="savePolicy">
        <div :inert="saving" :aria-busy="saving" class="policy-fields">
          <div v-if="!saving" class="grid gap-2 empty:hidden" aria-label="Policy request errors">
            <ApiActionError
              v-if="unconfirmed"
              :error="loadError ?? store.actionState.savePolicy.error"
              title="Policy save not confirmed"
              :recovery="unconfirmedRecovery"
            />
            <ApiActionError
              v-else
              :error="loadError"
              :title="
                initialized ? 'Local data could not be refreshed' : 'Allocation policy unavailable'
              "
              :recovery="
                initialized ? loadRecovery : 'Retry loading local data before editing your policy.'
              "
            />
            <Button
              v-if="showRecovery"
              id="policy-verify-save"
              type="button"
              variant="outline"
              class="justify-self-start"
              :class="{ 'policy-verify': unconfirmed }"
              :aria-disabled="store.actionState.refreshWorkspace.pending"
              @click="retryLocalVerification"
              >{{ unconfirmed ? 'Verify saved policy' : 'Retry local refresh' }}</Button
            >
          </div>
          <ResourceFreshnessNotice
            v-if="!unconfirmed && !saving"
            :resources="['portfolio', 'policy']"
          />

          <PolicySleevesEditor
            v-if="initialized"
            :draft="editorState.form"
            :validation-errors="validationErrors"
            :current-sleeves="confirmedCurrentSleeves"
            :saved-sleeves="activePolicy?.sleeves ?? []"
            :assignments-edited="assignmentsEdited"
            :wash-restrictions="currentWashRestrictions"
            :target-sum="targetSum"
            :target-correction="editorState.dirty ? targetCorrection : ''"
            :first-use="firstUse"
            @update:sleeves="updateSleeves"
            ref="sleevesEditor"
            :us-etf-share="currentUsEtfShare === 'Unavailable' ? '' : currentUsEtfShare"
          >
            <p v-if="portfolio?.sync.omitted_tickers?.length" class="policy-wash-note">
              Tax lots were unavailable for {{ portfolio.sync.omitted_tickers.join(', ') }}. Current
              allocation excludes these holdings. Choose Holdings or Sync All in
              <RouterLink class="underline" to="/">Overview</RouterLink> to retry.
            </p>
            <p v-if="portfolio?.unpriced_tickers?.length" class="policy-wash-note">
              Current weights need prices for {{ portfolio.unpriced_tickers.join(', ') }}. Choose
              Prices from the sync menu in
              <RouterLink class="underline" to="/">Overview</RouterLink>.
            </p>
            <p v-if="confirmedPortfolio?.unassigned_tickers.length" class="policy-wash-note">
              Holdings without a sleeve in the saved policy:
              {{ confirmedPortfolio.unassigned_tickers.join(', ') }}. Priced holdings still count in
              portfolio value.
            </p>
            <p
              v-if="unassignedIssues.length"
              id="policy-unresolved-holdings"
              class="policy-assignment-error"
              tabindex="-1"
              role="alert"
            >
              Holdings without a sleeve in this draft:
              {{ unassignedIssues.map((issue) => issue.ticker).join(', ') }}. Check their
              classifications and assign eligible ETFs to a sleeve.
            </p>
            <p v-if="washUnavailable" class="policy-wash-note" role="status">
              Wash-sale restrictions are unavailable. Check Wash Sales after syncing the portfolio.
            </p>
            <p
              v-else-if="washEvidence && !currentWashRestrictions.length"
              class="policy-wash-note"
              role="status"
            >
              No current restrictions were reported. Check history in
              <RouterLink class="underline" to="/wash-sales">Wash Sales</RouterLink>; incomplete
              history does not establish clearance.
            </p>
          </PolicySleevesEditor>
          <div v-if="saveError" id="policy-save-failure" tabindex="-1">
            <ApiActionError
              :error="saveError"
              title="Policy save not confirmed"
              :recovery="saveRecovery"
            />
          </div>
          <section
            v-if="validationErrors.length > 1 || needsSummary"
            id="policy-corrections"
            tabindex="-1"
            aria-labelledby="policy-corrections-title"
            class="policy-corrections border-s-2 border-negative ps-3 text-sm"
          >
            <h2 id="policy-corrections-title" class="font-semibold">Review these corrections</h2>
            <ul class="m-0 grid gap-1">
              <li v-for="(issue, index) in validationErrors" :key="`${index}:${issue.field}`">
                <a
                  :href="`#${correctionTarget(issue)}`"
                  @click.prevent="
                    focusCorrection(correctionTarget(issue), correctionSection(issue))
                  "
                >
                  {{ correctionText(issue) }}
                </a>
              </li>
            </ul>
          </section>

          <PolicyTaxBatchSettings
            v-if="initialized"
            :settings="settings"
            :limits="limits"
            :transition="verifiedTransition"
            :tax-facts-locked="taxFactsLocked"
            :tax-facts-unverified="taxFactsUnverified"
            :locked-draft-conflict="lockedTaxDraftConflict"
            :validation-errors="validationErrors"
            @change-setting="updateSettings"
            @jump-transition="focusCorrection('policy-transition')"
          />
        </div>
      </form>
      <TransitionLifecycle v-show="initialized" :inert="saving" class="policy-transition-panel" />
    </section>
  </div>
</template>

<script setup lang="ts">
import { computed, nextTick, onMounted, ref, watch } from 'vue';
import ApiActionError from '@/components/ApiActionError.vue';
import { Check } from '@lucide/vue';
import ResourceFreshnessNotice from '@/components/ResourceFreshnessNotice.vue';
import PolicySleevesEditor from '@/components/PolicySleevesEditor.vue';
import PolicyTaxBatchSettings from '@/components/PolicyTaxBatchSettings.vue';
import TransitionLifecycle from '@/components/TransitionLifecycle.vue';
import { equalPolicyDecimals, isNonnegativePolicyDecimal } from '@/utils/exact-usd';
import { formatEasternInstant } from '@/utils/date-display';
import { formatPercent } from '@/utils/display-values';
import { useElementSize } from '@vueuse/core';
import { lockedTaxSettings } from '@/utils/transition-display';
import { Button } from '@/components/ui/button';
import { useWorkspaceStore } from '@/stores/workspace-store';
import {
  normalizePolicyTicker,
  exactHundredComplement,
  editableSettingsFromDocument,
  policyFormToPayload,
  policyCorrection,
  policySleeveControlId,
  policySettingLabel,
  sumExactDecimals,
  sameSleeveAssignments,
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
const verifiedTransition = computed(() =>
  taxFactsUnverified.value || store.transition.state.writing ? null : store.transition.state.value,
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
const initialized = computed(() => editorState.initialized);
const saving = computed(() => store.actionState.savePolicy.pending);
const conversion = computed(() => policyFormToPayload(editorState.form));
const validationErrors = computed<PolicyValidationErrorResponse[]>(() => {
  if (!editorState.dirty || saving.value) return [];
  const errors = [...conversion.value.issues, ...editorState.fieldErrors.map(policyCorrection)];
  if (sleeves.value.length && !sleeves.value.some((sleeve) => sleeve.is_direct_index_container))
    errors.push({
      section: 'sleeves',
      field: 'is_direct_index_container',
      message: 'Choose a US equities sleeve.',
    });
  return errors;
});
const unassignedIssues = computed(() =>
  validationErrors.value.filter((issue) => issue.code === 'unassigned_holding' && issue.ticker),
);
const targetSum = computed(() =>
  sleeves.value.every((sleeve) => isNonnegativePolicyDecimal(sleeve.target_pct))
    ? sumExactDecimals(sleeves.value.map((sleeve) => sleeve.target_pct))
    : null,
);
const targetDifference = computed(() =>
  targetSum.value === null ? null : exactHundredComplement(targetSum.value),
);
const targetCorrection = computed(() => {
  const difference = targetDifference.value;
  if (!sleeves.value.length) return 'Add a sleeve';
  if (difference === null) return 'Check the target percentages';
  if (/^0(?:\.0*)?$/.test(difference)) return '';
  const amount = difference.replace(/(\.\d*?)0+$/, '$1').replace(/\.$/, '');
  return amount.startsWith('-')
    ? `Remove ${amount.slice(1)} pp to reach 100%.`
    : `Add ${amount} pp to reach 100%.`;
});
const loadError = computed(
  () => store.actionState.loadPortfolio.error ?? store.actionState.loadHealth?.error,
);
const unconfirmed = computed(() => editorState.saveStatus === 'unconfirmed');
const announceSaved = ref(false);
const retryingLocalRefresh = ref(false);
const showRecovery = computed(
  () => unconfirmed.value || !!loadError.value || retryingLocalRefresh.value,
);
const unconfirmedRecovery = computed(() => {
  const confirmedAt = store.resourceFreshness.policy.confirmedAt;
  const message =
    'Current allocation and transition limits can’t be verified until the saved policy is checked. Your edits are kept.';
  return confirmedAt
    ? `${message} Last confirmed policy: ${formatEasternInstant(confirmedAt)}.`
    : message;
});
const saveError = computed(() =>
  editorState.saveStatus === 'failed' && !saving.value ? store.actionState.savePolicy.error : null,
);
const lockRejected = computed(() => saveError.value?.code === 'transition_tax_facts_locked');
const firstUse = computed(() => initialized.value && store.policy?.policy === null);
const clean = computed(
  () => initialized.value && !firstUse.value && !editorState.dirty && !saving.value,
);
const loadRecovery = computed(() => {
  if (editorState.saveStatus === 'confirmed' && store.policySaveRefreshFailed)
    return 'Your policy was saved. Retry the local refresh before relying on current allocation.';
  return 'Some local data could not be verified. Retry the local refresh; your edits are kept.';
});
const saveRecovery = computed(() => {
  if (lockRejected.value)
    return 'Your edits are kept. Refresh local evidence. If the transition is active or paused, finish it before saving tax changes.';
  if (validationErrors.value.length)
    return 'Your edits are kept. Review the corrections and save again.';
  return 'Your edits are kept. Check the local connection and try saving again.';
});
const onlyIssue = computed(() =>
  validationErrors.value.length === 1 ? validationErrors.value[0] : undefined,
);
const statusFallback = computed(() =>
  onlyIssue.value ? correctionSection(onlyIssue.value) : statusLink.value,
);
const needsSummary = computed(
  () =>
    !!onlyIssue.value &&
    ((!onlyIssue.value.sleeve_key &&
      onlyIssue.value.section === 'allowed_securities' &&
      onlyIssue.value.code !== 'unassigned_holding') ||
      ['settings', 'sleeve_key', 'sort_order', 'sleeves'].includes(onlyIssue.value.field)),
);
const statusLink = computed(() => {
  if (unconfirmed.value && !saving.value) return 'policy-verify-save';
  if (saving.value || !editorState.dirty) return '';
  if (lockedTaxDraftConflict.value || lockRejected.value) return 'policy-transition';
  if (validationErrors.value.length)
    return onlyIssue.value && !needsSummary.value
      ? correctionTarget(onlyIssue.value)
      : 'policy-corrections';
  if (saveError.value) return 'policy-save-failure';
  if (targetCorrection.value)
    return sleeves.value.length ? 'policy-target-total' : 'policy-add-sleeve';
  return '';
});
const statusLinkText = computed(() => {
  if (statusLink.value === 'policy-verify-save') return 'Review recovery';
  if (statusLink.value === 'policy-transition') return 'Review transition';
  const count = validationErrors.value.length;
  if (count) return `${count} field${count === 1 ? '' : 's'} to correct`;
  if (statusLink.value === 'policy-save-failure') return 'Review recovery';
  return targetCorrection.value.length > 64 ? 'Review the total target' : targetCorrection.value;
});
const statusText = computed(() => {
  if (saving.value) return 'Saving policy…';
  if (unconfirmed.value)
    return store.actionState.refreshWorkspace.pending
      ? 'Checking saved policy…'
      : 'Save not confirmed';
  if (!initialized.value) return loadError.value ? 'Unavailable' : 'Loading policy…';
  if (lockedTaxDraftConflict.value)
    return taxFactsLocked.value ? 'Tax changes are locked' : 'Tax changes not yet verified';
  if (saveError.value) return 'Save not confirmed';
  if (statusLink.value) return '';
  if (editorState.dirty)
    return store.transition.state.writing ? 'Waiting for transition…' : 'Unsaved changes';
  return firstUse.value ? 'Not yet saved' : 'Saved';
});
const canSave = computed(
  () =>
    initialized.value &&
    editorState.dirty &&
    !!conversion.value.payload &&
    !targetCorrection.value &&
    sleeves.value.some((sleeve) => sleeve.is_direct_index_container) &&
    !saving.value &&
    !unconfirmed.value &&
    !lockedTaxDraftConflict.value &&
    !store.transition.state.writing,
);
const portfolio = computed(() => (store.portfolio?.status === 'ready' ? store.portfolio : null));
const activePolicy = computed(() => store.activePolicy);

const assignmentsEdited = computed(
  () => !!activePolicy.value && !sameSleeveAssignments(activePolicy.value.sleeves, sleeves.value),
);
const confirmedPortfolio = computed(() => {
  const freshness = store.resourceFreshness;
  const current = portfolio.value;
  if (
    !current ||
    !activePolicy.value ||
    store.workspaceResourceLoadPending ||
    saving.value ||
    store.actionState.syncPortfolio.pending ||
    store.actionState.refreshPrices?.pending ||
    store.health?.status !== 'ok' ||
    !store.health.schema_ready ||
    freshness.health.status !== 'fresh' ||
    freshness.portfolio.status !== 'fresh' ||
    freshness.policy.status !== 'fresh' ||
    !current.sync.complete
  )
    return null;
  return current;
});
const confirmedCurrentSleeves = computed(() => {
  const current = confirmedPortfolio.value;
  return assignmentsEdited.value || current?.unpriced_tickers?.length
    ? null
    : (current?.current_sleeves ?? null);
});
const usSleeve = computed(() => sleeves.value.find((sleeve) => sleeve.is_direct_index_container));
const currentUsTransition = computed(() => {
  const transition = portfolio.value?.us_transition;
  return confirmedPortfolio.value &&
    !assignmentsEdited.value &&
    transition?.sleeve_key === usSleeve.value?.sleeve_key
    ? transition
    : null;
});
const currentUsEtfShare = computed(() => {
  const share = currentUsTransition.value?.current.etf_pct;
  return formatPercent(share);
});
const washLoading = computed(
  () =>
    store.actionState.loadWashSales.pending ||
    store.workspaceResourceLoadPending ||
    store.actionState.syncPortfolio.pending ||
    saving.value,
);
const washEvidence = computed(() =>
  !washLoading.value && store.resourceFreshness.washSales.status === 'fresh'
    ? store.washSales
    : null,
);
const currentWashRestrictions = computed(() => washEvidence.value?.current_restrictions ?? []);
const washUnavailable = computed(() => !washLoading.value && !washEvidence.value);
const report = ref<HTMLElement | null>(null);
const header = ref<HTMLElement | null>(null);
const { height: headerHeight } = useElementSize(header, undefined, { box: 'border-box' });
const sleevesEditor = ref<{ revealControl: (id: string) => void } | null>(null);

function correctionSection(issue: PolicyValidationErrorResponse): string {
  if (issue.section === 'settings') return 'policy-tax-settings';
  if (issue.section === 'allowed_securities') return 'replacement-sets';
  return 'policy-allocation-targets';
}
function correctionTarget(issue: PolicyValidationErrorResponse): string {
  if (issue.code === 'unassigned_holding' && issue.ticker) return 'policy-unresolved-holdings';
  if (issue.section === 'settings') return `policy-setting-${issue.field}`;
  if (issue.section === 'allowed_securities' && issue.sleeve_key) {
    const sleeve = sleeves.value.find((item) => item.sleeve_key === issue.sleeve_key);
    const ticker = normalizePolicyTicker(issue.ticker ?? '');
    const rank = sleeve?.etfs.findIndex((item) => normalizePolicyTicker(item) === ticker) ?? -1;
    return policySleeveControlId(issue.sleeve_key, rank >= 0 ? `etf-${rank}` : 'etfs');
  }
  if (issue.field === 'is_direct_index_container') return 'us-equities-sleeve';
  if (issue.field === 'is_cash_sleeve') return 'cash-sleeve';
  if (issue.field === 'sleeves') return 'policy-add-sleeve';
  if (issue.field === 'target_pct' && !issue.sleeve_key) return 'policy-target-total';
  if (issue.sleeve_key) return policySleeveControlId(issue.sleeve_key, issue.field);
  return correctionSection(issue);
}
function correctionText(issue: PolicyValidationErrorResponse): string {
  const sleeve = sleeves.value.find((sleeve) => sleeve.sleeve_key === issue.sleeve_key);
  const subject = [
    sleeve?.display_name,
    issue.ticker,
    issue.section === 'settings' ? policySettingLabel(issue.field) : undefined,
  ]
    .filter(Boolean)
    .join(' · ');
  return subject ? `${subject}: ${issue.message}` : issue.message;
}
async function focusCorrection(id: string, fallback = id): Promise<void> {
  sleevesEditor.value?.revealControl(id);
  await nextTick();
  const target = document.getElementById(id);
  const control =
    target instanceof HTMLElement && !target.matches(':disabled')
      ? target
      : document.getElementById(fallback);
  control?.focus({ preventScroll: true });
  control?.scrollIntoView({
    block: control.id === 'policy-transition' ? 'start' : 'center',
    inline: 'nearest',
  });
}
function keepFocusVisible(target: EventTarget | null): void {
  const bar = header.value;
  if (!(target instanceof HTMLElement) || !bar || bar.contains(target)) return;
  const columns = target.closest('.allocation-book')?.querySelector('.allocation-columns');
  const stickyBottom = Math.max(
    editorState.dirty || saving.value ? bar.getBoundingClientRect().bottom : 0,
    columns?.getBoundingClientRect().bottom ?? 0,
  );
  if (target.getBoundingClientRect().top < stickyBottom + 5)
    target.scrollIntoView({ block: 'center', inline: 'nearest' });
}
function markDirty(): void {
  editor.markDirty();
  if (!editorState.dirty) editor.initialize(store.policy);
}
function updateSleeves(value: EditableSleeve[]): void {
  if (saving.value) return;
  editorState.form.sleeves = value;
  markDirty();
}
function updateSettings(key: keyof EditablePolicySettings, value: string): void {
  if (saving.value || (taxEditingBlocked.value && lockedTaxSettings.some((name) => name === key)))
    return;
  editorState.form.settings[key] = value;
  markDirty();
}
async function savePolicy(): Promise<void> {
  if (!canSave.value || !conversion.value.payload) return;
  const save = editor.savePolicy(conversion.value.payload);
  const button = header.value?.querySelector<HTMLButtonElement>('[name="save-policy"]');
  // Keep focus outside the temporarily inert editing area during a keyboard submit.
  if (report.value?.contains(document.activeElement)) button?.focus({ preventScroll: true });
  if (!(await save)) return;
  editor.initialize(store.policy);
  await nextTick();
  // The confirmed heading is no longer sticky. Reveal it without reclaiming focus.
  if (button && button === button.ownerDocument.activeElement)
    header.value?.scrollIntoView({ block: 'nearest', inline: 'nearest' });
}
async function retryLocalVerification(): Promise<void> {
  if (store.actionState.refreshWorkspace.pending) return;
  // The read clears its previous error at the start, not when recovery succeeds.
  retryingLocalRefresh.value = !unconfirmed.value;
  try {
    await store.refreshWorkspace();
  } finally {
    retryingLocalRefresh.value = false;
  }
}
watch(showRecovery, async (visible) => {
  if (visible || document.activeElement?.id !== 'policy-verify-save') return;
  await nextTick();
  if (document.activeElement === document.body) {
    const title = header.value?.querySelector<HTMLElement>('#policy-title');
    title?.focus({ preventScroll: true });
    title?.scrollIntoView({ block: 'center', inline: 'nearest' });
  }
});
watch(
  () => editorState.saveStatus,
  (status) => {
    announceSaved.value = status === 'confirmed';
  },
);
watch(
  [() => store.actionState.loadPortfolio.pending, () => store.actionState.loadHealth?.pending],
  ([portfolioPending, healthPending]) => {
    if (portfolioPending || healthPending) announceSaved.value = false;
  },
);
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
watch(
  () => editorState.dirty,
  async (dirty) => {
    if (!dirty) return;
    await nextTick();
    if (report.value?.contains(document.activeElement)) keepFocusVisible(document.activeElement);
  },
);
onMounted(() => {
  void loadInitial().then(async () => {
    if (!window.location.hash.endsWith('#replacement-sets')) return;
    await nextTick();
    const sleeve = usSleeve.value ?? sleeves.value[0];
    await focusCorrection(
      sleeve ? policySleeveControlId(sleeve.sleeve_key, 'etfs') : 'policy-add-sleeve',
      'replacement-sets',
    );
  });
});
</script>

<style scoped>
.policy-report {
  padding-block-start: 0;
}
.policy-heading {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 8px 12px;
  padding-block: 20px 12px;
  border-bottom: 1px solid var(--border);
  background: var(--card);
}
.policy-heading.is-editing {
  position: sticky;
  top: 0;
  z-index: 10;
}
.policy-heading h1 {
  margin-inline-end: auto;
}
.policy-heading h1:focus-visible {
  outline: 2px solid var(--ring);
  outline-offset: 2px;
}
.policy-status {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  min-width: 0;
  overflow-wrap: anywhere;
  gap: 4px 8px;
  color: var(--muted-foreground);
  font-size: 0.8125rem;
  line-height: 18px;
  font-weight: 500;
}
.policy-heading.is-editing .policy-status {
  color: var(--foreground);
}
.policy-status [role='status'] {
  display: inline-flex;
  align-items: center;
  gap: 5px;
}
.policy-verify {
  min-height: 36px;
}
.policy-save {
  min-height: 36px;
  padding-inline: 12px;
  border: 1px solid transparent;
  border-radius: 6px;
  font-weight: 550;
}
.policy-save[aria-disabled='true'] {
  background: var(--muted);
  border-color: var(--border);
  color: var(--muted-foreground);
  cursor: default;
}
.policy-assignment-error,
.policy-wash-note {
  margin: 12px 0 0;
  border-inline-start: 3px solid currentColor;
  padding-inline-start: 10px;
  color: var(--warning);
  font-size: 0.875rem;
  line-height: 1.45;
}
.policy-assignment-error {
  color: var(--negative);
}
.policy-status a {
  display: inline-flex;
  align-items: center;
  gap: 4px;
  min-height: 20px;
}
.policy-status a,
.policy-corrections a {
  color: var(--negative);
  text-decoration: underline;
  text-underline-offset: 3px;
}
.policy-fields {
  overflow-wrap: anywhere;
  display: grid;
  min-width: 0;
  grid-template-columns: minmax(0, 1fr);
  gap: 16px;
  padding-block: 20px;
}
.policy-transition-panel {
  scroll-margin-block-start: calc(var(--policy-sticky-top) + 8px);
}
.policy-fields :deep(:is(input, button, select, summary, a, [tabindex])) {
  scroll-margin-block-start: 8rem;
}
@container (width <= 705px) {
  .policy-status a {
    min-height: 22px;
  }
  .policy-heading {
    padding-block: 12px;
  }
  .policy-verify,
  .policy-save {
    min-height: 44px;
  }
  .policy-fields {
    padding-block-start: 16px;
  }
}
@container (width <= 520px) {
  .policy-status {
    flex-basis: 100%;
    order: 1;
  }
  .policy-heading.is-clean .policy-status {
    flex-basis: auto;
    min-height: 44px;
  }
  .policy-heading.is-clean .policy-save:not(:focus) {
    display: none;
  }
  .policy-save {
    font-size: 0.8125rem;
    padding-inline: 9px;
  }
}
@container (width <= 370px) {
  .policy-heading {
    gap: 6px;
  }
  .policy-heading h1 {
    font-size: 1.2rem;
  }
  .policy-save {
    padding-inline: 6px;
  }
}
</style>
