// @vitest-environment jsdom
import { mount } from '@vue/test-utils';
import { nextTick, reactive } from 'vue';
import { describe, expect, it, vi } from 'vitest';
import { createEmptyPolicySettings, type EditablePolicySettings } from '@/pages/policy-form';
import PolicyTaxBatchSettings from './PolicyTaxBatchSettings.vue';
import type { PolicyValidationErrorResponse } from '@/types/api';

function drawerTrigger(wrapper: ReturnType<typeof mount>, key: 'tax' | 'optimizer') {
  return wrapper.get(`button[data-advanced-drawer-trigger="${key}"]`);
}

function fieldInputByLabel(wrapper: ReturnType<typeof mount>, labelText: string) {
  const label = wrapper.findAll('label').find((candidate) => candidate.text().includes(labelText));
  if (!label) throw new Error(`Field label not found: ${labelText}`);
  const id = label.attributes('for');
  if (!id) throw new Error(`Field label missing for attribute: ${labelText}`);
  return wrapper.get(`input[data-slot="input-group-control"][id="${id}"]`);
}

describe('PolicyTaxBatchSettings form', () => {
  it('renders InputGroups, tooltips, TLH inputs, percentage tax rates, and collapsed-by-default drawers', async () => {
    const settings = reactive({
      ...createEmptyPolicySettings(),
      short_term_tax_rate: '0.29',
      long_term_tax_rate: '0.238',
      ordinary_income_deduction_limit_usd: '3000.00',
      carryforward_loss_discount_factor: '0.50',
      min_tlh_loss_pct: '3.0',
      min_tlh_loss_usd: '100.00',
      max_sector_drift_pp: '5.00',
      objective_band_weight: '1.0',
      objective_allocation_weight: '1.0',
      objective_tax_weight: '1.0',
      objective_cleanup_weight: '1.0',
    });
    const wrapper = mount(PolicyTaxBatchSettings, {
      attachTo: document.body,
      props: {
        settings,
        sourceRevisionId: null,
        'onUpdate:settings': (next: EditablePolicySettings) => Object.assign(settings, next),
      },
    });

    // Both drawers start collapsed on initial render.
    const taxTrigger = drawerTrigger(wrapper, 'tax');
    const optimizerTrigger = drawerTrigger(wrapper, 'optimizer');
    expect(taxTrigger.attributes('aria-expanded')).toBe('false');
    expect(optimizerTrigger.attributes('aria-expanded')).toBe('false');
    expect(wrapper.find('input[id$="-ordinary-income-deduction-limit"]').exists()).toBe(false);
    expect(wrapper.find('input[id$="-objective_band_weight"]').exists()).toBe(false);

    // 17 visible inputs outside drawers; 0 comboboxes; max-sector-drift-pp and removed fields stay absent.
    const visibleInputs = wrapper.findAll('input[data-slot="input-group-control"]');
    const selectors = wrapper.findAll('button[role="combobox"]');
    expect(visibleInputs).toHaveLength(17);
    expect(selectors).toHaveLength(0);
    expect(wrapper.find('input[id$="-max-sector-drift-pp"]').exists()).toBe(false);
    for (const removed of [
      'ytd_source',
      'ytd_as_of',
      'budget_period',
      'prefer_etf_buys',
      'allow_gain_sales',
      'permit_etf_harvest',
      'permit_muni_exit',
      'min_buy_order_notional_usd',
      'cash_reserve_usd',
      'estimated_spread_bps',
      'estimated_fee_per_order_usd',
      'objective_trading_cost_weight',
      'objective_turnover_weight',
    ]) {
      expect(wrapper.html()).not.toContain(removed);
    }
    expect(wrapper.text()).not.toContain('ST/LT tax rates use fraction units');
    expect(wrapper.text()).not.toContain('(fraction, nullable)');

    // Every visible input has a matching label, sits inside InputGroup, and has an accessible help button.
    for (const control of visibleInputs) {
      const id = control.attributes('id');
      expect(id).toBeTruthy();
      const label = wrapper
        .findAll('label')
        .find((candidate) => candidate.attributes('for') === id);
      expect(label).toBeDefined();
      const group = control.element.closest('[data-slot="input-group"]');
      expect(group).not.toBeNull();
      const helpBtn = group?.querySelector<HTMLButtonElement>('button[type="button"]');
      expect(helpBtn).not.toBeNull();
      expect(helpBtn?.getAttribute('aria-label')).toBe(`Help for ${label!.text().trim()}`);
    }

    // Percentage tax rates display exact percent values and convert losslessly back to wire fractions.
    const stInput = fieldInputByLabel(wrapper, 'Short-term marginal tax rate');
    const ltInput = fieldInputByLabel(wrapper, 'Long-term marginal tax rate');
    expect((stInput.element as HTMLInputElement).value).toBe('29');
    expect((ltInput.element as HTMLInputElement).value).toBe('23.8');
    const stGroup = stInput.element.closest('[data-slot="input-group"]')!;
    const stPercentText = stGroup.querySelector<HTMLElement>('[data-slot="input-group-text"]')!;
    expect(stPercentText.textContent).toBe('%');
    stPercentText.click();
    expect(document.activeElement).toBe(stInput.element);

    // Tooltip opens on focus/interaction with accessible content.
    const stHelpButton = stInput.element
      .closest('[data-slot="input-group"]')!
      .querySelector<HTMLButtonElement>(
        'button[aria-label^="Help for Short-term marginal tax rate"]',
      )!;
    stHelpButton.focus();
    stHelpButton.dispatchEvent(new FocusEvent('focus', { bubbles: true }));
    await nextTick();
    expect(document.body.textContent).toContain('Combined federal/state/NIIT marginal rate');

    await stInput.setValue('25.00000000000000001');
    expect(settings.short_term_tax_rate).toBe('0.2500000000000000001');
    expect(settings.max_sector_drift_pp).toBe('5.00');

    // TLH materiality thresholds are visible and editable with % and $ addons.
    const minTlhPct = fieldInputByLabel(wrapper, 'Minimum TLH loss (%)');
    const minTlhUsd = fieldInputByLabel(wrapper, 'Minimum TLH loss (USD)');
    expect(minTlhPct.element.closest('[data-slot="input-group"]')?.textContent).toContain('%');
    expect(minTlhUsd.element.closest('[data-slot="input-group"]')?.textContent).toContain('$');
    await minTlhPct.setValue('3.25');
    expect(settings.min_tlh_loss_pct).toBe('3.25');
    await minTlhUsd.setValue('150.00');
    expect(settings.min_tlh_loss_usd).toBe('150.00');
    await fieldInputByLabel(wrapper, 'Incremental realized-gain budget').setValue('');
    expect(settings.gain_budget_usd).toBe('');
    expect(wrapper.text()).toContain('No minimum SELL notional is configured here.');

    // Editing visible fields before expanding drawers preserves hidden drawer values intact.
    expect(settings.ordinary_income_deduction_limit_usd).toBe('3000.00');
    expect(settings.carryforward_loss_discount_factor).toBe('0.50');
    expect(settings.objective_band_weight).toBe('1.0');

    // Expand both drawers -> all 23 inputs present, accurate discount factor copy, values editable & preserved across collapse.
    await taxTrigger.trigger('click');
    await optimizerTrigger.trigger('click');
    await nextTick();
    expect(taxTrigger.attributes('aria-expanded')).toBe('true');
    expect(optimizerTrigger.attributes('aria-expanded')).toBe('true');
    expect(wrapper.findAll('input[data-slot="input-group-control"]')).toHaveLength(23);
    expect(wrapper.text()).toContain('Carryforward loss discount factor (fraction, 0–1)');

    const deductionInput = fieldInputByLabel(wrapper, 'Ordinary-income deduction limit (USD)');
    const discountInput = fieldInputByLabel(wrapper, 'Carryforward loss discount factor');
    const bandWeightInput = fieldInputByLabel(wrapper, 'Band objective weight');
    await deductionInput.setValue('1500.00');
    await discountInput.setValue('0.65');
    await bandWeightInput.setValue('1.25');
    expect(settings.ordinary_income_deduction_limit_usd).toBe('1500.00');
    expect(settings.carryforward_loss_discount_factor).toBe('0.65');
    expect(settings.objective_band_weight).toBe('1.25');

    // Collapse both, edit a visible field, and re-expand -> edited drawer values remain intact.
    await taxTrigger.trigger('click');
    await optimizerTrigger.trigger('click');
    await nextTick();
    expect(taxTrigger.attributes('aria-expanded')).toBe('false');
    expect(optimizerTrigger.attributes('aria-expanded')).toBe('false');

    await minTlhUsd.setValue('175.00');
    expect(settings.ordinary_income_deduction_limit_usd).toBe('1500.00');
    expect(settings.objective_band_weight).toBe('1.25');

    await taxTrigger.trigger('click');
    await optimizerTrigger.trigger('click');
    await nextTick();
    expect(
      (
        fieldInputByLabel(wrapper, 'Ordinary-income deduction limit (USD)')
          .element as HTMLInputElement
      ).value,
    ).toBe('1500.00');
    expect(
      (fieldInputByLabel(wrapper, 'Band objective weight').element as HTMLInputElement).value,
    ).toBe('1.25');
    wrapper.unmount();
  });

  it('preserves active user typing (trailing dots, zeros, negatives, invalid strings) on percentage tax rates', async () => {
    const settings = reactive({
      ...createEmptyPolicySettings(),
      short_term_tax_rate: '0.25',
    });
    const wrapper = mount(PolicyTaxBatchSettings, {
      props: {
        settings,
        sourceRevisionId: 'rev-1',
        'onUpdate:settings': (next: EditablePolicySettings) => Object.assign(settings, next),
      },
    });
    const stInput = fieldInputByLabel(wrapper, 'Short-term marginal tax rate');

    await stInput.setValue('25.');
    expect(settings.short_term_tax_rate).toBe('0.25');
    expect((stInput.element as HTMLInputElement).value).toBe('25.');

    await stInput.setValue('25.0');
    expect(settings.short_term_tax_rate).toBe('0.25');
    expect((stInput.element as HTMLInputElement).value).toBe('25.0');

    await stInput.setValue('25.05');
    expect(settings.short_term_tax_rate).toBe('0.2505');
    expect((stInput.element as HTMLInputElement).value).toBe('25.05');

    await stInput.setValue('0.');
    expect(settings.short_term_tax_rate).toBe('0');
    expect((stInput.element as HTMLInputElement).value).toBe('0.');

    // Negatives convert cleanly to wire so backend validation catches them.
    await stInput.setValue('-5');
    expect(settings.short_term_tax_rate).toBe('-0.05');
    expect((stInput.element as HTMLInputElement).value).toBe('-5');

    // Invalid input stays uncorrupted in input & wire and shows inline syntax error on blur.
    await stInput.setValue('not-valid');
    await stInput.trigger('blur');
    expect(settings.short_term_tax_rate).toBe('not-valid');
    expect((stInput.element as HTMLInputElement).value).toBe('not-valid');
    expect(stInput.attributes('aria-invalid')).toBe('true');
    expect(wrapper.get('[id$="-short-term-tax-rate-error"]').text()).toContain(
      'exact decimal string',
    );

    // Clearing a non-blank rate resets wire to null.
    await stInput.setValue('');
    expect(settings.short_term_tax_rate).toBeNull();
    expect((stInput.element as HTMLInputElement).value).toBe('');
    wrapper.unmount();
  });

  it('renders inline errors and surfaces collapsed drawer error badges for backend and client issues', async () => {
    const settings = reactive(createEmptyPolicySettings());
    const errors: PolicyValidationErrorResponse[] = [
      {
        code: 'invalid_tax_rate_order',
        message: 'Short-term tax rate must be at least the long-term rate',
        section: 'settings',
        field: 'short_term_tax_rate',
        sleeve_key: null,
        ticker: null,
      },
      {
        code: 'invalid_nonnegative_setting',
        message: 'ordinary_income_deduction_limit_usd must be finite and nonnegative',
        section: 'settings',
        field: 'ordinary_income_deduction_limit_usd',
        sleeve_key: null,
        ticker: null,
      },
      {
        code: 'invalid_max_sector_drift_pp',
        message: 'Maximum sector drift percentage points must be finite and between 0 and 100',
        section: 'sector_drift',
        field: 'max_sector_drift_pp',
        sleeve_key: null,
        ticker: null,
      },
      {
        code: 'invalid_objective_weight_sum',
        message: 'At least one core objective weight must be positive',
        section: 'settings',
        field: 'objective_weights',
        sleeve_key: null,
        ticker: null,
      },
    ];
    const wrapper = mount(PolicyTaxBatchSettings, {
      props: {
        settings,
        sourceRevisionId: null,
        validationErrors: errors,
      },
    });

    const shortTerm = wrapper.get('input[id$="-short-term-tax-rate"]');
    const shortTermError = wrapper.get('[id$="-short-term-tax-rate-error"]');
    expect(shortTerm.attributes('aria-invalid')).toBe('true');
    expect(shortTermError.text()).toContain(
      'Short-term tax rate must be at least the long-term rate',
    );

    expect(wrapper.text()).not.toContain(
      'Maximum sector drift percentage points must be finite and between 0 and 100',
    );

    // Drawer triggers display visible error badges while collapsed.
    const taxBadge = wrapper.get('[data-advanced-drawer-errors="tax"]');
    const optimizerBadge = wrapper.get('[data-advanced-drawer-errors="optimizer"]');
    expect(taxBadge.text()).toContain('1 error');
    expect(optimizerBadge.text()).toContain('1 error');

    // Expanding drawers reveals inline field errors and the objective_weights sum alert.
    await drawerTrigger(wrapper, 'tax').trigger('click');
    await drawerTrigger(wrapper, 'optimizer').trigger('click');
    await nextTick();
    expect(
      wrapper.get('input[id$="-ordinary-income-deduction-limit"]').attributes('aria-invalid'),
    ).toBe('true');
    expect(wrapper.get('[id$="-ordinary-income-deduction-limit-error"]').text()).toContain(
      'ordinary_income_deduction_limit_usd must be finite and nonnegative',
    );
    expect(wrapper.text()).toContain('At least one core objective weight must be positive');

    // Client touched error inside Advanced Tax Settings stays counted when collapsed & returns on re-expand.
    const discountInput = fieldInputByLabel(wrapper, 'Carryforward loss discount factor');
    await discountInput.setValue('bad-factor');
    await discountInput.trigger('blur');
    await nextTick();
    expect(wrapper.get('[data-advanced-drawer-errors="tax"]').text()).toContain('2 errors');

    await drawerTrigger(wrapper, 'tax').trigger('click');
    await nextTick();
    expect(drawerTrigger(wrapper, 'tax').attributes('aria-expanded')).toBe('false');
    expect(wrapper.get('[data-advanced-drawer-errors="tax"]').text()).toContain('2 errors');

    await drawerTrigger(wrapper, 'tax').trigger('click');
    await nextTick();
    expect(
      wrapper.get('input[id$="-carryforward-loss-discount-factor"]').attributes('aria-invalid'),
    ).toBe('true');
    expect(wrapper.get('[id$="-carryforward-loss-discount-factor-error"]').text()).toContain(
      'exact decimal string',
    );
    wrapper.unmount();
  });

  it('resets from external draft loads without emitting a feedback update', async () => {
    const settings = reactive(createEmptyPolicySettings());
    const updateSettings = vi.fn((next: EditablePolicySettings) => Object.assign(settings, next));
    const wrapper = mount(PolicyTaxBatchSettings, {
      props: { settings, sourceRevisionId: 'revision-1', 'onUpdate:settings': updateSettings },
    });
    const shortTerm = wrapper.get('input[id$="-short-term-tax-rate"]');

    settings.short_term_tax_rate = '0.2500000000000000001';
    await nextTick();
    expect((shortTerm.element as HTMLInputElement).value).toBe('25.00000000000000001');
    expect(updateSettings).not.toHaveBeenCalled();

    settings.short_term_tax_rate = null;
    await nextTick();
    expect((shortTerm.element as HTMLInputElement).value).toBe('');
    expect(updateSettings).not.toHaveBeenCalled();

    await shortTerm.setValue('37');
    expect(updateSettings).toHaveBeenCalledTimes(1);
    expect(settings.short_term_tax_rate).toBe('0.37');
    const stLoss = wrapper.get('input[id$="-st-loss-carryforward"]');
    const stLossError = () => wrapper.find('[id$="-st-loss-carryforward-error"]');
    await stLoss.setValue('not-a-number');
    await stLoss.trigger('blur');
    expect(stLoss.attributes('aria-invalid')).toBe('true');
    expect(stLossError().exists()).toBe(true);

    settings.st_loss_carryforward_usd = '0.00';
    await wrapper.setProps({ sourceRevisionId: 'revision-2' });
    expect((stLoss.element as HTMLInputElement).value).toBe('0.00');
    expect(stLoss.attributes('aria-invalid')).toBeUndefined();
    expect(stLossError().exists()).toBe(false);

    await stLoss.setValue('not-a-number');
    await stLoss.trigger('blur');
    expect(stLossError().exists()).toBe(true);
    await stLoss.setValue('still-invalid');
    expect((stLoss.element as HTMLInputElement).value).toBe('still-invalid');
    expect(stLossError().exists()).toBe(true);

    await wrapper.setProps({ sourceRevisionId: 'revision-3' });
    expect((stLoss.element as HTMLInputElement).value).toBe('still-invalid');
    expect(stLoss.attributes('aria-invalid')).toBeUndefined();
    expect(stLossError().exists()).toBe(false);
    expect(updateSettings).toHaveBeenCalledTimes(4);
    wrapper.unmount();
  });
});
