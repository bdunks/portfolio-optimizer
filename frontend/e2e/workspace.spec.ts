import { readFile } from 'node:fs/promises';
import { sumExactUsd } from '../src/utils/exact-usd';
import { postTradeNetLossUsd, selectedSellGainUsd } from '../src/pages/recommendations-state';
import { expect, test } from './fixtures';
import type {
  ActivityPageResponse,
  LotPageResponse,
  OptimizerRecommendationsResponse,
  PolicySaveResponse,
  PolicyResponse,
  PortfolioReadyResponse,
  SyncResponseDTO,
  WashSalesResponse,
} from '../src/types/api';

test('portfolio loading retries when policy changes during the portfolio request', async ({
  seededApp,
  page,
}) => {
  const initialResponse = await page.request.get(`${seededApp.apiBaseUrl}/api/v1/policy`);
  expect(initialResponse.ok()).toBeTruthy();
  const initialPolicy = (await initialResponse.json()) as PolicyResponse;
  const initialDocument = initialPolicy.policy ?? initialPolicy.defaults;
  const targetA = initialDocument.settings.us_etf_target_pct;
  const targetB = targetA === '64' ? '65' : '64';
  let signalPortfolioStarted!: () => void;
  let releaseFirstPortfolio!: () => void;
  const portfolioStarted = new Promise<void>((resolve) => {
    signalPortfolioStarted = resolve;
  });
  const releasePortfolio = new Promise<void>((resolve) => {
    releaseFirstPortfolio = resolve;
  });
  let signalRetryPortfolioStarted!: () => void;
  let releaseRetryPortfolio!: () => void;
  const retryPortfolioStarted = new Promise<void>((resolve) => {
    signalRetryPortfolioStarted = resolve;
  });
  const releaseRetry = new Promise<void>((resolve) => {
    releaseRetryPortfolio = resolve;
  });
  let firstPortfolio: PortfolioReadyResponse | null = null;
  let retriedPortfolio: PortfolioReadyResponse | null = null;
  let portfolioRequests = 0;
  const observedPolicyTargets: string[] = [];
  let signalPolicyReadsComplete!: () => void;
  const policyReadsComplete = new Promise<void>((resolve) => {
    signalPolicyReadsComplete = resolve;
  });

  await page.route('**/api/v1/policy', async (route) => {
    const response = await route.fetch();
    const body = (await response.json()) as PolicyResponse;
    observedPolicyTargets.push((body.policy ?? body.defaults).settings.us_etf_target_pct);
    if (observedPolicyTargets.length === 4) signalPolicyReadsComplete();
    await route.fulfill({ response, json: body });
  });
  await page.route('**/api/v1/portfolio', async (route) => {
    portfolioRequests += 1;
    const response = await route.fetch();
    const body = (await response.json()) as PortfolioReadyResponse;
    if (portfolioRequests === 1) {
      firstPortfolio = body;
      signalPortfolioStarted();
      await releasePortfolio;
      await route.fulfill({ response, json: body });
      return;
    }
    retriedPortfolio = body;
    signalRetryPortfolioStarted();
    await releaseRetry;
    await route.fulfill({ response, json: body });
  });

  await page.setViewportSize({ width: 768, height: 900 });
  await page.goto(new URL('/', seededApp.baseUrl).toString());
  await portfolioStarted;
  try {
    const changedPolicy = await page.request.put(`${seededApp.apiBaseUrl}/api/v1/policy`, {
      headers: { 'If-Match': initialResponse.headers()['etag'] ?? '' },
      data: {
        settings: { ...initialDocument.settings, us_etf_target_pct: targetB },
        sleeves: initialDocument.sleeves,
      },
    });
    expect(changedPolicy.ok()).toBeTruthy();
  } finally {
    releaseFirstPortfolio();
  }

  await retryPortfolioStarted;
  const policyTarget = page.getByRole('region', { name: 'Policy target' });
  try {
    await expect(page.getByRole('heading', { name: 'Overview', exact: true })).toBeVisible();
    await expect(
      page.getByRole('status').filter({ hasText: 'US transition data unavailable.' }),
    ).toBeVisible();
    await expect(policyTarget).toHaveCount(0);
  } finally {
    releaseRetryPortfolio();
  }
  await expect(policyTarget).toBeVisible();
  await expect(policyTarget).toContainText(`${targetB}%`);
  await expect(page.getByText('Percentages within the US sleeve')).toBeVisible();
  const confirmedEtfPct = (retriedPortfolio as PortfolioReadyResponse | null)?.us_transition
    ?.current.etf_pct;
  if (confirmedEtfPct !== null && confirmedEtfPct !== undefined) {
    await expect(
      page.getByRole('progressbar', { name: 'Current ETF share of US sleeve' }),
    ).toHaveAttribute('aria-valuetext', `${confirmedEtfPct}%`);
  }
  await policyReadsComplete;
  expect(firstPortfolio).not.toBeNull();
  expect(retriedPortfolio).not.toBeNull();
  expect(portfolioRequests).toBe(2);
  expect(observedPolicyTargets).toEqual([targetA, targetB, targetB, targetB]);
});

test('saved policy reads without ETags cannot confirm a portfolio transition', async ({
  seededApp,
  page,
}) => {
  const initialResponse = await page.request.get(`${seededApp.apiBaseUrl}/api/v1/policy`);
  expect(initialResponse.ok()).toBeTruthy();
  expect(initialResponse.headers().etag).toBeTruthy();
  const initialPolicy = (await initialResponse.json()) as PolicyResponse;
  const savedDocument = initialPolicy.policy;
  expect(savedDocument).not.toBeNull();
  if (!savedDocument) throw new Error('Expected the fixture to have a saved policy.');

  let policyReads = 0;
  let portfolioReads = 0;
  await page.route('**/api/v1/policy', async (route) => {
    policyReads += 1;
    // Replay the saved policy without its ETag, independent of the intercepted response lifetime.
    await route.fulfill({ json: initialPolicy });
  });
  await page.route('**/api/v1/portfolio', async (route) => {
    portfolioReads += 1;
    await route.continue();
  });

  await page.goto(new URL('/', seededApp.baseUrl).toString());
  await expect(page.getByRole('heading', { name: 'Overview', exact: true })).toBeVisible();
  await expect(page.getByText('policy changed while loading portfolio; refresh')).toBeVisible();
  await expect(
    page.getByRole('status').filter({ hasText: 'US transition data unavailable.' }),
  ).toBeVisible();
  await expect(page.getByRole('region', { name: 'Policy target' })).toHaveCount(0);
  expect(policyReads).toBe(4);
  expect(portfolioReads).toBe(2);

  await page.goto(new URL('/#/policy', seededApp.baseUrl).toString());
  await expect(page.getByRole('heading', { name: 'Allocation Policy' })).toBeVisible();
  await expect(page.getByRole('textbox', { name: 'ETF target within US sleeve' })).toHaveValue(
    savedDocument.settings.us_etf_target_pct,
  );
});
test('an acknowledged policy survives a superseding failed workspace refresh', async ({
  seededApp,
  page,
}) => {
  let putSucceeded = false;
  let postSavePolicyGets = 0;
  let signalHeldPolicyGet!: () => void;
  let releaseHeldPolicyGet!: () => void;
  let signalFailedPolicyGet!: () => void;
  const heldPolicyGet = new Promise<void>((resolve) => {
    signalHeldPolicyGet = resolve;
  });
  const releaseHeldGet = new Promise<void>((resolve) => {
    releaseHeldPolicyGet = resolve;
  });
  const failedPolicyGet = new Promise<void>((resolve) => {
    signalFailedPolicyGet = resolve;
  });
  await page.route('**/api/v1/policy', async (route) => {
    const method = route.request().method();
    if (method === 'GET' && putSucceeded) {
      postSavePolicyGets += 1;
      if (postSavePolicyGets === 1) {
        const response = await route.fetch();
        signalHeldPolicyGet();
        await releaseHeldGet;
        await route.fulfill({ response });
        return;
      }
      if (postSavePolicyGets >= 2) {
        signalFailedPolicyGet();
        await route.fulfill({
          status: 503,
          json: {
            code: 'policy_read_unavailable',
            message: 'Injected newer policy read failure',
            correlation_id: 'synthetic-policy-refresh-failure',
            details: {},
          },
        });
        return;
      }
    }
    const response = await route.fetch();
    if (method === 'PUT' && response.ok()) putSucceeded = true;
    await route.fulfill({ response });
  });

  const initialResponse = await page.request.get(`${seededApp.apiBaseUrl}/api/v1/policy`);
  expect(initialResponse.ok()).toBeTruthy();
  const initialPolicy = (await initialResponse.json()) as PolicyResponse;
  const initialDocument = initialPolicy.policy ?? initialPolicy.defaults;
  const savedTarget = initialDocument.settings.us_etf_target_pct === '60' ? '61' : '60';

  await page.goto(new URL('/#/policy', seededApp.baseUrl).toString());
  await expect(page.getByRole('heading', { name: 'Allocation Policy' })).toBeVisible();
  await page.getByRole('textbox', { name: 'ETF target within US sleeve' }).fill(savedTarget);
  const saveResponsePromise = page.waitForResponse(
    (response) =>
      response.url().includes('/api/v1/policy') && response.request().method() === 'PUT',
  );
  await page.getByRole('button', { name: 'Save Policy' }).click();
  const saveResponse = await saveResponsePromise;
  expect(saveResponse.ok()).toBeTruthy();
  await heldPolicyGet;
  expect(postSavePolicyGets).toBe(1);

  await page.getByRole('link', { name: /^Overview/ }).click();
  await expect(page.getByRole('heading', { name: 'Overview', exact: true })).toBeVisible();
  const syncResponsePromise = page.waitForResponse(
    (response) =>
      response.url().includes('/api/v1/portfolio/sync') && response.request().method() === 'POST',
  );
  await page.getByRole('button', { name: 'Sync portfolio' }).click();
  expect((await syncResponsePromise).ok()).toBeTruthy();
  await failedPolicyGet;
  const policyReadError = page.getByRole('alert').filter({ hasText: 'policy_read_unavailable' });
  await expect(policyReadError.getByText('policy_read_unavailable', { exact: true })).toBeVisible();
  await expect(policyReadError.getByText('Injected newer policy read failure')).toBeVisible();
  await expect(
    policyReadError.getByText('Correlation ID: synthetic-policy-refresh-failure'),
  ).toBeVisible();
  expect(postSavePolicyGets).toBe(2);
  await expect(
    page.getByRole('status').filter({ hasText: 'US transition data unavailable.' }),
  ).toBeVisible();
  await expect(page.getByRole('region', { name: 'Policy target' })).toHaveCount(0);

  try {
    releaseHeldPolicyGet();
    await page.getByRole('link', { name: /^Allocation Policy/ }).click();
    await expect(page.getByRole('heading', { name: 'Allocation Policy' })).toBeVisible();
    // The persistent editor leaves its Saving label only when the save operation has settled.
    await expect(page.getByRole('button', { name: 'Save Policy' })).toBeEnabled();
    await page.getByRole('link', { name: /^Overview/ }).click();
    await page.getByRole('link', { name: /^Allocation Policy/ }).click();
    await expect(page.getByRole('heading', { name: 'Allocation Policy' })).toBeVisible();
    await expect(page.getByRole('textbox', { name: 'ETF target within US sleeve' })).toHaveValue(
      savedTarget,
    );
  } finally {
    releaseHeldPolicyGet();
  }
  expect(postSavePolicyGets).toBeGreaterThanOrEqual(2);
});

