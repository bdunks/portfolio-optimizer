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

test('Overview publishes a full sync through the operation API', async ({
  page,
  transitionApp,
}) => {
  await page.goto(transitionApp.baseUrl);
  // The synthetic broker provides one held quote refresh before the second snapshot.
  await page.getByRole('button', { name: 'Refresh Prices' }).click();
  const sync = page.getByRole('button', { name: 'Sync Portfolio', exact: true });
  const accepted = page.waitForResponse(
    (r) => r.request().method() === 'POST' && new URL(r.url()).pathname === `${api}/portfolio/sync`,
  );
  await sync.click();
  expect((await accepted).status()).toBe(202);
  await expect(sync).toBeEnabled();
  await page.reload();
  await page.getByRole('button', { name: /Portfolio as of/ }).click();
  await expect(page.getByText('Sync generation').locator('..')).toContainText('2');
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
  await page.getByRole('checkbox', { name: /I reviewed saved actual YTD/ }).check();
  await page.getByRole('button', { name: 'Start managed transition' }).click();
  await page
    .getByRole('navigation', { name: 'Primary navigation' })
    .getByRole('link', { name: /^Overview / })
    .click();
  await page.getByRole('button', { name: 'Replan Locally', exact: true }).click();
  await page.getByRole('link', { name: 'Adjust plan', exact: true }).click();
  const entry = page.getByRole('button', { name: 'Adjust plan', exact: true });
  const editor = page.getByRole('region', { name: 'Adjust plan' });
  await expect(editor.getByRole('heading')).toBeFocused();
  const choice = editor.getByRole('checkbox', { name: /^Include group/ });
  const apply = editor.getByRole('button', { name: 'Apply & recalculate' });
  await expect(choice).toBeChecked();
  await expect(apply).toBeDisabled();
  await choice.focus();
  await page.keyboard.press('Space');
  await expect(editor.getByRole('status')).toContainText('1 unapplied change');
  const orders = page.getByRole('region', { name: 'Proposed orders' });
  await expect(orders.getByRole('button', { name: /Show 2 SELL lots for AAPL/ })).toBeVisible();
  const startChecklist = orders.getByRole('button', { name: 'Start trade checklist' });
  const lotReminder = orders.getByRole('checkbox', {
    name: /Reminder for SELL AAPL lot opening-one/,
  });
  await startChecklist.click();
  await orders.getByRole('button', { name: /Show 2 SELL lots for AAPL/ }).click();
  await lotReminder.check();
  expect(writes).toEqual([`${transition}/start`, runs]);
  await editor.getByRole('button', { name: 'Cancel draft' }).click();
  await expect(entry).toBeFocused();
  await entry.click();
  await expect(choice).toBeChecked();
  await choice.click();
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
  await expect(
    page.getByRole('region', { name: 'Order tools' }).getByRole('button', { name: 'Adjust plan' }),
  ).toBeEnabled();
  await expect(orders.getByRole('button', { name: /SELL lots for AAPL/ })).toHaveCount(0);
  await entry.click();
  await expect(choice).not.toBeChecked();
  await expect(editor.getByText(/Include to request its saved sales again/)).toBeVisible();
  await choice.click();
  const restoring = page.waitForResponse(
    (r) => r.request().method() === 'POST' && r.url() === response.url(),
  );
  await apply.click();
  const restored = await restoring;
  expect(restored.status(), await restored.text()).toBe(202);
  expect(restored.request().postDataJSON()).toMatchObject({ basket_revision: 2 });
  await expect(startChecklist).toBeVisible();
  await expect(lotReminder).toHaveCount(0);
  await startChecklist.click();
  await orders.getByRole('button', { name: /Show 2 SELL lots for AAPL/ }).click();
  await expect(lotReminder).not.toBeChecked();
  const selectionPath = new URL(response.url()).pathname;
  expect(writes).toEqual([`${transition}/start`, runs, selectionPath, selectionPath]);
});

