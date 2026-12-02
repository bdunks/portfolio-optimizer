import { expect, test } from './fixtures';
import type {
  OptimizerRecommendationsResponse,
  OptimizerSelectionInput,
  PolicySaveResponse,
} from '../src/types/api';
import { formatUsd } from '../src/utils/display-values';
import { selectedSellGrossLossUsd } from '../src/pages/recommendations-state';

const api = (baseUrl: string, path: string) => new URL(`/api/v1${path}`, baseUrl).toString();

function selectionIntentFromReadback(
  run: OptimizerRecommendationsResponse,
): OptimizerSelectionInput {
  const allLotsByGroup = new Map<string, Set<string>>();
  const selectedLotsByGroup = new Map<string, Set<string>>();
  for (const leg of run.consolidated_legs) {
    if (leg.side !== 'SELL') continue;
    for (const groupId of leg.group_ids) {
      const allLots = allLotsByGroup.get(groupId) ?? new Set<string>();
      const selectedLots = selectedLotsByGroup.get(groupId) ?? new Set<string>();
      for (const lot of leg.selected_lots) {
        allLots.add(lot.broker_lot_id);
        if (lot.selected) selectedLots.add(lot.broker_lot_id);
      }
      allLotsByGroup.set(groupId, allLots);
      selectedLotsByGroup.set(groupId, selectedLots);
    }
  }
  return {
    selected_group_ids: run.groups
      .filter((group) => group.selected)
      .map((group) => group.group_id)
      .sort(),
    selected_sell_lots: Object.fromEntries(
      [...selectedLotsByGroup.entries()]
        .filter(([groupId, lotIds]) => lotIds.size < (allLotsByGroup.get(groupId)?.size ?? 0))
        .sort(([left], [right]) => left.localeCompare(right))
        .map(([groupId, lotIds]) => [groupId, [...lotIds].sort()]),
    ),
  };
}

test('policy saves exact percentages through the API and remains usable on mobile', async ({
  seededApp,
  page,
}) => {
  await page.setViewportSize({ width: 1440, height: 1000 });
  await page.goto(new URL('/#/policy', seededApp.baseUrl).toString());
  await expect(page.getByRole('heading', { name: 'Allocation Policy' })).toBeVisible();

  const etfTarget = page.getByRole('textbox', { name: 'ETF target within US sleeve' });
  await etfTarget.fill('65.00000000000000000001');
  await expect(page.getByText('Direct index target: 34.99999999999999999999%')).toBeVisible();
  const retainedLoss = page.getByRole('textbox', { name: 'Target retained net loss (USD)' });
  await retainedLoss.fill('2345.670000000000001');

  const save = page.waitForResponse(
    (response) =>
      response.url().includes('/api/v1/policy') && response.request().method() === 'PUT',
  );
  await page.getByRole('button', { name: 'Save Policy' }).click();
  const response = await save;
  expect(response.status()).toBe(200);
  const saved = (await response.json()) as PolicySaveResponse;
  expect(saved.policy.settings.us_etf_target_pct).toBe('65.00000000000000000001');
  expect(saved.policy.settings.target_retained_net_loss_usd).toBe('2345.670000000000001');

  await page.reload();
  await expect(etfTarget).toHaveValue('65.00000000000000000001');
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
  const saved = await save;
  expect(saved.status()).toBe(200);
  const document = ((await saved.json()) as PolicySaveResponse).policy;
  expect(
    document.sleeves.find((sleeve) => sleeve.display_name === 'Synthetic equities')?.etfs,
  ).toContain('ITOT');

  await page.reload();
  await page.getByRole('button', { name: 'Edit replacement ETFs for Synthetic equities' }).click();
  const persisted = await page
    .getByRole('dialog', { name: 'Replacement ETFs for Synthetic equities' })
    .getByRole('list', { name: 'Candidates for Synthetic equities' })
    .locator('li > span:first-child')
    .allTextContents();
  expect(persisted).toEqual(
    document.sleeves.find((sleeve) => sleeve.display_name === 'Synthetic equities')?.etfs,
  );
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

test('activity drafts apply trimmed filters and UTC dates only on request', async ({
  seededApp,
  page,
}) => {
  const isActivityUrl = (url: string) => new URL(url).pathname === '/api/v1/activity';
  const requests: URL[] = [];
  page.on('request', (request) => {
    if (isActivityUrl(request.url())) requests.push(new URL(request.url()));
  });
  await page.goto(new URL('/#/activity', seededApp.baseUrl).toString());
  const apply = page.getByRole('button', { name: 'Apply filters', exact: true });
  await expect(apply).toBeEnabled();
  const initialCount = requests.length;

  const eventType = page.getByLabel('Event type', { exact: true });
  await page.getByLabel('Quick category selection').selectOption('sync');
  await eventType.fill(' custom.Event / v2 ');
  await page.getByLabel('Status', { exact: true }).fill(' pending-or-unlisted ');
  await page.getByLabel('Correlation ID', { exact: true }).fill(' id/with spaces ');
  await page.getByLabel('Since (UTC)', { exact: true }).fill('2025-02-01T12:30');
  await page.getByLabel('Until (UTC)', { exact: true }).fill('2025-02-02T13:45:10.123');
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
    limit: '25',
  });

  const cleared = page.waitForResponse((response) => isActivityUrl(response.url()));
  await page.getByRole('button', { name: 'Clear filters', exact: true }).click();
  expect((await cleared).ok()).toBe(true);
  expect(Object.fromEntries(requests.at(-1)!.searchParams)).toEqual({ offset: '0', limit: '25' });
  await expect(eventType).toBeEmpty();
});

