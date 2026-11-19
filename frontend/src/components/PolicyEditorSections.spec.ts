// @vitest-environment jsdom
import { mount } from '@vue/test-utils';
import { nextTick, reactive } from 'vue';
import { describe, expect, it } from 'vitest';
import PolicyHoldingOverridesEditor from './PolicyHoldingOverridesEditor.vue';
import PolicyReplacementSetsEditor from './PolicyReplacementSetsEditor.vue';
import PolicySleevesEditor from './PolicySleevesEditor.vue';
import PolicyTaxBatchSettings from './PolicyTaxBatchSettings.vue';
import { Checkbox } from '@/components/ui/checkbox';
import { Select, SelectItem } from '@/components/ui/select';
import {
  createEmptyPolicyDraft,
  createEmptyPolicySettings,
  type EditableSleeve,
  type EditablePolicySettings,
} from '@/pages/policy-form';
import type { PositionResponse } from '@/types/api';

function sleeve(key: string, values: Partial<EditableSleeve> = {}): EditableSleeve {
  return {
    sleeve_key: key,
    display_name: key,
    sort_order: 0,
    parent_sleeve_key: null,
    target_pct: '0',
    drift_band_pp: '0',
    is_direct_index_container: false,
    is_direct_index_sleeve: false,
    is_transition_destination: false,
    is_cash_sleeve: false,
    enabled: true,
    ...values,
  };
}

function position(
  ticker: string,
  sleeveKey: string | null,
  subSleeveKey: string | null = null,
): PositionResponse {
  return {
    ticker,
    asset_type: 'EQUITY',
    shares: '1',
    market_value_usd: '100.00',
    last_price_usd: '100.00',
    quote_source: 'fixture',
    quote_as_of: '2025-01-31T00:00:00Z',
    sleeve_key: sleeveKey,
    sub_sleeve_key: subSleeveKey,
  };
}

function expectSleeveTable(wrapper: ReturnType<typeof mount>, caption: string): void {
  const editor = wrapper.find('[data-policy-sleeves-root]');
  expect(editor.exists()).toBe(true);
  expect(editor.find('[data-slot="card"]').exists()).toBe(true);
  const region = editor.find('[role="region"][aria-label="Sleeve allocation policy settings"]');
  expect(region.exists()).toBe(true);
  expect(region.attributes('tabindex')).toBe('0');
  const table = region.get('table');
  expect(table.find('caption').text().replace(/\s+/g, ' ').trim()).toBe(caption);
  expect(table.findAll('thead th[scope="col"]').map((header) => header.text().trim())).toEqual([
    'Allocation',
    'Name',
    'Sleeve Role',
    'Target (% of portfolio / parent)',
    'Drift band (pp)',
    'Enabled',
    'Replacement ETFs',
    'Actions',
  ]);
  const controls = editor.findAll(
    'input, button[data-slot="checkbox"], button[data-slot="select-trigger"]',
  );
  const ids = controls.map((control) => control.attributes('id'));
  expect(ids.every(Boolean)).toBe(true);
  expect(new Set(ids).size).toBe(ids.length);
}

function sleeveCheckbox(wrapper: ReturnType<typeof mount>, labelText: string): HTMLButtonElement {
  const labels = [
    ...wrapper.element.querySelectorAll('label'),
    ...document.body.querySelectorAll('label'),
  ];
  const label = labels.find(
    (candidate) => candidate.textContent?.replace(/\s+/g, ' ').trim() === labelText,
  );
  if (!label) throw new Error(`Sleeve checkbox label not found: ${labelText}`);
  const id = label.getAttribute('for');
  if (!id) throw new Error(`Sleeve checkbox label is not associated: ${labelText}`);
  const checkbox =
    (wrapper.element as HTMLElement).querySelector<HTMLButtonElement>(
      `[data-slot="checkbox"][id="${id}"]`,
    ) ?? document.body.querySelector<HTMLButtonElement>(`[data-slot="checkbox"][id="${id}"]`);
  if (!checkbox) throw new Error(`Sleeve checkbox control not found: ${labelText}`);
  return checkbox;
}

async function setSleeveCheckboxValue(
  wrapper: ReturnType<typeof mount>,
  labelText: string,
  checked: boolean,
): Promise<void> {
  const checkbox = sleeveCheckbox(wrapper, labelText);
  if (checkbox.getAttribute('aria-checked') !== String(checked)) checkbox.click();
  await nextTick();
}

async function chooseSleeveAction(
  wrapper: ReturnType<typeof mount>,
  displayName: string,
  actionLabel: string,
): Promise<void> {
  await wrapper.get(`button[aria-label="Actions for ${displayName}"]`).trigger('click');
  await nextTick();
  const items = [
    ...(wrapper.element as HTMLElement).querySelectorAll<HTMLElement>('[role="menuitem"]'),
    ...document.body.querySelectorAll<HTMLElement>('[role="menuitem"]'),
  ];
  const action = items.find(
    (candidate) => candidate.textContent?.replace(/\s+/g, ' ').trim() === actionLabel,
  );
  if (!action) throw new Error(`Sleeve action not found for ${displayName}: ${actionLabel}`);
  action.click();
  await nextTick();
}

async function closeSleeveSettings(): Promise<void> {
  const close = document.body.querySelector<HTMLButtonElement>('[data-slot="sheet-close"]');
  if (!close) throw new Error('Sleeve settings sheet close button not found');
  close.click();
  await nextTick();
}

function sleeveDeletionPanel(wrapper: ReturnType<typeof mount>) {
  return wrapper.findAll('[role="group"]').find((candidate) => candidate.find('h3').exists());
}

function sleeveSelect(wrapper: ReturnType<typeof mount>, labelText: string) {
  const labels = [
    ...wrapper.element.querySelectorAll('label'),
    ...document.body.querySelectorAll('label'),
  ];
  const label = labels.find(
    (candidate) => candidate.textContent?.replace(/\s+/g, ' ').trim() === labelText,
  );
  if (!label) throw new Error(`Sleeve select label not found: ${labelText}`);
  const labelId = label.id;
  if (!labelId) throw new Error(`Sleeve select label has no ID: ${labelText}`);
  const select = wrapper
    .findAllComponents(Select)
    .find((candidate) =>
      candidate.find(`[data-slot="select-trigger"][aria-labelledby="${labelId}"]`).exists(),
    );
  if (!select) throw new Error(`Sleeve select not found: ${labelText}`);
  return {
    select,
    triggerId:
      wrapper.element
        .querySelector(`[data-slot="select-trigger"][aria-labelledby="${labelId}"]`)
        ?.getAttribute('id') ??
      document.body
        .querySelector(`[data-slot="select-trigger"][aria-labelledby="${labelId}"]`)
        ?.getAttribute('id') ??
      '',
  };
}

async function setSleeveSelectValue(
  wrapper: ReturnType<typeof mount>,
  labelText: string,
  optionLabel: string,
): Promise<void> {
  const { select, triggerId } = sleeveSelect(wrapper, labelText);
  const sectionLabel = wrapper.get('[data-policy-sleeves-root]').attributes('aria-labelledby');
  const sectionId = sectionLabel?.replace(/-title$/, '');
  if (!sectionId || !triggerId) throw new Error(`Sleeve select has no stable ID: ${labelText}`);
  let kind: string;
  if (triggerId.startsWith(`${sectionId}-delete-parent-`)) {
    kind = `delete-parent-${decodeURIComponent(triggerId.slice(`${sectionId}-delete-parent-`.length))}`;
  } else if (triggerId.endsWith('-parent')) {
    kind = 'parent';
  } else {
    kind = 'reassignment';
  }
  let domainValue: string | null;
  if (optionLabel === 'Top level') {
    domainValue = null;
  } else if (optionLabel === 'Choose destination' || optionLabel === 'Choose new parent') {
    domainValue = '';
  } else {
    const row = wrapper.findAll('tbody tr').find((candidate) => {
      const nameInput = candidate.find('input[aria-label^="Sleeve display name for "]');
      const key = candidate.find('.sleeve-key').text().trim();
      return (
        (nameInput.exists() &&
          nameInput.attributes('aria-label') === `Sleeve display name for ${optionLabel}`) ||
        key.toLowerCase() === optionLabel.toLowerCase()
      );
    });

    if (!row) throw new Error(`Sleeve select option not found: ${optionLabel}`);
    domainValue = row.get('.sleeve-key').text().trim();
  }
  const token = `${sectionId}-${kind}-${domainValue === null ? 'none' : `value-${encodeURIComponent(domainValue)}`}`;
  select.vm.$emit('update:modelValue', token);
  await nextTick();
}