test('flat allocation policy and exact ETF split save through the real policy endpoint', async ({
  seededApp,
  page,
}) => {
  await page.setViewportSize({ width: 1440, height: 1000 });
  await page.goto(new URL('/#/policy#replacement-sets', seededApp.baseUrl).toString());
  const replacementSetsMount = page.locator('#replacement-sets');
  await expect(replacementSetsMount).toHaveCount(1);
  await expect(replacementSetsMount).toHaveAttribute('tabindex', '-1');
  await expect(replacementSetsMount).toBeFocused();
  await expect(page.getByRole('heading', { name: 'Allocation Policy' })).toBeVisible();
  const gainBudget = page.getByRole('textbox', {
    name: 'Incremental realized-gain budget (USD, nullable)',
  });
  const originalGainBudget = await gainBudget.inputValue();
  const gainBudgetCard = page
    .getByRole('region', { name: 'Policy summary' })
    .locator('[data-slot="card"]')
    .filter({ hasText: 'Gain Budget' });
  await gainBudget.fill('-100');
  await expect(gainBudgetCard).toHaveText(/Unavailable/);
  await gainBudget.fill('-0.00');
  await expect(gainBudgetCard).toHaveText(/\$0\.00/);
  await gainBudget.fill('');
  await expect(gainBudgetCard).toHaveText(/Uncapped/);
  await gainBudget.fill(originalGainBudget);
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
  const advancedSettingsTrigger = page.getByRole('button', { name: 'Advanced Optimizer Settings' });
  await expect(advancedSettingsTrigger).toHaveAttribute('aria-expanded', 'false');
  await advancedSettingsTrigger.click();
  await page.getByRole('textbox', { name: 'Minimum TLH loss (%)' }).fill('4.5');
  const stRate = page.getByRole('textbox', { name: 'Short-term marginal tax rate (%, nullable)' });
  const ltRate = page.getByRole('textbox', { name: 'Long-term marginal tax rate (%, nullable)' });
  await stRate.fill('25.00000000000000001');
  await ltRate.fill('');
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
  expect(body.policy.settings.min_tlh_loss_pct).toBe('4.5');
  expect(saved.request().postDataJSON().settings).toMatchObject({
    short_term_tax_rate: '0.2500000000000000001',
    long_term_tax_rate: null,
  });
  expect(body.policy.settings).toMatchObject({
    short_term_tax_rate: '0.2500000000000000001',
    long_term_tax_rate: null,
  });

  await page.reload();
  await expect(page.getByRole('textbox', { name: 'Target retained net loss (USD)' })).toHaveValue(
    '2345.670000000000001',
  );
  await expect(page.getByRole('textbox', { name: 'ETF target within US sleeve' })).toHaveValue(
    '65.00000000000000000001',
  );
  await expect(stRate).toHaveValue('25.00000000000000001');
  await expect(ltRate).toHaveValue('');
  await expect(page.getByRole('button', { name: 'Advanced Optimizer Settings' })).toHaveAttribute(
    'aria-expanded',
    'false',
  );
  await advancedSettingsTrigger.click();
  await expect(page.getByRole('textbox', { name: 'Minimum TLH loss (%)' })).toHaveValue('4.5');
  const allocationRegion = page.getByRole('region', { name: 'Top-level allocation targets' });
  const replacementCardBox = await page.locator('#replacement-sets').boundingBox();
  const allocationRegionBox = await allocationRegion.boundingBox();
  expect(replacementCardBox).not.toBeNull();
  expect(allocationRegionBox).not.toBeNull();
  expect(replacementCardBox!.x).toBeGreaterThan(allocationRegionBox!.x);
  const desktopViewport = page.viewportSize();
  expect(desktopViewport).not.toBeNull();
  await page.setViewportSize({ width: 390, height: 844 });
  await expect(page.getByRole('region', { name: 'Policy summary' })).toBeVisible();
  await expect(page.getByText('Require individual manual order approval: Always on')).toBeVisible();
  const mobileAllocationBox = await allocationRegion.boundingBox();
  const mobileReplacementBox = await page.locator('#replacement-sets').boundingBox();
  expect(mobileAllocationBox).not.toBeNull();
  expect(mobileReplacementBox).not.toBeNull();
  expect(mobileReplacementBox!.y).toBeGreaterThan(mobileAllocationBox!.y);
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth)).toBe(
    true,
  );
  await page.setViewportSize(desktopViewport!);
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

  await page.reload();
  await expect(etfTarget).toHaveValue('65.00000000000000000001');
  await expect(allocationRegion.getByRole('cell', { name: 'Outside band' })).toBeVisible();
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

