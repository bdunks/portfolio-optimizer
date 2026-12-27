import { readFile } from 'node:fs/promises';
import { expect, test } from './fixtures';
import type {
  ManagedTransitionResponse,
  OptimizerExportJSONResponse,
  OperationAccepted,
  OptimizerOperationResponse,
  OptimizerRecommendationsResponse,
  TransitionEstimateConfirmationResponse,
  TransitionEstimatePreviewResponse,
} from '../src/types/api';

const api = '/api/v1';
const runs = `${api}/optimizer/runs`;
const refresh = `${api}/portfolio/refresh-prices`;
const transition = `${api}/transition`;
const preview = `${transition}/estimate-preview`;
const confirmation = `${transition}/estimate-confirmation`;

test('a dirty policy can be saved from the bottom of a managed transition', async ({
  page,
  transitionApp,
}) => {
  await page.setViewportSize({ width: 390, height: 620 });
  await page.goto(`${transitionApp.baseUrl}/#/policy`);
  await page.getByRole('button', { name: 'Review saved facts and limits' }).click();
  await page.getByRole('checkbox', { name: /I reviewed my saved/ }).check();
  await page.getByRole('button', { name: 'Start managed transition' }).click();
  const finish = page.getByRole('button', { name: 'Finish transition…' });
  await expect(finish).toBeEnabled();
  await page.getByRole('textbox', { name: 'Gross gains allowed (USD)' }).fill('311');
  await page.getByRole('link', { name: /Transition active/i }).press('Enter');
  const region = page.locator('#policy-transition');
  await expect(region).toBeFocused();
  expect(
    await region.evaluate(
      (node) =>
        node.getBoundingClientRect().top >=
        document.querySelector('.policy-heading')!.getBoundingClientRect().bottom,
    ),
  ).toBe(true);
  await page.evaluate(() => window.scrollTo(0, document.documentElement.scrollHeight));
  expect(
    await page.evaluate(
      () => document.documentElement.scrollHeight - window.scrollY - window.innerHeight,
    ),
  ).toBeLessThan(2);
  const save = page.getByRole('button', { name: 'Save policy' });
  await expect(save).toBeInViewport({ ratio: 1 });
  await expect(page.locator('#policy-save-status')).toHaveText('Unsaved changes');
  const writes: string[] = [];
  page.on('request', (request) => {
    if (request.method() !== 'GET') writes.push(new URL(request.url()).pathname);
  });
  const saved = page.waitForResponse(
    (response) => response.url().endsWith(`${api}/policy`) && response.request().method() === 'PUT',
  );
  await save.click();
  expect((await saved).status()).toBe(200);
  await expect(page.locator('#policy-save-status')).toContainText('Policy saved.');
  await expect(save).toBeFocused();
  await expect(save).toBeInViewport({ ratio: 1 });
  expect(writes).toEqual([`${api}/policy`]);
});

