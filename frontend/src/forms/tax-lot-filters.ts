import type { LotQuery } from '@/services/api';

export const TAX_LOT_PAGE_LIMITS = [50, 100, 250, 500] as const;

export const TAX_LOT_SORT_FIELDS = [
  'ticker',
  'broker_lot_id',
  'acquired_date',
  'remaining_shares',
  'available_shares',
  'adjusted_unit_basis_usd',
  'adjusted_total_basis_usd',
  'current_price_usd',
  'unrealized_pl_usd',
  'unrealized_pl_pct',
  'term',
  'sleeve_key',
  'sub_sleeve_key',
] as const satisfies readonly NonNullable<LotQuery['sort_by']>[];

export type TaxLotFilterValues = {
  search: string;
  term: '' | 'ST' | 'LT';
  fractional: '' | 'true' | 'false';
  limit: (typeof TAX_LOT_PAGE_LIMITS)[number];
  sortBy: (typeof TAX_LOT_SORT_FIELDS)[number];
  sortDirection: 'asc' | 'desc';
};

export function isTaxLotPageLimit(value: unknown): value is TaxLotFilterValues['limit'] {
  return TAX_LOT_PAGE_LIMITS.some((limit) => limit === value);
}

export function isTaxLotSortField(value: string): value is TaxLotFilterValues['sortBy'] {
  return TAX_LOT_SORT_FIELDS.some((field) => field === value);
}

export function taxLotFilterDefaults(filters: LotQuery): TaxLotFilterValues {
  return {
    search: filters.search ?? '',
    term: filters.term === 'ST' || filters.term === 'LT' ? filters.term : '',
    fractional:
      filters.fractional === undefined || filters.fractional === null
        ? ''
        : String(filters.fractional) === 'true'
          ? 'true'
          : 'false',
    limit: isTaxLotPageLimit(filters.limit) ? filters.limit : 100,
    sortBy: filters.sort_by ?? 'ticker',
    sortDirection: filters.sort_direction ?? 'asc',
  };
}
