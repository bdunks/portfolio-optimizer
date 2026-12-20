import { readFile } from 'node:fs/promises';
import { expect, test } from './fixtures';
import type {
  ManagedTransitionResponse,
  OptimizerExportJSONResponse,
  OptimizerOperationAccepted,
  OptimizerOperationResponse,
  OptimizerRecommendationsResponse,
  TransitionEstimateConfirmationResponse,
  TransitionEstimatePreviewResponse,
} from '../src/types/api';

const api = '/api/v1';
const runs = `${api}/optimizer/runs`;
const sync = `${api}/portfolio/sync`;
const refresh = `${api}/portfolio/refresh-prices`;
const transition = `${api}/transition`;
const preview = `${transition}/estimate-preview`;
const confirmation = `${transition}/estimate-confirmation`;

test('two local planning modes share one explicitly advanced provisional transition', async ({
  page,
  transitionApp,
}) => {
  const writes: string[] = [];
  page.on('request', (request) => {
    const path = new URL(request.url()).pathname;
    if (path.startsWith(api) && request.method() !== 'GET') writes.push(path);
  });
  const post = (path: string) =>
    page.waitForResponse(
      (r) => new URL(r.url()).pathname === path && r.request().method() === 'POST',
    );
  async function get<T>(path: string): Promise<T> {
    const response = await page.request.get(`${transitionApp.apiBaseUrl}${path}`);
    expect(response.ok(), await response.text()).toBe(true);
    return (await response.json()) as T;
  }
  const state = () => get<ManagedTransitionResponse>(transition);
  const nav = (name: string) =>
    page
      .getByRole('navigation', { name: 'Primary navigation' })
      .getByRole('link', { name: new RegExp(`^${name} `) })
      .click();
  const replan = page.getByRole('button', { name: 'Replan Locally' });
  const start = page.getByRole('button', { name: 'Start managed transition' });
  const reviewed = page.getByRole('checkbox', { name: /I reviewed saved actual YTD/ });
  const ytd = page.getByRole('textbox', { name: 'YTD realized LT gain / loss (USD)' });
  const dialog = page.getByRole('dialog', { name: 'Review selected trade orders' });
  const reviewTitle = dialog.getByRole('heading', { name: 'Review selected trade orders' });

  async function planned(acceptedResponse: Awaited<ReturnType<typeof post>>) {
    expect(acceptedResponse.status(), await acceptedResponse.text()).toBe(202);
    const accepted = (await acceptedResponse.json()) as OptimizerOperationAccepted;
    let operation: OptimizerOperationResponse | undefined;
    await expect
      .poll(async () => {
        operation = await get<OptimizerOperationResponse>(accepted.status_url);
        return operation.status;
      })
      .toBe('completed');
    expect(operation?.result_run_id, JSON.stringify(operation)).toBeTruthy();
    const path = `${runs}/${operation!.result_run_id}`;
    const guard = `basket_revision=${operation!.basket_revision}`;
    const basket = await get<OptimizerRecommendationsResponse>(`${path}/recommendations?${guard}`);
    return { basket, path, guard };
  }

  await page.goto(`${transitionApp.baseUrl}/#/policy`);
  await expect(reviewed).toBeEnabled();
  await expect(start).toBeDisabled();
  await reviewed.focus();
  await page.keyboard.press('Space');
  const starting = post(`${transition}/start`);
  await start.click();
  expect((await starting).ok()).toBe(true);
  await expect(ytd).toBeDisabled();
  const opening = await state();
  expect(opening).toMatchObject({ status: 'active', tax_facts_locked: true });
  expect(writes).toEqual([`${transition}/start`]);

  await nav('Overview');
  const firstStart = post(runs);
  await replan.click();
  const first = await planned(await firstStart);
  expect(first.basket).toMatchObject({ mode: 'orders_20', orders_count: 2, lots_sold_count: 2 });
  const overviewReview = page.getByRole('button', { name: 'Review Trades', exact: false });
  await expect(overviewReview).toBeEnabled();
  await overviewReview.focus();
  await page.keyboard.press('Enter');
  await expect(reviewTitle).toBeFocused();
  await expect(dialog).toContainText(/20 orders · 2 orders · 2 SELL lots/);
  await page.keyboard.press('Escape');
  await expect(dialog).toBeHidden();
  await expect(overviewReview).toBeFocused();

  await nav('Recommendations');
  const full = page.getByRole('button', { name: 'Full portfolio', exact: true });
  await full.focus();
  await page.keyboard.press('Space');
  const secondStart = post(runs);
  await replan.click();
  const { basket, path, guard } = await planned(await secondStart);
  expect(basket).toMatchObject({
    mode: 'full_portfolio',
    orders_count: 2,
    lots_sold_count: 2,
    actionable: false,
    source_generation: first.basket.source_generation,
  });
  expect(basket.run_id).not.toBe(first.basket.run_id);
  expect(writes).toEqual([`${transition}/start`, runs, runs]);
  const trigger = page.getByRole('button', { name: 'Review Selected Trades' });
  await trigger.click();
  await expect(reviewTitle).toBeFocused();
  await expect(dialog).toContainText(/Full portfolio · 2 orders · 2 SELL lots/);
  const checkedLot = dialog.getByRole('checkbox', {
    name: /Reminder for SELL AAPL lot opening-one/,
  });
  const uncheckedLot = dialog.getByRole('checkbox', {
    name: /Reminder for SELL AAPL lot opening-two/,
  });
  const buy = dialog.getByRole('checkbox', { name: /Reminder for BUY ITOT/ });
  await expect(checkedLot).not.toBeChecked();
  await expect(uncheckedLot).not.toBeChecked();
  await expect(buy).not.toBeChecked();
  await checkedLot.focus();
  await page.keyboard.press('Space');
  await expect(checkedLot).toBeChecked();
  await expect(uncheckedLot).not.toBeChecked();
  await expect(buy).not.toBeChecked();
  await buy.click();
  await expect(buy).toBeChecked();
  await expect(checkedLot).toBeChecked();
  await expect(uncheckedLot).not.toBeChecked();
  expect(writes).toEqual([`${transition}/start`, runs, runs]);
  await page.keyboard.press('Escape');
  await expect(trigger).toBeFocused();

  await nav('Overview');
  const refreshing = post(refresh);
  await page.getByRole('button', { name: 'Refresh Prices' }).click();
  expect((await refreshing).ok()).toBe(true);
  await nav('Recommendations');
  await trigger.click();
  await expect(checkedLot).not.toBeChecked();
  await expect(buy).not.toBeChecked();
  await expect(dialog).toContainText('Skipped losses, different execution and unrelated trades');
  await checkedLot.click();
  const confirm = dialog.getByRole('button', { name: 'Confirm counting the whole estimate' });
  const reviewEstimate = dialog.getByRole('button', { name: 'Review frozen estimate' });
  const beforeSync = post(preview);
  await reviewEstimate.click();
  const beforeSyncResponse = await beforeSync;
  expect(beforeSyncResponse.ok(), await beforeSyncResponse.text()).toBe(true);
  const before = (await beforeSyncResponse.json()) as TransitionEstimatePreviewResponse;
  expect(before).toMatchObject({
    run_id: basket.run_id,
    basket_revision: basket.basket_revision,
    later_full_sync_generation: null,
  });
  await expect(confirm).toBeDisabled();

  const syncing = post(sync);
  await dialog.getByRole('button', { name: 'Sync Portfolio' }).click();
  expect((await syncing).ok()).toBe(true);
  await expect(dialog).toContainText('Stale basket · frozen API context · read-only');
  await expect(dialog).toContainText(
    `Run ${basket.run_id} · basket revision ${basket.basket_revision}`,
  );
  await expect(checkedLot).toBeChecked();
  await expect(uncheckedLot).not.toBeChecked();
  await expect(confirm).toBeDisabled();
  expect(await state()).toEqual(opening);
  const syncedPreview = post(preview);
  await reviewEstimate.click();
  const syncedPreviewResponse = await syncedPreview;
  expect(syncedPreviewResponse.ok(), await syncedPreviewResponse.text()).toBe(true);
  const after = (await syncedPreviewResponse.json()) as TransitionEstimatePreviewResponse;
  expect(after).toMatchObject({
    run_id: before.run_id,
    basket_revision: before.basket_revision,
    sell_lots: before.sell_lots,
    proposed: { gross_gain_usd: '1', realized_st_usd: '0', realized_lt_usd: '1' },
    later_full_sync_generation: basket.source_generation + 1,
  });
  const writesBeforeAdvance = [`${transition}/start`, runs, runs, refresh, preview, sync, preview];
  expect(writes).toEqual(writesBeforeAdvance);
  const counting = post(confirmation);
  await confirm.click();
  const countedResponse = await counting;
  expect(countedResponse.ok(), await countedResponse.text()).toBe(true);
  const counted = (await countedResponse.json()) as TransitionEstimateConfirmationResponse;
  expect(counted.provisional).toEqual(after.projected_after);
  expect(counted.provisional.remaining_gain_budget_usd).toBe('1/2');
  await expect(dialog).toContainText('use Plan Next Batch separately');
  await expect(confirm).toBeHidden();
  expect(writes).toEqual([...writesBeforeAdvance, confirmation]);

  await page.keyboard.press('Escape');
  await expect(trigger).toBeFocused();
  await page.getByRole('button', { name: '20 orders', exact: true }).click();
  const nextStart = post(runs);
  await page.getByRole('button', { name: 'Plan Next Batch' }).click();
  const next = await planned(await nextStart);
  expect(next.basket).toMatchObject({
    mode: 'orders_20',
    lots_sold_count: 0,
    source_generation: after.later_full_sync_generation,
    frozen_display_context: {
      transition_revision: counted.transition_revision,
      provisional_transition: { remaining_gain_budget_usd: '1/2' },
    },
  });
  expect(writes).toEqual([...writesBeforeAdvance, confirmation, runs]);

  const advanced = await state();
  expect(advanced.provisional).toEqual(counted.provisional);
  await transitionApp.restartBackend();
  await page.reload();
  expect(await state()).toEqual(advanced);
  await nav('Activity');
  const reopen = page.getByRole('button', { name: 'Reopen saved optimizer run' });
  const row = page
    .locator('li')
    .filter({ has: page.locator('pre').filter({ hasText: basket.run_id }) });
  await row.getByRole('button', { name: 'Reopen saved optimizer run' }).click();
  await trigger.click();
  await expect(dialog).toContainText('Historical saved run');
  const downloaded = page.waitForEvent('download');
  await dialog.getByRole('button', { name: 'Export JSON' }).click();
  const download = await downloaded;
  const exported = JSON.parse(
    await readFile((await download.path())!, 'utf8'),
  ) as OptimizerExportJSONResponse;
  expect(exported.run).toEqual(basket);
  await page.keyboard.press('Escape');

  await nav('Activity');
  await page.getByRole('button', { name: 'Delete all activity', exact: true }).click();
  const reset = page.getByRole('alertdialog', { name: 'Permanently delete all local activity?' });
  await expect(reset.getByRole('button', { name: 'Cancel' })).toBeFocused();
  await reset.getByRole('button', { name: 'Delete all activity' }).click();
  await expect(reset).toBeHidden();
  await expect(reopen).toHaveCount(0);
  expect(
    (await page.request.get(`${transitionApp.apiBaseUrl}${path}/export?${guard}`)).status(),
  ).toBe(404);
  expect(await state()).toEqual(advanced);

  await nav('Allocation Policy');
  await expect(ytd).toBeDisabled();
  const actual = await ytd.inputValue();
  expect(Number(actual)).toBe(0);
  await page.getByRole('button', { name: 'Pause transition' }).click();
  await expect(page.getByRole('button', { name: 'Resume transition' })).toBeVisible();
  await expect(ytd).toBeDisabled();
  expect((await state()).provisional).toEqual(advanced.provisional);
  await page.getByRole('button', { name: 'Resume transition' }).click();
  await expect(page.getByRole('button', { name: 'Pause transition' })).toBeVisible();
  expect((await state()).provisional).toEqual(advanced.provisional);
  await page.getByRole('button', { name: 'Finish transition' }).click();
  const finish = page.getByRole('alertdialog', { name: 'Finish managed transition?' });
  await expect(finish.getByRole('button', { name: 'Keep transition' })).toBeFocused();
  await finish.getByRole('button', { name: 'Finish and unlock tax settings' }).click();
  await expect(ytd).toBeEditable();
  await expect(ytd).toHaveValue(actual);
  await expect(start).toBeDisabled();
  await ytd.fill('-5');
  await page.getByRole('button', { name: 'Save Policy' }).click();
  await expect(reviewed).toBeEnabled();
  await expect(start).toBeDisabled();
  await reviewed.click();
  const restarting = post(`${transition}/start`);
  await start.click();
  expect((await restarting).ok()).toBe(true);
  const restarted = await state();
  expect(restarted.provisional?.budget.transition_id).not.toBe(
    advanced.provisional?.budget.transition_id,
  );
  expect(restarted.provisional).toMatchObject({
    remaining_gain_budget_usd: '3/2',
    budget: { opening: { tax: { ytd_realized_lt_usd: '-5' } }, counted: { gross_gain_usd: '0' } },
  });
  expect(writes).toEqual([
    ...writesBeforeAdvance,
    confirmation,
    runs,
    `${api}/activity`,
    `${transition}/lifecycle/pause`,
    `${transition}/lifecycle/resume`,
    `${transition}/lifecycle/finish`,
    `${api}/policy`,
    `${transition}/start`,
  ]);
});
