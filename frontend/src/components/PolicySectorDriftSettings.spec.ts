// @vitest-environment jsdom
import { mount } from '@vue/test-utils';
import { nextTick, ref } from 'vue';
import { describe, expect, it, vi } from 'vitest';
import PolicySectorDriftSettings from './PolicySectorDriftSettings.vue';
import type { PolicyValidationErrorResponse } from '@/types/api';

describe('PolicySectorDriftSettings', () => {
  it('displays ITOT plain-English copy, handles null <-> blank, and preserves exact decimals', async () => {
    const value = ref<string | null>(null);
    const updates: Array<string | null> = [];
    const wrapper = mount(PolicySectorDriftSettings, {
      props: {
        maxSectorDriftPp: value.value,
        sourceRevisionId: 'rev-1',
        'onUpdate:max-sector-drift-pp': (next: string | null) => {
          updates.push(next);
          value.value = next;
          void wrapper.setProps({ maxSectorDriftPp: next });
        },
      },
    });

    expect(wrapper.find('section[data-policy-sector-drift-root]').exists()).toBe(true);
    expect(wrapper.get('[role="heading"][aria-level="2"]').text()).toBe('Sector Drift');
    expect(wrapper.text()).toContain('ITOT');
    expect(wrapper.text()).toContain('no manual sector targets');
    expect(wrapper.findAll('input[data-slot="input"]')).toHaveLength(1);

    const label = wrapper
      .findAll('label')
      .find((candidate) => candidate.text().includes('Max Sector Drift (± pp, vs. ITOT)'));
    expect(label).toBeDefined();
    const input = wrapper.get(`input[id="${label!.attributes('for')}"]`);
    expect((input.element as HTMLInputElement).value).toBe('');
    expect(updates).toEqual([]);

    await input.setValue('4.2500000000000000001');
    expect(value.value).toBe('4.2500000000000000001');

    await input.setValue('');
    expect(value.value).toBeNull();
    expect((input.element as HTMLInputElement).value).toBe('');
    expect(updates).toEqual(['4.2500000000000000001', null]);
    wrapper.unmount();
  });

  it('shows local decimal syntax errors on blur and clears them on source revision change', async () => {
    const value = ref<string | null>('5.00');
    const onUpdate = vi.fn((next: string | null) => {
      value.value = next;
    });
    const wrapper = mount(PolicySectorDriftSettings, {
      props: {
        maxSectorDriftPp: value.value,
        sourceRevisionId: 'rev-1',
        'onUpdate:max-sector-drift-pp': onUpdate,
      },
    });

    const input = wrapper.get('input[id$="-max-sector-drift-pp"]');
    const errorEl = () => wrapper.find('[id$="-max-sector-drift-pp-error"]');

    await input.setValue('not-a-decimal');
    await input.trigger('blur');
    expect(input.attributes('aria-invalid')).toBe('true');
    expect(errorEl().exists()).toBe(true);
    expect(errorEl().text()).toContain('exact decimal string');

    await wrapper.setProps({ maxSectorDriftPp: '3.50', sourceRevisionId: 'rev-2' });
    await nextTick();
    expect((input.element as HTMLInputElement).value).toBe('3.50');
    expect(input.attributes('aria-invalid')).toBeUndefined();
    expect(errorEl().exists()).toBe(false);
    wrapper.unmount();
  });

  it('renders inline backend validation errors for sector_drift with distinct instance IDs', () => {
    const errors: PolicyValidationErrorResponse[] = [
      {
        code: 'invalid_max_sector_drift_pp',
        message: 'Maximum sector drift percentage points must be finite and between 0 and 100',
        section: 'sector_drift',
        field: 'max_sector_drift_pp',
        sleeve_key: null,
        ticker: null,
      },
    ];
    const wrapper = mount({
      components: { PolicySectorDriftSettings },
      setup: () => ({ errors }),
      template: `
        <div>
          <PolicySectorDriftSettings
            max-sector-drift-pp="120"
            source-revision-id="rev-1"
            :validation-errors="errors"
          />
          <PolicySectorDriftSettings
            max-sector-drift-pp="5"
            source-revision-id="rev-2"
            :validation-errors="[]"
          />
        </div>
      `,
    });

    const inputs = wrapper.findAll('input[id$="-max-sector-drift-pp"]');
    expect(inputs).toHaveLength(2);
    expect(new Set(inputs.map((input) => input.attributes('id'))).size).toBe(2);
    expect(inputs[0]!.attributes('aria-invalid')).toBe('true');
    expect(inputs[1]!.attributes('aria-invalid')).toBeUndefined();

    const errorEl = wrapper.get('[id$="-max-sector-drift-pp-error"]');
    expect(errorEl.text()).toContain(
      'Maximum sector drift percentage points must be finite and between 0 and 100',
    );
    expect(inputs[0]!.attributes('aria-describedby')).toContain(errorEl.attributes('id'));
    expect(wrapper.find('[data-slot="alert"]').exists()).toBe(false);
    wrapper.unmount();
  });

  it('renders unmatched section === "sector_drift" errors in the section alert without flagging the input', () => {
    const errors: PolicyValidationErrorResponse[] = [
      {
        code: 'itot_exposure_missing',
        message: 'Cached ITOT sector look-through exposure is unavailable',
        section: 'sector_drift',
        field: 'sector_drift',
        sleeve_key: null,
        ticker: null,
      },
    ];
    const wrapper = mount(PolicySectorDriftSettings, {
      props: {
        maxSectorDriftPp: '5.0',
        sourceRevisionId: 'rev-1',
        validationErrors: errors,
      },
    });

    const input = wrapper.get('input[id$="-max-sector-drift-pp"]');
    expect(input.attributes('aria-invalid')).toBeUndefined();
    expect(wrapper.find('[id$="-max-sector-drift-pp-error"]').exists()).toBe(false);
    const alert = wrapper.get('[data-slot="alert"][role="alert"]');
    expect(alert.text()).toContain('Cached ITOT sector look-through exposure is unavailable');
    wrapper.unmount();
  });
});
