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
  const usRole = page.getByRole('combobox', { name: 'US equities sleeve (required)' });
  const cashRole = page.getByRole('combobox', { name: 'Cash sleeve (optional)' });

  await expect(usRole).toContainText(initialUs.display_name);
  await expect(cashRole).toContainText(initialCash.display_name);
  const renamedUs = `${initialUs.display_name} renamed`;
  await page
    .locator(`[data-sleeve-key="${initialUs.sleeve_key}"]`)
    .getByRole('textbox')
    .first()
    .fill(renamedUs);
  await expect(usRole).toContainText(renamedUs);
  const renamedCash = `${initialCash.display_name} renamed`;
  await page
    .locator(`[data-sleeve-key="${initialCash.sleeve_key}"]`)
    .getByRole('textbox')
    .first()
    .fill(renamedCash);
  await expect(cashRole).toContainText(renamedCash);
  await page
    .locator(`[data-sleeve-key="${initialCash.sleeve_key}"]`)
    .getByRole('textbox')
    .first()
    .fill(initialCash.display_name);
  await expect(cashRole).toContainText(initialCash.display_name);
  await page
    .locator(`[data-sleeve-key="${initialUs.sleeve_key}"]`)
    .getByRole('textbox')
    .first()
    .fill(initialUs.display_name);
  await expect(
    page
      .locator(`[data-sleeve-key="${initialUs.sleeve_key}"]`)
      .getByRole('button', { name: `Delete ${initialUs.display_name}` }),
  ).toBeDisabled();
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
    page
      .locator(`[data-sleeve-key="${initialCash.sleeve_key}"]`)
      .getByText('US equities', { exact: true }),
  ).toBeVisible();
  await expect(
    page
      .locator(`[data-sleeve-key="${initialUs.sleeve_key}"]`)
      .getByRole('button', { name: `Delete ${initialUs.display_name}` }),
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
  await expect(usRole).toContainText(initialCash.display_name);
  await expect(cashRole).toContainText(initialUs.display_name);
});
test('policy saves exact gain ceiling, retained-loss credit and explicit exit intent', async ({
  seededApp,
  page,
}) => {
  await page.goto(new URL('/#/policy', seededApp.baseUrl).toString());
  const gainCeiling = page.getByRole('textbox', { name: 'Gross gains allowed (USD)' });
  await gainCeiling.fill('65.00000000000000000001');
  const exit = page.getByRole('checkbox', { name: 'Recommend a full exit from individual stocks' });
  await expect(exit).not.toBeChecked();
  await exit.click();
  const retainedLoss = page.getByRole('textbox', { name: 'Retained-loss credit cap (USD)' });
  await retainedLoss.fill('2345.670000000000001');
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
  await expect(page.getByText('Require individual manual order approval: Always on')).toBeVisible();
  await page.setViewportSize({ width: 390, height: 844 });
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth)).toBe(
    true,
  );
  const allocation = await page
    .getByRole('region', { name: 'Top-level allocation targets' })
    .boundingBox();
  const replacements = await page.locator('#replacement-sets').boundingBox();
  expect(allocation).not.toBeNull();
  expect(replacements).not.toBeNull();
  expect(replacements!.y).toBeGreaterThan(allocation!.y);
});

