import { expect, test } from './fixtures';
import type { PolicyResponse, PolicySaveResponse } from '../src/types/api';

test('sleeve roles reassign, save, and reload through the real policy endpoint', async ({
  seededApp,
  page,
}) => {
  await page.goto(new URL('/#/policy', seededApp.baseUrl).toString());
  const policyResponse = await page.request.get(`${seededApp.apiBaseUrl}/api/v1/policy`);
  expect(policyResponse.status()).toBe(200);
  const initial = (await policyResponse.json()) as PolicyResponse;
  const initialPolicy = initial.policy;
  if (!initialPolicy) throw new Error('The E2E policy fixture must start with a saved policy.');
  const initialUs = initialPolicy.sleeves.find((sleeve) => sleeve.is_direct_index_container);
  const initialCash = initialPolicy.sleeves.find((sleeve) => sleeve.is_cash_sleeve);
  if (!initialUs || !initialCash)
    throw new Error('The E2E policy fixture must have both sleeve roles.');
  const roles = page.getByRole('button', { name: 'Sleeve roles' });
  await roles.press('Enter');
  const usRole = page.getByRole('combobox', { name: 'US equities · Required' });
  const cashRole = page.getByRole('combobox', { name: 'Cash · Optional' });
  const usRow = page.locator(`[data-sleeve-key="${initialUs.sleeve_key}"]`);
  const cashRow = page.locator(`[data-sleeve-key="${initialCash.sleeve_key}"]`);
  const expand = (name: string) =>
    page.getByRole('button', { name: `Edit ${name} and ETF preference`, exact: true });

  await expect(usRole).toContainText(initialUs.display_name);
  await expect(cashRole).toContainText(initialCash.display_name);
  const renamedUs = `${initialUs.display_name} renamed`;
  await expand(initialUs.display_name).press('Enter');
  await usRow.getByRole('textbox', { name: 'Sleeve name' }).fill(renamedUs);
  await expect(usRole).toContainText(renamedUs);
  await expect(usRow.getByText('Required US sleeve.', { exact: false })).toBeVisible();
  await expect(usRow.getByRole('button', { name: /^Remove sleeve:/ })).toHaveCount(0);
  await usRow.getByRole('textbox', { name: 'Sleeve name' }).fill(initialUs.display_name);
  await usRole.click();
  await expect(
    page.getByRole('option', { name: initialCash.display_name, exact: true }),
  ).toBeDisabled();
  await page.keyboard.press('Escape');
  await cashRole.click();
  await page.getByRole('option', { name: 'None', exact: true }).click();
  await usRole.click();
  await page.getByRole('option', { name: initialCash.display_name, exact: true }).click();
  await cashRole.click();
  await page.getByRole('option', { name: initialUs.display_name, exact: true }).click();

  await usRole.click();
  await expect(
    page.getByRole('option', { name: initialCash.display_name, exact: true }),
  ).toBeEnabled();
  await page.keyboard.press('Escape');
  await expect(
    page.getByText(
      'Current weights are unavailable until the new assignments are saved and checked.',
    ),
  ).toBeVisible();
  await expect(usRow.locator('.sleeve-weight')).toContainText('Unavailable');
  await expect(cashRow.locator('.sleeve-weight')).toContainText('Unavailable');
  await expect(
    usRow.getByRole('button', { name: `Remove sleeve: ${initialUs.display_name}` }),
  ).toBeEnabled();
  const save = page.waitForResponse(
    (response) =>
      response.url().includes('/api/v1/policy') && response.request().method() === 'PUT',
  );
  await page.getByRole('button', { name: 'Save Policy' }).click();
  const response = await save;
  expect(response.status()).toBe(200);
  const saved = ((await response.json()) as PolicySaveResponse).policy;
  const reassignedUs = saved.sleeves.find((sleeve) => sleeve.is_direct_index_container)!;
  const reassignedCash = saved.sleeves.find((sleeve) => sleeve.is_cash_sleeve)!;
  expect(reassignedUs.sleeve_key).toBe(initialCash.sleeve_key);
  expect(reassignedCash.sleeve_key).toBe(initialUs.sleeve_key);
  for (const original of initialPolicy.sleeves) {
    const updated = saved.sleeves.find((sleeve) => sleeve.sleeve_key === original.sleeve_key)!;
    expect({
      display_name: updated.display_name,
      target_pct: updated.target_pct,
      drift_band_pp: updated.drift_band_pp,
      etfs: updated.etfs,
      sort_order: updated.sort_order,
    }).toEqual({
      display_name: original.display_name,
      target_pct: original.target_pct,
      drift_band_pp: original.drift_band_pp,
      etfs: original.etfs,
      sort_order: original.sort_order,
    });
  }
  await page.reload();
  await roles.click();
  await expect(usRole).toContainText(initialCash.display_name);
  await expect(cashRole).toContainText(initialUs.display_name);
});
test('policy keeps a draft across navigation and links rejected saves to the correction', async ({
  seededApp,
  page,
}) => {
  await page.goto(new URL('/#/policy', seededApp.baseUrl).toString());
  const save = page.getByRole('button', { name: 'Save policy' });
  const status = page.locator('#policy-save-status');
  const rate = page.getByRole('textbox', { name: 'Short-term marginal tax rate (%)' });
  const policyEndpoint = `${seededApp.apiBaseUrl}/api/v1/policy`;
  const committed = () => page.request.get(policyEndpoint).then((response) => response.json());
  const original = await committed();
  const writes: string[] = [];
  page.on('request', (request) => {
    if (/^(PUT|POST|PATCH|DELETE)$/.test(request.method()))
      writes.push(new URL(request.url()).pathname);
  });
  await expect(status).toHaveText('Saved');
  await expect(save).toBeDisabled();
  await expect(rate).toBeEditable();
  await rate.focus();
  const priorRate = await rate.inputValue();
  await rate.press('End');
  await rate.pressSequentially('.5');
  await expect(rate).toHaveValue(`${priorRate}.5`);
  await rate.fill('120');
  await expect(status).toHaveText('Unsaved changes');
  await rate.fill(priorRate);
  await expect(save).toBeDisabled();
  await rate.fill('120');
  await page.getByRole('link', { name: /^Overview/ }).click();
  await page.getByRole('link', { name: /^Allocation Policy/ }).click();
  await expect(rate).toHaveValue('120');
  await expect(status).toHaveText('Unsaved changes');
  expect(writes).toEqual([]);

  const nextPut = () =>
    page.waitForResponse(
      (response) =>
        response.request().method() === 'PUT' && response.url().endsWith('/api/v1/policy'),
    );
  const rejected = nextPut();
  await save.click();
  expect((await rejected).status()).toBe(422);
  await expect(status).toHaveText('Save not confirmed');
  await expect(save).toBeFocused();
  await expect(rate).toHaveValue('120');
  expect(await committed()).toEqual(original);
  await page.setViewportSize({ width: 320, height: 844 });
  await page.getByRole('link', { name: '1 field to correct' }).click();
  await expect(rate).toBeFocused();
  await expect(rate).toHaveAccessibleDescription('Enter a percentage from 0 to 100.');
  expect(
    await rate.evaluate(
      (input) =>
        input.getBoundingClientRect().top >
        document.querySelector('.policy-heading')!.getBoundingClientRect().bottom,
    ),
  ).toBe(true);

  await rate.fill('0');
  const wrongOrder = nextPut();
  await rate.press('Enter');
  expect((await wrongOrder).status()).toBe(422);
  await expect(rate).toHaveAccessibleDescription(
    'Enter a short-term rate at least as high as the long-term rate.',
  );
  await page.getByRole('link', { name: '1 field to correct' }).press('Enter');
  await expect(rate).toBeFocused();

  const exactRate = '45.1234567890123456789';
  await rate.press('ControlOrMeta+a');
  await rate.pressSequentially(exactRate);
  await rate.press('Tab');
  await expect(rate).toHaveValue(exactRate);
  await rate.focus();
  await expect(rate).toHaveValue(exactRate);
  expect(await page.evaluate(() => window.scrollY)).toBeGreaterThan(56);
  await rate.press('Enter');
  await expect(status).toContainText('Policy saved.');
  await expect(save).toBeDisabled();
  await expect(save).toBeFocused();
  await expect(save).toBeInViewport({ ratio: 1 });
  await expect(status).toBeInViewport({ ratio: 1 });
  await page.reload();
  await expect(rate).toHaveValue(exactRate);
  expect((await committed()).policy.settings.short_term_tax_rate).toBe('0.451234567890123456789');
  expect(writes).toEqual(['/api/v1/policy', '/api/v1/policy', '/api/v1/policy']);
});