function expectOverrideTable(wrapper: ReturnType<typeof mount>, caption: string): HTMLTableElement {
  const editor = wrapper.find('[data-policy-holding-overrides-root]');
  expect(editor.exists()).toBe(true);
  expect(editor.find('[data-slot="card"]').exists()).toBe(true);
  const region = editor.find('[role="region"][aria-label="Holding sleeve overrides"]');
  expect(region.exists()).toBe(true);
  expect(region.attributes('tabindex')).toBe('0');
  const table = region.get('table');
  expect(table.find('caption').text().replace(/\s+/g, ' ').trim()).toBe(caption);
  const headers = table.findAll('thead th[scope="col"]');
  expect(headers.map((header) => header.text().trim())).toEqual([
    'Ticker',
    'Destination sleeve',
    'Sub-sleeve',
    'Actions',
  ]);
  const controls = table.findAll('button[data-slot="select-trigger"]');
  const controlIds = controls.map((control) => control.attributes('id'));
  expect(controlIds.every(Boolean)).toBe(true);
  expect(new Set(controlIds).size).toBe(controlIds.length);
  for (const control of controls) {
    const labelId = control.attributes('aria-labelledby');
    const label = labelId ? wrapper.element.querySelector(`[id="${labelId}"]`) : null;
    expect(label?.textContent).toMatch(/^\s*Destination (sleeve|sub-sleeve) for \S+\s*$/);
  }
  return table.element;
}
function expectReplacementTable(
  wrapper: ReturnType<typeof mount>,
  caption: string,
): HTMLTableElement {
  const editor = wrapper.find('[data-policy-replacement-sets-root]');
  expect(editor.exists()).toBe(true);
  expect(editor.find('[data-slot="card"]').exists()).toBe(true);
  const region = editor.find('[role="region"][aria-label="Replacement security candidates"]');
  expect(region.exists()).toBe(true);
  expect(region.attributes('tabindex')).toBe('0');
  const table = region.get('table');
  expect(table.find('caption').text().replace(/\s+/g, ' ').trim()).toBe(caption);
  expect(table.findAll('thead th[scope="col"]').map((header) => header.text().trim())).toEqual([
    'Order',
    'Ticker',
    'Priority',
    'Parent sleeve',
    'Sub-sleeve',
    'Enabled',
    'Actions',
  ]);
  return table.element;
}

function replacementInput(wrapper: ReturnType<typeof mount>, labelText: string) {
  const label = wrapper
    .findAll('label')
    .find((candidate) => candidate.text().replace(/\s+/g, ' ').trim() === labelText);
  if (!label) throw new Error(`Replacement input label not found: ${labelText}`);
  const inputId = label.attributes('for');
  if (!inputId) throw new Error(`Replacement input label is not associated: ${labelText}`);
  return wrapper.get(`[id="${inputId}"]`);
}

function selectByLabel(wrapper: ReturnType<typeof mount>, labelText: string) {
  const labels = [
    ...wrapper.element.querySelectorAll('label'),
    ...document.body.querySelectorAll('label'),
  ];
  const label = labels.find(
    (candidate) => candidate.textContent?.replace(/\s+/g, ' ').trim() === labelText,
  );
  if (!label) throw new Error(`Select label not found: ${labelText}`);
  const labelId = label.id;
  if (!labelId) throw new Error(`Select label has no ID: ${labelText}`);
  const select = wrapper
    .findAllComponents(Select)
    .find((candidate) =>
      candidate.find(`[data-slot="select-trigger"][aria-labelledby="${labelId}"]`).exists(),
    );
  if (!select) throw new Error(`Select not found for label: ${labelText}`);
  return select;
}

async function chooseLabeledSelectOption(
  wrapper: ReturnType<typeof mount>,
  labelText: string,
  optionLabel: string,
): Promise<void> {
  const select = selectByLabel(wrapper, labelText);
  const trigger = select.get('[data-slot="select-trigger"]');
  if (trigger.attributes('aria-expanded') !== 'true') {
    await trigger.trigger('click');
    await nextTick();
  }
  const option = select
    .findAllComponents(SelectItem)
    .find((item) => item.text().replace(/\s+/g, ' ').trim() === optionLabel);
  if (!option) throw new Error(`Select option not found for "${labelText}": ${optionLabel}`);
  select.vm.$emit('update:modelValue', option.props('value'));
  await nextTick();
  if (trigger.attributes('aria-expanded') === 'true') {
    await trigger.trigger('click');
    await nextTick();
  }
}

function overrideRow(wrapper: ReturnType<typeof mount>, ticker: string) {
  const row = wrapper
    .findAll('tbody tr')
    .find((candidate) => candidate.attributes('data-override-ticker') === ticker);
  if (!row) throw new Error(`Override table row not found: ${ticker}`);
  return row;
}

function overrideSelect(
  wrapper: ReturnType<typeof mount>,
  ticker: string,
  kind: 'sleeve' | 'sub-sleeve' = 'sleeve',
) {
  const labelPrefix = kind === 'sleeve' ? 'Destination sleeve for' : 'Destination sub-sleeve for';
  return selectByLabel(wrapper, `${labelPrefix} ${ticker}`);
}

async function setOverrideSelectValue(
  wrapper: ReturnType<typeof mount>,
  ticker: string,
  optionLabel: string,
  kind: 'sleeve' | 'sub-sleeve' = 'sleeve',
): Promise<void> {
  const labelPrefix = kind === 'sleeve' ? 'Destination sleeve for' : 'Destination sub-sleeve for';
  await chooseLabeledSelectOption(wrapper, `${labelPrefix} ${ticker}`, optionLabel);
}

async function openOverrideSelect(
  wrapper: ReturnType<typeof mount>,
  ticker: string,
  kind: 'sleeve' | 'sub-sleeve' = 'sleeve',
): Promise<void> {
  await overrideSelect(wrapper, ticker, kind).get('[data-slot="select-trigger"]').trigger('click');
  await nextTick();
}

