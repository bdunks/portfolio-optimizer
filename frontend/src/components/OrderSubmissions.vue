<template>
  <div class="grid gap-2 border-t py-2" role="region" aria-labelledby="app-submissions-title">
    <div class="flex flex-wrap items-center justify-between gap-2">
      <h3 id="app-submissions-title" class="m-0 font-semibold">App order submissions</h3>
      <Button
        size="sm"
        variant="outline"
        :disabled="store.loadingSubmissions || store.deletingReservation || store.linkingReceipt"
        @click="store.loadSubmissions()"
      >
        Refresh submissions
      </Button>
    </div>
    <p class="m-0 text-muted-foreground">
      Local records and last known evidence, separate from Activity filters and deletion. If a
      restored backup may omit recent orders, verify at E*TRADE before relying on this list.
    </p>
    <ApiActionError
      :error="store.submissionsError"
      title="Local submission records could not be refreshed"
      recovery="Use Refresh submissions to retry the local read. Any previously loaded records are kept below."
    />
    <ApiActionError
      :error="store.deletionError"
      title="Reservation deletion not confirmed"
      recovery="Check the refreshed list and verify the attempt at E*TRADE."
    />
    <ApiActionError
      :error="store.linkError"
      title="Receipt link not confirmed"
      recovery="Verify the original placement receipt and check status again."
    />
    <p v-if="store.linkingReceipt" role="status">
      Checking the broker order and linking the receipt…
    </p>
    <p v-if="store.deletingReservation" role="status">Deleting local reservation…</p>
    <p v-if="store.loadingSubmissions" role="status" class="m-0 text-muted-foreground">
      Reading local submission records…
    </p>
    <p v-else-if="store.submissions?.length === 0 && !store.submissionsError" class="m-0">
      No local submissions recorded.
    </p>
    <template v-if="ordered.length">
      <p class="m-0 text-muted-foreground">
        Check status reads orders and individual fills for fully executed app sales. It updates the
        active transition budget, not saved YTD or settlement. A missing order is not cancelled. To
        cancel, use E*TRADE. Transaction checks below are optional.
      </p>
      <ol class="m-0 grid list-none divide-y border-y p-0">
        <li
          v-for="order in ordered"
          :key="
            JSON.stringify([order.run_id, order.basket_revision, order.leg_id, order.claimed_at])
          "
          class="grid gap-1 py-2"
        >
          <h4 class="m-0 font-semibold tabular-nums">
            {{ order.side }} {{ order.ticker }} · {{ order.shares }} shares
          </h4>
          <p class="m-0" :class="{ 'font-semibold text-negative': order.broker_order_id === null }">
            {{ order.status }}
          </p>
          <p v-if="unresolved(order)" class="m-0">
            No verified broker order ID. Inspect E*TRADE before taking any further action; a similar
            order is not proof of a match.
            <span v-if="!order.can_delete_reservation">
              Refresh after submission finishes and the three-minute preview expires to review
              recovery options.
            </span>
          </p>
          <dl class="m-0 grid gap-x-4 gap-y-1 tabular-nums sm:grid-cols-2">
            <div>
              <dt class="text-xs text-muted-foreground">Recorded attempt</dt>
              <dd class="m-0">{{ formatEasternInstant(order.claimed_at, 'second') }}</dd>
            </div>
            <div v-if="order.broker_order_id !== null">
              <dt class="text-xs text-muted-foreground">Verified broker order ID</dt>
              <dd class="m-0 font-mono">{{ order.broker_order_id }}</dd>
            </div>
            <div v-if="order.receipt_at !== null">
              <dt class="text-xs text-muted-foreground">Receipt recorded</dt>
              <dd class="m-0">{{ formatEasternInstant(order.receipt_at, 'second') }}</dd>
            </div>
            <div>
              <dt class="text-xs text-muted-foreground">Last verified status observation</dt>
              <dd class="m-0">
                {{
                  order.observed_at
                    ? formatEasternInstant(order.observed_at, 'second')
                    : 'Not yet observed'
                }}
              </dd>
            </div>
            <div>
              <dt class="text-xs text-muted-foreground">Reported cumulative fill</dt>
              <dd class="m-0">
                {{
                  order.filled === null ? 'Unknown' : `${order.filled} of ${order.shares} shares`
                }}
              </dd>
            </div>
            <template v-if="order.sale_accounting">
              <div>
                <dt class="text-xs text-muted-foreground">
                  Verified sale shares counted in budget
                </dt>
                <dd class="m-0">{{ order.sale_accounting.accounted_shares }}</dd>
              </div>
              <div>
                <dt class="text-xs text-muted-foreground">
                  Verified gross gain / net gain or loss
                </dt>
                <dd class="m-0">
                  {{ transitionUsd(order.sale_accounting.verified_gross_gain_usd) }} /
                  {{ transitionUsd(order.sale_accounting.verified_net_gain_usd) }}
                </dd>
              </div>
              <div>
                <dt class="text-xs text-muted-foreground">Outstanding estimated gain hold</dt>
                <dd class="m-0">
                  {{ transitionUsd(order.sale_accounting.outstanding_gain_hold_usd) }}
                </dd>
              </div>
            </template>
          </dl>
          <ul v-if="order.notices.length" class="m-0 list-disc ps-5">
            <li v-for="(notice, noticeIndex) in order.notices" :key="noticeIndex">{{ notice }}</li>
          </ul>
          <template v-if="order.can_delete_reservation">
            <p class="m-0">
              If placed, use Check status above to find the original receipt. Never delete a placed
              order.
            </p>
            <AlertDialog v-for="candidate in receiptCandidates(order)" :key="candidate.id">
              <AlertDialogTrigger as-child>
                <Button
                  variant="outline"
                  size="sm"
                  class="justify-self-start"
                  :disabled="store.busy || store.loadingSubmissions || !!store.submissionsError"
                >
                  Link receipt · Order {{ candidate.id }}
                </Button>
              </AlertDialogTrigger>
              <AlertDialogContent>
                <AlertDialogTitle class="text-lg font-semibold"
                  >Link E*TRADE order {{ candidate.id }}?</AlertDialogTitle
                >
                <AlertDialogDescription>
                  {{ order.side }} {{ order.ticker }} · {{ order.shares }} shares · Attempt
                  {{ formatEasternInstant(order.claimed_at, 'second') }}. Confirm the order ID and
                  placement time {{ formatEasternInstant(candidate.placedAt, 'second') }} ({{
                    Date.parse(candidate.placedAt)
                  }}
                  ms) against the original placement receipt. This permanently links the local
                  attempt after rechecking E*TRADE. It does not submit an order. Use Check status
                  again to reconcile fills.
                </AlertDialogDescription>
                <div class="flex flex-wrap justify-end gap-2">
                  <AlertDialogCancel as-child
                    ><Button variant="outline">Cancel</Button></AlertDialogCancel
                  >
                  <AlertDialogAction as-child>
                    <Button
                      :disabled="store.busy || store.loadingSubmissions || !!store.submissionsError"
                      @click="store.linkReceipt(order, candidate.id, candidate.placedAt)"
                      >Verified receipt — link</Button
                    >
                  </AlertDialogAction>
                </div>
              </AlertDialogContent>
            </AlertDialog>
          </template>
          <AlertDialog v-if="order.can_delete_reservation">
            <AlertDialogTrigger as-child>
              <Button
                variant="outline"
                size="sm"
                class="justify-self-start"
                :disabled="store.busy || store.loadingSubmissions || !!store.submissionsError"
                >Delete reservation</Button
              >
            </AlertDialogTrigger>
            <AlertDialogContent>
              <AlertDialogTitle class="text-lg font-semibold">
                Delete the {{ order.side }} {{ order.ticker }} reservation?
              </AlertDialogTitle>
              <AlertDialogDescription>
                {{ order.shares }} shares · {{ formatEasternInstant(order.claimed_at, 'second') }}.
                Confirm only if you verified at E*TRADE that this order was never placed. A missing
                receipt is not proof. This permanently removes the local submission and releases its
                holds. It does not cancel an order at E*TRADE.
              </AlertDialogDescription>
              <div class="flex flex-wrap justify-end gap-2">
                <AlertDialogCancel as-child>
                  <Button variant="outline">Keep reservation</Button>
                </AlertDialogCancel>
                <AlertDialogAction as-child>
                  <Button
                    variant="destructive"
                    :disabled="store.busy || store.loadingSubmissions || !!store.submissionsError"
                    @click="store.deleteReservation(order)"
                    >Verified not placed — delete</Button
                  >
                </AlertDialogAction>
              </div>
            </AlertDialogContent>
          </AlertDialog>
        </li>
      </ol>
    </template>
  </div>
