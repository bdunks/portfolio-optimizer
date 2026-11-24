import { expect, test } from './fixtures';
import type {
  LotPageResponse,
  OptimizerRecommendationsResponse,
  PolicySaveResponse,
  PolicyResponse,
  PortfolioReadyResponse,
  SyncResponseDTO,
  WashSalesResponse,
} from '../src/types/api';

test('flat allocation policy and exact ETF split save through the real policy endpoint', async ({
  seededApp,
  page,
}) => {
  await page.goto(new URL('/#/policy#replacement-sets', seededApp.baseUrl).toString());
  const replacementSetsMount = page.locator('#replacement-sets');
  await expect(replacementSetsMount).toHaveCount(1);
  await expect(replacementSetsMount).toHaveAttribute('tabindex', '-1');
  await expect(replacementSetsMount).toBeFocused();
  await expect(page.getByRole('heading', { name: 'Allocation Policy' })).toBeVisible();
  const initialPolicyResponse = await page.request.get(`${seededApp.apiBaseUrl}/api/v1/policy`);
  expect(initialPolicyResponse.ok()).toBeTruthy();
  const policyBeforeInvalidSave = (await initialPolicyResponse.json()) as PolicyResponse;
  const target = page.getByRole('textbox', { name: 'Target retained net loss (USD)' });
  const sleeveKeysBeforeAdd = await page
    .locator('tr[data-sleeve-key]')
    .evaluateAll((rows) => rows.map((row) => row.getAttribute('data-sleeve-key')));
  await page.getByRole('button', { name: '+ Add Sleeve' }).click();
  const firstAddedKey = await page
    .locator('tr[data-sleeve-key]')
    .evaluateAll(
      (rows, previousKeys) =>
        rows
          .find((row) => !previousKeys.includes(row.getAttribute('data-sleeve-key')))
          ?.getAttribute('data-sleeve-key') ?? null,
      sleeveKeysBeforeAdd,
    );
  expect(firstAddedKey).toMatch(/^sleeve-/);
  if (firstAddedKey === null) throw new Error('The added sleeve row has no key.');
  const addedKeyRow = page.locator(`tr[data-sleeve-key="${firstAddedKey}"]`);
  await expect(addedKeyRow).toHaveCount(1);
  await addedKeyRow.getByRole('textbox').nth(1).fill('0');
  await addedKeyRow.getByRole('textbox').nth(2).fill('0');
  await addedKeyRow.getByRole('textbox').first().fill('Temporary sleeve');
  await expect(addedKeyRow).toHaveCount(1);
  await expect(addedKeyRow).toHaveAttribute('data-sleeve-key', firstAddedKey);
  await addedKeyRow.getByRole('button', { name: 'Move Temporary sleeve up' }).click();
  await expect(addedKeyRow).toHaveAttribute('data-sleeve-key', firstAddedKey);
  await addedKeyRow.getByRole('button', { name: 'Move Temporary sleeve down' }).click();
  await expect(addedKeyRow).toHaveAttribute('data-sleeve-key', firstAddedKey);

  const replacementTrigger = page.getByRole('button', {
    name: 'Replacement ETFs for Synthetic equities',
  });
  await replacementTrigger.click();
  const replacementDialog = page.getByRole('dialog', {
    name: 'Replacement ETFs for Synthetic equities',
  });
  await expect(replacementDialog).toBeVisible();
  await expect(
    page.getByText(/Distinct investments are a user-entered wash-sale assumption/),
  ).toBeVisible();
  await page.getByRole('button', { name: 'Add security' }).click();
  const candidateTicker = page.getByRole('textbox', { name: 'Ticker' }).last();
  await expect(candidateTicker).toBeFocused();
  await candidateTicker.pressSequentially('ABCD');
  await expect(candidateTicker).toHaveValue('ABCD');
  await expect(candidateTicker).toBeFocused();
  await page.getByRole('button', { name: 'Remove ABCD' }).click();
  await expect(page.getByRole('textbox', { name: 'Ticker' }).first()).toBeFocused();
  await page.keyboard.press('Escape');

  await expect(replacementTrigger).toBeFocused();
  const boundarySleeveKey = await page
    .locator('tr[data-sleeve-key]')
    .evaluateAll((rows) =>
      rows
        .find(
          (row) =>
            row instanceof HTMLTableRowElement &&
            Array.from(row.cells).some((cell) => /\d+(?:\.\d+)?%/.test(cell.textContent ?? '')),
        )
        ?.getAttribute('data-sleeve-key'),
    );
  expect(boundarySleeveKey).toBeTruthy();
  if (boundarySleeveKey === null) throw new Error('No sleeve with a known current weight.');
  const boundaryRow = page.locator(`tr[data-sleeve-key="${boundarySleeveKey}"]`);
  const boundaryTarget = boundaryRow.getByRole('textbox', { name: /^Target for / });
  const boundaryBand = boundaryRow.getByRole('textbox', { name: /^Drift band for / });
  const boundaryOriginalTarget = await boundaryTarget.inputValue();
  const boundaryOriginalBand = await boundaryBand.inputValue();
  const currentWeight = (
    await boundaryRow.getByRole('cell').filter({ hasText: /%/ }).first().innerText()
  )
    .replace('%', '')
    .trim();
  await boundaryBand.fill('0');
  await boundaryTarget.fill(`+${currentWeight}`);
  await expect(boundaryRow.getByRole('cell', { name: 'Within band' })).toBeVisible();
  const indistinguishableTarget = `${currentWeight}00000000000000000001`;
  expect(Number(indistinguishableTarget)).toBe(Number(currentWeight));
  await boundaryTarget.fill(indistinguishableTarget);
  await expect(boundaryRow.getByRole('cell', { name: 'Outside band' })).toBeVisible();
  await boundaryTarget.fill(boundaryOriginalTarget);
  await boundaryBand.fill(boundaryOriginalBand);
  const topLevelTarget = page.getByRole('textbox', { name: /^Target for / }).first();
  const originalTarget = await topLevelTarget.inputValue();
  await topLevelTarget.fill(originalTarget === '0' ? '1' : '0');
  await expect(page.getByRole('button', { name: 'Save Policy' })).toBeDisabled();
  await expect(
    page.getByRole('alert').filter({ hasText: 'Targets must total exactly 100%.' }),
  ).toBeVisible();
  await topLevelTarget.fill(originalTarget);
  await expect(page.getByRole('button', { name: 'Save Policy' })).toBeEnabled();
  const targetLabel = (await topLevelTarget.getAttribute('aria-label'))?.slice(
    'Target for '.length,
  );
  expect(targetLabel).toBeTruthy();
  await page.getByRole('textbox', { name: `Drift band for ${targetLabel}` }).fill('0.0000001');
  await target.fill('-1');
  const invalidResponse = page.waitForResponse(
    (response) =>
      response.url().includes('/api/v1/policy') && response.request().method() === 'PUT',
  );
  await page.getByRole('button', { name: 'Save Policy' }).click();
  expect((await invalidResponse).status()).toBe(422);
  await expect(
    page.getByRole('alert').filter({ hasText: 'must be finite and nonnegative' }).first(),
  ).toBeVisible();
  await expect(target).toHaveValue('-1');
  const unchangedResponse = await page.request.get(`${seededApp.apiBaseUrl}/api/v1/policy`);
  expect(unchangedResponse.ok()).toBeTruthy();
  expect(((await unchangedResponse.json()) as PolicyResponse).policy).toEqual(
    policyBeforeInvalidSave.policy,
  );
  const policyBeforeCashUpdate = policyBeforeInvalidSave.policy ?? policyBeforeInvalidSave.defaults;
  const priorCashSleeve = policyBeforeCashUpdate.sleeves.find(
    (sleeve) => sleeve.is_cash_sleeve && !sleeve.is_direct_index_container,
  );
  expect(priorCashSleeve).toBeDefined();
  if (!priorCashSleeve) throw new Error('Seeded policy has no non-US cash sleeve.');
  await target.fill(policyBeforeCashUpdate.settings.target_retained_net_loss_usd);
  const priorCashControl = page.getByRole('checkbox', {
    name: `Cash sleeve: ${priorCashSleeve.display_name || priorCashSleeve.sleeve_key}`,
  });
  const replacementCashControl = page.getByRole('checkbox', {
    name: 'Cash sleeve: Temporary sleeve',
  });
  await expect(priorCashControl).toBeChecked();
  await expect(replacementCashControl).toBeDisabled();
  await priorCashControl.uncheck();
  await expect(replacementCashControl).toBeEnabled();
  await addedKeyRow
    .locator('label')
    .filter({ hasText: /^Cash$/ })
    .click();
  await expect(replacementCashControl).toBeChecked();
  const cashSavePromise = page.waitForResponse(
    (response) =>
      response.url().includes('/api/v1/policy') && response.request().method() === 'PUT',
  );
  await page.getByRole('button', { name: 'Save Policy' }).click();
  const cashSave = await cashSavePromise;
  expect(cashSave.status()).toBe(200);
  const cashSavedPolicy = (await cashSave.json()) as PolicySaveResponse;
  expect(
    cashSavedPolicy.policy.sleeves.find((sleeve) => sleeve.sleeve_key === firstAddedKey)
      ?.is_cash_sleeve,
  ).toBe(true);
  expect(
    cashSavedPolicy.policy.sleeves.find(
      (sleeve) => sleeve.sleeve_key === priorCashSleeve.sleeve_key,
    )?.is_cash_sleeve,
  ).toBe(false);
  const cashPolicyResponse = await page.request.get(`${seededApp.apiBaseUrl}/api/v1/policy`);
  expect(cashPolicyResponse.ok()).toBeTruthy();
  const persistedCashPolicy = (await cashPolicyResponse.json()) as PolicyResponse;
  expect(
    persistedCashPolicy.policy?.sleeves.find((sleeve) => sleeve.sleeve_key === firstAddedKey)
      ?.is_cash_sleeve,
  ).toBe(true);
  await page.reload();
  await expect(replacementCashControl).toBeChecked();

  const etfTarget = page.getByRole('textbox', { name: 'ETF target within US sleeve' });
  const taxError = page
    .locator('[data-policy-tax-settings-root]')
    .getByText(/retained net loss target is required/);
  await target.fill('');
  await target.blur();
  await expect(taxError).toBeVisible();
  await etfTarget.fill('1e2');
  await expect(etfTarget).toHaveValue('1e2');
  await expect(etfTarget).toHaveAttribute('aria-invalid', 'true');
  await expect(page.getByText('Direct index target: unavailable', { exact: true })).toBeVisible();
  await expect(taxError).toBeVisible();
  await etfTarget.fill('65.00000000000000000001');
  await target.fill('2345.670000000000001');
  await expect(page.getByText('Direct index target: 34.99999999999999999999%')).toBeVisible();
  const etfRejection = 'Server rejected the US ETF target.';
  await page.route(
    '**/api/v1/policy',
    (route) =>
      route.fulfill({
        status: 422,
        json: {
          code: 'policy_validation_failed',
          correlation_id: 'test-us-etf-target-rejection',
          message: 'Policy validation failed',
          details: {
            errors: [{ section: 'settings', field: 'us_etf_target_pct', message: etfRejection }],
          },
        },
      }),
    { times: 1 },
  );
  await page.getByRole('button', { name: 'Save Policy' }).click();
  await expect(page.locator('#us-etf-target-error')).toHaveText(etfRejection);
  await expect(page.locator('[data-policy-tax-settings-root]').getByText(etfRejection)).toHaveCount(
    0,
  );
  const saveResponse = page.waitForResponse(
    (response) =>
      response.url().includes('/api/v1/policy') && response.request().method() === 'PUT',
  );
  await page.getByRole('button', { name: 'Save Policy' }).click();
  const saved = await saveResponse;
  expect(saved.status()).toBe(200);
  expect(saved.headers()['etag']).toMatch(/^"[0-9a-f-]{36}"$/i);
  const body = (await saved.json()) as PolicySaveResponse;
  expect(body.policy.settings.target_retained_net_loss_usd).toBe('2345.670000000000001');
  expect(body.policy.settings.us_etf_target_pct).toBe('65.00000000000000000001');

  await page.reload();
  await expect(page.getByRole('textbox', { name: 'Target retained net loss (USD)' })).toHaveValue(
    '2345.670000000000001',
  );
  await expect(page.getByRole('textbox', { name: 'ETF target within US sleeve' })).toHaveValue(
    '65.00000000000000000001',
  );
  const allocationRegion = page.getByRole('region', { name: 'Top-level allocation targets' });
  await expect(allocationRegion.getByRole('cell', { name: 'Outside band' })).toBeVisible();
  const savedSleeveRow = page.locator(`tr[data-sleeve-key="${firstAddedKey}"]`);
  await expect(savedSleeveRow).toHaveCount(1);
  await expect(savedSleeveRow.getByRole('textbox').nth(1)).toHaveValue('0');
  await expect(savedSleeveRow.getByRole('textbox').nth(2)).toHaveValue('0');
  page.once('dialog', async (dialog) => {
    expect(dialog.message()).toContain('Delete Temporary sleeve');
    await dialog.accept();
  });
  await savedSleeveRow.getByRole('button', { name: 'Delete Temporary sleeve' }).click();
  await expect(savedSleeveRow).toHaveCount(0);

  const existingSleeveKeys = await page
    .locator('tr[data-sleeve-key]')
    .evaluateAll((rows) => rows.map((row) => row.getAttribute('data-sleeve-key')));
  await page.getByRole('button', { name: '+ Add Sleeve' }).click();
  const secondAddedKey = await page
    .locator('tr[data-sleeve-key]')
    .evaluateAll(
      (rows, previousKeys) =>
        rows
          .find((row) => !previousKeys.includes(row.getAttribute('data-sleeve-key')))
          ?.getAttribute('data-sleeve-key') ?? null,
      existingSleeveKeys,
    );
  if (secondAddedKey === null) throw new Error('The re-added sleeve row has no key.');
  expect(secondAddedKey).toMatch(/^sleeve-/);
  expect(secondAddedKey).not.toBe(firstAddedKey);
  const secondAddedRow = page.locator(`tr[data-sleeve-key="${secondAddedKey}"]`);
  await expect(secondAddedRow.getByRole('textbox').nth(1)).toHaveValue('');
  await expect(secondAddedRow.getByRole('textbox').nth(2)).toHaveValue('');
  await expect(secondAddedRow.getByRole('cell').first()).toHaveText('Unavailable');

  const staleToken = '"00000000-0000-4000-8000-000000000001"';
  expect(saved.headers()['etag']).not.toBe(staleToken);
  await page.route('**/api/v1/policy', async (route) => {
    const response = await route.fetch();
    await route.fulfill({ response, headers: { ...response.headers(), etag: staleToken } });
  });
  await page.reload();
  await expect(etfTarget).toHaveValue('65.00000000000000000001');
  await expect(allocationRegion.getByRole('cell', { name: 'Unavailable' }).first()).toBeVisible();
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

test('replacement candidate priorities commit safely without reassigning an edited row', async ({
  seededApp,
  page,
}) => {
  await page.goto(new URL('/#/policy', seededApp.baseUrl).toString());
  const replacementTrigger = page.getByRole('button', {
    name: 'Replacement ETFs for Synthetic equities',
  });
  await replacementTrigger.click();
  const dialog = page.getByRole('dialog', { name: 'Replacement ETFs for Synthetic equities' });
  await expect(dialog).toBeVisible();

  const tickers = dialog.getByRole('textbox', { name: 'Ticker' });
  const initialPriorities = await dialog
    .getByRole('textbox', { name: 'Priority' })
    .evaluateAll((inputs) => inputs.map((input) => Number((input as HTMLInputElement).value)));
  const initialMaxPriority = Math.max(-1, ...initialPriorities);
  const initialCount = await tickers.count();
  await dialog.getByRole('button', { name: 'Add security' }).click();
  await dialog.getByRole('button', { name: 'Add security' }).click();
  const firstTicker = tickers.nth(initialCount);
  const secondTicker = tickers.nth(initialCount + 1);
  await firstTicker.fill('FIRST');
  await secondTicker.fill('SECOND');
  const firstRowId = await firstTicker
    .locator('xpath=ancestor::div[@data-candidate-id]')
    .getAttribute('data-candidate-id');
  const secondRowId = await secondTicker
    .locator('xpath=ancestor::div[@data-candidate-id]')
    .getAttribute('data-candidate-id');
  expect(firstRowId).toBeTruthy();
  expect(secondRowId).toBeTruthy();
  const firstRow = dialog.locator(`[data-candidate-id="${firstRowId}"]`);
  const secondRow = dialog.locator(`[data-candidate-id="${secondRowId}"]`);
  const firstPriority = firstRow.getByRole('textbox', { name: 'Priority' });
  await expect(firstRow.getByRole('textbox', { name: 'Priority' })).toHaveValue(
    String(initialMaxPriority + 1),
  );
  await expect(secondRow.getByRole('textbox', { name: 'Priority' })).toHaveValue(
    String(initialMaxPriority + 2),
  );
  await firstPriority.fill('');
  await firstPriority.pressSequentially('100');
  await expect(firstRow.getByRole('textbox', { name: 'Ticker' })).toHaveValue('FIRST');
  await expect(secondRow.getByRole('textbox', { name: 'Ticker' })).toHaveValue('SECOND');
  await expect(firstPriority).toHaveValue('100');

  await firstPriority.blur();
  await expect(tickers.nth(initialCount)).toHaveValue('SECOND');
  await expect(tickers.nth(initialCount + 1)).toHaveValue('FIRST');
  await expect(firstRow.getByRole('textbox', { name: 'Priority' })).toHaveValue('100');
  await expect(secondRow.getByRole('textbox', { name: 'Priority' })).toHaveValue(
    String(initialMaxPriority + 2),
  );

  const secondPriority = secondRow.getByRole('textbox', { name: 'Priority' });
  await secondPriority.fill('');
  await secondPriority.blur();
  await expect(secondPriority).toHaveValue(String(initialMaxPriority + 2));
  await expect(dialog.getByRole('alert')).toContainText('nonnegative whole-number priority');
  const committedPriority = String(initialMaxPriority + 2);
  await secondPriority.fill('1.0000000000000001');
  await secondPriority.blur();
  await expect(secondPriority).toHaveValue(committedPriority);
  await expect(dialog.getByRole('alert')).toContainText('nonnegative whole-number priority');
});
test('same-priority candidate ordering is canonical in the editor, pills, and saved policy', async ({
  seededApp,
  page,
}) => {
  await page.goto(new URL('/#/policy', seededApp.baseUrl).toString());
  await page.getByRole('button', { name: 'Replacement ETFs for Synthetic equities' }).click();
  const dialog = page.getByRole('dialog', { name: 'Replacement ETFs for Synthetic equities' });
  const tickers = dialog.getByRole('textbox', { name: 'Ticker' });
  const initialCount = await tickers.count();
  await dialog.getByRole('button', { name: 'Add security' }).click();
  await dialog.getByRole('button', { name: 'Add security' }).click();
  const laterTicker = tickers.nth(initialCount);
  const earlierTicker = tickers.nth(initialCount + 1);
  await laterTicker.focus();
  await laterTicker.pressSequentially('ZZZQ');
  await expect(laterTicker).toBeFocused();
  await earlierTicker.fill('AAAQ');
  const laterId = await laterTicker
    .locator('xpath=ancestor::div[@data-candidate-id]')
    .getAttribute('data-candidate-id');
  const earlierId = await earlierTicker
    .locator('xpath=ancestor::div[@data-candidate-id]')
    .getAttribute('data-candidate-id');
  if (!laterId || !earlierId) throw new Error('New candidate row ids were not rendered.');
  const laterRow = dialog.locator(`[data-candidate-id="${laterId}"]`);
  const earlierRow = dialog.locator(`[data-candidate-id="${earlierId}"]`);
  await laterRow.getByRole('textbox', { name: 'Priority' }).fill('0');
  await laterRow.getByRole('textbox', { name: 'Priority' }).blur();
  await earlierRow.getByRole('textbox', { name: 'Priority' }).fill('0');
  await earlierRow.getByRole('textbox', { name: 'Priority' }).blur();
  const draftOrder = await tickers.evaluateAll((inputs) =>
    inputs.map((input) => (input as HTMLInputElement).value),
  );
  expect(draftOrder.indexOf('AAAQ')).toBeLessThan(draftOrder.indexOf('ZZZQ'));
  await laterTicker.focus();
  await laterTicker.selectText();
  await laterTicker.pressSequentially('AAA');
  await expect(laterTicker).toBeFocused();
  await expect(laterTicker).toHaveValue('AAA');
  await expect(dialog).toBeVisible();
  await laterTicker.press('Escape');
  await expect(dialog).toBeHidden();
  await page.getByRole('button', { name: 'Replacement ETFs for Synthetic equities' }).click();
  const reopenedDialog = page.getByRole('dialog', {
    name: 'Replacement ETFs for Synthetic equities',
  });
  const reopenedTickers = reopenedDialog.getByRole('textbox', { name: 'Ticker' });
  const changedOrder = await reopenedTickers.evaluateAll((inputs) =>
    inputs.map((input) => (input as HTMLInputElement).value),
  );
  expect(changedOrder).toContain('AAA');
  expect(changedOrder.indexOf('AAA')).toBeLessThan(changedOrder.indexOf('AAAQ'));
  expect(changedOrder).not.toContain('ZZZQ');
  await page.keyboard.press('Escape');
  const save = page.waitForResponse(
    (response) =>
      response.url().includes('/api/v1/policy') && response.request().method() === 'PUT',
  );
  await page.getByRole('button', { name: 'Save Policy' }).click();
  const saved = await save;
  expect(saved.status()).toBe(200);
  const savedPolicy = ((await saved.json()) as PolicySaveResponse).policy;
  const usSleeveKey = savedPolicy.sleeves.find(
    (sleeve) => sleeve.display_name === 'Synthetic equities',
  )?.sleeve_key;
  if (!usSleeveKey) throw new Error('US sleeve was not returned by policy save.');
  const persistedOrder = savedPolicy.allowed_securities
    .filter(
      (security) =>
        security.sleeve_key === usSleeveKey && ['AAA', 'AAAQ'].includes(security.ticker),
    )
    .map((security) => security.ticker);
  expect(persistedOrder).toEqual(['AAA', 'AAAQ']);
  await page.keyboard.press('Escape');
  const pills = page
    .getByRole('heading', { name: 'Preferred replacement ETFs' })
    .locator('xpath=following-sibling::div[1]');
  await expect(pills.locator('[data-slot="badge"]').filter({ hasText: /^(AAA|AAAQ)$/ })).toHaveText(
    ['AAA', 'AAAQ'],
  );
  await page.reload();
  await page.getByRole('button', { name: 'Replacement ETFs for Synthetic equities' }).click();
  const reloadedOrder = await page
    .getByRole('dialog', { name: 'Replacement ETFs for Synthetic equities' })
    .getByRole('textbox', { name: 'Ticker' })
    .evaluateAll((inputs) => inputs.map((input) => (input as HTMLInputElement).value));
  expect(reloadedOrder.filter((ticker) => ['AAA', 'AAAQ'].includes(ticker))).toEqual([
    'AAA',
    'AAAQ',
  ]);
  expect(reloadedOrder).not.toContain('ZZZQ');
});

test('sync explicitly, run recommendations, and review seeded records', async ({
  seededApp,
  page,
}) => {
  const initialResponse = await page.request.get(`${seededApp.apiBaseUrl}/api/v1/portfolio`);
  expect(initialResponse.ok()).toBeTruthy();
  const initialPortfolio = (await initialResponse.json()) as PortfolioReadyResponse;
  let optimizerPostCount = 0;
  page.on('request', (request) => {
    if (
      request.method() === 'POST' &&
      new URL(request.url()).pathname === '/api/v1/optimizer/runs'
    ) {
      optimizerPostCount += 1;
    }
  });

  await page.goto(new URL('/', seededApp.baseUrl).toString());
  await expect(page.getByRole('heading', { name: 'Overview' })).toBeVisible();
  const syncResponsePromise = page.waitForResponse(
    (response) =>
      new URL(response.url()).pathname === '/api/v1/portfolio/sync' &&
      response.request().method() === 'POST',
  );
  await page.getByRole('button', { name: 'Sync portfolio' }).click();
  const syncResponse = await syncResponsePromise;
  expect(syncResponse.ok()).toBeTruthy();
  const sync = (await syncResponse.json()) as SyncResponseDTO;
  const refreshedResponse = await page.request.get(`${seededApp.apiBaseUrl}/api/v1/portfolio`);
  expect(refreshedResponse.ok()).toBeTruthy();
  const refreshedPortfolio = (await refreshedResponse.json()) as PortfolioReadyResponse;
  expect(refreshedPortfolio.status).toBe('ready');
  expect(refreshedPortfolio.sync.generation).toBe(sync.generation);
  expect(refreshedPortfolio.sync.generation).toBeGreaterThan(initialPortfolio.sync.generation);
  const generationTerm = page.locator('dt').filter({ hasText: 'Sync generation' });
  const generationDescription = generationTerm.locator('xpath=following-sibling::dd[1]');
  await expect(generationDescription).toHaveText(String(sync.generation));
  expect(optimizerPostCount).toBe(0);

  await page.goto(new URL('/#/recommendations', seededApp.baseUrl).toString());
  await expect(page.getByRole('heading', { name: 'Recommendations', exact: true })).toBeVisible();
  await page.getByLabel('Proposed trade date (optional)').fill('2026-11-15');
  expect(optimizerPostCount).toBe(0);

  const runResponsePromise = page.waitForResponse(
    (response) =>
      new URL(response.url()).pathname === '/api/v1/optimizer/runs' &&
      response.request().method() === 'POST',
  );
  await page.getByRole('button', { name: 'Run recommendations' }).click();
  const runResponse = await runResponsePromise;
  expect(runResponse.request().postDataJSON()).toEqual({ proposed_trade_date: '2026-11-15' });
  expect(runResponse.status()).toBe(201);
  expect(optimizerPostCount).toBe(1);
  const run = (await runResponse.json()) as OptimizerRecommendationsResponse;
  expect(run.actionable).toBe(false);
  expect(run.source_generation).toBe(sync.generation);

  const recommendationsResponse = await page.request.get(
    `${seededApp.apiBaseUrl}/api/v1/optimizer/runs/${run.run_id}/recommendations`,
  );
  expect(recommendationsResponse.ok()).toBeTruthy();
  const recommendations =
    (await recommendationsResponse.json()) as OptimizerRecommendationsResponse;
  expect(recommendations.run_id).toBe(run.run_id);
  const selectedSellLeg = recommendations.consolidated_legs.find(
    (leg) => leg.selected && leg.side === 'SELL' && (leg.selected_lots?.length ?? 0) > 0,
  );
  expect(selectedSellLeg).toBeDefined();
  expect(selectedSellLeg?.ticker).toBeTruthy();
  const selectedLotId = selectedSellLeg!.selected_lots![0]!.broker_lot_id;

  await expect(page.getByRole('heading', { name: 'Recommendations', exact: true })).toBeVisible();
  await page.getByRole('link', { name: 'Review selected trades' }).click();
  await expect(page.getByRole('heading', { name: 'Selected trades' })).toBeVisible();
  await expect(page.getByText(run.run_id, { exact: true })).toBeVisible();
  await expect(
    page.getByRole('heading', {
      name: new RegExp(`${selectedSellLeg!.side} ${selectedSellLeg!.ticker}`),
    }),
  ).toBeVisible();
  const sellAttribution = page.getByRole('region', { name: 'SELL lot attribution' });
  await expect(
    sellAttribution.getByRole('rowheader', { name: `Broker lot ID ${selectedLotId}` }),
  ).toBeVisible();
  await expect(sellAttribution.getByRole('checkbox')).toHaveCount(0);
  await expect(
    page.getByRole('button', {
      name: /preview order|approve order|place order|submit order|submit trade/i,
    }),
  ).toHaveCount(0);

  const lotsResponse = await page.request.get(
    `${seededApp.apiBaseUrl}/api/v1/lots?limit=100&offset=0`,
  );
  expect(lotsResponse.ok()).toBeTruthy();
  const lots = (await lotsResponse.json()) as LotPageResponse;
  expect(lots.items.length).toBeGreaterThan(0);
  const lotTicker = lots.items[0]!.ticker;
  await page.getByRole('link', { name: 'Tax Lots' }).click();
  await expect(page.getByRole('heading', { name: 'Tax Lots' })).toBeVisible();
  await expect(page.getByRole('heading', { name: lotTicker, exact: true })).toBeVisible();

  const washResponse = await page.request.get(`${seededApp.apiBaseUrl}/api/v1/wash-sales`);
  expect(washResponse.ok()).toBeTruthy();
  const washSales = (await washResponse.json()) as WashSalesResponse;
  const washAcquisition = washSales.acquisitions.find((record) => record.ticker);
  const washHistory = washSales.history.find((record) => record.ticker);
  expect(washAcquisition ?? washHistory).toBeDefined();
  await page.getByRole('link', { name: 'Wash Sales', exact: true }).click();
  await expect(page.getByRole('heading', { name: 'Wash Sales' })).toBeVisible();
  await expect(
    page.getByRole('heading', { name: 'Acquisition and transaction history' }),
  ).toBeVisible();
  if (washAcquisition) {
    await expect(
      page
        .getByRole('region', { name: 'Wash-sale acquisition rows' })
        .getByRole('rowheader', { name: washAcquisition.ticker! })
        .first(),
    ).toBeVisible();
  } else if (washHistory) {
    await expect(
      page
        .getByRole('region', { name: 'Wash-sale transaction history' })
        .getByRole('rowheader', { name: washHistory.ticker! })
        .first(),
    ).toBeVisible();
  }
});