describe('purpose-built policy editor sections', () => {
  it('keeps financial settings and batch limits as editable strings and preserves explicit booleans', async () => {
    const settings = reactive(createEmptyPolicySettings());
    const wrapper = mount(PolicyTaxBatchSettings, {
      props: {
        settings,
        sourceRevisionId: null,
        'onUpdate:settings': (next: EditablePolicySettings) => Object.assign(settings, next),
      },
    });
    expect(wrapper.find('section[data-policy-tax-settings-root]').exists()).toBe(true);
    expect(wrapper.get('[role="heading"][aria-level="2"]').text()).toContain(
      'Tax & Batch Settings',
    );
    const label = (labelText: string) =>
      wrapper.findAll('label').find((candidate) => candidate.text().includes(labelText))!;
    const field = (labelText: string) =>
      wrapper.get(`[id="${label(labelText).attributes('for')}"]`);

    const shortTermLabel = label('Short-term marginal tax rate');
    const shortTermInput = field('Short-term marginal tax rate');
    expect(shortTermLabel.attributes('for')).toBe(shortTermInput.attributes('id'));
    await shortTermInput.setValue('0.2500000000000000001');
    expect(settings.short_term_tax_rate).toBe('0.2500000000000000001');
    await field('ST loss carryforward').setValue('');
    expect(settings.st_loss_carryforward_usd).toBe('');
    await field('Maximum sell tickers per batch').setValue('12');
    expect(settings.max_sell_tickers_per_batch).toBe('12');
    await field('Minimum TLH loss (%)').setValue('0.0300000000000000001');
    expect(settings.min_tlh_loss_pct).toBe('0.0300000000000000001');
    await field('Minimum TLH loss (USD)').setValue('250.00');
    expect(settings.min_tlh_loss_usd).toBe('250.00');
    expect(wrapper.find('input[id$="-max-sector-drift-pp"]').exists()).toBe(false);
    expect(wrapper.findAllComponents(Select)).toHaveLength(0);
  });
  it('gives multiple instances distinct accessible section IDs', () => {
    const host = {
      components: { PolicyTaxBatchSettings },
      setup: () => ({
        first: reactive(createEmptyPolicySettings()),
        second: reactive(createEmptyPolicySettings()),
      }),
      template: `
        <div>
          <PolicyTaxBatchSettings :settings="first" source-revision-id="first" />
          <PolicyTaxBatchSettings :settings="second" source-revision-id="second" />
        </div>
      `,
    };
    const wrapper = mount(host);
    const sections = wrapper.findAll('section[data-policy-tax-settings-root]');
    expect(sections).toHaveLength(2);
    const headings = wrapper.findAll('[role="heading"][aria-level="2"]');
    const ids = headings.map((heading) => heading.attributes('id'));
    expect(new Set(ids).size).toBe(2);
    expect(headings[0]?.element.closest('section')?.getAttribute('aria-labelledby')).toBe(ids[0]);
    expect(headings[1]?.element.closest('section')?.getAttribute('aria-labelledby')).toBe(ids[1]);
  });

  it('shows replacement candidates at each configured allocation without inferring New holdings', async () => {
    const draft = reactive(createEmptyPolicyDraft());
    draft.sleeves = [
      sleeve('us', { display_name: 'US equities', is_direct_index_container: true }),
      sleeve('new', { display_name: 'New destination', parent_sleeve_key: 'us' }),
      sleeve('international', { display_name: 'International' }),
      sleeve('remote', {
        display_name: 'Remote destination',
        parent_sleeve_key: 'international',
        is_transition_destination: true,
      }),
    ];
    draft.allowedSecurities = [
      {
        ticker: 'REMOTE',
        sleeve_key: 'us',
        sub_sleeve_key: 'remote',
        priority: 0,
        enabled: false,
      },
      {
        ticker: 'VTI',
        sleeve_key: 'us',
        sub_sleeve_key: 'new',
        priority: 1,
        enabled: true,
      },
      {
        ticker: 'BAD',
        sleeve_key: 'international',
        sub_sleeve_key: 'new',
        priority: 2,
        enabled: true,
      },
    ];
    const wrapper = mount(PolicySleevesEditor, {
      props: {
        draft,
        positions: null,
        validationErrors: [],
        sourceRevisionId: null,
      },
    });
    const usRow = () => wrapper.get('tr[data-sleeve-key="us"]');
    const newRow = () => wrapper.get('tr[data-sleeve-key="new"]');

    expect(usRow().text()).toContain('REMOTE · Disabled · Remote destination');
    expect(usRow().text()).toContain('VTI · Enabled · New destination');
    expect(usRow().text()).not.toContain('New holdings');
    expect(newRow().text()).toContain('BAD · Enabled · New destination');

    const remote = draft.sleeves.find((item) => item.sleeve_key === 'remote');
    const newDestination = draft.sleeves.find((item) => item.sleeve_key === 'new');
    if (!remote || !newDestination) throw new Error('Replacement destination fixture is missing');
    remote.is_transition_destination = false;
    newDestination.is_transition_destination = true;
    await nextTick();
    expect(usRow().text()).toContain('VTI · Enabled · New holdings (New destination)');
    expect(usRow().text()).toContain('REMOTE · Disabled · Remote destination');
    expect(newRow().text()).toContain('BAD · Enabled · New destination');
    expect(newRow().text()).not.toContain('BAD · Enabled · New holdings');
    wrapper.unmount();
  });

  it('edits nested sleeve roles, stable keys, order, and explicit holdings on deletion', async () => {
    const draft = reactive(createEmptyPolicyDraft());
    draft.sleeves = [
      sleeve('us', { display_name: 'US equities', is_direct_index_container: true }),
      sleeve('legacy', {
        display_name: 'Direct indexing',
        parent_sleeve_key: 'us',
        is_direct_index_sleeve: true,
      }),
      sleeve('destination', {
        display_name: 'Transition destination',
        parent_sleeve_key: 'us',
        is_transition_destination: true,
      }),
      sleeve('cash', { display_name: 'Cash', is_cash_sleeve: true }),
      sleeve('other', { display_name: 'Other' }),
    ];
    const originalSleeves = draft.sleeves;
    const wrapper = mount(PolicySleevesEditor, {
      props: {
        draft,
        positions: [position('AAPL', 'us', 'legacy')],
        validationErrors: [],
        sourceRevisionId: null,
        'onUpdate:sleeves': (next: EditableSleeve[]) => {
          draft.sleeves = next;
        },
        'onUpdate:reassignments': (
          next: Record<string, string>,
          holdings: Record<string, string[]>,
        ) => {
          draft.reassignments = next;
          draft.reassignmentHoldings = holdings;
        },
      },
    });
    expectSleeveTable(wrapper, 'Configured sleeves and their allocation policy settings');
    expect(wrapper.text()).toContain(
      'Top-level targets and every populated nested allocation must total exactly 100%. Drift bands use percentage points. No tolerance, implicit cash sleeve, or normalization is applied. Transition progress uses an explicitly designated destination sub-sleeve and all descendants regardless of security type; it remains unavailable when no destination is configured.',
    );

    await wrapper
      .get('input[aria-label="Target percent of portfolio for US equities"]')
      .setValue('45.000000000000001');
    expect(draft.sleeves).not.toBe(originalSleeves);

    expect(wrapper.findAll('tbody tr').map((row) => row.attributes('data-sleeve-key'))).toEqual([
      'us',
      'legacy',
      'destination',
      'cash',
      'other',
    ]);
    expect(wrapper.get('tr[data-sleeve-key="legacy"]').attributes('data-hierarchy-depth')).toBe(
      '1',
    );
    expect(
      wrapper
        .find('input[aria-label="Target percent within US equities for Direct indexing"]')
        .exists(),
    ).toBe(true);
    expect(draft.sleeves[0]?.target_pct).toBe('45.000000000000001');
    await wrapper.get('button[aria-label="Move Direct indexing down"]').trigger('click');
    expect(draft.sleeves.map((item) => item.sleeve_key)).toEqual([
      'us',
      'destination',
      'legacy',
      'cash',
      'other',
    ]);
    await wrapper.get('button[aria-label="Move Other up"]').trigger('click');
    expect(draft.sleeves.map((item) => item.sleeve_key).slice(-2)).toEqual(['other', 'cash']);

    await chooseSleeveAction(wrapper, 'Other', 'Allocation settings');
    expect(wrapper.find('[data-slot="checkbox"][id$="-direct-index-container"]').exists()).toBe(
      false,
    );
    expect(wrapper.find('[data-slot="checkbox"][id$="-direct-index-sleeve"]').exists()).toBe(false);
    expect(wrapper.find('[data-slot="checkbox"][id$="-transition-destination"]').exists()).toBe(
      false,
    );
    expect(wrapper.find('[data-slot="checkbox"][id$="-cash-sleeve"]').exists()).toBe(false);
    await closeSleeveSettings();

    expect(draft.sleeves.find((item) => item.sleeve_key === 'us')?.is_direct_index_container).toBe(
      true,
    );
    expect(
      draft.sleeves.find((item) => item.sleeve_key === 'other')?.is_direct_index_container,
    ).toBe(false);
    expect(draft.sleeves.find((item) => item.sleeve_key === 'legacy')?.is_direct_index_sleeve).toBe(
      true,
    );
    expect(
      draft.sleeves.find((item) => item.sleeve_key === 'destination')?.is_transition_destination,
    ).toBe(true);
    await chooseLabeledSelectOption(wrapper, 'Sleeve role for Other', 'Cash');
    expect(draft.sleeves.find((item) => item.sleeve_key === 'other')?.is_cash_sleeve).toBe(true);
    expect(
      draft.sleeves.find((item) => item.sleeve_key === 'other')?.is_direct_index_container,
    ).toBe(false);
    await chooseLabeledSelectOption(wrapper, 'Sleeve role for Other', 'Standard');
    expect(draft.sleeves.find((item) => item.sleeve_key === 'other')?.is_cash_sleeve).toBe(false);
    expect(draft.sleeves.find((item) => item.sleeve_key === 'cash')?.is_cash_sleeve).toBe(true);

    await chooseSleeveAction(wrapper, 'US equities', 'Delete allocation');
    const deletePanel = sleeveDeletionPanel(wrapper)!;
    expect(deletePanel.attributes('aria-labelledby')).toBe(deletePanel.get('h3').attributes('id'));
    await setSleeveSelectValue(wrapper, 'Holding reassignment destination', 'Other');
    await setSleeveSelectValue(wrapper, 'Move child “Direct indexing” under', 'Other');
    await setSleeveSelectValue(wrapper, 'Move child “Transition destination” under', 'Other');
    const confirmDelete = wrapper
      .findAll('button')
      .find((button) => button.text() === 'Confirm delete');
    expect(confirmDelete).toBeDefined();
    await confirmDelete!.trigger('click');

    expect(draft.sleeves.some((item) => item.sleeve_key === 'us')).toBe(false);
    expect(draft.sleeves.find((item) => item.sleeve_key === 'legacy')?.parent_sleeve_key).toBe(
      'other',
    );
    expect(draft.sleeves.find((item) => item.sleeve_key === 'destination')?.parent_sleeve_key).toBe(
      'other',
    );
    expect(draft.reassignments).toEqual({ us: 'other' });
    expect(draft.reassignmentHoldings).toEqual({ us: ['AAPL'] });
  });

  it('adds unique new sleeves without coercing blank target and drift strings', async () => {
    const draft = reactive(createEmptyPolicyDraft());
    draft.sleeves = [sleeve('sleeve-new-1')];
    const wrapper = mount(PolicySleevesEditor, {
      props: {
        draft,
        positions: null,
        validationErrors: [],
        sourceRevisionId: null,
        'onUpdate:sleeves': (next: EditableSleeve[]) => {
          draft.sleeves = next;
        },
      },
    });

    const addButton = wrapper
      .findAll('button')
      .find((button) => button.text() === 'Add allocation');
    expect(addButton).toBeDefined();
    await addButton!.trigger('click');

    expect(draft.sleeves.map((item) => item.sleeve_key)).toEqual(['sleeve-new-1', 'sleeve-new-2']);
    expect(draft.sleeves[1]).toMatchObject({
      target_pct: '',
      drift_band_pp: '',
      parent_sleeve_key: null,
      enabled: true,
    });
    expect(typeof draft.sleeves[1]?.target_pct).toBe('string');
    expect(typeof draft.sleeves[1]?.drift_band_pp).toBe('string');
  });

  it('renders a depth-first sleeve hierarchy with accessible collapse and sibling-only ordering', async () => {
    const draft = reactive(createEmptyPolicyDraft());
    draft.sleeves = [
      sleeve('root', { display_name: 'Root', target_pct: '100' }),
      sleeve('child-a', { display_name: 'Child A', parent_sleeve_key: 'root', target_pct: '60' }),
      sleeve('grandchild', {
        display_name: 'Grandchild',
        parent_sleeve_key: 'child-a',
        target_pct: '100',
      }),
      sleeve('child-b', { display_name: 'Child B', parent_sleeve_key: 'root', target_pct: '40' }),
      sleeve('other', { display_name: 'Other', target_pct: '0' }),
    ];
    const wrapper = mount(PolicySleevesEditor, {
      props: {
        draft,
        positions: null,
        validationErrors: [],
        sourceRevisionId: null,
        'onUpdate:sleeves': (next: EditableSleeve[]) => {
          draft.sleeves = next;
        },
      },
    });

    expect(wrapper.findAll('tbody tr').map((row) => row.attributes('data-sleeve-key'))).toEqual([
      'root',
      'child-a',
      'grandchild',
      'child-b',
      'other',
    ]);
    expect(
      wrapper.findAll('tbody tr').map((row) => row.attributes('data-hierarchy-depth')),
    ).toEqual(['0', '1', '2', '1', '0']);
    expect(wrapper.find('input[aria-label="Target percent of portfolio for Root"]').exists()).toBe(
      true,
    );
    expect(
      wrapper.find('input[aria-label="Target percent within Root for Child A"]').exists(),
    ).toBe(true);
    expect(
      wrapper.find('input[aria-label="Target percent within Child A for Grandchild"]').exists(),
    ).toBe(true);

    await chooseSleeveAction(wrapper, 'Root', 'Allocation settings');
    expect(wrapper.find('[data-slot="checkbox"][id$="-direct-index-container"]').exists()).toBe(
      false,
    );
    await closeSleeveSettings();

    await wrapper.get('button[aria-label="Collapse children of Root"]').trigger('click');
    await nextTick();
    expect(wrapper.findAll('tbody tr').map((row) => row.attributes('data-sleeve-key'))).toEqual([
      'root',
      'other',
    ]);
    expect(
      wrapper.get('button[aria-label="Expand children of Root"]').attributes('aria-expanded'),
    ).toBe('false');
    await wrapper.get('button[aria-label="Expand children of Root"]').trigger('click');
    await nextTick();
    await wrapper.get('button[aria-label="Move Child B up"]').trigger('click');
    expect(wrapper.findAll('tbody tr').map((row) => row.attributes('data-sleeve-key'))).toEqual([
      'root',
      'child-b',
      'child-a',
      'grandchild',
      'other',
    ]);
    expect(draft.sleeves.find((item) => item.sleeve_key === 'grandchild')?.parent_sleeve_key).toBe(
      'child-a',
    );
    wrapper.unmount();
  });

  it('adds a blank child from its parent and reparents it through contextual settings', async () => {
    const draft = reactive(createEmptyPolicyDraft());
    draft.sleeves = [
      sleeve('root-a', { display_name: 'Root A' }),
      sleeve('prior', { display_name: 'Prior child', parent_sleeve_key: 'root-a' }),
      sleeve('root-b', { display_name: 'Root B' }),
    ];
    const wrapper = mount(PolicySleevesEditor, {
      props: {
        draft,
        positions: null,
        validationErrors: [],
        sourceRevisionId: null,
        'onUpdate:sleeves': (next: EditableSleeve[]) => {
          draft.sleeves = next;
        },
      },
    });

    await wrapper.get('button[aria-label="Collapse children of Root A"]').trigger('click');
    await nextTick();
    await chooseSleeveAction(wrapper, 'Root A', 'Add sub-sleeve');
    const newSleeve = draft.sleeves.find((item) => item.sleeve_key === 'sleeve-new-1');
    expect(newSleeve).toMatchObject({
      parent_sleeve_key: 'root-a',
      target_pct: '',
      drift_band_pp: '',
      enabled: true,
    });
    expect(
      wrapper.get('tr[data-sleeve-key="sleeve-new-1"]').attributes('data-parent-sleeve-key'),
    ).toBe('root-a');
    expect(
      wrapper.find('input[aria-label="Target percent within Root A for sleeve-new-1"]').exists(),
    ).toBe(true);

    await chooseSleeveAction(wrapper, 'sleeve-new-1', 'Allocation settings');
    await setSleeveSelectValue(wrapper, 'Parent sleeve for sleeve-new-1', 'Root B');
    expect(
      draft.sleeves.find((item) => item.sleeve_key === 'sleeve-new-1')?.parent_sleeve_key,
    ).toBe('root-b');
    expect(
      wrapper.get('tr[data-sleeve-key="sleeve-new-1"]').attributes('data-parent-sleeve-key'),
    ).toBe('root-b');
    expect(
      wrapper.find('input[aria-label="Target percent within Root B for sleeve-new-1"]').exists(),
    ).toBe(true);
    wrapper.unmount();
  });

  it('requires an explicit holdings destination when disabling and clears reassignment on reenable', async () => {
    const draft = reactive(createEmptyPolicyDraft());
    draft.sleeves = [
      sleeve('us', { display_name: 'US equities' }),
      sleeve('other', { display_name: 'Other' }),
    ];
    draft.reassignments = { us: 'stale' };
    draft.reassignmentHoldings = { us: ['OLD'] };
    const wrapper = mount(PolicySleevesEditor, {
      props: {
        draft,
        positions: [position('AAPL', 'us'), position('BND', null, 'us')],
        validationErrors: [],
        sourceRevisionId: null,
        'onUpdate:sleeves': (next: EditableSleeve[]) => {
          draft.sleeves = next;
        },
        'onUpdate:reassignments': (
          next: Record<string, string>,
          holdings: Record<string, string[]>,
        ) => {
          draft.reassignments = next;
          draft.reassignmentHoldings = holdings;
        },
      },
    });

    await setSleeveCheckboxValue(wrapper, 'Enabled US equities', false);
    expect(draft.sleeves.find((item) => item.sleeve_key === 'us')?.enabled).toBe(false);
    await setSleeveSelectValue(wrapper, 'Reassign holdings from US equities', 'Other');
    expect(draft.reassignments).toEqual({ us: 'other' });
    expect(draft.reassignmentHoldings).toEqual({ us: ['AAPL', 'BND'] });

    await setSleeveCheckboxValue(wrapper, 'Disabled US equities', true);
    expect(draft.sleeves.find((item) => item.sleeve_key === 'us')?.enabled).toBe(true);
    expect(draft.reassignments).toEqual({});
    expect(draft.reassignmentHoldings).toEqual({});
  });

  it('cancels two-step deletion and resets pending child choices on source revision changes', async () => {
    const draft = reactive(createEmptyPolicyDraft());
    draft.sleeves = [
      sleeve('parent', { display_name: 'Parent' }),
      sleeve('child', { display_name: 'Child', parent_sleeve_key: 'parent' }),
      sleeve('other', { display_name: 'Other' }),
    ];
    const wrapper = mount(PolicySleevesEditor, {
      props: {
        draft,
        positions: null,
        validationErrors: [],
        sourceRevisionId: 'revision-1',
        'onUpdate:sleeves': (next: EditableSleeve[]) => {
          draft.sleeves = next;
        },
      },
    });

    await chooseSleeveAction(wrapper, 'Parent', 'Delete allocation');
    await setSleeveSelectValue(wrapper, 'Move child “Child” under', 'Other');
    const cancelButton = wrapper.findAll('button').find((button) => button.text() === 'Cancel');
    expect(cancelButton).toBeDefined();
    await cancelButton!.trigger('click');
    expect(sleeveDeletionPanel(wrapper) !== undefined).toBe(false);
    expect(draft.sleeves.map((item) => item.sleeve_key)).toEqual(['parent', 'child', 'other']);

    await chooseSleeveAction(wrapper, 'Parent', 'Delete allocation');
    await setSleeveSelectValue(wrapper, 'Move child “Child” under', 'Other');
    await wrapper.setProps({ sourceRevisionId: 'revision-2' });
    expect(sleeveDeletionPanel(wrapper) !== undefined).toBe(false);
    expect(draft.sleeves.map((item) => item.sleeve_key)).toEqual(['parent', 'child', 'other']);
  });

  it('displays a top-level child reparent selection before deletion is confirmed', async () => {
    const draft = reactive(createEmptyPolicyDraft());
    draft.sleeves = [
      sleeve('parent', { display_name: 'Parent' }),
      sleeve('child', { display_name: 'Child', parent_sleeve_key: 'parent' }),
    ];
    const wrapper = mount(PolicySleevesEditor, {
      props: {
        draft,
        positions: null,
        validationErrors: [],
        sourceRevisionId: 'revision-1',
        'onUpdate:sleeves': (next: EditableSleeve[]) => {
          draft.sleeves = next;
        },
      },
    });

    await chooseSleeveAction(wrapper, 'Parent', 'Delete allocation');
    const childParentLabel = 'Move child “Child” under';
    await setSleeveSelectValue(wrapper, childParentLabel, 'Top level');

    const { triggerId } = sleeveSelect(wrapper, childParentLabel);
    const childParentTrigger = wrapper.get(`[data-slot="select-trigger"][id="${triggerId}"]`);
    expect(childParentTrigger.text()).toContain('Top level');
    expect(draft.sleeves.find((item) => item.sleeve_key === 'child')?.parent_sleeve_key).toBe(
      'parent',
    );

    const confirmButton = wrapper
      .findAll('button')
      .find((button) => button.text() === 'Confirm delete');
    expect(confirmButton).toBeDefined();
    await confirmButton!.trigger('click');
    expect(draft.sleeves.find((item) => item.sleeve_key === 'parent')).toBeUndefined();
    expect(draft.sleeves.find((item) => item.sleeve_key === 'child')?.parent_sleeve_key).toBeNull();
    wrapper.unmount();
  });

  it('keeps replacement candidate ordering grouped by set and edits enabled metadata', async () => {
    const draft = reactive(createEmptyPolicyDraft());
    draft.sleeves = [
      sleeve('us', { display_name: 'US equities' }),
      sleeve('new', { display_name: 'Transition destination', parent_sleeve_key: 'us' }),
    ];
    draft.allowedSecurities = [
      {
        ticker: 'VTI',
        sleeve_key: 'us',
        sub_sleeve_key: null,
        priority: 0,
        enabled: true,
      },
      {
        ticker: 'ITOT',
        sleeve_key: 'us',
        sub_sleeve_key: null,
        priority: 1,
        enabled: true,
      },
    ];
    const wrapper = mount(PolicyReplacementSetsEditor, {
      props: {
        draft,
        'onUpdate:allowed-securities': (next) => {
          draft.allowedSecurities = next;
        },
      },
    });
    const table = expectReplacementTable(
      wrapper,
      'Configured replacement ETF candidates and policy settings',
    );
    const enabledToggle = wrapper.findAllComponents(Checkbox)[0]!;
    expect(enabledToggle.props('modelValue')).toBe(true);
    expect(table.querySelectorAll('tbody tr')).toHaveLength(2);

    await wrapper.find('button[aria-label="Move VTI down"]').trigger('click');
    expect(draft.allowedSecurities.map((item) => [item.ticker, item.priority])).toEqual([
      ['ITOT', 0],
      ['VTI', 1],
    ]);

    await replacementInput(wrapper, 'Security ticker').setValue('ITOT-EDITED');
    expect(draft.allowedSecurities[0]?.ticker).toBe('ITOT-EDITED');
    const itotRow = wrapper
      .findAll('tbody tr')
      .find((row) => row.find('button[aria-label="Remove ITOT-EDITED"]').exists());
    if (!itotRow) throw new Error('Replacement row not found: ITOT-EDITED');
    itotRow.findComponent(Checkbox).vm.$emit('update:modelValue', false);
    await nextTick();
    expect(draft.allowedSecurities[0]?.enabled).toBe(false);
    await wrapper.find('button[aria-label="Remove ITOT-EDITED"]').trigger('click');
    expect(draft.allowedSecurities.map((item) => item.ticker)).toEqual(['VTI']);
  });

  it('shows active-only overrides, supports Add override picker and manual entry, and repairs invalid targets', async () => {
    const draft = reactive(createEmptyPolicyDraft());
    draft.sleeves = [
      sleeve('us', { display_name: 'US equities' }),
      sleeve('direct', { display_name: 'Direct index', parent_sleeve_key: 'us' }),
      sleeve('other', { display_name: 'Other' }),
      sleeve('disabled', { display_name: 'Legacy disabled', enabled: false }),
    ];
    draft.overrides = [
      { ticker: 'AAPL', sleeve_key: 'us', sub_sleeve_key: 'direct' },
      { ticker: 'OLD', sleeve_key: 'disabled', sub_sleeve_key: null },
      { ticker: 'GONE', sleeve_key: 'deleted', sub_sleeve_key: null },
    ];
    const wrapper = mount(PolicyHoldingOverridesEditor, {
      props: {
        draft,
        positions: [
          position('AAPL', 'us', 'direct'),
          position('AAPL', 'us', 'direct'),
          position('MSFT', 'us', 'direct'),
        ],
        portfolioAvailable: true,
        portfolioLoading: false,
        'onUpdate:overrides': (next) => {
          draft.overrides = next;
        },
      },
    });
    expect(wrapper.text()).toContain('Approved replacement ETFs resolve automatically');
    expect(wrapper.text()).toContain('VB / VXF resolve automatically');
    const table = expectOverrideTable(wrapper, 'Active explicit holding overrides by ticker');
    // Only active overrides appear in the table (un-overridden MSFT is excluded from table, available in picker).
    expect(
      [...table.querySelectorAll('tbody tr')].map((row) =>
        row.getAttribute('data-override-ticker'),
      ),
    ).toEqual(['AAPL', 'OLD', 'GONE']);
    expect(overrideRow(wrapper, 'AAPL').text()).toContain('us → direct');

    // Add un-overridden holding MSFT via picker -> Other.
    await chooseLabeledSelectOption(wrapper, 'Pick held ticker', 'MSFT (us → direct)');
    await chooseLabeledSelectOption(wrapper, 'Destination sleeve', 'Other');
    await wrapper.get('button[id$="-add-button"]').trigger('click');
    await nextTick();
    expect(draft.overrides.find((item) => item.ticker === 'MSFT')).toEqual({
      ticker: 'MSFT',
      sleeve_key: 'other',
      sub_sleeve_key: null,
    });

    // Add manual custom ticker NVDA -> US equities -> Direct index.
    await wrapper.get('input[id$="-add-ticker"]').setValue(' nvda ');
    await chooseLabeledSelectOption(wrapper, 'Destination sleeve', 'US equities');
    await chooseLabeledSelectOption(wrapper, 'Destination sub-sleeve', 'Direct index');
    await wrapper.get('button[id$="-add-button"]').trigger('click');
    await nextTick();
    expect(draft.overrides.find((item) => item.ticker === 'NVDA')).toEqual({
      ticker: 'NVDA',
      sleeve_key: 'us',
      sub_sleeve_key: 'direct',
    });

    await openOverrideSelect(wrapper, 'OLD');
    const disabledAssignment = wrapper
      .findAllComponents(SelectItem)
      .find((item) => item.text().includes('Current sleeve — disabled'));
    expect(disabledAssignment).toBeDefined();
    expect(disabledAssignment!.props('disabled')).toBe(true);
    await setOverrideSelectValue(wrapper, 'OLD', 'Other');
    expect(draft.overrides.find((item) => item.ticker === 'OLD')).toEqual({
      ticker: 'OLD',
      sleeve_key: 'other',
      sub_sleeve_key: null,
    });

    await openOverrideSelect(wrapper, 'GONE');
    const missingAssignment = wrapper
      .findAllComponents(SelectItem)
      .find((item) => item.text().includes('Current sleeve — missing target'));
    expect(missingAssignment).toBeDefined();
    expect(missingAssignment!.props('disabled')).toBe(true);

    await setOverrideSelectValue(wrapper, 'AAPL', 'Other');
    expect(draft.overrides.find((item) => item.ticker === 'AAPL')).toEqual({
      ticker: 'AAPL',
      sleeve_key: 'other',
      sub_sleeve_key: null,
    });
    await setOverrideSelectValue(wrapper, 'AAPL', 'US equities');
    await setOverrideSelectValue(wrapper, 'AAPL', 'Direct index', 'sub-sleeve');
    expect(draft.overrides.find((item) => item.ticker === 'AAPL')).toEqual({
      ticker: 'AAPL',
      sleeve_key: 'us',
      sub_sleeve_key: 'direct',
    });

    await wrapper.get('button[aria-label="Remove override for AAPL"]').trigger('click');
    await nextTick();
    expect(draft.overrides.map((item) => item.ticker)).toEqual(['OLD', 'GONE', 'MSFT', 'NVDA']);
    wrapper.unmount();
  });
  it('emits typed section updates without mutating draft props before the parent applies them', async () => {
    const sleeveDraft = reactive(createEmptyPolicyDraft());
    sleeveDraft.sleeves = [sleeve('us')];
    const sleevesBefore = sleeveDraft.sleeves;
    const sleeveWrapper = mount(PolicySleevesEditor, {
      props: {
        draft: sleeveDraft,
        positions: null,
        validationErrors: [],
        sourceRevisionId: 'source',
      },
    });
    await sleeveWrapper
      .find('input[aria-label="Target percent of portfolio for us"]')
      .setValue('0.00000001');
    expect(sleeveDraft.sleeves).toBe(sleevesBefore);
    expect(sleeveDraft.sleeves[0]?.target_pct).toBe('0');
    const sleeveUpdate = sleeveWrapper.emitted('update:sleeves')?.[0]?.[0] as EditableSleeve[];
    expect(sleeveUpdate[0]?.target_pct).toBe('0.00000001');

    const replacementDraft = reactive(createEmptyPolicyDraft());
    replacementDraft.allowedSecurities = [
      {
        ticker: 'VTI',
        sleeve_key: 'us',
        priority: 0,
        enabled: true,
      },
    ];
    const securitiesBefore = replacementDraft.allowedSecurities;
    const replacementWrapper = mount(PolicyReplacementSetsEditor, {
      props: { draft: replacementDraft },
    });

    await replacementInput(replacementWrapper, 'Security ticker').setValue('VTI-EDITED');
    expect(replacementDraft.allowedSecurities).toBe(securitiesBefore);
    expect(replacementDraft.allowedSecurities[0]?.ticker).toBe('VTI');
    const securityUpdate = replacementWrapper.emitted('update:allowed-securities')?.[0]?.[0] as {
      ticker?: string;
    }[];
    expect(securityUpdate[0]?.ticker).toBe('VTI-EDITED');

    const overrideDraft = reactive(createEmptyPolicyDraft());
    overrideDraft.sleeves = [sleeve('us'), sleeve('other')];
    overrideDraft.overrides = [{ ticker: 'AAPL', sleeve_key: 'us', sub_sleeve_key: null }];
    const overridesBefore = overrideDraft.overrides;
    const overrideWrapper = mount(PolicyHoldingOverridesEditor, {
      props: {
        draft: overrideDraft,
        positions: [position('AAPL', 'us')],
        portfolioAvailable: true,
        portfolioLoading: false,
      },
    });
    await setOverrideSelectValue(overrideWrapper, 'AAPL', 'other');
    expect(overrideDraft.overrides).toBe(overridesBefore);
    expect(overrideDraft.overrides[0]?.sleeve_key).toBe('us');
    const overrideUpdate = overrideWrapper.emitted('update:overrides')?.[0]?.[0] as {
      ticker: string;
      sleeve_key: string;
      sub_sleeve_key: string | null;
    }[];
    expect(overrideUpdate).toEqual([{ ticker: 'AAPL', sleeve_key: 'other', sub_sleeve_key: null }]);

    sleeveWrapper.unmount();
    replacementWrapper.unmount();
    overrideWrapper.unmount();
  });

  it('resets form selections on same and new draft updates with unique row and instance labels', async () => {
    const draft = reactive(createEmptyPolicyDraft());
    draft.sleeves = [
      sleeve('us', { display_name: 'US equities' }),
      sleeve('direct', { display_name: 'Direct index', parent_sleeve_key: 'us' }),
      sleeve('other', { display_name: 'Other' }),
    ];
    draft.overrides = [{ ticker: 'AAPL', sleeve_key: 'us', sub_sleeve_key: null }];
    const wrapper = mount(PolicyHoldingOverridesEditor, {
      props: {
        draft,
        positions: [position('AAPL', 'us')],
        portfolioAvailable: true,
        portfolioLoading: false,
        'onUpdate:overrides': (next) => {
          draft.overrides = next;
        },
      },
    });
    expect(overrideSelect(wrapper, 'AAPL').get('[data-slot="select-trigger"]').text()).toContain(
      'US equities',
    );

    await setOverrideSelectValue(wrapper, 'AAPL', 'Other');
    expect(draft.overrides[0]?.sleeve_key).toBe('other');
    expect(overrideSelect(wrapper, 'AAPL').get('[data-slot="select-trigger"]').text()).toContain(
      'Other',
    );
    draft.overrides = [{ ticker: 'AAPL', sleeve_key: 'us', sub_sleeve_key: 'direct' }];
    await nextTick();
    expect(
      overrideSelect(wrapper, 'AAPL', 'sub-sleeve').get('[data-slot="select-trigger"]').text(),
    ).toContain('Direct index');

    const replacementDraft = reactive(createEmptyPolicyDraft());
    replacementDraft.sleeves = [sleeve('us'), sleeve('other')];
    replacementDraft.overrides = [{ ticker: 'MSFT', sleeve_key: 'other', sub_sleeve_key: null }];
    await wrapper.setProps({ draft: replacementDraft, positions: [position('MSFT', 'us')] });
    expect(overrideSelect(wrapper, 'MSFT').get('[data-slot="select-trigger"]').text()).toContain(
      'other',
    );
    const table = expectOverrideTable(wrapper, 'Active explicit holding overrides by ticker');
    expect(
      [...table.querySelectorAll('tbody tr')].map((row) =>
        row.getAttribute('data-override-ticker'),
      ),
    ).toEqual(['MSFT']);

    const siblingDraft = reactive(createEmptyPolicyDraft());
    siblingDraft.sleeves = [sleeve('us'), sleeve('other')];
    siblingDraft.overrides = [{ ticker: 'GOOG', sleeve_key: 'us', sub_sleeve_key: null }];
    const siblings = mount({
      components: { PolicyHoldingOverridesEditor },
      setup: () => ({
        firstDraft: replacementDraft,
        secondDraft: siblingDraft,
        firstPositions: [position('MSFT', 'us')],
        secondPositions: [position('GOOG', 'us')],
      }),
      template: `
        <div>
          <PolicyHoldingOverridesEditor
            :draft="firstDraft"
            :positions="firstPositions"
            :portfolio-available="true"
            :portfolio-loading="false"
          />
          <PolicyHoldingOverridesEditor
            :draft="secondDraft"
            :positions="secondPositions"
            :portfolio-available="true"
            :portfolio-loading="false"
          />
        </div>
      `,
    });
    const rowControls = siblings.findAll('table tbody button[data-slot="select-trigger"]');
    expect(rowControls).toHaveLength(4);
    expect(new Set(rowControls.map((control) => control.attributes('id'))).size).toBe(4);
    const labelIds = rowControls.map((control) => control.attributes('aria-labelledby'));
    expect(new Set(labelIds).size).toBe(4);
    expect(
      labelIds.map((labelId) =>
        siblings.element.querySelector(`[id="${labelId}"]`)?.textContent?.trim(),
      ),
    ).toEqual([
      'Destination sleeve for MSFT',
      'Destination sub-sleeve for MSFT',
      'Destination sleeve for GOOG',
      'Destination sub-sleeve for GOOG',
    ]);
    wrapper.unmount();
    siblings.unmount();
  });
  it('renders holding feedback with shadcn alerts and accessible roles', async () => {
    const loading = mount(PolicyHoldingOverridesEditor, {
      props: {
        draft: createEmptyPolicyDraft(),
        positions: null,
        portfolioAvailable: false,
        portfolioLoading: true,
      },
    });
    const loadingBanner = loading.get('[data-slot="alert"]');
    expect(loadingBanner.attributes('role')).toBe('status');
    expect(loadingBanner.text()).toContain('Loading the current single-account holding list');

    const unavailableDraft = reactive(createEmptyPolicyDraft());
    unavailableDraft.sleeves = [sleeve('us'), sleeve('other')];
    unavailableDraft.overrides = [{ ticker: 'SAVED', sleeve_key: 'us', sub_sleeve_key: null }];
    const unavailable = mount(PolicyHoldingOverridesEditor, {
      props: {
        draft: unavailableDraft,
        positions: null,
        portfolioAvailable: false,
        portfolioLoading: false,
      },
    });
    expect(unavailable.get('[data-slot="alert"]').text()).toContain(
      'Current holdings are unavailable. Existing saved overrides remain editable below, and you can still enter a ticker manually.',
    );
    const unavailableTable = expectOverrideTable(
      unavailable,
      'Active explicit holding overrides by ticker',
    );
    expect(
      [...unavailableTable.querySelectorAll('tbody tr')].map((row) =>
        row.getAttribute('data-override-ticker'),
      ),
    ).toEqual(['SAVED']);
    expect(unavailable.find('button[data-slot="select-trigger"]').exists()).toBe(true);

    const empty = mount(PolicyHoldingOverridesEditor, {
      props: {
        draft: createEmptyPolicyDraft(),
        positions: [position('AAPL', 'us')],
        portfolioAvailable: true,
        portfolioLoading: false,
      },
    });
    const emptyTable = expectOverrideTable(empty, 'Active explicit holding overrides by ticker');
    expect(emptyTable.querySelector('[data-slot="empty-title"]')?.textContent).toBe(
      'No explicit holding overrides',
    );
    expect(emptyTable.querySelectorAll('tbody tr[data-override-ticker]')).toHaveLength(0);
    loading.unmount();
    unavailable.unmount();
    empty.unmount();
    const invalidDraft = reactive(createEmptyPolicyDraft());
    invalidDraft.sleeves = [sleeve('us')];
    const validation = mount(PolicySleevesEditor, {
      props: {
        draft: invalidDraft,
        positions: null,
        validationErrors: [
          {
            code: 'top_level_target_sum',
            message: 'Enabled targets must sum to 100%',
            section: 'sleeves',
            field: 'target_pct',
            sleeve_key: 'us',
          },
        ],
        sourceRevisionId: null,
      },
    });
    const validationAlert = validation.get('[role="status"]');
    expect(validationAlert.attributes('aria-live')).toBe('polite');
    expect(validationAlert.text()).toContain('Enabled targets must sum to 100%');
    expect(
      validation
        .get('input[aria-label="Target percent of portfolio for us"]')
        .attributes('aria-invalid'),
    ).toBe('true');

    const overrideValidationDraft = reactive(createEmptyPolicyDraft());
    overrideValidationDraft.sleeves = [sleeve('us')];
    overrideValidationDraft.overrides = [
      { ticker: 'AAPL', sleeve_key: 'missing', sub_sleeve_key: null },
    ];
    const overrideValidation = mount(PolicyHoldingOverridesEditor, {
      props: {
        draft: overrideValidationDraft,
        positions: [position('AAPL', 'us')],
        portfolioAvailable: true,
        portfolioLoading: false,
        validationErrors: [
          {
            code: 'missing_override_sleeve',
            message: 'Assigned override sleeve does not exist.',
            section: 'overrides',
            field: 'sleeve_key',
            ticker: 'AAPL',
          },
          {
            code: 'unknown_override_ticker',
            message: 'Ticker GONE is not in portfolio holdings.',
            section: 'overrides',
            field: 'ticker',
            ticker: 'GONE',
          },
        ],
      },
    });
    expect(overrideValidation.text()).toContain('Assigned override sleeve does not exist.');
    expect(overrideValidation.get('[role="alert"]').text()).toContain(
      'Ticker GONE is not in portfolio holdings.',
    );
    expect(
      overrideSelect(overrideValidation, 'AAPL')
        .get('[data-slot="select-trigger"]')
        .attributes('aria-invalid'),
    ).toBe('true');

    const errorDraft = reactive(createEmptyPolicyDraft());
    errorDraft.sleeves = [sleeve('parent'), sleeve('child', { parent_sleeve_key: 'parent' })];
    const editor = mount(PolicySleevesEditor, {
      props: {
        draft: errorDraft,
        positions: null,
        validationErrors: [],
        sourceRevisionId: null,
      },
    });
    await setSleeveCheckboxValue(editor, 'Enabled parent', false);
    const alert = editor.get('[role="alert"]');
    expect(alert.text()).toBe(
      'Disable or reparent enabled child sleeves before disabling this parent.',
    );
  });

  it('surfaces conflicting multi-role sleeves and orphaned ETF candidates inline in PolicySleevesEditor', async () => {
    const draft = reactive(createEmptyPolicyDraft());
    draft.sleeves = [
      sleeve('us', {
        display_name: 'US equities',
        is_direct_index_container: true,
        is_cash_sleeve: true,
      }),
      sleeve('new', { display_name: 'New destination', parent_sleeve_key: 'us' }),
      sleeve('intl', { display_name: 'International' }),
    ];
    draft.allowedSecurities = [
      {
        ticker: 'ORPHAN',
        sleeve_key: 'missing-parent',
        sub_sleeve_key: 'missing-child',
        priority: 0,
        enabled: true,
      },
      {
        ticker: 'UNASSIGNED',
        sleeve_key: '',
        sub_sleeve_key: null,
        priority: 1,
        enabled: true,
      },
    ];
    const wrapper = mount(PolicySleevesEditor, {
      props: {
        draft,
        positions: null,
        validationErrors: [
          {
            code: 'invalid_allowed_security',
            message: 'Allowed ETFs must reference enabled draft sleeves',
            section: 'allowed_securities',
            field: 'sleeve_key',
            sleeve_key: 'us',
            ticker: 'VTI',
          },
        ],
        sourceRevisionId: null,
        'onUpdate:sleeves': (next: EditableSleeve[]) => {
          draft.sleeves = next;
        },
        'onUpdate:allowed-securities': (next) => {
          draft.allowedSecurities = next;
        },
      },
    });

    // Multi-role sleeve shows explicit invalid state & error, and normalizes cleanly when selected.
    const roleTrigger = selectByLabel(wrapper, 'Sleeve role for US equities').get(
      '[data-slot="select-trigger"]',
    );
    expect(roleTrigger.text()).toContain('Invalid / Multiple roles');
    expect(roleTrigger.attributes('aria-invalid')).toBe('true');
    await chooseLabeledSelectOption(
      wrapper,
      'Sleeve role for US equities',
      'US Equities Container',
    );
    expect(draft.sleeves[0]).toMatchObject({
      is_direct_index_container: true,
      is_direct_index_sleeve: false,
      is_transition_destination: false,
      is_cash_sleeve: false,
    });

    // Row-level allowed_securities error is displayed directly in the sleeve's replacements cell.
    expect(wrapper.get('tr[data-sleeve-key="us"]').text()).toContain(
      'VTI: Allowed ETFs must reference enabled draft sleeves',
    );

    // Orphaned / unassigned ETF candidates appear in inline cleanup panel for reassignment & deletion.
    const cleanup = wrapper.get('[data-orphaned-etf-cleanup]');
    expect(cleanup.text()).toContain('ORPHAN');
    expect(cleanup.text()).toContain('UNASSIGNED');

    await chooseLabeledSelectOption(wrapper, 'Reassign sleeve for ORPHAN', 'US equities');
    expect(draft.allowedSecurities[0]?.sleeve_key).toBe('us');
    // Still flagged because sub-sleeve 'missing-child' is not under 'us' yet; reassign sub-sleeve next.
    await chooseLabeledSelectOption(wrapper, 'Reassign sub-sleeve for ORPHAN', 'New destination');
    expect(draft.allowedSecurities[0]).toMatchObject({
      ticker: 'ORPHAN',
      sleeve_key: 'us',
      sub_sleeve_key: 'new',
    });

    await wrapper.get('button[aria-label="Remove orphaned candidate UNASSIGNED"]').trigger('click');
    await nextTick();
    expect(draft.allowedSecurities.map((item) => item.ticker)).toEqual(['ORPHAN']);
    expect(wrapper.find('[data-orphaned-etf-cleanup]').exists()).toBe(false);
    wrapper.unmount();
  });

  it('normalizes untrimmed override tickers consistently and edits/removes duplicate malformed rows by index', async () => {
    const draft = reactive(createEmptyPolicyDraft());
    draft.sleeves = [
      sleeve('us', { display_name: 'US equities' }),
      sleeve('other', { display_name: 'Other' }),
    ];
    draft.overrides = [
      { ticker: ' AAPL ', sleeve_key: 'us', sub_sleeve_key: null },
      { ticker: ' AAPL ', sleeve_key: 'other', sub_sleeve_key: null },
    ];
    const wrapper = mount(PolicyHoldingOverridesEditor, {
      props: {
        draft,
        positions: [position('AAPL', 'us')],
        portfolioAvailable: true,
        portfolioLoading: false,
        validationErrors: [
          {
            code: 'duplicate_override',
            message: 'Each security can have at most one override',
            section: 'overrides',
            field: 'sleeve_key',
            ticker: 'AAPL',
          },
        ],
        'onUpdate:overrides': (next) => {
          draft.overrides = next;
        },
      },
    });

    // Untrimmed ' AAPL ' matches 'AAPL' inline rather than leaking to the unmatched alert.
    expect(wrapper.find('[role="alert"][data-slot="alert"]').exists()).toBe(false);
    expect(wrapper.text()).toContain('Each security can have at most one override');

    // Duplicate rows keep distinct DOM control IDs and remove/edit operates strictly by row index.
    const rowTriggers = wrapper.findAll('table tbody button[data-slot="select-trigger"]');
    expect(rowTriggers).toHaveLength(4);
    expect(new Set(rowTriggers.map((trigger) => trigger.attributes('id'))).size).toBe(4);

    const removeButtons = wrapper.findAll('button[aria-label^="Remove override for "]');
    expect(removeButtons).toHaveLength(2);
    await removeButtons[1]!.trigger('click');
    await nextTick();
    expect(draft.overrides).toEqual([{ ticker: ' AAPL ', sleeve_key: 'us', sub_sleeve_key: null }]);
    wrapper.unmount();
  });
});