</template>

<script setup lang="ts">
import { computed } from 'vue';
import { AlertDialogAction } from 'reka-ui';
import {
  AlertDialog,
  AlertDialogCancel,
  AlertDialogContent,
  AlertDialogDescription,
  AlertDialogTitle,
  AlertDialogTrigger,
} from '@/components/ui/alert-dialog';
import ApiActionError from '@/components/ApiActionError.vue';
import { Button } from '@/components/ui/button';
import { useOrderInspection } from '@/stores/order-inspection';
import { formatEasternInstant } from '@/utils/date-display';
import type { OrderSubmission } from '@/types/api';
import { transitionUsd } from '@/utils/transition-display';

const store = useOrderInspection();
function receiptCandidates(attempt: OrderSubmission) {
  if (store.error) return [];
  const claimed = Date.parse(attempt.claimed_at);
  return (store.latest?.orders ?? []).flatMap((order) => {
    const detail = order.details[0];
    const leg = detail?.legs[0];
    if (
      order.order_type !== 'EQ' ||
      order.details.length !== 1 ||
      !detail?.placed_at ||
      detail.legs.length !== 1 ||
      leg?.security_type !== 'EQ' ||
      leg.action !== attempt.side ||
      leg.symbol !== attempt.ticker ||
      leg.ordered !== attempt.shares ||
      Date.parse(detail.placed_at) < claimed ||
      Date.parse(detail.placed_at) > claimed + 180000 ||
      store.submissions?.some((row) => row.broker_order_id === order.order_id)
    )
      return [];
    return [{ id: order.order_id, placedAt: detail.placed_at }];
  });
}
function unresolved(order: OrderSubmission) {
  return (
    order.broker_order_id === null &&
    order.rejection_code == null &&
    order.rejection_message == null
  );
}
const ordered = computed(() =>
  (store.submissions ?? []).toSorted(
    (left, right) => Number(unresolved(right)) - Number(unresolved(left)),
  ),
);
</script>