test('allocation edits keep exact totals and reveal hidden corrections before a real save', async ({
  seededApp,
  page,
}) => {
  await page.setViewportSize({ width: 320, height: 844 });
  await page.goto(new URL('/#/policy', seededApp.baseUrl).toString());
  const save = page.getByRole('button', { name: 'Save policy' });
  const equity = page.getByRole('textbox', { name: 'Target for Synthetic equities (%)' });
  const cash = page.getByRole('textbox', { name: 'Target for Synthetic cash (%)' });
  const band = page.getByRole('textbox', { name: 'Drift band for Synthetic equities (pp)' });
  const total = page.locator('#policy-target-total');
  await expect(equity).toHaveValue('90.00');
  await equity.focus();
  await expect(equity).toHaveValue('90');
  await expect(page.locator('#policy-save-status')).toHaveText('Saved');
  await equity.press('End');
  await equity.pressSequentially('.500');
  await expect(equity).toHaveValue('90.500');
  await cash.focus();
  await expect(equity).toHaveValue('90.50');
  await equity.focus();
  await expect(equity).toHaveValue('90.500');
  await band.focus();
  await expect(band).toHaveValue('10');
  await band.press('End');
  await band.pressSequentially('.500');
  await expect(band).toHaveValue('10.500');
  await equity.focus();
  await expect(band).toHaveValue('10.50');
  await band.focus();
  await expect(band).toHaveValue('10.500');
  await equity.fill('89.75');
  await expect(total.getByText('99.75%', { exact: true })).toBeVisible();
  await page.getByRole('link', { name: /Add 0.25 pp to reach 100%/ }).click();
  await expect(total).toBeFocused();
  await expect(save).toBeDisabled();
  const delta = `0.${'0'.repeat(38)}1`;
  for (const [value, action] of [
    [`90.${delta.slice(2)}`, 'Remove'],
    [`89.${'9'.repeat(39)}`, 'Add'],
  ] as const) {
    await equity.fill(value);
    await expect(total).toContainText(`${action} ${delta} pp to reach 100%.`);
    await expect(save).toBeDisabled();
    await expect(page.locator('.policy-status a')).toBeInViewport({ ratio: 1 });
    expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBe(320);
  }
  await equity.fill('-1');
  await cash.fill('101');
  await expect(equity).toHaveAccessibleDescription('Enter a target of 0% or more.');
  await expect(save).toBeDisabled();
  await equity.fill('abc');
  await expect(equity).toHaveAccessibleDescription('Enter a target percentage.');
  await expect(save).toBeDisabled();
  await equity.fill('89.99999999999999999999');
  await cash.fill('10.00000000000000000001');
  await band.fill('-0.00000000000000000001');
  await expect(band).toHaveAccessibleDescription('Enter a band of 0 pp or more.');
  await expect(save).toBeDisabled();
  await band.fill('10');

  const toggle = page.getByRole('button', { name: 'Edit Synthetic equities and ETF preference' });
  await toggle.press('Enter');
  const name = page.getByRole('textbox', { name: 'Sleeve name' });
  await name.fill('');
  await name.press('Escape');
  await expect(name).toHaveCount(0);
  await expect(
    page.getByRole('button', { name: 'Edit Unnamed sleeve and ETF preference' }),
  ).toBeFocused();
  await page.getByRole('link', { name: /1 field to correct/ }).click();
  await expect(name).toBeFocused();
  await expect(name).toHaveAccessibleDescription('Enter a sleeve name.');
  await name.fill('Synthetic equities');
  await expect(total).toContainText('100.00%');
  await expect(save).toBeEnabled();
  const cashBand = page.getByRole('textbox', { name: 'Drift band for Synthetic cash (pp)' });
  await cashBand.fill('2');
  await cashBand.evaluate((input) => input.scrollIntoView({ block: 'center' }));
  expect(await page.evaluate(() => window.scrollY)).toBeGreaterThan(56);
  const saved = page.waitForResponse(
    (response) =>
      response.request().method() === 'PUT' && response.url().endsWith('/api/v1/policy'),
  );
  await cashBand.press('Enter');
  expect((await saved).status()).toBe(200);
  await expect(page.locator('#policy-save-status')).toContainText('Policy saved.');
  await expect(save).toBeFocused();
  await expect(save).toBeInViewport({ ratio: 1 });
  await expect(page.locator('#policy-save-status')).toBeInViewport({ ratio: 1 });
  await page.reload();
  await expect(equity).toHaveValue('89.99999999999999999999');
  await expect(cash).toHaveValue('10.00000000000000000001');
});
test('policy saves exact gain ceiling, retained-loss credit and explicit exit intent', async ({
  seededApp,
  page,
}) => {
  await page.goto(new URL('/#/policy', seededApp.baseUrl).toString());
  const gainCeiling = page.getByRole('textbox', { name: 'Gross gains allowed (USD)' });
  await gainCeiling.fill('65.00000000000000000001');
  const hold = page.getByRole('radio', { name: 'Hold' });
  const exit = page.getByRole('radio', { name: 'Exit all over time' });
  await expect(hold).toBeChecked();
  await hold.press('ArrowRight');
  await expect(exit).toBeChecked();
  expect(
    await page.request.get(`${seededApp.apiBaseUrl}/api/v1/policy`).then((r) => r.json()),
  ).toMatchObject({ policy: { settings: { stock_exit: 'hold' } } });
  await page.getByRole('link', { name: 'Transition not started' }).press('Enter');
  await expect(page.locator('#policy-transition')).toBeFocused();
  await expect(exit).toBeChecked();
  await page.getByText('How do the two limits interact?', { exact: true }).press('Enter');
  await expect(page.getByText(/A \$500\.00 gain and a \$500\.00 loss/)).toBeVisible();
  const retainedLoss = page.getByRole('textbox', { name: 'Retained-loss target (USD)' });
  await retainedLoss.fill('2345.670000000000001');
  const loss = page.getByRole('textbox', {
    name: 'Short-term realized gain or loss this year (USD)',
  });
  await loss.fill('-450.75');
  const blankRate = page.getByRole('textbox', { name: 'Long-term marginal tax rate (%)' });
  const blankCap = page.getByRole('textbox', { name: 'Maximum added tax (USD)' });
  const blankSettings = [
    [blankRate, 'Not provided'],
    [blankCap, 'Uncapped'],
  ] as const;
  async function expectBlank([input, placeholder]: (typeof blankSettings)[number]) {
    await expect(input).toHaveValue('');
    await expect(input).toHaveAttribute('placeholder', placeholder);
    await expect(input.and(page.locator(':placeholder-shown'))).toBeVisible();
    await expect(input.locator('../..').getByText(/^[%$]$/)).toBeHidden();
  }
  for (const setting of blankSettings) {
    const [input] = setting;
    await input.fill('   ');
    await input.press('Tab');
    await expectBlank(setting);
  }
  await page.getByRole('textbox', { name: 'Minimum loss as a share of sale value (%)' }).fill('0');
  await page.getByRole('textbox', { name: 'Minimum loss per lot (USD)' }).fill('0');
  const save = page.waitForResponse(
    (response) =>
      response.url().includes('/api/v1/policy') && response.request().method() === 'PUT',
  );
  await page.getByRole('button', { name: 'Save Policy' }).click();
  const response = await save;
  expect(response.status()).toBe(200);
  const saved = (await response.json()) as PolicySaveResponse;
  expect(saved.policy.settings.gain_budget_usd).toBe('65.00000000000000000001');
  expect(saved.policy.settings.target_retained_net_loss_usd).toBe('2345.670000000000001');
  await page.reload();
  await expect(gainCeiling).toHaveValue('65.00000000000000000001');
  await expect(exit).toBeChecked();
  await expect(retainedLoss).toHaveValue('2345.670000000000001');
  await expect(page.getByText('$2,345.670000000000001', { exact: true })).toBeVisible();
  await expect(loss).toHaveValue('-450.75');
  await expect(
    page.locator('#policy-tax-settings').getByText('−$450.75', { exact: true }),
  ).toBeVisible();
  const writes: string[] = [];
  page.on('request', (request) => {
    if (request.method() === 'PUT') writes.push(new URL(request.url()).pathname);
  });
  for (const setting of blankSettings) {
    const [input] = setting;
    await expectBlank(setting);
    await input.press('Space');
    await input.press('Space');
    await input.press('Tab');
    await expectBlank(setting);
    await expect(page.locator('#policy-save-status')).toHaveText('Saved');
  }
  expect(writes).toEqual([]);
  expect(saved.policy.settings).toMatchObject({
    stock_exit: 'full',
    ytd_realized_st_usd: '-450.75',
    long_term_tax_rate: null,
    max_incremental_tax_cost_usd: null,
    min_tlh_loss_pct: '0',
    min_tlh_loss_usd: '0',
  });
  await expect(page.getByText('No order submission')).toBeVisible();
  await page.setViewportSize({ width: 390, height: 844 });
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth)).toBe(
    true,
  );
  await expect(page.getByRole('region', { name: 'Top-level allocation targets' })).toBeVisible();
  const associatedSubmits = await page.locator('#allocation-policy-form').evaluate((form) =>
    Array.from((form as HTMLFormElement).elements)
      .filter((control) => control instanceof HTMLButtonElement && control.type === 'submit')
      .map((control) => (control as HTMLButtonElement).name),
  );
  expect(associatedSubmits).toEqual(['save-policy']);
});

