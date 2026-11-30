import type { OptimizerRecommendationsResponse, PortfolioReadyResponse } from '../src/types/api';
import { expect, test } from './fixtures';

const optimizerPath = '/api/v1/optimizer/runs';

test('Overview withholds a current run with inconsistent group and leg linkage', async ({
  seededApp,
  page,
}) => {
  await page.route(
    `**${optimizerPath}`,
    async (route) => {
      const response = await route.fetch();
      const run = (await response.json()) as OptimizerRecommendationsResponse;
      const group = run.groups.find((candidate) => candidate.selected && candidate.leg_ids.length);
      if (!group) throw new Error('Expected a selected group with linked legs in the fixture run.');
      await route.fulfill({
        response,
        json: {
          ...run,
          groups: run.groups.map((candidate) =>
            candidate === group ? { ...group, leg_ids: group.leg_ids.slice(1) } : candidate,
          ),
        },
      });
    },
    { times: 1 },
  );

  await page.goto(new URL('/', seededApp.baseUrl).toString());
  const syncResponse = page.waitForResponse(
    (response) =>
      new URL(response.url()).pathname === '/api/v1/portfolio/sync' &&
      response.request().method() === 'POST',
  );
  await page.getByRole('button', { name: 'Sync Portfolio' }).click();
  expect((await syncResponse).ok()).toBe(true);
  await expect(page.getByRole('button', { name: 'Run Optimizer' })).toBeEnabled();
  const portfolioResponse = await page.request.get(`${seededApp.apiBaseUrl}/api/v1/portfolio`);
  expect(portfolioResponse.ok()).toBe(true);
  const portfolio = (await portfolioResponse.json()) as PortfolioReadyResponse;
  const currentEtfPct = portfolio.us_transition?.current.etf_pct;
  expect(currentEtfPct).toEqual(expect.any(String));

  await page.getByRole('link', { name: /^Recommendations/ }).click();
  const runResponse = page.waitForResponse(
    (response) =>
      new URL(response.url()).pathname === optimizerPath && response.request().method() === 'POST',
  );
  await page.getByRole('button', { name: 'Run Optimizer' }).click();
  const response = await runResponse;
  expect(response.status()).toBe(201);
  const run = (await response.json()) as OptimizerRecommendationsResponse;
  expect(run.source_generation).toBe(portfolio.sync.generation);
  expect(run.portfolio_effects?.us_transition?.proposed_basket).toBeTruthy();
  expect(
    run.consolidated_legs.some((leg) =>
      run.groups.some(
        (group) => leg.group_ids.includes(group.group_id) && !group.leg_ids.includes(leg.leg_id),
      ),
    ),
  ).toBe(true);
  await expect(
    page.getByText(/Recommendation leg references are missing or inconsistent/),
  ).toBeVisible();
  await expect(
    page.getByText(/This run is stale|Run provenance or recommendation linkage/),
  ).toHaveCount(0);

  await page.getByRole('link', { name: /^Overview/ }).click();
  await expect(page.getByText(/No confirmed recommendations are available/)).toBeVisible();
  await expect(page.getByRole('checkbox', { name: /Select SELL group rank|BUY leg/ })).toHaveCount(
    0,
  );
  await expect(page.getByRole('button', { name: 'Review Basket', exact: true })).toHaveCount(0);
  await expect(page.getByRole('button', { name: 'Review Trades', exact: true })).toBeDisabled();

  const metrics = page.getByRole('region', { name: 'Current optimization outcomes' });
  await expect(metrics.getByText('Unavailable', { exact: true })).toHaveCount(2);
  await expect(metrics.getByText('ST Unavailable / LT Unavailable')).toBeVisible();
  const transition = page.getByRole('region', { name: 'US Equities Transition' });
  await expect(transition.getByText('No proposed basket returned.')).toBeVisible();
  await expect(
    transition.getByRole('progressbar', { name: 'Current ETF share of US sleeve' }),
  ).toHaveAttribute('aria-valuetext', `${currentEtfPct}%`);
});