test('replacement ETF lists edit, warn, save, and reload by sleeve', async ({
  seededApp,
  page,
}) => {
  const restriction = {
    run_id: '00000000-0000-4000-8000-000000000133',
    ticker: 'VTI',
    trigger: 'proposed_loss_sale',
    loss_sale_date: '2026-01-10',
    source: 'Optimizer recommendation; not an executed trade',
    next_eligible_purchase_date: '2026-02-09',
    validation: 'not_live_validated',
  };
  let washSalesRequestCount = 0;
  let signalPendingWashSales!: () => void;
  let releasePendingWashSales!: () => void;
  const pendingWashSalesStarted = new Promise<void>((resolve) => {
    signalPendingWashSales = resolve;
  });
  const releasePendingWashSalesPromise = new Promise<void>((resolve) => {
    releasePendingWashSales = resolve;
  });
  await page.route('**/api/v1/wash-sales', async (route) => {
    washSalesRequestCount += 1;
    if (washSalesRequestCount === 3) {
      signalPendingWashSales();
      await releasePendingWashSalesPromise;
    }
    const response = await route.fetch();
    const body = (await response.json()) as WashSalesResponse;
    await route.fulfill({
      response,
      json: {
        ...body,
        current_restrictions: [
          {
            ...restriction,
            run_id: null,
            trigger: 'loss_sale',
            source: 'test_fixture',
            validation: 'confirmed_current_restriction',
          },
        ],
        proposed_restrictions: [{ ...restriction, ticker: 'ITOT' }],
      } satisfies WashSalesResponse,
    });
  });
  await page.goto(new URL('/#/policy', seededApp.baseUrl).toString());
  const initialTrigger = page.getByRole('button', {
    name: 'Edit replacement ETFs for Synthetic equities',
  });
  const table = page
    .getByRole('region', { name: 'Allowed ETF Replacement Sets' })
    .getByRole('table');
  await expect(table.getByRole('columnheader')).toHaveText([
    'Sleeve',
    'Strategy',
    'Approved ETF candidates',
    'Edit',
  ]);
  await expect(initialTrigger).toBeVisible();
  await expect(page.getByText('Currently wash-sale restricted')).toHaveCount(1);
  await expect(page.getByText('ITOT', { exact: true })).toHaveCount(0);
  await page.getByRole('link', { name: /Wash Sales/ }).click();
  await expect(page.getByRole('heading', { name: 'Wash Sales' })).toBeVisible();
  const purchaseRestrictions = page.getByRole('region', {
    name: 'Wash-sale purchase restrictions',
  });
  const currentRestriction = purchaseRestrictions.getByRole('cell', { name: 'VTI', exact: true });
  const proposedRestriction = purchaseRestrictions.getByRole('cell', { name: 'ITOT', exact: true });
  await expect(currentRestriction).toBeVisible();
  await expect(proposedRestriction).toBeVisible();
  const beforeLocalFilters = washSalesRequestCount;
  await page.getByRole('combobox', { name: 'Transaction kind' }).click();
  await page.getByRole('option', { name: 'OTHER', exact: true }).click();
  await expect(currentRestriction).toBeVisible();
  await expect(proposedRestriction).toBeVisible();
  await page.getByRole('searchbox', { name: 'Filter records' }).fill('  itot  ');
  await expect(currentRestriction).toHaveCount(0);
  await expect(proposedRestriction).toBeVisible();
  expect(washSalesRequestCount).toBe(beforeLocalFilters);
  await page
    .getByRole('link', { name: /Review configured replacement-set assumptions in Policy/ })
    .click();
  await pendingWashSalesStarted;
  try {
    await expect(table).toBeVisible();
    await expect(page.getByText('Currently wash-sale restricted')).toHaveCount(0);
  } finally {
    releasePendingWashSales();
  }
  await expect(page.getByText('Currently wash-sale restricted')).toHaveCount(1);
  const renamedSleeveKey = await page
    .locator('tr[data-sleeve-key]')
    .evaluateAll(
      (rows) =>
        rows
          .find((row) =>
            Array.from(row.querySelectorAll('input')).some(
              (input) => (input as HTMLInputElement).value === 'Synthetic equities',
            ),
          )
          ?.getAttribute('data-sleeve-key') ?? null,
    );
  if (renamedSleeveKey === null)
    throw new Error('The synthetic-equities sleeve row was not found.');
  const quotedSleeveName = 'US "Core"';
  const renamedSleeveRow = page.locator(`tr[data-sleeve-key="${renamedSleeveKey}"]`);
  await renamedSleeveRow.getByRole('textbox').first().fill(quotedSleeveName);
  const trigger = page.getByRole('button', {
    name: `Edit replacement ETFs for ${quotedSleeveName}`,
  });
  await trigger.click();
  const dialog = page.getByRole('dialog', { name: 'Replacement ETFs for US "Core"' });
  await expect(dialog).toBeVisible();
  await expect(dialog.getByText('Currently wash-sale restricted')).toBeVisible();
  await dialog.getByRole('textbox', { name: 'ETF ticker for US "Core"' }).fill('TEMP');
  await dialog.getByRole('button', { name: 'Add ETF ticker' }).click();
  await expect(dialog.getByText('TEMP', { exact: true })).toBeVisible();
  await dialog.getByRole('button', { name: 'Remove TEMP' }).click();
  await expect(dialog.getByRole('textbox', { name: 'ETF ticker for US "Core"' })).toBeFocused();
  await dialog.getByRole('textbox', { name: 'ETF ticker for US "Core"' }).fill('ITOT');
  await dialog.getByRole('button', { name: 'Add ETF ticker' }).click();
  await expect(
    dialog.locator('li').filter({ hasText: 'ITOT' }).getByText('Currently wash-sale restricted'),
  ).toHaveCount(0);
  await dialog.getByRole('button', { name: 'Move ITOT up' }).click();
  await page.keyboard.press('Escape');
  await expect(dialog).toBeHidden();
  await expect(trigger).toBeFocused();
  const save = page.waitForResponse(
    (response) =>
      response.url().includes('/api/v1/policy') && response.request().method() === 'PUT',
  );
  await page.getByRole('button', { name: 'Save Policy' }).click();
  const saved = await save;
  expect(saved.status()).toBe(200);
  const policy = ((await saved.json()) as PolicySaveResponse).policy;
  const usSleeve = policy.sleeves.find((sleeve) => sleeve.display_name === 'US "Core"');
  expect(usSleeve?.etfs).toEqual(['ITOT', 'VTI']);
  expect(policy.sleeves.find((sleeve) => sleeve.display_name === 'Synthetic cash')?.etfs).toEqual(
    [],
  );
  await page.reload();
  await trigger.click();
  const persisted = await page
    .getByRole('dialog', { name: 'Replacement ETFs for US "Core"' })
    .getByRole('list', { name: 'Candidates for US "Core"' })
    .locator('li > span:first-child')
    .allTextContents();
  expect(persisted).toEqual(['ITOT', 'VTI']);
});
test('wash-sale data failure is visible but does not block policy initialization', async ({
  seededApp,
  page,
}) => {
  await page.route('**/api/v1/wash-sales', (route) => route.abort());
  await page.goto(new URL('/#/policy', seededApp.baseUrl).toString());
  await expect(page.getByRole('heading', { name: 'Allocation Policy' })).toBeVisible();
  await expect(
    page.getByRole('region', { name: 'Allowed ETF Replacement Sets' }).getByRole('table'),
  ).toBeVisible();
  await expect(
    page.getByRole('status').filter({ hasText: 'wash-sale data data is unavailable' }),
  ).toBeVisible();
});

test('activity drafts wait for Apply and send trimmed criteria with UTC dates', async ({
  seededApp,
  page,
}) => {
  const isActivityUrl = (url: string) => new URL(url).pathname === '/api/v1/activity';
  const requests: URL[] = [];
  page.on('request', (request) => {
    if (isActivityUrl(request.url())) requests.push(new URL(request.url()));
  });
  const initial = page.waitForResponse((response) => isActivityUrl(response.url()));
  await page.goto(new URL('/#/activity', seededApp.baseUrl).toString());
  expect((await initial).ok()).toBe(true);
  const apply = page.getByRole('button', { name: 'Apply filters', exact: true });
  await expect(apply).toBeEnabled();
  const initialCount = requests.length;

  const eventType = page.getByLabel('Event type', { exact: true });
  await page.getByLabel('Quick category selection').selectOption('sync');
  await expect(eventType).toHaveValue('sync');
  await eventType.fill(' custom.Event / v2 ');
  await page.getByLabel('Status', { exact: true }).fill(' pending-or-unlisted ');
  await page.getByLabel('Correlation ID', { exact: true }).fill(' id/with spaces ');
  await page.getByLabel('Since (UTC)', { exact: true }).fill('2025-02-01T12:30');
  await page.getByLabel('Until (UTC)', { exact: true }).fill('2025-02-02T13:45:10.123');
  await page.getByRole('combobox', { name: 'Rows per page' }).click();
  await page.getByRole('option', { name: '50', exact: true }).click();
  expect(requests).toHaveLength(initialCount);

  const applied = page.waitForResponse((response) => isActivityUrl(response.url()));
  await apply.click();
  expect((await applied).ok()).toBe(true);
  expect(requests).toHaveLength(initialCount + 1);
  expect(Object.fromEntries(requests.at(-1)!.searchParams)).toEqual({
    event_type: 'custom.Event / v2',
    status: 'pending-or-unlisted',
    correlation_id: 'id/with spaces',
    since: '2025-02-01T12:30:00Z',
    until: '2025-02-02T13:45:10.123Z',
    offset: '0',
    limit: '50',
  });
  await expect(eventType).toHaveValue(' custom.Event / v2 ');

  const cleared = page.waitForResponse((response) => isActivityUrl(response.url()));
  await page.getByRole('button', { name: 'Clear filters', exact: true }).click();
  expect((await cleared).ok()).toBe(true);
  expect(Object.fromEntries(requests.at(-1)!.searchParams)).toEqual({ offset: '0', limit: '25' });
  await expect(eventType).toBeEmpty();
});

test('long activity categories fit beside their status on narrow screens', async ({
  page,
  seededApp,
}) => {
  await page.setViewportSize({ width: 320, height: 844 });
  await page.route('**/api/v1/activity?**', (route) =>
    route.fulfill({
      json: {
        total: 1,
        offset: 0,
        limit: 25,
        items: [
          {
            id: 'fixture-recommendation-selection',
            created_at: '2026-01-01T00:00:00Z',
            event_type: 'recommendation_selection',
            status: 'complete',
            correlation_id: 'fixture-selection',
            details: { selected_group_ids: ['fixture-group'] },
          },
        ],
      } satisfies ActivityPageResponse,
    }),
  );
  await page.goto(`${seededApp.baseUrl}/#/activity`);
  const event = page.getByRole('list', { name: 'Activity events' });
  const category = event.getByRole('heading', { name: 'Recommendation selection' });
  const status = event.getByRole('status');
  await expect(status).toHaveText('Completed');
  await expect(category).toBeVisible();
  const statusBounds = (await status.boundingBox())!;
  const fits = await category.evaluate((heading, statusBounds) => {
    const bounds = heading.getBoundingClientRect();
    const range = document.createRange();
    range.selectNodeContents(heading);
    return [...range.getClientRects()].every(
      (text) =>
        text.left >= bounds.left &&
        text.right <= bounds.right &&
        (text.right <= statusBounds.x ||
          text.left >= statusBounds.x + statusBounds.width ||
          text.bottom <= statusBounds.y ||
          text.top >= statusBounds.y + statusBounds.height),
    );
  }, statusBounds);
  expect(fits).toBe(true);
});