test('Overview publishes a full sync through the operation API', async ({
  page,
  transitionApp,
}) => {
  const syncRequests: string[] = [];
  page.on('request', (request) => {
    if (
      request.method() === 'POST' &&
      new URL(request.url()).pathname === `${api}/portfolio/sync`
    ) {
      syncRequests.push(request.url());
    }
  });
  await page.goto(transitionApp.baseUrl);
  // The synthetic broker provides one held quote refresh before the second snapshot.
  await page.getByRole('button', { name: 'Choose sync action' }).click();
  await page.getByRole('menuitem', { name: 'Prices', exact: true }).click();
  await expect(
    page.getByText('Held prices updated. Holdings, lots and cash are unchanged.'),
  ).toBeVisible();
  expect(syncRequests).toHaveLength(0);
  await expect(page.getByRole('button', { name: 'Prices', exact: true })).toBeVisible();
  await page.reload();
  await expect(page.getByRole('button', { name: 'Prices', exact: true })).toBeVisible();
  await page.getByRole('button', { name: 'Choose sync action' }).press('Enter');
  await expect(page.getByRole('menuitem')).toHaveText([
    'Sync All',
    'Prices',
    'Transactions',
    'Holdings',
  ]);
  const sync = page.getByRole('menuitem', { name: 'Sync All', exact: true });
  const accepted = page.waitForResponse(
    (r) => r.request().method() === 'POST' && new URL(r.url()).pathname === `${api}/portfolio/sync`,
  );
  await sync.press('Enter');
  const response = await accepted;
  expect(response.status()).toBe(202);
  expect(response.request().postDataJSON()).toMatchObject({ scope: 'all' });
  await page.reload();
  await page.getByRole('button', { name: 'Data & connection', exact: true }).click();
  await page.getByText('Source timestamps', { exact: true }).press('Enter');
  await expect(page.getByText(/· Sync 2$/)).toBeVisible();
  expect(syncRequests).toHaveLength(1);
});
test('an applied sale-group revision clears temporary reminders without changing sale-group intent', async ({
  page,
  transitionApp,
}) => {
  const writes: string[] = [];
  page.on('request', (request) => {
    const path = new URL(request.url()).pathname;
    if (path.startsWith(api) && request.method() !== 'GET') writes.push(path);
  });
  await page.goto(`${transitionApp.baseUrl}/#/policy`);
  await page.getByRole('button', { name: 'Review saved facts and limits' }).click();
  await page.getByRole('checkbox', { name: /I reviewed my saved/ }).check();
  await page.getByRole('button', { name: 'Start managed transition' }).click();
  await page
    .getByRole('navigation', { name: 'Primary navigation' })
    .getByRole('link', { name: /^Overview / })
    .click();
  await page.getByRole('button', { name: 'New plan', exact: true }).click();
  await page.getByRole('button', { name: 'Replan Locally', exact: true }).click();
  await page.getByRole('link', { name: 'Adjust plan', exact: true }).click();
  const entry = page.getByRole('button', { name: 'Adjust plan', exact: true });
  const editor = page.getByRole('region', { name: 'Adjust plan' });
  await expect(editor.getByRole('heading')).toBeFocused();
  const choice = editor.getByRole('checkbox', { name: /^Include group/ });
  const apply = editor.getByRole('button', { name: 'Apply & recalculate' });
  await choice.uncheck();
  const orders = page.getByRole('region', { name: 'Proposed orders' });
  const startChecklist = orders.getByRole('button', { name: 'Start trade checklist' });
  const lotReminder = orders.getByRole('checkbox', {
    name: /Reminder for SELL AAPL lot opening-one/,
  });
  await startChecklist.click();
  await orders.getByRole('button', { name: /Show 2 SELL lots for AAPL/ }).click();
  await lotReminder.check();
  await expect(
    orders.getByRole('checkbox', { name: /SELL AAPL lot opening-two/ }),
  ).not.toBeChecked();
  const selection = page.waitForResponse(
    (r) => r.request().method() === 'POST' && new URL(r.url()).pathname.endsWith('/selection'),
  );
  await apply.click();
  const response = await selection;
  expect(response.status(), await response.text()).toBe(202);
  expect(response.request().postDataJSON()).toMatchObject({
    basket_revision: 1,
    selected_group_ids: [],
  });
  await expect(editor).toBeHidden();
  await expect(entry).toBeEnabled();
  await expect(orders.getByRole('button', { name: /SELL lots for AAPL/ })).toHaveCount(0);
  await entry.click();
  await expect(choice).not.toBeChecked();
  await choice.click();
  const restoring = page.waitForResponse(
    (r) => r.request().method() === 'POST' && r.url() === response.url(),
  );
  await apply.click();
  const restored = await restoring;
  expect(restored.status(), await restored.text()).toBe(202);
  expect(restored.request().postDataJSON()).toMatchObject({ basket_revision: 2 });
  await startChecklist.click();
  await orders.getByRole('button', { name: /Show 2 SELL lots for AAPL/ }).click();
  await expect(lotReminder).not.toBeChecked();
  const selectionPath = new URL(response.url()).pathname;
  expect(writes).toEqual([`${transition}/start`, runs, selectionPath, selectionPath]);
});

