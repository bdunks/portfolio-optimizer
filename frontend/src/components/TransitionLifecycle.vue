<script setup lang="ts">
import { computed, onMounted, ref, useId, watch } from 'vue';
import ApiActionError from '@/components/ApiActionError.vue';
import TransitionBudgetTable from '@/components/TransitionBudgetTable.vue';
import { Alert, AlertDescription } from '@/components/ui/alert';
import {
  AlertDialog,
  AlertDialogCancel,
  AlertDialogContent,
  AlertDialogDescription,
  AlertDialogTitle,
  AlertDialogTrigger,
} from '@/components/ui/alert-dialog';
import { Button } from '@/components/ui/button';
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from '@/components/ui/card';
import { Checkbox } from '@/components/ui/checkbox';
import { Field, FieldLabel } from '@/components/ui/field';
import { useWorkspaceStore } from '@/stores/workspace-store';
import { formatPercentDetail } from '@/utils/display-values';
import { fractionToPercentString } from '@/utils/exact-usd';
import { easternTaxYear, transitionUsd } from '@/utils/transition-display';

const store = useWorkspaceStore();
const { state, start, change, isBusy, startBlockReason, evidenceBlockReason, currentBudget } =
  store.transition;
const reviewId = useId();
const reviewed = ref(false);
const finishRevision = ref<number | null>(null);
const value = computed(() => state.value);
const policy = computed(() => store.activePolicy);
const taxYear = ref(easternTaxYear());
const busy = computed(isBusy);
const startBlock = computed(startBlockReason);
const evidenceBlock = computed(evidenceBlockReason);
const budget = computed(currentBudget);
const canStart = computed(() => !startBlock.value && !!policy.value);
const rollover = computed(() => value.value?.planning_block_reason === 'tax_year_changed');
const changed = computed(() => value.value?.planning_block_reason === 'tax_facts_changed');
watch(
  [canStart, () => policy.value?.id, () => value.value?.revision],
  () => {
    reviewed.value = false;
  },
  { flush: 'sync' },
);
onMounted(() => void store.loadTransition());

function startReviewed() {
  if (!canStart.value || !reviewed.value || !value.value || !policy.value) return;
  if (easternTaxYear() !== taxYear.value) {
    taxYear.value = easternTaxYear();
    reviewed.value = false;
    return;
  }
  void start({
    expected_revision: value.value.revision,
    reviewed_policy_save_token: policy.value.id,
    reviewed_tax_year: taxYear.value,
  });
}

function finish() {
  if (finishRevision.value !== null) void change('finish', finishRevision.value);
  finishRevision.value = null;
}

function rate(value: string | null) {
  return value === null ? 'Unavailable' : formatPercentDetail(fractionToPercentString(value));
}
</script>