test('replacement ETFs edit, save, and reload from the real policy endpoint', async ({
  seededApp,
  page,
}) => {
  await page.goto(new URL('/#/policy', seededApp.baseUrl).toString());
  const trigger = page.getByRole('button', {
    name: 'Edit replacement ETFs for Synthetic equities',
  });
  await trigger.click();
  const dialog = page.getByRole('dialog', { name: 'Replacement ETFs for Synthetic equities' });
  const candidates = dialog.getByRole('list', { name: 'Candidates for Synthetic equities' });
  const input = dialog.getByRole('textbox', { name: 'ETF ticker for Synthetic equities' });
  await input.fill('TEMP');
  await dialog.getByRole('button', { name: 'Add ETF ticker' }).click();
  await expect(candidates.getByText('TEMP', { exact: true })).toBeVisible();
  await dialog.getByRole('button', { name: 'Remove TEMP' }).click();
  await expect(input).toBeFocused();
  await input.fill('ITOT');
  await dialog.getByRole('button', { name: 'Add ETF ticker' }).click();
  await expect(candidates.getByText('ITOT', { exact: true })).toBeVisible();
  await page.keyboard.press('Escape');
  await expect(dialog).toBeHidden();
  await expect(trigger).toBeFocused();
  const save = page.waitForResponse(
    (response) =>
      response.url().includes('/api/v1/policy') && response.request().method() === 'PUT',
  );
  await page.getByRole('button', { name: 'Save Policy' }).click();
  const response = await save;
  expect(response.status()).toBe(200);
  const policy = ((await response.json()) as PolicySaveResponse).policy;
  expect(
    policy.sleeves.find((sleeve) => sleeve.display_name === 'Synthetic equities')?.etfs,
  ).toContain('ITOT');
  await page.reload();
  await page.getByRole('button', { name: 'Edit replacement ETFs for Synthetic equities' }).click();
  await expect(
    page
      .getByRole('dialog', { name: 'Replacement ETFs for Synthetic equities' })
      .getByRole('list', { name: 'Candidates for Synthetic equities' }),
  ).toContainText('ITOT');
});
test('new sleeves append after sparse saved order through real delete, save, and reload', async ({
  seededApp,
  page,
}) => {
  await page.goto(new URL('/#/policy', seededApp.baseUrl).toString());
  const rows = page.locator('tr[data-sleeve-key]');
  await expect(rows.first()).toBeVisible();
  const addedKeys: string[] = [];
  for (const name of ['Zero fixture one', 'Zero fixture two']) {
    const before = await rows.evaluateAll((items) =>
      items.map((item) => item.getAttribute('data-sleeve-key')),
    );
    await page.getByRole('button', { name: '+ Add Sleeve' }).click();
    const key = await rows.evaluateAll(
      (items, previous) =>
        items
          .find((item) => !previous.includes(item.getAttribute('data-sleeve-key')))
          ?.getAttribute('data-sleeve-key') ?? null,
      before,
    );
    if (!key) throw new Error('Added sleeve key was not rendered.');
    addedKeys.push(key);
    const row = page.locator(`tr[data-sleeve-key="${key}"]`);
    await row.getByRole('textbox').first().fill(name);
    await row.getByRole('textbox').nth(1).fill('0');
    await row.getByRole('textbox').nth(2).fill('0');
    const index = await rows.evaluateAll(
      (items, sleeveKey) =>
        items.findIndex((item) => item.getAttribute('data-sleeve-key') === sleeveKey),
      key,
    );
    for (let move = index; move > 0; move -= 1) {
      await row.getByRole('button', { name: `Move ${name} up` }).click();
    }
  }
  const firstSave = page.waitForResponse(
    (response) =>
      response.url().includes('/api/v1/policy') && response.request().method() === 'PUT',
  );
  await page.getByRole('button', { name: 'Save Policy' }).click();
  expect((await firstSave).status()).toBe(200);
  await page.reload();

  for (const key of addedKeys) {
    page.once('dialog', (dialog) => dialog.accept());
    const row = page.locator(`tr[data-sleeve-key="${key}"]`);
    const name = await row.getByRole('textbox').first().inputValue();
    await row.getByRole('button', { name: `Delete ${name}` }).click();
  }
  const beforeNew = await rows.evaluateAll((items) =>
    items.map((item) => item.getAttribute('data-sleeve-key')),
  );
  await page.getByRole('button', { name: '+ Add Sleeve' }).click();
  const newKey = await rows.evaluateAll(
    (items, previous) =>
      items
        .find((item) => !previous.includes(item.getAttribute('data-sleeve-key')))
        ?.getAttribute('data-sleeve-key') ?? null,
    beforeNew,
  );
  if (!newKey) throw new Error('Re-added sleeve key was not rendered.');
  const newRow = page.locator(`tr[data-sleeve-key="${newKey}"]`);
  await newRow.getByRole('textbox').first().fill('Final zero fixture');
  await newRow.getByRole('textbox').nth(1).fill('0');
  await newRow.getByRole('textbox').nth(2).fill('0');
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
  const sync = page.getByRole('button', { name: 'Sync Portfolio' });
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
