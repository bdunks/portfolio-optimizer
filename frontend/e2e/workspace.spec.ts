import { expect, test } from './fixtures';
import type {
  LotPageResponse,
  OptimizerRecommendationsResponse,
  PolicyResponse,
  PolicyRevisionResponse,
  PortfolioReadyResponse,
  SyncResponseDTO,
  WashSalesResponse,
} from '../src/types/api';

test('policy edit persists as a new draft revision', async ({ seededApp, page }) => {
  const initial = await page.request.get(`${seededApp.apiBaseUrl}/api/v1/policy`);
  expect(initial.ok()).toBeTruthy();
  const before = (await initial.json()) as PolicyResponse;
  const previousDraftIds = new Set(before.drafts.map((draft) => draft.id));
  expect(before.active?.id).toBeTruthy();
  const originalActiveId = before.active!.id;

  await page.goto(new URL('/#/policy', seededApp.baseUrl).toString());
  await expect(page.getByRole('heading', { name: 'Allocation Policy' })).toBeVisible();
  const target = page.getByRole('textbox', { name: 'Target retained net loss (USD)' });
  await target.fill('2345.670000000000001');
  const saveResponse = page.waitForResponse(
    (response) =>
      response.url().includes('/api/v1/policy/drafts') && response.request().method() === 'POST',
  );
  await page.getByRole('button', { name: 'Save new draft revision' }).click();
  const saved = await saveResponse;
  expect(saved.status()).toBe(201);
  const savedRevision = (await saved.json()) as PolicyRevisionResponse;

  const persistedResponse = await page.request.get(`${seededApp.apiBaseUrl}/api/v1/policy`);
  expect(persistedResponse.ok()).toBeTruthy();
  const persisted = (await persistedResponse.json()) as PolicyResponse;
  const newDraft = persisted.drafts.find((draft) => draft.id === savedRevision.id);
  expect(newDraft).toBeDefined();
  expect(newDraft?.settings.target_retained_net_loss_usd).toBe('2345.670000000000001');
  expect(persisted.active?.id ?? null).toBe(originalActiveId);
  expect(previousDraftIds.has(savedRevision.id)).toBe(false);

  await page.reload();
  await expect(page.getByRole('textbox', { name: 'Target retained net loss (USD)' })).toHaveValue(
    '2345.670000000000001',
  );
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