<template>
  <Card id="managed-transition">
    <CardHeader>
      <CardTitle role="heading" aria-level="2">Managed transition</CardTitle>
      <CardDescription
        >Shared local planning allowances, not actual YTD, a record of fills, or permission to
        trade.</CardDescription
      >
    </CardHeader>
    <CardContent class="grid gap-3">
      <ApiActionError :error="state.readError" title="Transition status unavailable" />
      <ApiActionError :error="state.writeError" title="Transition change not confirmed" />
      <p v-if="state.writeError" role="status" class="m-0 text-sm">
        Review the refreshed transition state before taking another action. No request was retried.
      </p>
      <p class="m-0 text-sm" role="status">
        <template v-if="state.writing">Saving transition change…</template>
        <template v-else-if="state.loading">Checking transition status…</template>
        <template v-else-if="!state.ready">Current transition state is not confirmed.</template>
        <template v-else>
          Status: {{ value?.status === 'not_started' ? 'Not started' : value?.status
          }}<template v-if="value?.provisional">
            · Tax year {{ value.provisional.budget.tax_year }}</template
          >.</template
        >
      </p>
      <p v-if="evidenceBlock" role="status" class="m-0 text-sm">{{ evidenceBlock }}</p>
      <Button
        v-if="evidenceBlock"
        type="button"
        variant="outline"
        class="justify-self-start"
        name="refresh-transition-evidence"
        :disabled="
          state.loading ||
          state.writing ||
          store.actionState.loadPortfolio.pending ||
          store.actionState.syncPortfolio.pending ||
          store.actionState.savePolicy.pending
        "
        @click="store.refreshTransitionEvidence"
        >Refresh local evidence</Button
      >
      <Alert v-if="rollover || changed" variant="warning">
        <AlertDescription>
          {{
            rollover
              ? 'The Eastern tax year changed.'
              : 'The saved tax facts no longer match the opening reference.'
          }}
          Finish this transition, review and update actual YTD and tax assumptions in Policy, then
          explicitly start a new transition. Allowances do not reset automatically.
        </AlertDescription>
      </Alert>
      <template v-if="value?.tax_facts_locked">
        <p class="m-0 text-sm">
          Actual YTD, rates, carryforwards and deduction assumptions stay locked, even while paused.
          Allocation, ETF preferences, harvest thresholds and ceilings remain editable. Finish first
          to edit tax facts.
        </p>
        <p v-if="value.provisional" class="m-0 text-sm text-muted-foreground">
          Opening ordinary deduction cap:
          {{ transitionUsd(value.provisional.budget.opening.tax.ordinary_deduction_usd) }} ·
          retained-loss credit factor:
          {{ rate(value.provisional.budget.opening.tax.retained_loss_discount) }}.
        </p>
        <div class="flex flex-wrap gap-2">
          <Button
            v-if="value.status === 'active'"
            type="button"
            variant="outline"
            :disabled="busy"
            @click="change('pause', value.revision)"
            >Pause transition</Button
          >
          <Button
            v-if="value.status === 'paused'"
            type="button"
            variant="outline"
            :disabled="busy || rollover || changed"
            @click="change('resume', value.revision)"
            >Resume transition</Button
          >
          <AlertDialog
            :open="finishRevision !== null"
            @update:open="
              (open) => {
                finishRevision = open ? (value?.revision ?? null) : null;
              }
            "
          >
            <AlertDialogTrigger as-child>
              <Button type="button" variant="outline" :disabled="busy">Finish transition</Button>
            </AlertDialogTrigger>
            <AlertDialogContent>
              <AlertDialogTitle>Finish managed transition?</AlertDialogTitle>
              <AlertDialogDescription
                >This ends this transition and unlocks tax settings. Nothing is posted to actual
                YTD. Review and update actual YTD and tax assumptions before starting again with new
                allowances.</AlertDialogDescription
              >
              <div class="flex flex-wrap justify-end gap-2">
                <AlertDialogCancel as-child
                  ><Button type="button" variant="outline"
                    >Keep transition</Button
                  ></AlertDialogCancel
                >
                <Button
                  type="button"
                  variant="destructive"
                  :disabled="busy || finishRevision !== value.revision"
                  @click="finish"
                  >Finish and unlock tax settings</Button
                >
              </div>
            </AlertDialogContent>
          </AlertDialog>
        </div>
      </template>
      <template v-else-if="state.ready && value">
        <p class="m-0 text-sm">
          {{
            value.status === 'finished'
              ? 'Review and update actual YTD before a new start. The prior estimates are not carried into actual YTD.'
              : 'Review your saved actual YTD and tax assumptions before starting.'
          }}
          A complete synced portfolio and current saved policy are required. Starting does not sync
          or solve.
        </p>
        <template v-if="policy">
          <dl class="m-0 grid gap-2 text-sm sm:grid-cols-2">
            <div>
              <dt>Saved actual YTD · ST / LT</dt>
              <dd class="m-0">
                {{ transitionUsd(policy.settings.ytd_realized_st_usd) }} /
                {{ transitionUsd(policy.settings.ytd_realized_lt_usd) }}
              </dd>
            </div>
            <div>
              <dt>Marginal rates · ST / LT</dt>
              <dd class="m-0">
                {{ rate(policy.settings.short_term_tax_rate) }} /
                {{ rate(policy.settings.long_term_tax_rate) }}
              </dd>
            </div>
            <div>
              <dt>Loss carryforwards · ST / LT</dt>
              <dd class="m-0">
                {{ transitionUsd(policy.settings.st_loss_carryforward_usd) }} /
                {{ transitionUsd(policy.settings.lt_loss_carryforward_usd) }}
              </dd>
            </div>
            <div>
              <dt>Opening gross gains / added tax ceilings</dt>
              <dd class="m-0">
                {{ transitionUsd(policy.settings.gain_budget_usd, 'Uncapped') }} /
                {{ transitionUsd(policy.settings.max_incremental_tax_cost_usd, 'Uncapped') }}
              </dd>
            </div>
            <div>
              <dt>Retained-loss credit cap</dt>
              <dd class="m-0">{{ transitionUsd(policy.settings.target_retained_net_loss_usd) }}</dd>
            </div>
          </dl>
          <p class="m-0 text-sm text-muted-foreground">
            The modeled ordinary deduction cap and discounted carryforward assumptions in Tax &amp;
            Transition Settings are also frozen.
          </p>
          <p v-if="startBlock && startBlock !== evidenceBlock" class="m-0 text-sm" role="status">
            {{ startBlock }}
          </p>
          <Field orientation="horizontal">
            <Checkbox :id="reviewId" v-model="reviewed" :disabled="!canStart" />
            <FieldLabel :for="reviewId"
              >I reviewed saved actual YTD, tax assumptions and opening ceilings for
              {{ taxYear }} (Eastern).</FieldLabel
            >
          </Field>
          <Button
            type="button"
            class="justify-self-start"
            :disabled="!canStart || !reviewed"
            @click="startReviewed"
            >Start managed transition</Button
          >
        </template>
      </template>
      <template v-if="budget">
        <p v-if="value?.status === 'finished'" class="m-0 text-sm font-medium">
          Finished transition · historical estimates
        </p>
        <TransitionBudgetTable :budget="budget" />
      </template>
    </CardContent>
  </Card>
</template>