test('tax lot sort applies the draft but refresh keeps the last applied filters', async ({
  seededApp,
  page,
}) => {
  const isLotsUrl = (url: string) => new URL(url).pathname === '/api/v1/lots';
  const requests: URL[] = [];
  page.on('request', (request) => {
    if (isLotsUrl(request.url())) requests.push(new URL(request.url()));
  });
  const initial = page.waitForResponse((response) => isLotsUrl(response.url()));
  await page.goto(new URL('/#/lots', seededApp.baseUrl).toString());
  expect((await initial).ok()).toBe(true);
  const sort = page.getByRole('combobox', { name: 'Sort API results by' });
  await expect(sort).toBeEnabled();
  const initialCount = requests.length;
  expect(requests.at(-1)!.searchParams.has('fractional')).toBe(false);

  const search = page.getByRole('searchbox', { name: 'Search all account lots' });
  await search.fill(' VTI ');
  await page.getByRole('combobox', { name: 'Fractional cleanup' }).click();
  await page.getByRole('option', { name: 'No unsupported fractional cleanup' }).click();
  expect(requests).toHaveLength(initialCount);

  const sorted = page.waitForResponse((response) => isLotsUrl(response.url()));
  await sort.click();
  await page.getByRole('option', { name: 'Acquired date', exact: true }).click();
  expect((await sorted).ok()).toBe(true);
  expect(requests).toHaveLength(initialCount + 1);
  const applied = {
    search: 'VTI',
    fractional: 'false',
    sort_by: 'acquired_date',
    sort_direction: 'asc',
    offset: '0',
    limit: '100',
  };
  expect(Object.fromEntries(requests.at(-1)!.searchParams)).toEqual(applied);

  await search.fill('different draft');
  const refreshed = page.waitForResponse((response) => isLotsUrl(response.url()));
  await page.getByRole('button', { name: 'Refresh lots', exact: true }).click();
  expect((await refreshed).ok()).toBe(true);
  expect(requests).toHaveLength(initialCount + 2);
  expect(Object.fromEntries(requests.at(-1)!.searchParams)).toEqual(applied);
});

test('a tax-lot checkbox requests and clears only its exact lot without writing', async ({
  seededApp,
  page,
}) => {
  const writes: string[] = [];
  await page.route('**/api/v1/**', async (route) => {
    const request = route.request();
    if (request.method() === 'GET') {
      await route.continue();
    } else {
      writes.push(`${request.method()} ${new URL(request.url()).pathname}`);
      await route.abort();
    }
  });

  const lotsResponse = page.waitForResponse(
    (response) => new URL(response.url()).pathname === '/api/v1/lots',
  );
  await page.goto(new URL('/#/lots', seededApp.baseUrl).toString());
  const response = await lotsResponse;
  expect(response.ok()).toBe(true);
  const lots = (await response.json()) as LotPageResponse;
  expect(lots.items.length).toBeGreaterThan(1);
  const lot = lots.items[1]!;
  const checkbox = page.getByRole('checkbox', {
    name: `Request ${lot.ticker} lot ${lot.broker_lot_id}`,
    exact: true,
  });
  const checkedLots = page.getByRole('checkbox', { name: /^Request /, checked: true });
  const summary = page.getByRole('region', { name: /^Requested lot intent/ });
  await expect(checkbox).toBeEnabled();
  await expect(checkedLots).toHaveCount(0);

  await checkbox.press('Space');
  await expect(checkbox).toBeChecked();
  await expect(checkedLots).toHaveCount(1);
  await expect(summary.getByRole('heading')).toHaveText('Requested lot intent · 1');
  await expect(summary.getByRole('listitem')).toContainText(
    `${lot.ticker} · ${lot.broker_lot_id} · generation ${lots.source_generation}`,
  );

  await checkbox.click();
  await expect(checkbox).not.toBeChecked();
  await expect(checkedLots).toHaveCount(0);
  await expect(summary.getByRole('heading')).toHaveText('Requested lot intent · 0');
  await expect(
    summary.getByText('Requested set is empty; clearing is explicit and must be applied.'),
  ).toBeVisible();
  expect(writes).toEqual([]);
});

