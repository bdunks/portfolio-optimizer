import { describe, expect, it } from 'vitest';
import { isWashSalesTransactionKind, WASH_SALES_TRANSACTION_KINDS } from './wash-sales-filters';

describe('wash-sales filters', () => {
  it('keeps accepted transaction-kind choices and validates each', () => {
    expect(WASH_SALES_TRANSACTION_KINDS).toEqual(['BUY', 'SELL', 'DIVIDEND', 'OTHER']);
    for (const transactionKind of WASH_SALES_TRANSACTION_KINDS) {
      expect(isWashSalesTransactionKind(transactionKind)).toBe(true);
    }
  });

  it('rejects invalid filter values without coercion', () => {
    expect(isWashSalesTransactionKind('WASH')).toBe(false);
    expect(isWashSalesTransactionKind('')).toBe(false);
    expect(isWashSalesTransactionKind('buy')).toBe(false);
  });
});