test('replacement ETFs edit, rank, save, and reload inside the sleeve', async ({
  seededApp,
  page,
}) => {
  await page.goto(new URL('/#/policy', seededApp.baseUrl).toString());
  const trigger = page.getByRole('button', { name: 'Edit Synthetic equities and ETF preference' });
  const list = page.getByRole('list', { name: 'ETF preference for Synthetic equities' });
  const input = page.getByRole('textbox', { name: 'ETF ticker for Synthetic equities' });
  const save = page.getByRole('button', { name: 'Save policy' });
  const writes: string[] = [];
  page.on('request', (request) => {
    if (request.method() === 'PUT') writes.push(new URL(request.url()).pathname);
  });
  await trigger.press('Enter');
  await expect(trigger).toHaveAttribute('aria-expanded', 'true');
  const band = page.getByRole('textbox', { name: 'Drift band for Synthetic equities (pp)' });
  await band.fill('11');
  await input.fill(' temp ');
  await input.press('Enter');
  await page.getByRole('button', { name: 'Remove TEMP' }).press('Enter');
  await expect(input).toBeFocused();

  const ticker = 'X_12345678901234567890';
  await input.fill(ticker.toLowerCase());
  await input.press('Enter');
  await expect(input).toBeFocused();
  await expect(input).toHaveValue('');
  await input.fill(' itot ');
  await page.getByRole('button', { name: 'Add ETF', exact: true }).click();
  const up = list.getByRole('button', { name: 'Move ITOT up' });
  await up.press('Enter');
  await expect(up).toBeFocused();
  await up.press('Enter');
  await expect(list.getByRole('button', { name: 'Move ITOT down' })).toBeFocused();
  await expect(list.getByRole('listitem')).toHaveText([
    /Rank 1: ITOT/,
    /Rank 2: VTI/,
    new RegExp(ticker),
  ]);
  await page.keyboard.press('Escape');
  await expect(trigger).toBeFocused();
  await expect(list).toBeHidden();
  expect(writes).toEqual([]);

  await page.getByRole('link', { name: /^Overview/ }).click();
  await page.getByRole('link', { name: /^Allocation Policy/ }).click();
  await trigger.click();
  await expect(list.getByRole('listitem').first()).toContainText('Rank 1: ITOT');
  const persisted = page.waitForResponse(
    (response) =>
      response.request().method() === 'PUT' && response.url().endsWith('/api/v1/policy'),
  );
  await save.press('Enter');
  const response = await persisted;
  expect(response.status()).toBe(200);
  const policy = ((await response.json()) as PolicySaveResponse).policy;
  expect(policy.sleeves.find((sleeve) => sleeve.sleeve_key === 'equity')?.etfs).toEqual([
    'ITOT',
    'VTI',
    ticker,
  ]);
  expect(writes).toEqual(['/api/v1/policy']);
  await page.reload();
  await expect(band).toHaveValue('11.00');
  await trigger.click();
  await expect(list.getByRole('listitem')).toHaveText([
    /Rank 1: ITOT/,
    /Rank 2: VTI/,
    new RegExp(ticker),
  ]);
});