test('sync explicitly, run recommendations, and review seeded records', async ({
  seededApp,
  page,
}) => {
  const initialResponse = await page.request.get(`${seededApp.apiBaseUrl}/api/v1/portfolio`);
  const initialLotsResponse = await page.request.get(
    `${seededApp.apiBaseUrl}/api/v1/lots?limit=1&offset=0`,
  );
  expect(initialLotsResponse.ok()).toBeTruthy();
  const initialLots = (await initialLotsResponse.json()) as LotPageResponse;

  expect(initialResponse.ok()).toBeTruthy();
  const initialPortfolio = (await initialResponse.json()) as PortfolioReadyResponse;
  expect(initialLots.source_generation).toBe(initialPortfolio.sync.generation);
  let optimizerPostCount = 0;
  let exposureRefreshPostCount = 0;
  page.on('request', (request) => {
    if (
      request.method() === 'POST' &&
      new URL(request.url()).pathname === '/api/v1/optimizer/runs'
    ) {
      optimizerPostCount += 1;
    }
    if (
      request.method() === 'POST' &&
      new URL(request.url()).pathname === '/api/v1/market-data/exposures/refresh'
    ) {
      exposureRefreshPostCount += 1;
    }
  });

  await page.goto(new URL('/', seededApp.baseUrl).toString());
  await expect(page.getByRole('heading', { name: 'Overview' })).toBeVisible();
  await expect(
    page.getByText(
      `Account positions: ${initialPortfolio.position_count} · Tax lots: ${initialLots.total}`,
    ),
  ).toBeVisible();
  const exposureFooter = page.locator('footer.exposure-footer');
  await expect(exposureFooter).toContainText('Look-through: not configured · as of unavailable');
  expect(exposureRefreshPostCount).toBe(0);
  const fractionalAsOf = '2026-11-30T12:34:56.123456Z';
  const portfolioUrl = '**/api/v1/portfolio';
  await page.route(portfolioUrl, async (route) => {
    const response = await route.fetch();
    const portfolio = (await response.json()) as PortfolioReadyResponse;
    await route.fulfill({
      response,
      json: portfolio.status === 'ready' ? { ...portfolio, as_of: fractionalAsOf } : portfolio,
    });
  });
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
  await page.getByRole('button', { name: /^As of/ }).click();
  const syncStatus = page
    .getByRole('dialog', { name: /^As of/ })
    .filter({ has: page.getByRole('heading', { name: 'Portfolio sync status' }) });
  const generationTerm = syncStatus.locator('dt').filter({ hasText: 'Sync generation' });
  const generationDescription = generationTerm.locator('xpath=following-sibling::dd[1]');
  await expect(generationDescription).toHaveText(String(sync.generation));
  await expect(generationDescription).not.toHaveText(String(initialPortfolio.sync.generation));
  await page.keyboard.press('Escape');
  await expect(syncStatus).not.toBeVisible();
  await expect(page.getByRole('button', { name: /^As of/ })).toBeFocused();
  const syncTrigger = page.getByRole('button', { name: /^As of/ });
  await expect(syncTrigger).toContainText(fractionalAsOf);
  await expect(syncTrigger).toContainText('Portfolio data current');
  const desktop = page.viewportSize()!;
  await page.setViewportSize({ width: 375, height: 812 });
  expect(
    await syncTrigger.evaluate((trigger) => {
      const actions = trigger.closest('.page-actions')!;
      return (
        trigger.getBoundingClientRect().right <= actions.getBoundingClientRect().right &&
        trigger.scrollWidth <= trigger.clientWidth &&
        document.documentElement.scrollWidth <= window.innerWidth
      );
    }),
  ).toBe(true);
  await page.setViewportSize(desktop);
  await page.unroute(portfolioUrl);
  expect(exposureRefreshPostCount).toBe(0);
  const exposureRefreshResponsePromise = page.waitForResponse(
    (response) =>
      new URL(response.url()).pathname === '/api/v1/market-data/exposures/refresh' &&
      response.request().method() === 'POST',
  );
  await page.getByRole('button', { name: 'Refresh ETF Look-Through' }).click();
  const exposureRefreshResponse = await exposureRefreshResponsePromise;
  expect(exposureRefreshResponse.status()).toBe(503);
  const exposureRefreshError = (await exposureRefreshResponse.json()) as {
    code: string;
    message: string;
  };
  expect(exposureRefreshError.code).toBe('exposure_sources_unconfigured');
  expect(exposureRefreshError.message).toBe('No look-through exposure sources are configured');
  expect(exposureRefreshPostCount).toBe(1);
  await expect(exposureFooter).toContainText('Look-through: refresh failed · as of unavailable');
  await expect(page.getByRole('alert')).toContainText(
    'No look-through exposure sources are configured',
  );
  expect(optimizerPostCount).toBe(0);

  expect(optimizerPostCount).toBe(0);

  const runResponsePromise = page.waitForResponse(
    (response) =>
      new URL(response.url()).pathname === '/api/v1/optimizer/runs' &&
      response.request().method() === 'POST',
  );
  await page.getByRole('button', { name: 'Run Optimizer' }).click();
  const runResponse = await runResponsePromise;
  expect(runResponse.request().postDataJSON()).toEqual({});
  expect(runResponse.status()).toBe(201);
  expect(optimizerPostCount).toBe(1);
  const run = (await runResponse.json()) as OptimizerRecommendationsResponse;
  expect(run.actionable).toBe(false);
  expect(run.source_generation).toBe(sync.generation);
  expect(run.proposed_trade_date).toBe('2026-11-15');

  await expect(page.getByRole('heading', { name: 'Overview', exact: true })).toBeVisible();
  await expect(page.getByRole('heading', { name: 'Recommendations', exact: true })).toBeVisible();
  const recommendationsNavLink = page
    .getByRole('navigation', { name: 'Primary navigation' })
    .getByRole('link', { name: /^Recommendations\b/ });
  await recommendationsNavLink.click();
  await expect(page.getByRole('heading', { name: 'Recommendations', exact: true })).toBeVisible();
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

  const selectedCanonicalLegs = [
    ...new Map(
      recommendations.consolidated_legs
        .filter((leg) => leg.selected)
        .map((leg) => [leg.leg_id, leg] as const),
    ).values(),
  ];
  expect(selectedCanonicalLegs.some((leg) => leg.side === 'BUY')).toBeTruthy();
  const replacementBuy = selectedCanonicalLegs.find(
    (leg) => leg.side === 'BUY' && leg.group_ids.length === 1,
  );
  expect(replacementBuy).toBeDefined();
  expect(replacementBuy!.net_st_realized_usd ?? '0').toMatch(/^0(?:\.0+)?$/);
  expect(replacementBuy!.net_lt_realized_usd ?? '0').toMatch(/^0(?:\.0+)?$/);
  const replacementRow = page
    .getByRole('row')
    .filter({
      has: page.getByRole('cell', { name: 'Replacement BUY', exact: true }),
    })
    .filter({ has: page.getByRole('cell', { name: replacementBuy!.ticker!, exact: true }) })
    .first();
  await expect(replacementRow.getByRole('cell').nth(5)).toHaveText('—');
  const selectedBuyWithResolvedDependency = selectedCanonicalLegs.find(
    (leg) =>
      leg.side === 'BUY' &&
      leg.dependencies.some((dependencyId) =>
        selectedCanonicalLegs.some((candidate) => candidate.leg_id === dependencyId),
      ),
  );
  expect(selectedBuyWithResolvedDependency).toBeDefined();
  const expectedGainUsed = selectedSellGainUsd(selectedCanonicalLegs);
  const expectedPostTradeNetLoss = postTradeNetLossUsd(recommendations.optimizer_metrics);
  const selectedSellLegs = selectedCanonicalLegs.filter((leg) => leg.side === 'SELL');
  const selectedLots = selectedSellLegs.flatMap((leg) =>
    leg.selected_lots.filter((lot) => lot.selected),
  );
  expect(selectedLots.length).toBeGreaterThan(0);
  const negativeLotPl = selectedLots
    .map((lot) => lot.realized_pl_usd)
    .filter((value) => value.startsWith('-'));
  const negativeLotTotal = sumExactUsd(negativeLotPl);
  const expectedGrossLoss = negativeLotTotal?.startsWith('-')
    ? negativeLotTotal.slice(1)
    : negativeLotTotal;
  const expectedNetRealized = sumExactUsd([
    recommendations.estimated_realized_st_usd,
    recommendations.estimated_realized_lt_usd,
  ]);
  const assertReviewDialog = async (historical: boolean): Promise<void> => {
    const dialog = page.getByRole('dialog', { name: 'Review selected trade orders' });
    await expect(dialog).toBeVisible();
    await expect(dialog.getByRole('status')).toHaveCount(1);
    await expect(dialog.getByRole('status')).toContainText('No orders will be placed.');
    await expect(dialog.getByRole('status')).toContainText(
      'Broker preview and authorization are disabled.',
    );
    await expect(dialog.getByRole('status')).toContainText(
      historical ? 'Historical saved run' : 'Current API-confirmed selection',
    );
    await expect(
      dialog
        .getByText('API run provenance', { exact: true })
        .locator('xpath=following-sibling::dd[1]'),
    ).toHaveText(
      `Run ${recommendations.run_id} · policy revision ${recommendations.policy_revision_id} · source generation ${recommendations.source_generation} · as of ${recommendations.as_of}`,
    );
    const gainBudgetProgress = dialog
      .getByText('Gain budget used / frozen cap', { exact: true })
      .locator('xpath=following-sibling::dd[1]');
    const frozenSettings = recommendations.frozen_display_context.settings;
    const frozenGainBudget = frozenSettings?.gain_budget_usd;
    const expectedGainCap =
      frozenGainBudget === null
        ? 'Uncapped (no frozen cap)'
        : typeof frozenGainBudget === 'string'
          ? `${frozenGainBudget} USD`
          : 'Unavailable (not returned in frozen settings)';
    await expect(gainBudgetProgress).toHaveText(
      `${expectedGainUsed === null ? 'Unavailable (selected SELL lot realized P/L is missing or malformed)' : `${expectedGainUsed} USD`} / ${expectedGainCap}`,
    );
    const retainedTarget = frozenSettings?.target_retained_net_loss_usd;
    const expectedTarget =
      typeof retainedTarget === 'string'
        ? `${retainedTarget} USD`
        : 'Unavailable (not returned in frozen settings)';
    const retainedProgress = dialog
      .getByText('Post-trade net loss / frozen retained TLH target', { exact: true })
      .locator('xpath=following-sibling::dd[1]');
    await expect(retainedProgress).toHaveText(
      `${expectedPostTradeNetLoss === null ? 'Unavailable (API tax assessment net is missing or malformed)' : `${expectedPostTradeNetLoss} USD`} / ${expectedTarget}`,
    );
    const orderControls = dialog.getByRole('button', {
      name: /preview order|approve order|place order|submit order|submit trade/i,
    });
    await expect(orderControls).toHaveCount(0);
    const selectedOrderCount = dialog
      .getByText('Selected canonical orders', { exact: true })
      .locator('xpath=following-sibling::dd[1]');
    await expect(selectedOrderCount).toHaveText(String(selectedCanonicalLegs.length));

    const orderRows = dialog.locator('section[aria-labelledby="selected-orders-title"] ol > li');
    await expect(orderRows).toHaveCount(selectedCanonicalLegs.length);
    for (const leg of selectedCanonicalLegs) {
      const row = orderRows.filter({
        hasText: `${leg.side} ${leg.ticker ?? 'Ticker unavailable'} · ${leg.shares} shares`,
      });
      await expect(row).toHaveCount(1);
      await expect(row).toContainText(
        `#${leg.sequence} · ${leg.side} ${leg.ticker ?? 'Ticker unavailable'} · ${leg.shares} shares`,
      );
      if (leg.side === 'BUY') {
        const dependencyLabels = leg.dependencies.map((dependencyId) => {
          const dependency = selectedCanonicalLegs.find(
            (candidate) => candidate.leg_id === dependencyId,
          );
          return dependency
            ? `#${dependency.sequence} · ${dependency.side} ${dependency.ticker ?? 'Ticker unavailable'}`
            : `Unresolved dependency ID: ${dependencyId || 'unavailable ID'}`;
        });
        await expect(
          row.getByText(
            `Depends on: ${dependencyLabels.length ? dependencyLabels.join(', ') : 'No dependency IDs returned'}`,
            { exact: true },
          ),
        ).toBeVisible();
      }
      if (leg.side === 'SELL') {
        const lots = leg.selected_lots.filter((lot) => lot.selected);
        for (const lot of lots) {
          const assessmentsValue = (
            recommendations.optimizer_metrics as Record<string, unknown> | null
          )?.sale_wash_assessments;
          const assessments = Array.isArray(assessmentsValue) ? assessmentsValue : [];
          const matchingAssessment = assessments.find((value) => {
            if (typeof value !== 'object' || value === null || Array.isArray(value)) return false;
            const assessment = value as Record<string, unknown>;
            return (
              assessment.broker_lot_id === lot.broker_lot_id &&
              typeof assessment.ticker === 'string' &&
              assessment.ticker.toUpperCase() === leg.ticker?.toUpperCase()
            );
          });
          if (lot.realized_pl_usd.startsWith('-')) {
            expect(matchingAssessment).toBeDefined();
            const assessment = matchingAssessment as Record<string, unknown>;
            const restrictionText = row.getByText(/Proposed-sale conditional wash restriction/);
            await expect(restrictionText).toBeVisible();
            await expect(restrictionText).toContainText(String(assessment.no_buy_through));
            await expect(restrictionText).toContainText(
              String(assessment.next_eligible_purchase_date),
            );
          }
          const lotAttribution = row.getByText(
            `SELL lot ${lot.broker_lot_id} · ${lot.shares} shares · ${lot.st_lt} · P/L ${lot.realized_pl_usd} USD`,
            { exact: true },
          );
          await expect(lotAttribution).toBeVisible();
        }
      }
    }

    const grossLossText = dialog
      .getByText('Gross harvested losses · selected SELL lots', { exact: true })
      .locator('xpath=following-sibling::dd[1]');
    await expect(grossLossText).toHaveText(
      expectedGrossLoss === null
        ? 'Unavailable (selected-lot realized P/L is missing or malformed)'
        : `${expectedGrossLoss} USD`,
    );
    const estimatedTax = recommendations.estimated_tax_benefit_usd;
    const expectedTax =
      estimatedTax === null
        ? `Unavailable (${recommendations.estimated_tax_benefit_status || 'not returned by API'})`
        : `${estimatedTax} USD`;
    const taxBenefitText = dialog
      .getByText('Estimated tax benefit', { exact: true })
      .locator('xpath=following-sibling::dd[1]');
    await expect(taxBenefitText).toHaveText(expectedTax);
    expect(expectedGrossLoss === null ? '' : `${expectedGrossLoss} USD`).not.toBe(expectedTax);
    const expectedSt =
      recommendations.estimated_realized_st_usd === null
        ? 'Unavailable'
        : `${recommendations.estimated_realized_st_usd} USD`;
    const expectedLt =
      recommendations.estimated_realized_lt_usd === null
        ? 'Unavailable'
        : `${recommendations.estimated_realized_lt_usd} USD`;
    await expect(
      dialog
        .getByText('Signed ST / LT realized P/L', { exact: true })
        .locator('xpath=following-sibling::dd[1]'),
    ).toHaveText(`${expectedSt} / ${expectedLt}`);
    await expect(
      dialog
        .getByText('Signed net realized P/L', { exact: true })
        .locator('xpath=following-sibling::dd[1]'),
    ).toHaveText(
      expectedNetRealized === null
        ? 'Unavailable (ST/LT estimate not valid)'
        : `${expectedNetRealized} USD`,
    );
    await expect(dialog.getByRole('button', { name: 'Export CSV', exact: true })).toBeEnabled();
    await expect(dialog.getByRole('button', { name: 'Export JSON', exact: true })).toBeEnabled();
    return;
  };

  const recommendationsTrigger = page.getByRole('button', {
    name: 'Review Selected Trades',
    exact: true,
  });
  await expect(recommendationsTrigger).toBeVisible();
  await page.setViewportSize({ width: 390, height: 320 });
  await recommendationsTrigger.click();
  await assertReviewDialog(false);
  const currentDialog = page.getByRole('dialog', { name: 'Review selected trade orders' });
  const title = currentDialog.getByRole('heading', {
    name: 'Review selected trade orders',
    exact: true,
  });
  await expect(title).toBeFocused();
  const dialogGeometry = await currentDialog.evaluate((element) => {
    const titleElement = element.querySelector('h2');
    if (!titleElement) return null;
    const dialogRect = element.getBoundingClientRect();
    const titleRect = titleElement.getBoundingClientRect();
    return {
      scrollHeight: element.scrollHeight,
      clientHeight: element.clientHeight,
      titleTop: titleRect.top,
      titleBottom: titleRect.bottom,
      dialogTop: dialogRect.top,
      dialogBottom: dialogRect.bottom,
    };
  });
  expect(dialogGeometry).not.toBeNull();
  expect(dialogGeometry!.scrollHeight).toBeGreaterThan(dialogGeometry!.clientHeight);
  expect(dialogGeometry!.titleTop).toBeGreaterThanOrEqual(dialogGeometry!.dialogTop);
  expect(dialogGeometry!.titleBottom).toBeLessThanOrEqual(dialogGeometry!.dialogBottom);
  const csvDownloadPromise = page.waitForEvent('download');
  const csvExportResponsePromise = page.waitForResponse(
    (response) =>
      new URL(response.url()).pathname === `/api/v1/optimizer/runs/${run.run_id}/export` &&
      new URL(response.url()).searchParams.get('format') === 'csv',
  );
  await currentDialog.getByRole('button', { name: 'Export CSV', exact: true }).click();
  const [csvDownload, csvResponse] = await Promise.all([
    csvDownloadPromise,
    csvExportResponsePromise,
  ]);
  expect(csvResponse.ok()).toBeTruthy();
  expect(csvDownload.suggestedFilename()).toBe(`optimizer-run-${run.run_id}.csv`);
  const csvPath = await csvDownload.path();
  if (!csvPath) throw new Error('CSV export download did not produce a file.');
  const csvContents = await readFile(csvPath, 'utf8');
  expect(csvContents).toContain('run_id');
  expect(csvContents).toContain(run.run_id);

  const jsonDownloadPromise = page.waitForEvent('download');
  const jsonExportResponsePromise = page.waitForResponse(
    (response) =>
      new URL(response.url()).pathname === `/api/v1/optimizer/runs/${run.run_id}/export` &&
      new URL(response.url()).searchParams.get('format') === 'json',
  );
  await currentDialog.getByRole('button', { name: 'Export JSON', exact: true }).click();
  const [jsonDownload, jsonResponse] = await Promise.all([
    jsonDownloadPromise,
    jsonExportResponsePromise,
  ]);
  expect(jsonResponse.ok()).toBeTruthy();
  expect(jsonDownload.suggestedFilename()).toBe(`optimizer-run-${run.run_id}.json`);
  const jsonPath = await jsonDownload.path();
  if (!jsonPath) throw new Error('JSON export download did not produce a file.');
  const jsonContents = JSON.parse(await readFile(jsonPath, 'utf8')) as {
    metadata: { run_id: string };
    run: OptimizerRecommendationsResponse;
  };
  expect(jsonContents.metadata.run_id).toBe(run.run_id);
  expect(jsonContents.run.run_id).toBe(run.run_id);
  expect(jsonContents.run.consolidated_legs).toEqual(recommendations.consolidated_legs);

  await currentDialog.getByRole('button', { name: 'Close', exact: true }).click();
  await expect(currentDialog).toBeHidden();
  await expect(recommendationsTrigger).toBeFocused();
  await recommendationsTrigger.click();
  await assertReviewDialog(false);
  await page.keyboard.press('Escape');
  await expect(currentDialog).toBeHidden();
  await expect(recommendationsTrigger).toBeFocused();
  await page.setViewportSize({ width: 1440, height: 1000 });

  let appDocumentNavigationRequests = 0;
  page.on('request', (request) => {
    if (request.isNavigationRequest()) appDocumentNavigationRequests += 1;
  });
  await page.getByRole('link', { name: /^Overview/ }).click();
  await expect(page.getByRole('heading', { name: 'Overview', exact: true })).toBeVisible();
  expect(appDocumentNavigationRequests).toBe(0);
  const overviewTrigger = page.getByRole('button', { name: 'Review Basket', exact: true });
  await overviewTrigger.click();
  await assertReviewDialog(false);
  const overviewDialog = page.getByRole('dialog', { name: 'Review selected trade orders' });
  await overviewDialog.getByRole('button', { name: 'Close', exact: true }).click();
  await expect(overviewDialog).toBeHidden();
  await expect(overviewTrigger).toBeFocused();

  await recommendationsNavLink.click();
  await expect(page.getByRole('heading', { name: 'Recommendations', exact: true })).toBeVisible();
  const optimizerGetPaths: string[] = [];
  page.on('request', (request) => {
    const url = new URL(request.url());
    if (request.method() === 'GET' && url.pathname.startsWith('/api/v1/optimizer/runs/')) {
      optimizerGetPaths.push(url.pathname);
    }
  });
  await page.reload();
  await expect(page.getByRole('heading', { name: 'Recommendations', exact: true })).toBeVisible();
  await page.getByRole('link', { name: /^Activity\b/ }).click();
  await expect(page.getByRole('heading', { name: 'Activity', exact: true })).toBeVisible();
  const savedRecommendationsResponsePromise = page.waitForResponse(
    (response) =>
      new URL(response.url()).pathname === `/api/v1/optimizer/runs/${run.run_id}/recommendations` &&
      response.request().method() === 'GET',
  );
  const activityRun = page.getByRole('button', { name: 'Reopen saved optimizer run', exact: true });
  await activityRun.click();
  await expect(page.getByRole('heading', { name: 'Recommendations', exact: true })).toBeVisible();
  await expect(page.getByText(/historical.*read-only|read-only.*historical/i)).toBeVisible();
  await expect(page.getByRole('checkbox', { name: /SELL/i }).first()).toBeDisabled();
  const savedRecommendationsResponse = await savedRecommendationsResponsePromise;
  expect(savedRecommendationsResponse.ok()).toBeTruthy();
  expect(optimizerGetPaths).toEqual([`/api/v1/optimizer/runs/${run.run_id}/recommendations`]);
  const savedRecommendations =
    (await savedRecommendationsResponse.json()) as OptimizerRecommendationsResponse;
  expect(savedRecommendations.run_id).toBe(run.run_id);
  await expect(
    page.getByText(`Run outcome: ${savedRecommendations.status}`, { exact: true }),
  ).toBeVisible();
  const frozenAssumptions = page.getByText('Frozen run assumptions', { exact: true });
  await frozenAssumptions.click();
  const assumptions = page.locator('details').filter({ has: frozenAssumptions });
  await expect(assumptions.locator('p').first()).toHaveText(/Proposed trade date:\s*2026-11-15/);
  await expect(assumptions.getByText(/VTI ·/)).toBeVisible();
  expect(savedRecommendations.consolidated_legs).toEqual(recommendations.consolidated_legs);
  await expect(
    page.getByRole('button', { name: 'Review Selected Trades', exact: true }),
  ).toBeVisible();
  const savedTrigger = page.getByRole('button', { name: 'Review Selected Trades', exact: true });
  await savedTrigger.click();
  await assertReviewDialog(true);
  const savedDialog = page.getByRole('dialog', { name: 'Review selected trade orders' });
  await savedDialog.getByRole('button', { name: 'Close', exact: true }).click();
  await expect(savedDialog).toBeHidden();
  await expect(savedTrigger).toBeFocused();

  // Offline presentation simulation only: retain the real saved response, then alter the returned status.
  const recommendationsPath = `/api/v1/optimizer/runs/${run.run_id}/recommendations`;
  await page.route(
    `**${recommendationsPath}`,
    async (route) => {
      const response = await route.fetch();
      const body = (await response.json()) as OptimizerRecommendationsResponse;
      await route.fulfill({
        response,
        json: {
          ...body,
          frozen_display_context: {
            ...body.frozen_display_context,
            available: false,
            source: null,
            settings: null,
            sleeves: null,
            allowed_securities: null,
            unavailable_reason: 'Frozen policy snapshot is unavailable',
          },
          status: 'infeasible',
          groups: [],
          consolidated_legs: [],
          orders_count: 0,
          lots_sold_count: 0,
        },
      });
    },
    { times: 1 },
  );
  await page.getByRole('link', { name: /^Activity\b/ }).click();
  await expect(page.getByRole('heading', { name: 'Activity', exact: true })).toBeVisible();
  await page.getByRole('button', { name: 'Reopen saved optimizer run', exact: true }).click();
  await expect(page.getByRole('heading', { name: 'Recommendations', exact: true })).toBeVisible();
  await expect(page.getByText('Run outcome: infeasible', { exact: true })).toBeVisible();
  await frozenAssumptions.click();
  await expect(page.getByText(/Proposed trade date:\s*2026-11-15/)).toBeVisible();
  await expect(assumptions.getByText(/Frozen policy settings unavailable/)).toBeVisible();
  await expect(assumptions.locator('dt').first()).toBeVisible();

  const freshRunPromise = page.waitForResponse(
    (response) =>
      new URL(response.url()).pathname === '/api/v1/optimizer/runs' &&
      response.request().method() === 'POST',
  );
  await page.getByRole('button', { name: 'Run Optimizer' }).click();
  const freshRunResponse = await freshRunPromise;
  expect(freshRunResponse.status()).toBe(201);
  const freshRun = (await freshRunResponse.json()) as OptimizerRecommendationsResponse;
  const selectedGroup = freshRun.groups.find((group) =>
    freshRun.consolidated_legs.some(
      (leg) => leg.side === 'SELL' && leg.group_ids.includes(group.group_id),
    ),
  );
  expect(selectedGroup).toBeDefined();
  if (!selectedGroup) throw new Error('Fresh run has no selected SELL group.');
  const oldLotId = 'AAPL-OLD-001';
  const recentLotId = 'AAPL-RECENT-001';
  const lotRow = (id: string) => page.getByRole('row').filter({ hasText: id });
  await expect(
    lotRow(oldLotId).getByRole('checkbox', { name: `SELL lot ${oldLotId}` }),
  ).toBeChecked();
  await expect(
    lotRow(recentLotId).getByRole('checkbox', { name: `SELL lot ${recentLotId}` }),
  ).toBeChecked();
  const selectionPath = `/api/v1/optimizer/runs/${freshRun.run_id}/selection`;
  const selectionPromise = page.waitForResponse(
    (response) =>
      new URL(response.url()).pathname === selectionPath && response.request().method() === 'POST',
  );
  await lotRow(oldLotId)
    .getByRole('checkbox', { name: `SELL lot ${oldLotId}` })
    .click();
  const rejectedResponse = await selectionPromise;
  expect(rejectedResponse.status()).toBe(422);
  expect(rejectedResponse.request().postDataJSON()).toEqual({
    selected_group_ids: [selectedGroup.group_id],
    selected_sell_lots: { [selectedGroup.group_id]: [recentLotId] },
  });
  await expect(page.getByRole('alert')).toContainText(/intent/i);
  await expect(
    lotRow(oldLotId).getByRole('checkbox', { name: `SELL lot ${oldLotId}` }),
  ).toBeChecked();
  const rejectedPersistedResponse = await page.request.get(
    `${seededApp.apiBaseUrl}/api/v1/optimizer/runs/${freshRun.run_id}/recommendations`,
  );
  expect(rejectedPersistedResponse.ok()).toBeTruthy();
  const rejectedPersisted =
    (await rejectedPersistedResponse.json()) as OptimizerRecommendationsResponse;
  expect(rejectedPersisted.consolidated_legs).toEqual(freshRun.consolidated_legs);

  const clearPromise = page.waitForResponse(
    (response) =>
      new URL(response.url()).pathname === selectionPath && response.request().method() === 'POST',
  );
  const clearButton = page.getByRole('button', { name: 'Clear' });
  let releaseClearRoute!: () => void;
  let signalClearRoute!: () => void;
  const clearRouteStarted = new Promise<void>((resolve) => {
    signalClearRoute = resolve;
  });
  const clearRouteRelease = new Promise<void>((resolve) => {
    releaseClearRoute = resolve;
  });
  await page.route(
    `**${selectionPath}`,
    async (route) => {
      signalClearRoute();
      await clearRouteRelease;
      await route.continue();
    },
    { times: 1 },
  );
  await clearButton.focus();
  await page.keyboard.press('Enter');
  await clearRouteStarted;
  try {
    await expect(clearButton).toHaveAttribute('aria-disabled', 'true');
    await expect(clearButton).toBeFocused();
    await expect(page.locator('footer[aria-label="Selected basket summary"]')).not.toContainText(
      'orders selected',
    );
  } finally {
    releaseClearRoute();
  }
  const clearResponse = await clearPromise;
  expect(clearResponse.status()).toBe(200);
  expect(clearResponse.request().postDataJSON()).toEqual({
    selected_group_ids: [],
    selected_sell_lots: {},
  });
  await expect(clearButton).toBeFocused();
  const confirmedSelection = (await clearResponse.json()) as OptimizerRecommendationsResponse;
  await expect(page.getByText('0 orders selected', { exact: true })).toBeVisible();

  const persistedSelectionResponse = await page.request.get(
    `${seededApp.apiBaseUrl}/api/v1/optimizer/runs/${freshRun.run_id}/recommendations`,
  );
  expect(persistedSelectionResponse.ok()).toBeTruthy();
  const persistedSelection =
    (await persistedSelectionResponse.json()) as OptimizerRecommendationsResponse;
  expect(persistedSelection.consolidated_legs).toEqual(confirmedSelection.consolidated_legs);

  const selectAllPromise = page.waitForResponse(
    (response) =>
      new URL(response.url()).pathname === selectionPath && response.request().method() === 'POST',
  );
  await page.getByRole('button', { name: /Select all/ }).click();
  const selectAllResponse = await selectAllPromise;
  expect(selectAllResponse.status()).toBe(200);
  expect(selectAllResponse.request().postDataJSON()).toEqual({
    selected_group_ids: [selectedGroup.group_id],
    selected_sell_lots: {},
  });
  const selectedAgain = (await selectAllResponse.json()) as OptimizerRecommendationsResponse;
  expect(
    selectedAgain.consolidated_legs
      .flatMap((leg) => leg.selected_lots ?? [])
      .filter((lot) => lot.selected).length,
  ).toBeGreaterThan(0);
  await expect(page.locator('footer[aria-label="Selected basket summary"]')).toContainText(
    /\d+ orders selected/,
  );
  await page.getByRole('link', { name: /^Overview/ }).click();
  await expect(page.getByRole('heading', { name: 'Overview', exact: true })).toBeVisible();
  for (const heading of [
    'Selected gross losses',
    'Estimated tax benefit',
    'ST / LT realized P/L',
    'Direct equities',
    'US ETF transition',
  ]) {
    await expect(page.getByRole('heading', { name: heading, exact: true })).toBeVisible();
  }
  const reviewTradesTrigger = page.getByRole('button', { name: /Review Trades/ });
  await reviewTradesTrigger.click();
  const reviewTradesDialog = page.getByRole('dialog', { name: 'Review selected trade orders' });
  await expect(reviewTradesDialog).toBeVisible();
  await page.keyboard.press('Escape');
  await expect(reviewTradesDialog).toBeHidden();
  await expect(reviewTradesTrigger).toBeFocused();

  const buyLegs = selectedAgain.consolidated_legs.filter((leg) => leg.side === 'BUY');
  expect(buyLegs.length).toBeGreaterThan(0);
  for (const leg of buyLegs) {
    await expect(
      page.getByRole('checkbox', {
        name: `BUY leg ${leg.sequence} selection is API-controlled in run ${freshRun.run_id}`,
      }),
    ).toBeDisabled();
  }

  const removeSellGroup = page.getByRole('checkbox', {
    name: `Select SELL group rank ${selectedGroup.rank} for run ${freshRun.run_id}`,
  });
  const overviewBasket = page.locator('footer [aria-label="Selected basket summary"]');
  const initialOverviewBasket = (await overviewBasket.textContent()) ?? '';
  const overviewFilters = page.getByRole('group', { name: 'Filter recommendations by sleeve' });
  const sleeveButton = overviewFilters.getByRole('button').nth(1);
  await expect(sleeveButton).toBeVisible();
  await sleeveButton.click();
  await expect(sleeveButton).toHaveAttribute('data-state', 'on');
  await expect(overviewBasket).toHaveText(initialOverviewBasket);
  const allSleevesButton = overviewFilters.getByRole('button', { name: 'All', exact: true });
  await allSleevesButton.click();
  await expect(allSleevesButton).toHaveAttribute('data-state', 'on');
  await expect(overviewBasket).toHaveText(initialOverviewBasket);
  let releaseOverviewSelection!: () => void;
  let signalOverviewSelection!: () => void;
  const overviewSelectionStarted = new Promise<void>((resolve) => {
    signalOverviewSelection = resolve;
  });
  const releaseOverviewSelectionPromise = new Promise<void>((resolve) => {
    releaseOverviewSelection = resolve;
  });
  await page.route(`**${selectionPath}`, async (route) => {
    const response = await route.fetch();
    signalOverviewSelection();
    await releaseOverviewSelectionPromise;
    await route.fulfill({ response });
  });
  const overviewSelectionResponsePromise = page.waitForResponse(
    (response) =>
      new URL(response.url()).pathname === selectionPath && response.request().method() === 'POST',
  );
  await removeSellGroup.click();
  await overviewSelectionStarted;
  await expect(
    page.getByRole('status').filter({
      hasText: 'Selection recalculation is pending API confirmation',
    }),
  ).toBeVisible();
  await expect(overviewBasket).toBeHidden();
  releaseOverviewSelection();
  const overviewSelectionResponse = await overviewSelectionResponsePromise;
  await page.unroute(`**${selectionPath}`);
  expect(overviewSelectionResponse.status()).toBe(200);
  expect(overviewSelectionResponse.request().postDataJSON()).toEqual({
    selected_group_ids: [],
    selected_sell_lots: {},
  });
  const overviewEmptySelection =
    (await overviewSelectionResponse.json()) as OptimizerRecommendationsResponse;
  await expect(overviewBasket).toContainText('0 orders selected');
  await expect(overviewBasket).toContainText(/Unavailable \(no confirmed selection metrics\)/i);
  const emptySelectionReadback = await page.request.get(
    `${seededApp.apiBaseUrl}/api/v1/optimizer/runs/${freshRun.run_id}/recommendations`,
  );
  expect(emptySelectionReadback.ok()).toBeTruthy();
  const persistedEmptySelection =
    (await emptySelectionReadback.json()) as OptimizerRecommendationsResponse;
  expect(persistedEmptySelection.consolidated_legs).toEqual(
    overviewEmptySelection.consolidated_legs,
  );

  await expect(page.getByRole('heading', { name: 'Overview', exact: true })).toBeVisible();
  const regressionRunPromise = page.waitForResponse(
    (response) =>
      new URL(response.url()).pathname === '/api/v1/optimizer/runs' &&
      response.request().method() === 'POST',
  );
  await page.getByRole('button', { name: 'Run Optimizer' }).click();
  const regressionRunResponse = await regressionRunPromise;
  expect(regressionRunResponse.status()).toBe(201);
  const regressionRun = (await regressionRunResponse.json()) as OptimizerRecommendationsResponse;
  const regressionSell = regressionRun.groups.find((group) =>
    regressionRun.consolidated_legs.some(
      (leg) => leg.side === 'SELL' && leg.group_ids.includes(group.group_id),
    ),
  );
  expect(regressionSell).toBeDefined();
  await expect(page.getByRole('heading', { name: 'Recommendations', exact: true })).toBeVisible();
  const regressionCheckbox = page.getByRole('checkbox', {
    name: `Select SELL group rank ${regressionSell!.rank} for run ${regressionRun.run_id}`,
  });
  await expect(regressionCheckbox).toBeChecked();
  const staleSelectionPath = `/api/v1/optimizer/runs/${regressionRun.run_id}/selection`;
  await page.route(
    `**${staleSelectionPath}`,
    async (route) => {
      await route.fulfill({
        status: 409,
        contentType: 'application/json',
        json: {
          code: 'stale_optimizer_input',
          message: 'The saved optimizer run no longer matches current account or policy inputs',
          correlation_id: 'synthetic-stale-optimizer-input',
          details: { basket_unchanged: true },
        },
      });
    },
    { times: 1 },
  );
  const stalePostPromise = page.waitForResponse(
    (response) =>
      new URL(response.url()).pathname === staleSelectionPath &&
      response.request().method() === 'POST',
  );
  await regressionCheckbox.click();
  const staleResponse = await stalePostPromise;
  expect(staleResponse.status()).toBe(409);
  await expect(page.getByRole('alert')).toContainText('stale_optimizer_input');
  await expect(page.getByRole('alert')).toContainText(
    'The saved optimizer run no longer matches current account or policy inputs',
  );
  await expect(page.getByRole('button', { name: 'Review Basket', exact: true })).toBeHidden();
  await expect(page.getByRole('button', { name: /Review Trades/ })).toBeDisabled();
  await expect(overviewBasket).toBeHidden();
  await page.unroute(`**${staleSelectionPath}`);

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
  await page.setViewportSize({ width: 390, height: 844 });
  const lotsFrame = page.getByRole('region', { name: `Tax lots for ${lotTicker}` });
  await expect(lotsFrame).toHaveAttribute('tabindex', '0');
  expect(await lotsFrame.evaluate((frame) => frame.scrollWidth > frame.clientWidth)).toBe(true);
  const lotIdWrapping = await lotsFrame
    .getByRole('rowheader')
    .locator('.broker-lot-id')
    .first()
    .evaluate((node) => {
      const style = getComputedStyle(node);
      return { whiteSpace: style.whiteSpace, overflowWrap: style.overflowWrap };
    });
  expect(lotIdWrapping).toEqual({ whiteSpace: 'normal', overflowWrap: 'anywhere' });
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth)).toBe(
    true,
  );
  await page.getByRole('searchbox', { name: 'Search all account lots' }).fill(lotTicker);
  const filteredLotsResponse = page.waitForResponse((response) => {
    const url = new URL(response.url());
    return url.pathname === '/api/v1/lots' && url.searchParams.get('search') === lotTicker;
  });
  await page.getByRole('button', { name: 'Apply API filters' }).click();
  expect((await filteredLotsResponse).ok()).toBe(true);
  await expect(page.getByRole('heading', { name: lotTicker, exact: true })).toBeVisible();

  const washResponse = await page.request.get(`${seededApp.apiBaseUrl}/api/v1/wash-sales`);
  expect(washResponse.ok()).toBeTruthy();
  const washSales = (await washResponse.json()) as WashSalesResponse;
  const washAcquisition = washSales.acquisitions.find((record) => record.ticker);
  const washHistory = washSales.history.find((record) => record.ticker);
  expect(washAcquisition ?? washHistory).toBeDefined();
  await page.getByRole('link', { name: 'Wash Sales', exact: true }).click();
  await expect(page.getByRole('heading', { name: 'Wash Sales' })).toBeVisible();
  const washTableLabel = washAcquisition
    ? 'Wash-sale acquisition rows'
    : 'Wash-sale transaction history';
  const washFrame = page.getByRole('region', { name: washTableLabel });
  await expect(washFrame).toBeVisible();
  await expect(washFrame).toHaveAttribute('tabindex', '0');
  expect(await washFrame.evaluate((frame) => frame.scrollWidth > frame.clientWidth)).toBe(true);
  expect(
    await washFrame.locator('td').evaluateAll((cells) =>
      cells.some((cell) => {
        const style = getComputedStyle(cell);
        return (
          style.maxWidth === '224px' &&
          style.overflowWrap === 'anywhere' &&
          style.whiteSpace === 'normal'
        );
      }),
    ),
  ).toBe(true);
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth)).toBe(
    true,
  );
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