test('the same eligible order is reviewable from a new or reopened plan', async ({
  page,
  transitionApp,
}) => {
  const { baseUrl, restartBackend } = transitionApp;
  await page.goto(`${baseUrl}/#/policy`);
  await page.getByRole('button', { name: 'Review saved facts and limits' }).click();
  await page.getByRole('checkbox', { name: /I reviewed my saved/ }).check();
  const starting = page.waitForResponse((response) =>
    response.url().endsWith(`${transition}/start`),
  );
  await page.getByRole('button', { name: 'Start managed transition' }).click();
  expect((await starting).ok()).toBe(true);

  const writes: string[] = [];
  page.on('request', (request) => {
    const path = new URL(request.url()).pathname;
    if (path.startsWith(api) && request.method() !== 'GET') writes.push(path);
  });
  await page.goto(`${baseUrl}/#/recommendations`);
  await page.getByRole('button', { name: 'Replan Locally', exact: true }).click();
  const sellReview = page.getByRole('button', { name: /Review order · SELL AAPL/ });
  const previewOrder = page.getByRole('button', { name: 'Preview with E*TRADE', exact: true });
  await expect(sellReview).toBeEnabled();
  await expect(page.getByRole('button', { name: /Review order · BUY/ })).toBeDisabled();

  async function openRecent() {
    await page.getByRole('button', { name: 'Recent plans', exact: true }).click();
    await page
      .getByRole('dialog', { name: 'Recent plans' })
      .getByRole('button', { name: /^Open / })
      .click();
    await expect(page.getByRole('heading', { name: 'Saved plan', exact: true })).toBeVisible();
    await expect(sellReview).toBeEnabled();
    await expect(previewOrder).toHaveCount(0);
    await expect(page.getByRole('button', { name: 'Adjust plan', exact: true })).toBeEnabled();
  }

  await openRecent();
  await page.goto(`${baseUrl}/#/activity`);
  await page.reload();
  await page.getByRole('button', { name: 'Open saved plan', exact: true }).click();
  await expect(sellReview).toBeEnabled();
  await expect(previewOrder).toHaveCount(0);

  await restartBackend();
  await page.reload();
  await openRecent();
  expect(writes).toEqual([runs]);
  await sellReview.click();
  await expect(previewOrder).toBeVisible();
  expect(writes).toEqual([runs, expect.stringMatching(/^\/api\/v1\/orders\/[^/]+\/review$/)]);
});

