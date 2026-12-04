<script setup lang="ts">
import { Badge } from '@/components/ui/badge';
import { Checkbox } from '@/components/ui/checkbox';
import { Field, FieldLabel } from '@/components/ui/field';
import {
  Table,
  TableBody,
  TableCaption,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from '@/components/ui/table';
import BrokerLotIdentity from '@/components/BrokerLotIdentity.vue';
import type { LotResponse } from '@/types/api';
import { formatPercent, formatUsd } from '@/utils/display-values';
import { isNegativeExactUsd, isZeroExactUsd } from '@/utils/exact-usd';

const props = defineProps<{
  ticker: string;
  lots: LotResponse[];
  requestedLotIds: ReadonlySet<string>;
  confirmedSellLotIds: ReadonlySet<string>;
  canChangeIntent: boolean;
  sourceGeneration: number | null;
}>();

const emit = defineEmits<{
  intentChange: [
    change: {
      brokerLotId: string;
      ticker: string;
      sourceGeneration: number | null;
      requested: boolean;
    },
  ];
}>();

function financialReviewLabel(value: string | null, positionValueMarkEstimated: boolean): string {
  if (positionValueMarkEstimated) return 'Position-value estimate · not a tax decision';
  const isLoss = isNegativeExactUsd(value);
  if (isLoss === true) return 'Loss opportunity · eligibility unknown';
  if (isLoss === false && isZeroExactUsd(value) === false) {
    return 'Appreciated-lot review · not authorized';
  }
  if (isLoss === false) return 'No unrealized gain or loss';
  return 'Financial review unavailable';
}

function financialReviewTone(value: string | null, positionValueMarkEstimated: boolean): string {
  if (positionValueMarkEstimated) return 'text-muted-foreground';
  const isLoss = isNegativeExactUsd(value);
  if (isLoss === true) return 'text-negative';
  return isLoss === false && isZeroExactUsd(value) === false ? 'text-positive' : 'text-foreground';
}

function qualityFlagLabel(flag: string): string {
  if (flag === 'lot_unit_basis_approximate') return 'Unit basis approximate';
  if (flag === 'position_value_mark_estimated') return 'Position-value mark estimate';
  return flag;
}
function changeLotIntent(lot: LotResponse, requested: boolean | 'indeterminate'): void {
  if (
    !props.canChangeIntent ||
    typeof requested !== 'boolean' ||
    requested === props.requestedLotIds.has(lot.broker_lot_id)
  ) {
    return;
  }

  emit('intentChange', {
    brokerLotId: lot.broker_lot_id,
    ticker: lot.ticker,
    sourceGeneration: props.sourceGeneration,
    requested,
  });
}
</script>

<template>
  <Table class="tax-lot-table min-w-[1150px] border-collapse tabular-nums">
    <TableCaption class="m-0! sr-only">Tax lots for {{ ticker }}</TableCaption>
    <TableHeader>
      <TableRow>
        <TableHead scope="col">Intent</TableHead>
        <TableHead scope="col">Broker lot ID</TableHead>
        <TableHead scope="col">Acquired</TableHead>
        <TableHead scope="col">Remaining / available shares</TableHead>
        <TableHead scope="col">Adjusted basis (unit / total)</TableHead>
        <TableHead scope="col">Current price</TableHead>
        <TableHead scope="col">Unrealized P/L (USD / %)</TableHead>
        <TableHead scope="col">Term</TableHead>
        <TableHead scope="col">Sleeve</TableHead>
        <TableHead scope="col">Quality and cleanup flags</TableHead>
      </TableRow>
    </TableHeader>
    <TableBody>
      <TableRow v-for="lot in lots" :key="lot.broker_lot_id" class="even:bg-muted/20">
        <TableCell class="whitespace-normal">
          <Field orientation="horizontal" class="items-center gap-2">
            <Checkbox
              :id="`request-${lot.broker_lot_id}`"
              :model-value="requestedLotIds.has(lot.broker_lot_id)"
              :disabled="!canChangeIntent"
              :aria-label="`Request ${lot.ticker} lot ${lot.broker_lot_id}`"
              @update:model-value="changeLotIntent(lot, $event)"
            />
            <FieldLabel :for="`request-${lot.broker_lot_id}`" class="m-0! text-sm">
              {{ requestedLotIds.has(lot.broker_lot_id) ? 'Requested' : 'Request' }}
            </FieldLabel>
          </Field>
          <p
            v-if="confirmedSellLotIds.has(lot.broker_lot_id)"
            class="mb-0! mt-2! text-xs text-muted-foreground"
          >
            Backend-confirmed selected SELL lot in the loaded run
          </p>
        </TableCell>
        <TableHead scope="row" class="whitespace-normal">
          <BrokerLotIdentity :broker-lot-id="lot.broker_lot_id" />
        </TableHead>
        <TableCell>{{ lot.acquired_date }}</TableCell>
        <TableCell class="whitespace-normal">
          <span class="block">{{ lot.remaining_shares }} / {{ lot.available_shares }}</span>
          <span class="mt-1! block text-xs text-muted-foreground">
            Whole available {{ lot.whole_shares_available }} · fractional
            {{ lot.fractional_shares }}
          </span>
        </TableCell>
        <TableCell class="whitespace-normal">
          <span class="block"
            >{{ formatUsd(lot.adjusted_unit_basis_usd) }} /
            {{ formatUsd(lot.adjusted_total_basis_usd) }}</span
          >
        </TableCell>
        <TableCell>{{ formatUsd(lot.current_price_usd) }}</TableCell>
        <TableCell class="whitespace-normal">
          <span
            class="block font-semibold"
            :class="
              financialReviewTone(
                lot.unrealized_pl_usd,
                lot.quality_flags.includes('position_value_mark_estimated'),
              )
            "
            >{{ formatUsd(lot.unrealized_pl_usd) }} /
            {{ formatPercent(lot.unrealized_pl_pct) }}</span
          >
          <span class="mt-1! block text-xs text-muted-foreground">
            {{
              financialReviewLabel(
                lot.unrealized_pl_usd,
                lot.quality_flags.includes('position_value_mark_estimated'),
              )
            }}
          </span>
        </TableCell>
        <TableCell class="whitespace-normal">
          <div class="flex flex-wrap gap-1">
            <Badge v-if="lot.asset_type === 'UNCLASSIFIED'" variant="secondary">Unclassified</Badge>
            <Badge :variant="lot.term === 'ST' ? 'info' : 'outline'">{{ lot.term }}</Badge>
          </div>
        </TableCell>
        <TableCell class="whitespace-normal">
          <span class="block">{{ lot.sleeve_key ?? 'Unassigned' }}</span>
          <span class="mt-1! block text-xs text-muted-foreground">
            Sub-sleeve {{ lot.sub_sleeve_key ?? 'Unassigned' }}
          </span>
        </TableCell>
        <TableCell class="whitespace-normal">
          <div v-if="lot.quality_flags.length" class="flex flex-wrap gap-1">
            <Badge
              v-for="(flag, index) in lot.quality_flags"
              :key="`${flag}-${index}`"
              variant="secondary"
              >{{ qualityFlagLabel(flag) }}</Badge
            >
          </div>
          <ul
            v-if="
              lot.small_lot_cleanup_candidate ||
              lot.position_cleanup_candidate ||
              lot.fractional_cleanup_unsupported
            "
            class="mb-0! mt-2! list-disc pl-4 text-sm"
          >
            <li v-if="lot.small_lot_cleanup_candidate">Small-lot cleanup candidate</li>
            <li v-if="lot.position_cleanup_candidate">Only lot in position</li>
            <li v-if="lot.fractional_cleanup_unsupported">
              Fractional cleanup unsupported; not executable
            </li>
          </ul>
          <p
            v-if="
              !lot.quality_flags.length &&
              !lot.small_lot_cleanup_candidate &&
              !lot.position_cleanup_candidate &&
              !lot.fractional_cleanup_unsupported
            "
            class="mb-0! text-sm"
          >
            No quality or cleanup flags reported
          </p>
          <p class="mb-0! mt-2! text-xs text-muted-foreground">
            {{ lot.source }} · as of {{ lot.as_of }}
          </p>
        </TableCell>
      </TableRow>
    </TableBody>
  </Table>
</template>