test('Overview completes the explicit in-memory E*TRADE OAuth flow without syncing automatically', async ({
  seededApp,
  page,
}) => {
  let authStatus: {
    status: string;
    available: boolean;
    authenticated: boolean;
    pending_expires_at: string | null;
    account_id_key: string | null;
    phase: number;
    message: string;
  } = {
    status: 'unauthenticated',
    available: true,
    authenticated: false,
    pending_expires_at: null,
    account_id_key: null,
    phase: 3,
    message: 'Ready for authorization',
  };
  let statusReads = 0;
  let startRequests = 0;
  let syncRequests = 0;
  let verifyBody: unknown;
  await page.route('**/api/v1/auth/etrade/status', async (route) => {
    statusReads += 1;
    await route.fulfill({ json: authStatus });
  });
  await page.route('**/api/v1/auth/etrade/start', async (route) => {
    startRequests += 1;
    authStatus = {
      ...authStatus,
      status: 'pending',
      pending_expires_at: '2026-11-13T16:05:00Z',
      message: 'Authorization pending',
    };
    await route.fulfill({
      json: {
        authorize_url:
          'https://us.etrade.com/e/t/etws/authorize?key=synthetic-key&token=request-token',
      },
    });
  });
  await page.route('**/api/v1/auth/etrade/verify', async (route) => {
    verifyBody = route.request().postDataJSON();
    authStatus = {
      ...authStatus,
      status: 'authenticated',
      authenticated: true,
      pending_expires_at: null,
    };
    await route.fulfill({ json: authStatus });
  });
  await page.route('**/api/v1/portfolio/sync', async (route) => {
    syncRequests += 1;
    await route.continue();
  });

  await page.goto(new URL('/', seededApp.baseUrl).toString());
  await expect(page.getByRole('heading', { name: 'E*TRADE connection' })).toBeVisible();
  await expect(page.getByRole('button', { name: 'Start authorization' })).toBeVisible();
  const savedSnapshot = page.getByText(/^Saved portfolio snapshot:/);
  await expect(savedSnapshot).not.toContainText('Loading');
  const snapshotBeforeAuthorization = await savedSnapshot.textContent();
  expect(statusReads).toBe(1);
  expect(startRequests).toBe(0);
  expect(syncRequests).toBe(0);

  await page.getByRole('button', { name: 'Start authorization' }).click();
  const authorizeLink = page.getByRole('link', { name: 'Open E*TRADE authorization' });
  await expect(authorizeLink).toHaveAttribute(
    'href',
    'https://us.etrade.com/e/t/etws/authorize?key=synthetic-key&token=request-token',
  );
  await expect(authorizeLink).toHaveAttribute('target', '_blank');
  await expect(authorizeLink).toHaveAttribute('rel', 'noopener noreferrer');
  await page.getByRole('textbox', { name: 'E*TRADE verifier' }).fill('12345');
  await page.getByRole('button', { name: 'Verify authorization' }).click();
  await expect(
    page.getByText('Connected to E*TRADE. Portfolio sync remains a separate manual action.', {
      exact: true,
    }),
  ).toBeVisible();
  expect(verifyBody).toEqual({ verifier: '12345' });
  expect(await savedSnapshot.textContent()).toBe(snapshotBeforeAuthorization);
  expect(statusReads).toBe(2);
  expect(startRequests).toBe(1);
  expect(syncRequests).toBe(0);

  const syncResponsePromise = page.waitForResponse(
    (response) =>
      response.request().method() === 'POST' && response.url().includes('/api/v1/portfolio/sync'),
  );
  await page.getByRole('button', { name: 'Sync Portfolio' }).click();
  const syncResponse = await syncResponsePromise;
  expect(syncResponse.ok()).toBeTruthy();
  await expect(page.getByRole('button', { name: 'Sync Portfolio' })).toBeEnabled();
  expect(syncRequests).toBe(1);
});
