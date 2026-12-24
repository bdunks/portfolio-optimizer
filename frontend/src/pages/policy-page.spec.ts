import { createSSRApp } from 'vue';
import { renderToString } from '@vue/server-renderer';
import { expect, it, vi } from 'vitest';
import type {
  CurrentSleeveResponse,
  PolicyDocument,
  PolicySettingsResponse,
  StockExitLimits,
} from '@/types/api';
import { policyDocumentToForm } from './policy-form';
import PolicyPage from './PolicyPage.vue';

const storeRef = vi.hoisted(() => ({ current: null as Record<string, unknown> | null }));

vi.mock('@/stores/workspace-store', () => ({
  useWorkspaceStore: () => storeRef.current,
}));
vi.mock('@/components/ResourceFreshnessNotice.vue', () => ({ default: { render: () => null } }));
vi.mock('@/components/WorkspacePageHeader.vue', () => ({ default: { render: () => null } }));

function policyWorkspace() {
  const settings: PolicySettingsResponse = {
    short_term_tax_rate: '0.30',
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
        etfs: ['ITOT'],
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
  const workspace = {
    transition: {
      state: {
        value: null,
        ready: true,
        loading: false,
        writing: false,
        readError: null,
        writeError: null,
      },
      isBusy: () => false,
      startBlockReason: () => null,
      evidenceBlockReason: () => null,
      currentBudget: () => null,
    },
    policy: {
      policy,
      defaults: policy,
      stock_exit_limits: undefined as StockExitLimits | undefined,
    },
    activePolicy: { id: 'policy-revision', ...policy },
    policyEditor: editor,
    health: { status: 'ok', schema_ready: true },
    portfolio: {
      status: 'ready',
      sync: { complete: true, omitted_tickers: [] as string[] },
      unpriced_tickers: [] as string[],
      unassigned_tickers: [] as string[],
      current_sleeves: [
        {
          sleeve_key: 'current',
          display_name: 'Current sleeve',
          market_value_usd: '550.00',
          weight_pct: '55.00',
          target_pct: '50.00',
          target_gap_pp: '5.00',
          lower_pct: '45.00',
          upper_pct: '55.00',
          outside_band_usd: '0E-12',
        },
        {
          sleeve_key: 'proposed',
          display_name: 'Proposed sleeve',
          market_value_usd: '449.99999999999',
          weight_pct: '44.999999999999',
          target_pct: '50.00',
          target_gap_pp: '-5.000000000001',
          lower_pct: '45.00',
          upper_pct: '55.00',
          outside_band_usd: '-1E-11',
        },
      ] as CurrentSleeveResponse[],
      allocation: { current: { sleeve_weights_pct: { current: '7.00', proposed: '7.00' } } },
    },
    workspaceResourceLoadPending: false,
    resourceFreshness: {
      health: { status: 'fresh' },
      portfolio: { status: 'fresh' },
      policy: { status: 'fresh' },
      washSales: { status: 'fresh' },
    },
    washSales: {
      current_restrictions: [
        {
          ticker: ' itot ',
          loss_sale_date: '2026-12-08',
          next_eligible_purchase_date: '2027-01-08',
          trigger: 'synthetic loss sale',
          source: 'synthetic test',
          validation: 'fixture',
        },
      ],
      proposed_restrictions: [{ ticker: 'PROPOSED_ONLY' }],
    },
    actionState: {
      loadPortfolio: { pending: false, error: null },
      loadHealth: { pending: false, error: null },
      savePolicy: { pending: false, error: null },
      syncPortfolio: { pending: false, error: null },
      loadWashSales: { pending: false, error: null },
      refreshPrices: { pending: false },
    },
  };

  storeRef.current = workspace;
  return { workspace, draft: editor.state.form };
}

async function renderPolicy(): Promise<string> {
  const app = createSSRApp(PolicyPage);
  app.component('RouterLink', { template: '<a><slot /></a>' });
  return renderToString(app);
}

it('uses the field labels in the limits correction summary', async () => {
  const { workspace, draft } = policyWorkspace();
  workspace.policyEditor.state.dirty = true;
  draft.settings.gain_budget_usd = 'invalid';
  draft.settings.max_incremental_tax_cost_usd = 'invalid';
  const html = await renderPolicy();
  expect(html).toContain('Gross gains allowed: Enter a dollar amount or leave blank for no limit.');
  expect(html).toContain('Maximum added tax: Enter a dollar amount or leave blank for no limit.');
});

it('describes returned stock exit terms without assuming missing terms or a valid comparison', async () => {
  const { workspace, draft } = policyWorkspace();
  draft.settings.stock_exit = 'full';
  workspace.policy.stock_exit_limits = {
    benchmark: 'IVV',
    ticker_warning_pp: '1.5',
    sector_warning_pp: '2.25',
    extra_retirement_usd: '1734.25',
  };
  const html = await renderPolicy();
  expect(html).toContain('$1,734.25 more stock than the best validated no-gain plan');
  expect(html).toContain('1.5 pp per stock or 2.25 pp per sector');
  expect(html).toContain('No valid comparison means no stock sales at a gain.');
  workspace.policy.stock_exit_limits = { benchmark: 'IVV' };
  const incomplete = await renderPolicy();
  expect(incomplete).toContain('The minimum extra stock retirement is unavailable.');
  expect(incomplete).toContain('Benchmark or warning thresholds unavailable.');
  expect(incomplete).not.toContain('$1,000.00');
});
it('marks only fresh current wash restrictions on the corresponding ranked ticker', async () => {
  const { workspace } = policyWorkspace();
  const html = await renderPolicy();
  expect(html).toContain('ITOT restricted');
  expect(html).not.toContain('PROPOSED_ONLY restricted');

  workspace.resourceFreshness.washSales.status = 'stale';
  const stale = await renderPolicy();
  expect(stale).not.toContain('ITOT restricted');
  expect(stale).toContain('Wash-sale restrictions are unavailable.');
});

it('distinguishes a fresh empty restriction list from wash clearance', async () => {
  const { workspace } = policyWorkspace();
  workspace.washSales.current_restrictions = [];
  expect(await renderPolicy()).toContain('incomplete history does not establish clearance.');
});

function displayedStatuses(html: string): string[] {
  return Array.from(
    html.matchAll(/Range status: <\/span>(Above|Below|Within|Edited|—)/g),
    ([, status]) => status!,
  );
}

it('reports exact signed saved departures even when the displayed weights land on the boundaries', async () => {
  const { workspace, draft } = policyWorkspace();
  workspace.portfolio.sync.omitted_tickers = ['OMIT'];
  workspace.portfolio.unassigned_tickers = ['UNMAPPED'];
  let html = await renderPolicy();
  expect(html).toContain('55.00%');
  expect(html).toContain('45.00%');
  expect(html).not.toContain('7.00%');
  expect(html).toContain('45.00–55.00%');
  expect(html).toContain('Current allocation excludes these holdings.');
  expect(html).toContain('Holdings without a sleeve in the saved policy: UNMAPPED.');
  expect(displayedStatuses(html)).toEqual(['Within', 'Below']);

  workspace.portfolio.current_sleeves[0]!.outside_band_usd = '1E-11';
  draft.sleeves[0]!.display_name = 'Renamed';
  draft.sleeves[0]!.sort_order = 3;
  html = await renderPolicy();
  expect(displayedStatuses(html)).toEqual(['Below', 'Above']);
  expect(html).toContain('Renamed');

  draft.sleeves[0]!.drift_band_pp = '5.00000000000000000001';
  html = await renderPolicy();
  expect(displayedStatuses(html)).toEqual(['Below', 'Edited']);
  expect(html).toContain('44.99999999999999999999–55.00000000000000000001%');
  expect(html).toContain('55.00%');
});

it.each([
  [
    'membership',
    'Current weights are unavailable until the new assignments are saved and checked.',
  ],
  ['role', 'Current weights are unavailable until the new assignments are saved and checked.'],
  ['stale', 'Unavailable'],
  ['unpriced', 'Current weights need prices for NOQUOTE.'],
])(
  'withholds weights and saved-range assessments when %s evidence is unusable',
  async (scenario, message) => {
    const { workspace, draft } = policyWorkspace();
    if (scenario === 'membership') draft.sleeves[0]!.etfs.push('NEW_ETF');
    if (scenario === 'role') {
      draft.sleeves[0]!.is_direct_index_container = true;
      draft.sleeves[1]!.is_direct_index_container = false;
    }
    if (scenario === 'stale') workspace.resourceFreshness.portfolio.status = 'stale';
    if (scenario === 'unpriced') workspace.portfolio.unpriced_tickers = ['NOQUOTE'];
    const html = await renderPolicy();
    expect(html).toContain(message);
    expect(html.match(/Current<\/span>\s*<span[^>]*>Unavailable<\/span>/g)).toHaveLength(2);
    expect(displayedStatuses(html)).toEqual(['—', '—']);
  },
);