test('two local planning modes share one explicitly advanced provisional transition', async ({
  page,
  transitionApp,
}) => {
  const writes: string[] = [];
  const exportRequests: string[] = [];
  const downloads: string[] = [];
  page.on('download', (download) => downloads.push(download.suggestedFilename()));
  page.on('request', (request) => {
    const path = new URL(request.url()).pathname;
    if (path.startsWith(api) && request.method() !== 'GET') writes.push(path);
    if (path.startsWith(runs) && path.endsWith('/export')) exportRequests.push(request.url());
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

  await page.goto(`${transitionApp.baseUrl}/#/recommendations`);
  const startControls = page.getByRole('region', { name: 'New plan controls' });
  await expect(startControls.getByRole('button', { name: 'Run Optimizer' })).toBeEnabled();
  await expect(exportTrigger).toHaveCount(0);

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
  const overview = page.getByRole('region', { name: 'Current plan' });
  await expect(overview).toContainText('20-order maximum · 2 orders · 2 SELL lots');
  await expect(overview).toContainText('Estimated net gain / loss');
  await expect(overview.getByRole('table')).toHaveCount(0);
  const proposedDate = `Proposed trade date: ${first.basket.proposed_trade_date}`;
  await expect(overview).toContainText(proposedDate);
  const overviewReview = page.getByRole('link', { name: 'Review plan', exact: true });
  await overviewReview.focus();
  await page.keyboard.press('Enter');
  await expect(identity.getByRole('heading', { name: 'Current plan' })).toBeFocused();
  await expect(identity).toContainText('Confirmed plan scope: 20-order maximum');
  await expect(identity).toContainText(proposedDate);
  expect(writes).toEqual([`${transition}/start`, runs]);
  await expect(exportTrigger).toBeInViewport();
  await exportTrigger.focus();
  await page.keyboard.press('Enter');
  await expect(exportMenu.getByRole('menuitem', { name: 'Export CSV' })).toBeFocused();
  expect(exportRequests).toEqual([]);
  await page.keyboard.press('Escape');
  await expect(exportMenu).toBeHidden();
  await expect(exportTrigger).toBeFocused();

  const technical = page.getByText('Technical details', { exact: true });
  const viewport = page.viewportSize()!;
  await technical.focus();
  // Leave room for the closed trigger at the bottom but not for its wrapped open position.
  const bottom = await technical.evaluate((summary) => summary.getBoundingClientRect().bottom);
  await page.setViewportSize({ ...viewport, height: Math.ceil(bottom) + 4 });
  await expect(technical).toBeInViewport({ ratio: 1 });
  await page.keyboard.press('Enter');
  await expect(technical.locator('..')).toHaveAttribute('open', '');
  await expect(technical).toBeInViewport({ ratio: 1 });
  await expect(technical).toBeFocused();
  await expect(technical).toHaveCSS('outline-style', 'solid');

  // Closing pulls the same trigger up into the compact row.
  await technical.evaluate((summary) =>
    window.scrollBy(0, summary.getBoundingClientRect().top - 4),
  );
  await expect(technical).toBeInViewport({ ratio: 1 });
  await page.keyboard.press('Space');
  await expect(technical.locator('..')).not.toHaveAttribute('open', '');
  await expect(technical).toBeInViewport({ ratio: 1 });
  await expect(technical).toBeFocused();
  await page.keyboard.press('Tab');
  await expect(budgetToggle).toBeFocused();
  await page.setViewportSize(viewport);
  await exportTrigger.focus();
  expect(downloads).toEqual([]);

  // A second local client publishes a newer selection while this review still shows the old one.
  const newer = await planned(
    await page.request.post(`${transitionApp.apiBaseUrl}${first.path}/selection`, {
      data: {
        request_id: crypto.randomUUID(),
        basket_revision: first.basket.basket_revision,
        selected_group_ids: [],
      },
    }),
  );
  expect(newer.basket.run_id).toBe(first.basket.run_id);
  expect(newer.basket.basket_revision).toBeGreaterThan(first.basket.basket_revision);
  const conflicted = page.waitForResponse(
    (response) => new URL(response.url()).pathname === `${first.path}/export`,
  );
  await page.keyboard.press('Enter');
  await page.keyboard.press('ArrowDown');
  await expect(exportMenu.getByRole('menuitem', { name: 'Export JSON' })).toBeFocused();
  await page.keyboard.press('Enter');
  const conflict = await conflicted;
  expect(conflict.status()).toBe(409);
  expect(new URL(conflict.url()).searchParams.get('basket_revision')).toBe(
    String(first.basket.basket_revision),
  );
  await expect(page.getByRole('alert')).toContainText('Reopen the plan from Activity');
  await expect(exportTrigger).toBeFocused();
  expect(downloads).toEqual([]);
  await expect(identity).toContainText('Confirmed plan scope: 20-order maximum');
  expect(writes).toEqual([`${transition}/start`, runs]);
  await expect(page.getByRole('heading', { name: 'Current plan', exact: true })).toBeVisible();
  await expect(page.getByRole('button', { name: 'Full portfolio', exact: true })).toBeHidden();
  await newPlan.click();
  const full = page.getByRole('button', { name: 'Full portfolio', exact: true });
  await full.focus();
  await page.keyboard.press('Space');
  expect(writes).toEqual([`${transition}/start`, runs]);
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
  await expect(orders.getByRole('status')).toHaveText('2 of 2 orders shown');
  await tickerSearch.fill(' not-a-ticker ');
  await expect(orders.getByRole('status')).toContainText(
    '0 of 2 orders shown · No matching ticker',
  );
  await orders.getByRole('button', { name: 'Clear search' }).click();
  await expect(tickerSearch).toBeFocused();
  await tickerSearch.fill(' aapl ');
  await expect(orders.getByRole('status')).toHaveText('1 of 2 orders shown');
  await expect(orders).toContainText('1 sell · 2 lots · 1 buy');
  const showLots = orders.getByRole('button', { name: /Show 2 SELL lots for AAPL/ });
  await showLots.focus();
  await page.keyboard.press('Space');
  const hideLots = orders.getByRole('button', { name: /Hide 2 SELL lots for AAPL/ });
  await expect(hideLots).toBeFocused();
  await expect(orders.getByRole('rowheader', { name: 'opening-one', exact: true })).toBeVisible();
  await expect(orders.getByRole('rowheader', { name: 'opening-two', exact: true })).toBeVisible();
  await orders.getByRole('button', { name: 'Collapse lots shown' }).click();
  await expect(orders.getByRole('rowheader', { name: 'opening-one', exact: true })).toBeHidden();
  await orders.getByRole('button', { name: 'Expand lots shown' }).click();
  await expect(orders.getByRole('rowheader', { name: 'opening-one', exact: true })).toBeVisible();
  const csvResponse = page.waitForResponse((response) => {
    const url = new URL(response.url());
    return url.pathname === `${path}/export` && url.searchParams.get('format') === 'csv';
  });
  const csvDownload = page.waitForEvent('download');
  await exportTrigger.focus();
  await page.keyboard.press('Enter');
  await expect(exportMenu.getByRole('menuitem', { name: 'Export CSV' })).toBeFocused();
  await page.keyboard.press('Enter');
  const csv = await csvResponse;
  expect(new URL(csv.url()).searchParams.get('basket_revision')).toBe(
    String(basket.basket_revision),
  );
  expect(await readFile((await (await csvDownload).path())!, 'utf8')).toContain('ITOT');
  await orders.getByRole('button', { name: 'Clear search' }).click();
  await expect(identity).toContainText('Confirmed plan scope: Full portfolio');
  const recent = page.getByRole('button', { name: 'Recent plans', exact: true });
  const history = page.getByRole('dialog', { name: 'Recent plans' });
  await recent.click();
  const olderScope = history
    .getByRole('listitem')
    .filter({ has: page.getByRole('heading', { name: '20-order maximum', exact: true }) });
  const fullScope = history
    .getByRole('listitem')
    .filter({ has: page.getByRole('heading', { name: 'Full portfolio', exact: true }) });
  await expect(history.getByRole('heading', { name: 'Recent plans' })).toBeFocused();
  await expect(history.getByRole('listitem')).toHaveCount(2);
  await expect(olderScope).toContainText('Selection recorded:');
  await expect(olderScope).toContainText(`Revision ${newer.basket.basket_revision}`);
  await expect(fullScope).toContainText('2 orders · 2 sell lots');
  await olderScope.getByRole('checkbox').click();
  await fullScope.getByRole('checkbox').click();
  await expect(history.getByText('2 of 2 plans selected for comparison.')).toBeVisible();
  const compareButton = history.getByRole('button', { name: 'Compare plans', exact: true });
  const comparison = page.getByRole('dialog', { name: 'Compare saved plans', exact: true });
  const pinnedRead = (runPath: string, revision: number) =>
    page.waitForResponse((response) => {
      const url = new URL(response.url());
      return (
        url.pathname === `${runPath}/recommendations` &&
        url.searchParams.get('basket_revision') === String(revision)
      );
    });
  const adjustedRead = pinnedRead(newer.path, newer.basket.basket_revision);
  const fullRead = pinnedRead(path, basket.basket_revision);
  await compareButton.focus();
  await page.keyboard.press('Enter');
  expect((await adjustedRead).ok()).toBe(true);
  expect((await fullRead).ok()).toBe(true);
  await expect(comparison.getByRole('heading', { name: 'Compare saved plans' })).toBeFocused();
  await expect(comparison.getByText(/Revision .*Adjusted selection/i)).toBeVisible();
  const outcomes = comparison.getByRole('table', { name: 'Proposed outcome' });
  await expect(outcomes.getByRole('row', { name: /^Orders/ })).toContainText('2');
  await comparison.getByRole('button', { name: 'Swap reference' }).click();
  await expect(
    comparison.getByRole('heading', { name: 'A · Reference · Full portfolio' }),
  ).toBeVisible();
  await comparison.getByText('Tax and realized gains', { exact: true }).focus();
  await page.keyboard.press('Enter');
  await expect(comparison.getByRole('table', { name: 'Tax breakdown' })).toBeVisible();
  await comparison.getByRole('button', { name: 'Back to review' }).focus();
  await page.keyboard.press('Enter');
  await expect(recent).toBeFocused();
  await expect(identity.getByRole('heading', { name: 'Current plan' })).toBeVisible();
  await expect(identity).toContainText('Confirmed plan scope: Full portfolio');
  await expect(orders.getByRole('rowheader', { name: 'opening-one', exact: true })).toBeVisible();
  expect(writes).toEqual([`${transition}/start`, runs, runs]);
  const startChecklist = orders.getByRole('button', { name: 'Start trade checklist' });
  const endChecklist = orders.getByRole('button', { name: 'End trade checklist' });
  await startChecklist.click();
  const checkedLot = orders.getByRole('checkbox', {
    name: /Reminder for SELL AAPL lot opening-one/,
  });
  const uncheckedLot = orders.getByRole('checkbox', {
    name: /Reminder for SELL AAPL lot opening-two/,
  });
  const buy = orders.getByRole('checkbox', { name: /Reminder for BUY ITOT/ });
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
  await tickerSearch.fill('ITOT');
  await expect(checkedLot).toHaveCount(0);
  await expect(buy).toBeChecked();
  await orders.getByRole('button', { name: 'Clear search' }).click();
  await hideLots.click();
  await showLots.click();
  await expect(checkedLot).toBeChecked();
  await expect(uncheckedLot).not.toBeChecked();
  expect(writes).toEqual([`${transition}/start`, runs, runs]);

  await nav('Overview');
  const refreshing = post(refresh);
  await page.getByRole('button', { name: 'Refresh Prices' }).click();
  expect((await refreshing).ok()).toBe(true);
  await nav('Recommendations');
  await showLots.click();
  await expect(startChecklist).toBeVisible();
  await expect(checkedLot).toHaveCount(0);
  await startChecklist.click();
  await budgetToggle.click();
  await expect(checkedLot).not.toBeChecked();
  await expect(buy).not.toBeChecked();
  await expect(estimateReview).toContainText('Skipped losses, different fills or unrelated trades');
  await checkedLot.click();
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
  await expect(continueToConfirmation).toBeEnabled();
  await expect(confirm).toBeHidden();
  await endChecklist.click();
  await expect(startChecklist).toBeFocused();
  await expect(checkedLot).toHaveCount(0);
  await startChecklist.click();
  await expect(checkedLot).not.toBeChecked();
  await expect(uncheckedLot).not.toBeChecked();
  const desktopViewport = page.viewportSize();
  await page.setViewportSize({ width: 390, height: 844 });
  const budget = estimateReview.getByRole('table', { name: /Provisional planning estimates/ });
  const remaining = budget.getByRole('row', { name: /Remaining gross gain limit/ });
  await expect(remaining.getByRole('cell')).toHaveText([
    'Counted to date $1.50',
    'Proposed basket Not applicable',
    'Combined if counted $0.50',
  ]);
  await expect(remaining.getByText('Combined if counted', { exact: true })).toBeVisible();
  await continueToConfirmation.click();
  await expect(countDialog).toBeInViewport();
  const back = countDialog.getByRole('button', { name: 'Back without counting' });
  await expect(back).toBeFocused();
  await expect(countDialog).toContainText(
    `Basket revision ${basket.basket_revision} · 2 orders · 2 SELL lots`,
  );
  await page.keyboard.press('Escape');
  await expect(countDialog).toBeHidden();
  await expect(continueToConfirmation).toBeFocused();
  expect(await state()).toEqual(opening);
  const writesBeforeAdvance = [`${transition}/start`, runs, runs, refresh, preview];
  expect(writes).toEqual(writesBeforeAdvance);
  const counting = post(confirmation);
  await continueToConfirmation.click();
  await expect(confirm).toBeEnabled();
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
  await expect(estimateReview).toContainText('Whole estimate counted at transition revision');
  await expect(estimateReview).toContainText('Current headroom for this transition');
  await expect(estimateReview).toContainText('Refresh Prices alone does not update');
  await expect(confirm).toBeHidden();
  await expect(estimateReview.getByRole('heading', { level: 3 })).toBeFocused();
  expect(writes).toEqual([...writesBeforeAdvance, confirmation]);
  if (desktopViewport) await page.setViewportSize(desktopViewport);

  await newPlan.click();
  await page.getByRole('button', { name: '20 orders', exact: true }).click();
  await expect(page.getByText(/Sync is recommended, not required/)).toBeVisible();
  await expect(page.locator('[aria-labelledby="plan-identity-title"]')).toContainText(
    'Confirmed plan scope: Full portfolio',
  );
  expect(writes).toEqual([...writesBeforeAdvance, confirmation]);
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
  await page.reload();
  expect(await state()).toEqual(advanced);
  await recent.click();
  const openRecent = fullScope.getByRole('button', { name: /^Open Full portfolio/ });
  await expect(openRecent).toBeEnabled();
  const recentRead = page.waitForResponse((response) => {
    const url = new URL(response.url());
    return url.pathname === `${path}/recommendations` && url.search === `?${guard}`;
  });
  await openRecent.click();
  expect(await (await recentRead).json()).toEqual(basket);
  await expect(identity.getByRole('heading', { name: 'Saved plan' })).toBeFocused();
  await expect(identity).toContainText('Confirmed plan scope: Full portfolio');

  await recent.click();
  await history.getByRole('link', { name: 'Older plans in Activity' }).click();
  const reopen = page.getByRole('button', { name: 'Open saved plan' });
  const row = page
    .locator('li')
    .filter({ has: page.locator('pre').filter({ hasText: basket.run_id }) });
  await row.getByRole('button', { name: 'Open saved plan' }).click();
  const savedIdentity = page.getByRole('region', { name: 'Saved plan' });
  await expect(savedIdentity.getByRole('heading', { name: 'Saved plan' })).toBeFocused();
  await expect(savedIdentity).toContainText('Confirmed plan scope: Full portfolio');

  const writesBeforeReview = [...writes];
  await nav('Overview');
  await expect(savedIdentity).toContainText('Full portfolio · 2 orders · 2 SELL lots');
  await expect(savedIdentity).toContainText('Historical saved run');
  await expect(savedIdentity.getByRole('link', { name: 'Adjust plan' })).toHaveCount(0);
  const savedReview = savedIdentity.getByRole('link', { name: 'Review plan' });
  await savedReview.focus();
  await page.keyboard.press('Enter');
  await expect(savedIdentity.getByRole('heading', { name: 'Saved plan' })).toBeFocused();
  expect(writes).toEqual(writesBeforeReview);

  await newPlan.click();
  await expect(page.getByRole('button', { name: '20 orders', exact: true })).toHaveAttribute(
    'aria-pressed',
    'true',
  );
  await expect(savedIdentity).toContainText('Confirmed plan scope: Full portfolio');
  await tickerSearch.fill('ITOT');
  await expect(orders.getByRole('status')).toHaveText('1 of 2 orders shown');
  await expect(savedIdentity).toContainText('Frozen plan · read-only');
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
  await nav('Recommendations');
  await recent.click();
  await expect(history.getByText(/No recent saved plans/)).toBeVisible();
  await page.keyboard.press('Escape');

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
