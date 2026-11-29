export const WASH_SALES_TRANSACTION_KINDS = ['BUY', 'SELL', 'DIVIDEND', 'OTHER'] as const;

export type WashSalesTransactionKind = (typeof WASH_SALES_TRANSACTION_KINDS)[number];

export type WashSalesFilterValues = {
  search: string;
  transactionKind: '' | WashSalesTransactionKind;
};

export function isWashSalesTransactionKind(value: string): value is WashSalesTransactionKind {
  return WASH_SALES_TRANSACTION_KINDS.some((kind) => kind === value);
}
