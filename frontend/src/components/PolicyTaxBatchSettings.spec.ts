// @vitest-environment jsdom
import { mount } from '@vue/test-utils';
import { nextTick, reactive } from 'vue';
import { describe, expect, it, vi } from 'vitest';
import { createEmptyPolicySettings, type EditablePolicySettings } from '@/pages/policy-form';
import PolicyTaxBatchSettings from './PolicyTaxBatchSettings.vue';
import type { PolicyValidationErrorResponse } from '@/types/api';

describe('PolicyTaxBatchSettings form', () => {
  it('preserves financial text and nullable blanks while exposing labelled controls', async () => {
    const settings = reactive(createEmptyPolicySettings());
    const wrapper = mount(PolicyTaxBatchSettings, {
      props: {
        settings,
        sourceRevisionId: null,
        'onUpdate:settings': (next: EditablePolicySettings) => Object.assign(settings, next),
      },
    });

    const inputs = wrapper.findAll('input[data-slot="input"]');
    const selectors = wrapper.findAll('button[role="combobox"]');
    expect(inputs).toHaveLength(24);
    expect(selectors).toHaveLength(0);
    for (const control of inputs) {
      const id = control.attributes('id');
      expect(id).toBeTruthy();
      expect(wrapper.findAll('label').some((label) => label.attributes('for') === id)).toBe(true);
    }

    const label = (labelText: string) =>
      wrapper.findAll('label').find((candidate) => candidate.text().includes(labelText))!;
    const field = (labelText: string) =>
      wrapper.get(`[id="${label(labelText).attributes('for')}"]`);
    await field('Short-term marginal tax rate').setValue('0.2500000000000000001');
    expect(settings.short_term_tax_rate).toBe('0.2500000000000000001');
    await field('Incremental realized-gain budget').setValue('');
    expect(settings.gain_budget_usd).toBe('');
    await field('Minimum TLH loss (%)').setValue('3.25');
    expect(settings.min_tlh_loss_pct).toBe('3.25');
    await field('Minimum TLH loss (USD)').setValue('150.00');
    expect(settings.min_tlh_loss_usd).toBe('150.00');
    await field('Maximum sector drift tolerance').setValue('4.5');
    expect(settings.max_sector_drift_pp).toBe('4.5');
    expect(wrapper.text()).toContain('No minimum SELL notional is configured here.');

    await field('Band objective weight').setValue('1.25');
    expect(settings.objective_band_weight).toBe('1.25');
    wrapper.unmount();
  });

  it('renders inline backend validation errors for settings, sector_drift, and objective_weights', () => {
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

    const sectorDrift = wrapper.get('input[id$="-max-sector-drift-pp"]');
    const sectorDriftError = wrapper.get('[id$="-max-sector-drift-pp-error"]');
    expect(sectorDrift.attributes('aria-invalid')).toBe('true');
    expect(sectorDriftError.text()).toContain(
      'Maximum sector drift percentage points must be finite and between 0 and 100',
    );

    expect(wrapper.text()).toContain('At least one core objective weight must be positive');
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
    expect((shortTerm.element as HTMLInputElement).value).toBe('0.2500000000000000001');
    expect(updateSettings).not.toHaveBeenCalled();

    settings.short_term_tax_rate = null;
    await nextTick();
    expect((shortTerm.element as HTMLInputElement).value).toBe('');
    expect(updateSettings).not.toHaveBeenCalled();

    await shortTerm.setValue('0.00');
    expect(updateSettings).toHaveBeenCalledTimes(1);
    expect(settings.short_term_tax_rate).toBe('0.00');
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
