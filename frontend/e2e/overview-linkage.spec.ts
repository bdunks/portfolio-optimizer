import type { OptimizerRecommendationsResponse } from '../src/types/api';
import { expect, test } from './fixtures';

test('real optimizer runs expose consistent bidirectional group and leg links', async ({
  seededApp,
  page,
}) => {
  await page.goto(new URL('/', seededApp.baseUrl).toString());
  const sync = page.waitForResponse(
    (response) =>
      new URL(response.url()).pathname === '/api/v1/portfolio/sync' &&
      response.request().method() === 'POST',
  );
  await page.getByRole('button', { name: /Sync portfolio/i }).click();
  expect((await sync).ok()).toBe(true);

  const created = page.waitForResponse(
    (response) =>
      new URL(response.url()).pathname === '/api/v1/optimizer/runs' &&
      response.request().method() === 'POST',
  );
  await page.getByRole('button', { name: 'Run Optimizer' }).click();
  const response = await created;
  expect(response.status()).toBe(201);
  const run = (await response.json()) as OptimizerRecommendationsResponse;
  const groups = new Map(run.groups.map((group) => [group.group_id, group]));
  const legs = new Map(run.consolidated_legs.map((leg) => [leg.leg_id, leg]));
  expect(groups.size).toBeGreaterThan(0);
  expect(legs.size).toBeGreaterThan(0);
  for (const group of groups.values()) {
    for (const legId of group.leg_ids) {
      expect(legs.get(legId)?.group_ids).toContain(group.group_id);
    }
  }
  for (const leg of legs.values()) {
    for (const groupId of leg.group_ids) {
      expect(groups.get(groupId)?.leg_ids).toContain(leg.leg_id);
    }
  }

  await page.getByRole('link', { name: /^Recommendations/ }).click();
  await expect(page.getByRole('heading', { name: 'Recommendations', exact: true })).toBeVisible();
  await expect(
    page.getByText(/Recommendation leg references are missing or inconsistent/),
  ).toHaveCount(0);
  await expect(page.getByText(/No confirmed recommendations are available/)).toHaveCount(0);
});
