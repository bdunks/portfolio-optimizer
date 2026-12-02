import { createSSRApp } from 'vue';
import { renderToString } from '@vue/server-renderer';
import { expect, it, vi } from 'vitest';
import type { PolicyDocument, PolicySettingsResponse } from '@/types/api';
import { policyDocumentToForm } from './policy-form';
import PolicyPage from './PolicyPage.vue';

const storeRef = vi.hoisted(() => ({ current: null as Record<string, unknown> | null }));

vi.mock('@/stores/workspace-store', () => ({
  useWorkspaceStore: () => storeRef.current,
}));
vi.mock('@/components/ResourceFreshnessNotice.vue', () => ({ default: { render: () => null } }));
vi.mock('@/components/WorkspacePageHeader.vue', () => ({ default: { render: () => null } }));
vi.mock('@/components/PolicyReplacementSetsEditor.vue', () => ({
  default: { render: () => null },
}));
vi.mock('@/components/PolicySleevesEditor.vue', () => ({ default: { render: () => null } }));
vi.mock('@/components/PolicyTaxBatchSettings.vue', () => ({ default: { render: () => null } }));

it('marks current wash restrictions without treating proposed restrictions as current', async () => {
  const settings: PolicySettingsResponse = {
    short_term_tax_rate: '0.30',
    us_etf_target_pct: '60.00',
    long_term_tax_rate: '0.15',
    st_loss_carryforward_usd: '0',
    lt_loss_carryforward_usd: '0',
    ytd_realized_st_usd: '0',
    ytd_realized_lt_usd: '0',
    target_retained_net_loss_usd: '0',
    min_tlh_loss_pct: '0',
    min_tlh_loss_usd: '0',
    gain_budget_usd: null,
    max_incremental_tax_cost_usd: null,
    max_sell_tickers_per_batch: 2,
    max_sell_lots_per_batch: 5,
    max_total_orders_per_batch: 5,
    objective_band_weight: '1',
    objective_allocation_weight: '1',
    objective_tax_weight: '1',
    objective_cleanup_weight: '1',
  };
  const policy: PolicyDocument = {
    settings,
    sleeves: [
      {
        sleeve_key: 'current',
        display_name: 'Current sleeve',
        sort_order: 1,
        target_pct: '50.00',
        drift_band_pp: '5.00',
        is_direct_index_container: false,
        is_cash_sleeve: false,
        etfs: ['CURRENT_ONLY'],
      },
      {
        sleeve_key: 'proposed',
        display_name: 'Proposed sleeve',
        sort_order: 2,
        target_pct: '50.00',
        drift_band_pp: '5.00',
        is_direct_index_container: true,
        is_cash_sleeve: false,
        etfs: ['PROPOSED_ONLY'],
      },
    ],
  };
  const editor = {
    state: {
      form: policyDocumentToForm(policy),
      initialized: true,
      dirty: false,
      fieldErrors: [],
    },
    initialize: vi.fn(),
    markDirty: vi.fn(),
    savePolicy: vi.fn(),
  };
  storeRef.current = {
    policy: { policy, defaults: policy },
    activePolicy: { id: 'policy-revision', ...policy },
    policyEditor: editor,
    health: { status: 'ok', schema_ready: true },
    portfolio: null,
    workspaceResourceLoadPending: false,
    resourceFreshness: {
      health: { status: 'fresh' },
      portfolio: { status: 'fresh' },
      policy: { status: 'fresh' },
      washSales: { status: 'fresh' },
    },
    washSales: {
      current_restrictions: [{ ticker: ' current_only ' }],
      proposed_restrictions: [{ ticker: 'PROPOSED_ONLY' }],
    },
    actionState: {
      loadPortfolio: { pending: false, error: null },
      savePolicy: { pending: false, error: null },
      syncPortfolio: { pending: false, error: null },
      loadWashSales: { pending: false, error: null },
    },
  };

  const html = await renderToString(createSSRApp(PolicyPage));
  const rows = [...html.matchAll(/<tr\b[^>]*>([\s\S]*?)<\/tr>/g)].map((match) => match[1] ?? '');
  const currentRow = rows.find((row) => row.includes('CURRENT_ONLY'));
  const proposedRow = rows.find((row) => row.includes('PROPOSED_ONLY'));

  expect(currentRow).toBeDefined();
  expect(currentRow).toContain('Currently wash-sale restricted');
  expect(proposedRow).toBeDefined();
  expect(proposedRow).not.toContain('Currently wash-sale restricted');
  expect(html.match(/Currently wash-sale restricted/g)).toHaveLength(1);
});