test('two local planning modes share one explicitly advanced provisional transition', async ({
  page,
  transitionApp,
}) => {
  const writes: string[] = [];
  const downloads: string[] = [];
  page.on('download', (download) => downloads.push(download.suggestedFilename()));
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
  const lifecycle = page.getByRole('region', { name: 'Managed transition' });
  const reviewOpening = lifecycle.getByRole('button', { name: 'Review saved facts and limits' });
  const start = page.getByRole('button', { name: 'Start managed transition' });
  const reviewed = page.getByRole('checkbox', { name: /I reviewed my saved/ });
  const ytd = page.getByRole('textbox', {
    name: 'Long-term realized gain or loss this year (USD)',
  });
  const lockedYtd = page.locator('#policy-setting-ytd_realized_lt_usd');
  const identity = page.locator('[aria-labelledby="plan-identity-title"]');
  const exportTrigger = page.getByRole('button', { name: 'Export', exact: true });
  const exportMenu = page.getByRole('menu');
  const newPlan = page.getByRole('button', { name: 'New plan', exact: true });
  const budgetToggle = page.getByRole('button', { name: 'Review budget impact' });
  const estimateReview = page.getByRole('region', {
    name: 'Advance with the frozen basket estimate',
  });

  async function planned(
    acceptedResponse: Pick<Awaited<ReturnType<typeof post>>, 'status' | 'text' | 'json'>,
  ) {
    expect(acceptedResponse.status(), await acceptedResponse.text()).toBe(202);
    const accepted = (await acceptedResponse.json()) as OperationAccepted;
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
  await expect(start).toBeHidden();
  await reviewOpening.press('Enter');
  await expect(reviewed).toBeEnabled();
  await expect(start).toBeDisabled();
  await reviewed.focus();
  await page.keyboard.press('Space');
  await expect(start).toBeEnabled();
  await reviewOpening.press('Enter');
  await expect(start).toBeHidden();
  await reviewOpening.press('Enter');
  await expect(reviewed).not.toBeChecked();
  await reviewed.check();
  const starting = post(`${transition}/start`);
  await start.click();
  expect((await starting).ok()).toBe(true);
  await expect(ytd).toHaveCount(0);
  await expect(lockedYtd).toHaveText('$0.00');
  await page.getByRole('link', { name: 'Transition active' }).press('Enter');
  await expect(page.locator('#policy-transition')).toBeFocused();
  const opening = await state();
  expect(opening).toMatchObject({ status: 'active', tax_facts_locked: true });
  expect(writes).toEqual([`${transition}/start`]);

  await nav('Overview');
  await newPlan.press('Enter');
  const planner = page.getByRole('region', { name: 'New plan' });
  await expect(planner.getByRole('button', { name: '20 orders' })).toHaveAttribute(
    'data-state',
    'on',
  );
  await planner.getByRole('button', { name: 'Close', exact: true }).press('Enter');
  await expect(newPlan).toBeFocused();
  await expect(planner).toBeHidden();
  expect(writes).toEqual([`${transition}/start`]);
  await newPlan.press('Enter');
  const firstStart = post(runs);
  await replan.click();
  const first = await planned(await firstStart);
  expect(first.basket).toMatchObject({ mode: 'orders_20', orders_count: 2, lots_sold_count: 2 });
  const currentSummary = page.getByRole('region', { name: 'Current plan', exact: true });
  await expect(currentSummary).toContainText('2 of 20 orders · 2 sell lots');
  await expect(currentSummary).toContainText('Revision 1');
  await page.getByRole('button', { name: 'Current plan', exact: true }).press('Enter');
  await expect(currentSummary.getByRole('heading')).toBeFocused();
  await currentSummary.getByRole('link', { name: 'Review plan', exact: true }).click();
  await expect(identity.getByRole('heading', { name: 'Current plan' })).toBeFocused();

  // A second local client publishes a newer selection while this review still shows the old one.
  await planned(
    await page.request.post(`${transitionApp.apiBaseUrl}${first.path}/selection`, {
      data: {
        request_id: crypto.randomUUID(),
        basket_revision: first.basket.basket_revision,
        selected_group_ids: [],
      },
    }),
  );
  const conflicted = page.waitForResponse(
    (response) => new URL(response.url()).pathname === `${first.path}/export`,
  );
  await expect(exportTrigger).toBeEnabled();
  await exportTrigger.press('Enter');
  const exportJson = exportMenu.getByRole('menuitem', { name: 'Export JSON' });
  await expect(exportJson).toBeVisible();
  await exportJson.click();
  const conflict = await conflicted;
  expect(conflict.status()).toBe(409);
  expect(new URL(conflict.url()).searchParams.get('basket_revision')).toBe(
    String(first.basket.basket_revision),
  );
  await expect(page.getByRole('alert')).toContainText('Reopen the plan from Activity');
  await expect(exportTrigger).toBeFocused();
  expect(downloads).toEqual([]);
  await newPlan.click();
  await page.getByRole('button', { name: 'Full portfolio', exact: true }).click();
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
  const orders = page.getByRole('region', { name: 'Proposed orders' });
  const tickerSearch = orders.getByLabel('Find ticker');
  await tickerSearch.fill(' aapl ');
  await expect(orders.getByText('ITOT', { exact: true })).toHaveCount(0);
  const csvRequest = page.waitForRequest(
    (request) => new URL(request.url()).pathname === `${path}/export`,
  );
  const csvDownload = page.waitForEvent('download');
  await exportTrigger.focus();
  await page.keyboard.press('Enter');
  await expect(exportMenu.getByRole('menuitem', { name: 'Export CSV' })).toBeFocused();
  await page.keyboard.press('Enter');
  const downloadCsv = await csvDownload;
  expect(new URL((await csvRequest).url()).searchParams.get('basket_revision')).toBe(
    String(basket.basket_revision),
  );
  expect(await readFile((await downloadCsv.path())!, 'utf8')).toContain('ITOT');
  await orders.getByRole('button', { name: 'Clear search' }).click();
  const recent = page.getByRole('button', { name: 'Recent plans', exact: true });
  const history = page.getByRole('dialog', { name: 'Recent plans' });
  await recent.click();
  const olderScope = history
    .getByRole('listitem')
    .filter({ has: page.getByRole('heading', { name: '20-order maximum', exact: true }) });
  const fullScope = history
    .getByRole('listitem')
    .filter({ has: page.getByRole('heading', { name: 'Full portfolio', exact: true }) });
  await olderScope.getByRole('checkbox').click();
  await fullScope.getByRole('checkbox').click();
  const comparison = page.getByRole('dialog', { name: 'Compare saved plans', exact: true });
  await history.getByRole('button', { name: 'Compare plans', exact: true }).click();
  await expect(comparison.getByRole('heading', { name: 'Compare saved plans' })).toBeFocused();
  const outcomes = comparison.getByRole('table', { name: 'Proposed outcome' });
  const differences = outcomes
    .getByRole('row', { name: /^Orders/ })
    .getByRole('cell')
    .last();
  await expect(differences).toContainText('+2');
  await comparison.getByRole('button', { name: 'Swap reference' }).click();
  await expect(differences).toContainText('−2');
  await comparison.getByRole('button', { name: 'Back to review' }).click();
  await expect(recent).toBeFocused();
  await nav('Overview');
  const refreshing = post(refresh);
  await page.getByRole('button', { name: 'Choose sync action' }).click();
  await page.getByRole('menuitem', { name: 'Prices', exact: true }).click();
  expect((await refreshing).ok()).toBe(true);
  const staleSummary = page.getByRole('region', { name: 'Stale plan · Read-only' });
  await expect(staleSummary).toContainText('Full portfolio · 2 orders · 2 sell lots');
  await expect(staleSummary.getByRole('link', { name: 'Adjust plan' })).toHaveCount(0);
  await staleSummary.getByRole('link', { name: 'Review plan' }).click();
  await budgetToggle.click();
  const continueToConfirmation = estimateReview.getByRole('button', {
    name: 'Continue to confirmation',
  });
  const countDialog = page.getByRole('alertdialog', { name: 'Count the whole estimate?' });
  const confirm = countDialog.getByRole('button', { name: 'Count whole estimate' });
  const reviewEstimate = estimateReview.getByRole('button', { name: 'Review frozen estimate' });
  const beforeSync = post(preview);
  await reviewEstimate.click();
  const beforeSyncResponse = await beforeSync;
  expect(beforeSyncResponse.ok(), await beforeSyncResponse.text()).toBe(true);
  const before = (await beforeSyncResponse.json()) as TransitionEstimatePreviewResponse;
  expect(before).toMatchObject({
    run_id: basket.run_id,
    basket_revision: basket.basket_revision,
    proposed: { gross_gain_usd: '1', realized_st_usd: '0', realized_lt_usd: '1' },
  });
  const desktopViewport = page.viewportSize();
  await page.setViewportSize({ width: 390, height: 844 });
  const budget = estimateReview.getByRole('table', { name: /Provisional planning estimates/ });
  const remaining = budget.getByRole('row', { name: /Remaining gross gain limit/ });
  await expect(remaining.getByRole('cell').last()).toContainText('$0.50');
  await continueToConfirmation.click();
  await expect(countDialog).toBeInViewport();
  const back = countDialog.getByRole('button', { name: 'Back without counting' });
  await expect(back).toBeFocused();
  await page.keyboard.press('Escape');
  await expect(countDialog).toBeHidden();
  await expect(continueToConfirmation).toBeFocused();
  expect(await state()).toEqual(opening);
  const writesBeforeAdvance = [`${transition}/start`, runs, runs, refresh, preview];
  expect(writes).toEqual(writesBeforeAdvance);
  const counting = post(confirmation);
  await continueToConfirmation.click();
  await confirm.click();
  const countedResponse = await counting;
  expect(countedResponse.ok(), await countedResponse.text()).toBe(true);
  expect(countedResponse.request().postDataJSON()).toMatchObject({
    run_id: basket.run_id,
    basket_revision: basket.basket_revision,
    transition_id: before.transition_id,
    expected_transition_revision: before.transition_revision,
    reviewed_policy_save_token: before.policy_save_token,
  });
  const counted = (await countedResponse.json()) as TransitionEstimateConfirmationResponse;
  expect(counted.provisional).toEqual(before.projected_after);
  expect(counted.provisional.remaining_gain_budget_usd).toBe('1/2');
  if (desktopViewport) await page.setViewportSize(desktopViewport);

  await nav('Overview');
  await expect(page.getByText('Estimate counted.', { exact: true })).toBeVisible();
  await newPlan.click();
  await expect(planner.getByRole('button', { name: 'Full portfolio' })).toHaveAttribute(
    'data-state',
    'on',
  );
  await expect(planner).toContainText(/Provisional gross gains remaining\s*\$0\.50/);
  await page.getByRole('button', { name: '20 orders', exact: true }).click();
  const nextStart = post(runs);
  await page.getByRole('button', { name: 'Plan Next Batch' }).click();
  const next = await planned(await nextStart);
  expect(next.basket).toMatchObject({
    mode: 'orders_20',
    source_generation: basket.source_generation,
    frozen_display_context: {
      transition_revision: counted.transition_revision,
      provisional_transition: { remaining_gain_budget_usd: '1/2' },
    },
  });
  expect(writes).toEqual([...writesBeforeAdvance, confirmation, runs]);

  const advanced = await state();
  expect(advanced.provisional).toEqual(counted.provisional);
  await transitionApp.restartBackend();
  await nav('Recommendations');
  await page.reload();
  expect(await state()).toEqual(advanced);
  await recent.click();
  await history.getByRole('link', { name: 'Older plans in Activity' }).click();
  const reopen = page.getByRole('button', { name: 'Open saved plan' });
  const row = page
    .locator('li')
    .filter({ has: page.locator('pre').filter({ hasText: basket.run_id }) });
  await row.getByRole('button', { name: 'Open saved plan' }).click();
  const savedIdentity = page.getByRole('region', { name: 'Saved plan' });
  await expect(savedIdentity.getByRole('heading', { name: 'Saved plan' })).toBeFocused();
  await page.getByRole('button', { name: /Review order · SELL AAPL/ }).click();
  const brokerPreview = page.getByRole('button', { name: 'Preview with E*TRADE', exact: true });
  await expect(brokerPreview).toBeVisible();
  await brokerPreview.click();
  await expect(
    page.getByText(/The managed transition has changed since this plan was saved/),
  ).toBeVisible();

  await expect(page.getByRole('button', { name: 'Adjust plan', exact: true })).toBeEnabled();
  await tickerSearch.fill('ITOT');
  const downloaded = page.waitForEvent('download');
  await exportTrigger.click();
  await exportMenu.getByRole('menuitem', { name: 'Export JSON' }).click();
  const download = await downloaded;
  const exported = JSON.parse(
    await readFile((await download.path())!, 'utf8'),
  ) as OptimizerExportJSONResponse;
  expect(exported.run).toEqual(basket);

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
  await expect(ytd).toHaveCount(0);
  await expect(lockedYtd).toHaveText('$0.00');
  await page.getByRole('button', { name: 'Pause transition' }).click();
  await expect(page.getByRole('button', { name: 'Resume transition' })).toBeFocused();
  await expect(ytd).toHaveCount(0);
  await expect(lockedYtd).toHaveText('$0.00');
  expect((await state()).provisional).toEqual(advanced.provisional);
  await nav('Overview');
  await newPlan.click();
  await expect(planner.getByText('Transition paused', { exact: true })).toBeVisible();
  await expect(planner.getByRole('button', { name: 'Run Optimizer' })).toBeDisabled();
  await expect(planner).toContainText('Resume the transition in Policy to plan again.');
  await nav('Allocation Policy');
  await page.getByRole('button', { name: 'Resume transition' }).click();
  await expect(page.getByRole('button', { name: 'Pause transition' })).toBeFocused();
  expect((await state()).provisional).toEqual(advanced.provisional);
  const finishTrigger = lifecycle.getByRole('button', { name: 'Finish transition…' });
  await finishTrigger.press('Enter');
  const finish = page.getByRole('alertdialog', { name: 'Finish managed transition?' });
  await expect(finish.getByRole('button', { name: 'Keep transition' })).toBeFocused();
  await page.keyboard.press('Escape');
  await expect(finishTrigger).toBeFocused();
  await finishTrigger.press('Enter');
  await finish.getByRole('button', { name: 'Finish and unlock' }).click();
  await expect(ytd).toBeEditable();
  await expect(ytd).toHaveValue(/^[-+]?0(?:\.0*)?$/);
  await expect(lifecycle).toBeFocused();
  await expect(lifecycle.getByText(/Historical estimates/)).toBeVisible();
  await expect(lifecycle.getByRole('row', { name: /^Remaining/ })).toHaveCount(0);
  await expect(start).toBeHidden();
  await reviewOpening.press('Enter');
  await reviewed.check();
  await ytd.fill('-5');
  await expect(start).toBeDisabled();
  await expect(
    lifecycle.getByRole('row', { name: 'Realized this year $0.00 $0.00' }),
  ).toBeVisible();
  await page.getByRole('button', { name: 'Save Policy' }).click();
  await expect(reviewed).toBeEnabled();
  await expect(start).toBeDisabled();
  await expect(
    lifecycle.getByRole('row', { name: 'Realized this year $0.00 −$5.00' }),
  ).toBeVisible();
  await reviewed.check();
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
    `${api}/orders/${basket.consolidated_legs.find((leg) => leg.side === 'SELL')!.leg_id}/review`,
    `${api}/orders/${basket.consolidated_legs.find((leg) => leg.side === 'SELL')!.leg_id}/preview`,
    `${api}/activity`,
    `${transition}/lifecycle/pause`,
    `${transition}/lifecycle/resume`,
    `${transition}/lifecycle/finish`,
    `${api}/policy`,
    `${transition}/start`,
  ]);
});