test('Wash Sales opens ETF preferences and server rejection reveals the affected fund', async ({
  transitionApp,
  page,
}) => {
  await page.goto(new URL('/#/wash-sales', transitionApp.baseUrl).toString());
  await page
    .getByRole('link', { name: 'Review configured replacement-set assumptions in Policy' })
    .click();
  await expect(page).toHaveURL(/#replacement-sets$/);
  const input = page.getByRole('textbox', { name: 'ETF ticker for Synthetic equities' });
  await expect(input).toBeFocused();
  await expect(page.getByText(/incomplete history does not establish clearance/i)).toBeVisible();
  await input.fill(' itot ');
  await input.press('Enter');
  await expect(input).toHaveAccessibleDescription(
    'ITOT is already listed under Synthetic equities. Each ticker can appear only once.',
  );
  await input.fill(' vxf ');
  await input.press('Enter');
  await expect(input).toHaveAccessibleDescription(
    'VXF is a protected completion fund. Choose another ETF.',
  );

  await input.fill('AAPL');
  await input.press('Enter');
  const band = page.getByRole('textbox', { name: 'Drift band for Synthetic equities (pp)' });
  await band.fill('11');
  await input.press('Escape');
  const rejected = page.waitForResponse(
    (response) =>
      response.request().method() === 'PUT' && response.url().endsWith('/api/v1/policy'),
  );
  await page.getByRole('button', { name: 'Save policy' }).click();
  expect((await rejected).status()).toBe(422);
  await page.getByRole('link', { name: '1 field to correct' }).press('Enter');
  const affected = page.getByRole('group', { name: 'AAPL, rank 2' });
  await expect(affected).toBeFocused();
  await expect(affected).toHaveAccessibleDescription(
    'AAPL: This security is not classified as an ETF. Remove it from the list.',
  );
  await expect(band).toHaveValue('11.00');
  const saved = await page.request.get(`${transitionApp.apiBaseUrl}/api/v1/policy`);
  const policy = ((await saved.json()) as PolicyResponse).policy;
  expect(policy?.sleeves.find((sleeve) => sleeve.sleeve_key === 'equity')?.etfs).toEqual(['ITOT']);
});
test('new sleeves append after sparse saved order through real delete, save, and reload', async ({
  seededApp,
  page,
}) => {
  await page.goto(new URL('/#/policy', seededApp.baseUrl).toString());
  const rows = page.locator('[data-sleeve-key]');
  await expect(rows.first()).toBeVisible();
  const addedKeys: string[] = [];
  for (const name of ['Zero fixture one', 'Zero fixture two']) {
    const before = await rows.evaluateAll((items) =>
      items.map((item) => item.getAttribute('data-sleeve-key')),
    );
    await page.getByRole('button', { name: 'Add sleeve' }).click();
    const key = await rows.evaluateAll(
      (items, previous) =>
        items
          .find((item) => !previous.includes(item.getAttribute('data-sleeve-key')))
          ?.getAttribute('data-sleeve-key') ?? null,
      before,
    );
    if (!key) throw new Error('Added sleeve key was not rendered.');
    addedKeys.push(key);
    const row = page.locator(`[data-sleeve-key="${key}"]`);
    const nameField = row.getByRole('textbox', { name: 'Sleeve name' });
    await expect(nameField).toBeFocused();
    await nameField.fill(name);
    await row.getByRole('textbox', { name: /^Target/ }).fill('0');
    await row.getByRole('textbox', { name: /^Drift band/ }).fill('0');
    const index = await rows.evaluateAll(
      (items, sleeveKey) =>
        items.findIndex((item) => item.getAttribute('data-sleeve-key') === sleeveKey),
      key,
    );
    for (let move = index; move > 0; move -= 1) {
      await row.getByRole('button', { name: `Move ${name} up` }).click();
    }
    await expect(row.getByRole('button', { name: `Move ${name} down` })).toBeFocused();
  }
  const firstSave = page.waitForResponse(
    (response) =>
      response.url().includes('/api/v1/policy') && response.request().method() === 'PUT',
  );
  await page.getByRole('button', { name: 'Save Policy' }).click();
  expect((await firstSave).status()).toBe(200);
  await page.reload();
  await page.setViewportSize({ width: 320, height: 844 });

  for (const key of addedKeys) {
    const row = page.locator(`[data-sleeve-key="${key}"]`);
    await row.getByRole('button', { name: /and ETF preference/ }).click();
    const longName = 'X'.repeat(55);
    await row.getByRole('textbox', { name: 'Sleeve name' }).fill(longName);
    const remove = row.getByRole('button', { name: /^Remove sleeve:/ });
    await remove.press('Enter');
    const dialog = page.getByRole('alertdialog');
    const keep = dialog.getByRole('button', { name: 'Keep sleeve' });
    const confirm = dialog.getByRole('button', { name: 'Remove sleeve' });
    await expect(dialog).toHaveAccessibleName(`Remove ${longName}?`);
    await expect(keep).toBeFocused();
    await expect(dialog).toBeInViewport({ ratio: 1 });
    await expect(keep).toBeInViewport({ ratio: 1 });
    await expect(confirm).toBeInViewport({ ratio: 1 });
    expect(
      await dialog.evaluate(
        (element) => element.scrollLeft === 0 && element.scrollWidth === element.clientWidth,
      ),
    ).toBe(true);
    await page.keyboard.press('Escape');
    await expect(remove).toBeFocused();
    await remove.press('Enter');
    await keep.press('Enter');
    await expect(remove).toBeFocused();
    await remove.press('Enter');
    await confirm.click();
    await expect(row).toHaveCount(0);
    await expect(page.getByRole('button', { name: 'Add sleeve' })).toBeFocused();
  }
  const beforeNew = await rows.evaluateAll((items) =>
    items.map((item) => item.getAttribute('data-sleeve-key')),
  );
  await page.getByRole('button', { name: 'Add sleeve' }).click();
  const newKey = await rows.evaluateAll(
    (items, previous) =>
      items
        .find((item) => !previous.includes(item.getAttribute('data-sleeve-key')))
        ?.getAttribute('data-sleeve-key') ?? null,
    beforeNew,
  );
  if (!newKey) throw new Error('Re-added sleeve key was not rendered.');
  const newRow = page.locator(`[data-sleeve-key="${newKey}"]`);
  await newRow.getByRole('textbox', { name: 'Sleeve name' }).fill('Final zero fixture');
  await newRow.getByRole('textbox', { name: /^Target/ }).fill('0');
  await newRow.getByRole('textbox', { name: /^Drift band/ }).fill('0');
  expect(await rows.last().getAttribute('data-sleeve-key')).toBe(newKey);
  const save = page.waitForResponse(
    (response) =>
      response.url().includes('/api/v1/policy') && response.request().method() === 'PUT',
  );
  await page.getByRole('button', { name: 'Save Policy' }).click();
  const saved = await save;
  expect(saved.status()).toBe(200);
  const policy = ((await saved.json()) as PolicySaveResponse).policy;
  expect(policy.sleeves.at(-1)?.sleeve_key).toBe(newKey);
  expect(policy.sleeves.map((sleeve) => sleeve.sort_order)).toEqual(
    policy.sleeves.map((_, index) => index),
  );
  const persistedOrder = policy.sleeves.map((sleeve) => sleeve.sleeve_key);
  await page.reload();
  await expect(rows).toHaveCount(persistedOrder.length);
  expect(
    await rows.evaluateAll((items) => items.map((item) => item.getAttribute('data-sleeve-key'))),
  ).toEqual(persistedOrder);
});

test('activity filters apply only on request and preserve trimmed query values', async ({
  seededApp,
  page,
}) => {
  const activityUrl = (url: string) => new URL(url).pathname === '/api/v1/activity';
  const requests: URL[] = [];
  page.on('request', (request) => {
    if (activityUrl(request.url())) requests.push(new URL(request.url()));
  });
  await page.goto(new URL('/#/activity', seededApp.baseUrl).toString());
  const apply = page.getByRole('button', { name: 'Apply filters', exact: true });
  await expect(apply).toBeEnabled();
  const initialCount = requests.length;
  const eventType = page.getByLabel('Event type', { exact: true });
  await eventType.fill(' custom.Event / v2 ');
  await page.getByLabel('Status', { exact: true }).fill(' pending-or-unlisted ');
  await page.getByLabel('Correlation ID', { exact: true }).fill(' id/with spaces ');
  await page.getByLabel('Since (UTC)', { exact: true }).fill('2025-02-01T12:30');
  await page.getByLabel('Until (UTC)', { exact: true }).fill('2025-02-02T13:45:10.123');
  expect(requests).toHaveLength(initialCount);
  const applied = page.waitForResponse((response) => activityUrl(response.url()));
  await apply.click();
  expect((await applied).ok()).toBe(true);
  expect(Object.fromEntries(requests.at(-1)!.searchParams)).toEqual({
    event_type: 'custom.Event / v2',
    status: 'pending-or-unlisted',
    correlation_id: 'id/with spaces',
    since: '2025-02-01T12:30:00Z',
    until: '2025-02-02T13:45:10.123Z',
    offset: '0',
    limit: '25',
  });
  const cleared = page.waitForResponse((response) => activityUrl(response.url()));
  await page.getByRole('button', { name: 'Clear filters', exact: true }).click();
  expect((await cleared).ok()).toBe(true);
  expect(Object.fromEntries(requests.at(-1)!.searchParams)).toEqual({ offset: '0', limit: '25' });
  await expect(eventType).toBeEmpty();
});
test('tax-lot filters apply deliberately and refresh keeps the last applied query', async ({
  seededApp,
  page,
}) => {
  const isLotsUrl = (url: string) => new URL(url).pathname === '/api/v1/lots';
  const requests: URL[] = [];
  page.on('request', (request) => {
    if (isLotsUrl(request.url())) requests.push(new URL(request.url()));
  });
  await page.goto(new URL('/#/lots', seededApp.baseUrl).toString());
  await expect(page.getByRole('combobox', { name: 'Sort API results by' })).toBeEnabled();
  const initialCount = requests.length;

  await page.getByRole('searchbox', { name: 'Search all account lots' }).fill(' VTI ');
  await page.getByRole('combobox', { name: 'Fractional shares' }).click();
  await page.getByRole('option', { name: 'No fractional shares' }).click();
  expect(requests).toHaveLength(initialCount);

  const sorted = page.waitForResponse((response) => isLotsUrl(response.url()));
  await page.getByRole('combobox', { name: 'Sort API results by' }).click();
  await page.getByRole('option', { name: 'Acquired date', exact: true }).click();
  expect((await sorted).ok()).toBe(true);
  const applied = {
    search: 'VTI',
    fractional: 'false',
    sort_by: 'acquired_date',
    sort_direction: 'asc',
    offset: '0',
    limit: '100',
  };
  expect(Object.fromEntries(requests.at(-1)!.searchParams)).toEqual(applied);

  await page.getByRole('searchbox', { name: 'Search all account lots' }).fill('different draft');
  const refreshed = page.waitForResponse((response) => isLotsUrl(response.url()));
  await page.getByRole('button', { name: 'Refresh lots', exact: true }).click();
  expect((await refreshed).ok()).toBe(true);
  expect(Object.fromEntries(requests.at(-1)!.searchParams)).toEqual(applied);
});

test('E*TRADE OAuth restarts after a pending reload and verifies without syncing', async ({
  seededApp,
  page,
}) => {
  const syncRequests: string[] = [];
  page.on('request', (request) => {
    if (
      request.method() === 'POST' &&
      new URL(request.url()).pathname === '/api/v1/portfolio/sync'
    ) {
      syncRequests.push(request.url());
    }
  });
  await page.setViewportSize({ width: 390, height: 844 });
  await page.goto(seededApp.baseUrl);
  const sync = page.getByRole('button', { name: 'Sync All', exact: true });
  await expect(
    page.getByRole('heading', { name: 'Connect E*TRADE to get started.' }),
  ).toBeVisible();
  await expect(sync).toHaveCount(0);
  await page.getByRole('button', { name: 'Connect E*TRADE' }).press('Enter');
  const authorizeLink = page.getByRole('link', { name: 'Open E*TRADE authorization' });
  const verifier = page.getByRole('textbox', { name: 'E*TRADE verifier' });
  await expect(authorizeLink).toBeFocused();
  await expect(authorizeLink).toHaveAttribute(
    'href',
    'https://us.etrade.com/e/t/etws/authorize?key=browser-test-key&token=request-public-token',
  );
  await expect(authorizeLink).toHaveAttribute('target', '_blank');
  await expect(authorizeLink).toHaveAttribute('rel', 'noopener noreferrer');

  await page.reload();
  await expect(
    page.getByText('Authorization is pending, but this page no longer has the link.'),
  ).toBeVisible();
  await expect(authorizeLink).toHaveCount(0);
  await expect(verifier).toHaveCount(0);
  await page.getByRole('button', { name: 'Restart authorization' }).press('Enter');
  await expect(authorizeLink).toBeFocused();

  await verifier.fill('1234');
  await expect(page.getByRole('button', { name: 'Verify', exact: true })).toBeDisabled();
  await verifier.fill(' 12345');
  await verifier.press('Enter');
  await expect(page.getByRole('heading', { name: 'E*TRADE is connected.' })).toBeVisible();
  await expect(sync).toBeFocused();
  await expect(authorizeLink).toHaveCount(0);
  await expect(verifier).toHaveCount(0);
  expect(syncRequests).toEqual([]);
});
test('activity reset requires accessible confirmation before deleting saved history', async ({
  seededApp,
  page,
}) => {
  const deleteRequests: string[] = [];
  page.on('request', (request) => {
    if (new URL(request.url()).pathname === '/api/v1/activity' && request.method() === 'DELETE') {
      deleteRequests.push(request.url());
    }
  });
  await page.goto(new URL('/#/activity', seededApp.baseUrl).toString());

  const trigger = page.getByRole('button', { name: 'Delete all activity', exact: true });
  await trigger.click();
  const dialog = page.getByRole('alertdialog', {
    name: 'Permanently delete all local activity?',
  });
  await expect(dialog).toBeVisible();
  await expect(dialog).toContainText('every Activity event and every saved optimizer run');
  await expect(dialog.getByRole('button', { name: 'Cancel' })).toBeFocused();
  await page.keyboard.press('Escape');
  await expect(dialog).toBeHidden();
  await expect(trigger).toBeFocused();

  await trigger.click();
  await dialog.getByRole('button', { name: 'Cancel' }).click();
  await expect(dialog).toBeHidden();
  expect(deleteRequests).toEqual([]);

  await trigger.click();
  const deletion = page.waitForResponse(
    (response) =>
      new URL(response.url()).pathname === '/api/v1/activity' &&
      response.request().method() === 'DELETE',
  );
  await dialog.getByRole('button', { name: 'Delete all activity', exact: true }).click();
  expect((await deletion).status()).toBe(204);
  await expect(dialog).toBeHidden();
  expect(deleteRequests).toHaveLength(1);
  const activity = await page.request.get(`${seededApp.apiBaseUrl}/api/v1/activity`);
  expect((await activity.json()).total).toBe(0);
});