test('real unknown recommendation activity category fits beside its status on a narrow screen', async ({
  seededApp,
  page,
}) => {
  const sync = await page.request.post(api(seededApp.apiBaseUrl, '/portfolio/sync'));
  expect(sync.ok()).toBe(true);
  const created = await page.request.post(api(seededApp.apiBaseUrl, '/optimizer/runs'), {
    data: {},
  });
  expect(created.status()).toBe(201);
  const run = (await created.json()) as OptimizerRecommendationsResponse;
  const selection = await page.request.post(
    api(seededApp.apiBaseUrl, `/optimizer/runs/${run.run_id}/selection`),
    {
      data: { selected_group_ids: [], selected_sell_lots: {} },
    },
  );
  expect(selection.ok()).toBe(true);

  await page.setViewportSize({ width: 320, height: 844 });
  await page.goto(new URL('/#/activity', seededApp.baseUrl).toString());
  const events = page.getByRole('list', { name: 'Activity events' });
  const selectionEvent = events
    .getByRole('listitem')
    .filter({ hasText: 'API event: production_recommendation_selection' });
  const category = selectionEvent.getByRole('heading', {
    name: 'Other activity event',
    exact: true,
  });
  const status = selectionEvent.getByRole('status');
  await expect(
    selectionEvent.getByText('API event: production_recommendation_selection'),
  ).toBeVisible();
  await expect(status).toHaveText('Completed');
  await expect(category).toBeVisible();
  const statusBounds = (await status.boundingBox())!;
  const fits = await category.evaluate((heading, otherBounds) => {
    const bounds = heading.getBoundingClientRect();
    const range = document.createRange();
    range.selectNodeContents(heading);
    return [...range.getClientRects()].every(
      (text) =>
        text.left >= bounds.left &&
        text.right <= bounds.right &&
        (text.right <= otherBounds.x ||
          text.left >= otherBounds.x + otherBounds.width ||
          text.bottom <= otherBounds.y ||
          text.top >= otherBounds.y + otherBounds.height),
    );
  }, statusBounds);
  expect(fits).toBe(true);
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
  await page.getByRole('combobox', { name: 'Fractional cleanup' }).click();
  await page.getByRole('option', { name: 'No unsupported fractional cleanup' }).click();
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

test('tax-lot checkbox records local intent without a write', async ({ seededApp, page }) => {
  const writes: string[] = [];
  page.on('request', (request) => {
    const url = new URL(request.url());
    if (url.pathname.startsWith('/api/v1/') && request.method() !== 'GET') {
      writes.push(`${request.method()} ${url.pathname}`);
    }
  });
  const responsePromise = page.waitForResponse(
    (item) => new URL(item.url()).pathname === '/api/v1/lots',
  );
  await page.goto(new URL('/#/lots', seededApp.baseUrl).toString());
  const response = await responsePromise;
  expect(response.ok()).toBe(true);
  const body = (await response.json()) as {
    items: { ticker: string; broker_lot_id: string }[];
    source_generation: number;
  };
  expect(body.items.length).toBeGreaterThan(1);
  const lot = body.items[1]!;
  const checkbox = page.getByRole('checkbox', {
    name: `Request ${lot.ticker} lot ${lot.broker_lot_id}`,
    exact: true,
  });
  const summary = page.getByRole('region', { name: /^Requested lot intent/ });
  await checkbox.press('Space');
  await expect(checkbox).toBeChecked();
  await expect(summary.getByRole('listitem')).toContainText(
    `${lot.ticker} · ${lot.broker_lot_id} · generation ${body.source_generation}`,
  );
  await checkbox.click();
  await expect(checkbox).not.toBeChecked();
  await expect(
    summary.getByText('Requested set is empty; clearing is explicit and must be applied.'),
  ).toBeVisible();
  expect(writes).toEqual([]);
});

test('sync and optimizer actions are explicit; saved recommendations reopen read-only', async ({
  seededApp,
  page,
}) => {
  const writes: string[] = [];
  page.on('request', (request) => {
    const path = new URL(request.url()).pathname;
    if (path.startsWith('/api/v1/') && request.method() !== 'GET') {
      writes.push(`${request.method()} ${path}`);
    }
  });
  await page.goto(new URL('/', seededApp.baseUrl).toString());
  await expect(page.getByRole('heading', { name: 'Overview', exact: true })).toBeVisible();
  expect(writes).toEqual([]);

  const syncResponse = page.waitForResponse(
    (response) =>
      new URL(response.url()).pathname === '/api/v1/portfolio/sync' &&
      response.request().method() === 'POST',
  );
  await page.getByRole('button', { name: /Sync portfolio/i }).click();
  expect((await syncResponse).ok()).toBe(true);
  const runResponse = page.waitForResponse(
    (response) =>
      new URL(response.url()).pathname === '/api/v1/optimizer/runs' &&
      response.request().method() === 'POST',
  );
  await page.getByRole('button', { name: 'Run Optimizer' }).click();
  const response = await runResponse;
  expect(response.status()).toBe(201);
  expect(response.request().postDataJSON()).toEqual({});
  const run = (await response.json()) as OptimizerRecommendationsResponse;
  expect(run.actionable).toBe(false);
  await page.getByRole('link', { name: /^Recommendations/ }).click();
  await expect(page.getByRole('heading', { name: 'Recommendations', exact: true })).toBeVisible();
  await expect(
    page.getByRole('button', { name: 'Review Selected Trades', exact: true }),
  ).toBeVisible();
  await expect(
    page.getByRole('button', { name: 'Review Selected Trades', exact: true }),
  ).toBeEnabled();

  const selectionPath = `/api/v1/optimizer/runs/${run.run_id}/selection`;
  const isSelectionResponse = (response: { url(): string; request(): { method(): string } }) =>
    new URL(response.url()).pathname === selectionPath && response.request().method() === 'POST';
  const clearPromise = page.waitForResponse(isSelectionResponse);
  await page.getByRole('button', { name: 'Clear', exact: true }).click();
  const clearResponse = await clearPromise;
  expect(clearResponse.ok()).toBe(true);
  const clearedRun = (await clearResponse.json()) as OptimizerRecommendationsResponse;
  expect(clearResponse.request().postDataJSON()).toEqual(selectionIntentFromReadback(clearedRun));
  expect(selectionIntentFromReadback(clearedRun)).toEqual({
    selected_group_ids: [],
    selected_sell_lots: {},
  });
  expect(clearedRun.consolidated_legs.some((leg) => leg.selected)).toBe(false);
  await expect(page.getByText('0 orders selected', { exact: true })).toBeVisible();

  await page.getByRole('button', { name: 'Review Selected Trades', exact: true }).click();
  const emptyReview = page.getByRole('dialog', { name: 'Review selected trade orders' });
  await expect(emptyReview.getByRole('heading', { name: 'No orders selected' })).toBeVisible();
  await expect(
    emptyReview.getByRole('status').filter({ hasText: 'No orders will be placed.' }),
  ).toContainText('No orders will be placed. Broker preview and authorization are disabled.');
  await expect(
    emptyReview.getByRole('button', { name: /preview|authorize|place|submit/i }),
  ).toHaveCount(0);
  await emptyReview.getByRole('button', { name: 'Close', exact: true }).click();

  const sellLeg = run.consolidated_legs.find(
    (leg) => leg.side === 'SELL' && leg.selected_lots.length > 1,
  );
  expect(sellLeg).toBeDefined();
  const lotIds = sellLeg?.selected_lots.map((lot) => lot.broker_lot_id) ?? [];
  expect(lotIds).toHaveLength(2);
  const selectedLotId =
    lotIds.find((id) => {
      const assessment = (
        run.optimizer_metrics as { sale_wash_assessments?: { broker_lot_id: string }[] } | null
      )?.sale_wash_assessments?.find((row) => row.broker_lot_id === id);
      return Boolean(assessment);
    }) ?? lotIds[0]!;
  const groupId = run.groups.find((group) => group.leg_ids.includes(sellLeg!.leg_id))?.group_id;
  expect(groupId).toBeTruthy();

  const restoreGroupPromise = page.waitForResponse(isSelectionResponse);
  await page.getByRole('checkbox', { name: `Select group ${groupId}`, exact: true }).click();
  const restoreGroupResponse = await restoreGroupPromise;
  expect(restoreGroupResponse.ok()).toBe(true);
  const restoreGroupRun = (await restoreGroupResponse.json()) as OptimizerRecommendationsResponse;
  expect(restoreGroupResponse.request().postDataJSON()).toEqual(
    selectionIntentFromReadback(restoreGroupRun),
  );
  expect(restoreGroupRun.groups.find((group) => group.group_id === groupId)?.selected).toBe(true);
  const restoredLotIds = restoreGroupRun.consolidated_legs
    .filter((leg) => leg.side === 'SELL')
    .flatMap((leg) =>
      leg.selected_lots.filter((lot) => lot.selected).map((lot) => lot.broker_lot_id),
    );
  expect(restoredLotIds.sort()).toEqual([...lotIds].sort());
  expect(restoredLotIds).toContain(selectedLotId);
  const selectedLotOrderCount = restoreGroupRun.consolidated_legs.filter(
    (leg) => leg.selected,
  ).length;
  expect(selectedLotOrderCount).toBeGreaterThan(0);
  await expect(
    page.getByText(`${selectedLotOrderCount} orders selected`, { exact: true }),
  ).toBeVisible();

  await page.getByRole('button', { name: 'Review Selected Trades', exact: true }).click();
  const selectedReview = page.getByRole('dialog', { name: 'Review selected trade orders' });
  await expect(
    selectedReview.getByText(`SELL lot ${selectedLotId}`, { exact: false }),
  ).toBeVisible();
  const orderSummary = selectedReview.getByRole('region', { name: 'Selected order summary' });
  const assessments =
    (
      restoreGroupRun.optimizer_metrics as {
        sale_wash_assessments?: {
          broker_lot_id: string;
          no_buy_through: string;
          next_eligible_purchase_date: string;
        }[];
      } | null
    )?.sale_wash_assessments ?? [];
  const washAssessment = assessments.find(
    (assessment) => assessment.broker_lot_id === selectedLotId,
  );
  expect(washAssessment).toBeDefined();
  await expect(
    selectedReview.getByText(
      `Proposed-sale conditional wash restriction (not executed/live): no-buy-through ${washAssessment!.no_buy_through} · next eligible purchase ${washAssessment!.next_eligible_purchase_date}`,
    ),
  ).toBeVisible();
  const grossLossUsd = selectedSellGrossLossUsd(restoreGroupRun.consolidated_legs);
  const taxBenefitUsd = restoreGroupRun.estimated_tax_benefit_usd;
  expect(grossLossUsd).not.toBeNull();
  expect(taxBenefitUsd).not.toBeNull();
  expect(Number(grossLossUsd)).not.toBe(Number(taxBenefitUsd));
  const grossLoss = selectedReview
    .getByText('Gross harvested losses · selected SELL lots')
    .locator('..')
    .locator('dd');
  const taxBenefit = selectedReview
    .getByText('Estimated tax benefit', { exact: true })
    .locator('..')
    .locator('dd');
  await expect(grossLoss).toHaveText(formatUsd(grossLossUsd));
  await expect(taxBenefit).toHaveText(formatUsd(taxBenefitUsd));
  await expect(orderSummary.locator('dd').nth(1)).toHaveText(String(selectedLotOrderCount));
  await expect(
    selectedReview.getByRole('status').filter({ hasText: 'No orders will be placed.' }),
  ).toContainText('No orders will be placed. Broker preview and authorization are disabled.');
  await expect(
    selectedReview.getByRole('button', { name: /preview|authorize|place|submit/i }),
  ).toHaveCount(0);
  for (const format of ['csv', 'json'] as const) {
    const downloadPromise = page.waitForEvent('download');
    const exportRequestPromise = page.waitForRequest((request) => {
      const url = new URL(request.url());
      return (
        url.pathname === `/api/v1/optimizer/runs/${run.run_id}/export` &&
        url.searchParams.get('format') === format
      );
    });
    await selectedReview
      .getByRole('button', { name: `Export ${format.toUpperCase()}`, exact: true })
      .click();
    const [download, exportRequest] = await Promise.all([downloadPromise, exportRequestPromise]);
    expect(new URL(exportRequest.url()).pathname).toContain(run.run_id);
    expect(download.suggestedFilename()).toBe(`optimizer-run-${run.run_id}.${format}`);
  }
  await selectedReview.getByRole('button', { name: 'Close', exact: true }).click();

  expect(writes).toEqual([
    'POST /api/v1/portfolio/sync',
    'POST /api/v1/optimizer/runs',
    ...Array(2).fill(`POST ${selectionPath}`),
  ]);

  await page.getByRole('link', { name: /^Activity\b/ }).click();
  await page.getByRole('button', { name: 'Reopen saved optimizer run', exact: true }).click();
  await expect(page.getByText(/historical.*read-only|read-only.*historical/i)).toBeVisible();
  await expect(page.getByRole('checkbox', { name: /SELL/i }).first()).toBeDisabled();
  await expect(
    page.getByRole('button', { name: 'Review Selected Trades', exact: true }),
  ).toBeVisible();
  expect(writes.some((entry) => /order|trade/i.test(entry))).toBe(false);
  expect(run.run_id).toBeTruthy();
});

test('E*TRADE OAuth uses real backend endpoints and never syncs automatically', async ({
  seededApp,
  page,
}) => {
  const writes: string[] = [];
  page.on('request', (request) => {
    if (request.method() !== 'GET')
      writes.push(`${request.method()} ${new URL(request.url()).pathname}`);
  });
  const snapshotBefore = await page.request.get(api(seededApp.apiBaseUrl, '/portfolio'));
  expect(snapshotBefore.ok()).toBe(true);
  const before = await snapshotBefore.json();

  await page.goto(new URL('/', seededApp.baseUrl).toString());
  await expect(page.getByRole('heading', { name: 'E*TRADE connection' })).toBeVisible();
  await page.getByRole('button', { name: 'Start authorization' }).click();
  const authorizeLink = page.getByRole('link', { name: 'Open E*TRADE authorization' });
  await expect(authorizeLink).toHaveAttribute(
    'href',
    'https://us.etrade.com/e/t/etws/authorize?key=browser-test-key&token=request-public-token',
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
  expect(writes.filter((entry) => entry.includes('/portfolio/sync'))).toHaveLength(0);
  expect(await (await page.request.get(api(seededApp.apiBaseUrl, '/portfolio'))).json()).toEqual(
    before,
  );

  const sync = page.waitForResponse(
    (response) =>
      new URL(response.url()).pathname === '/api/v1/portfolio/sync' &&
      response.request().method() === 'POST',
  );
  await page.getByRole('button', { name: /Sync portfolio/i }).click();
  expect((await sync).ok()).toBe(true);
  expect(writes.filter((entry) => entry.includes('/portfolio/sync'))).toHaveLength(1);
});
