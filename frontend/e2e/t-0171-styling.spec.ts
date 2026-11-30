import { mkdir, writeFile } from 'node:fs/promises';
import { join } from 'node:path';
import { expect, test } from './fixtures';
import type { Route } from '@playwright/test';
import type { OptimizerRecommendationsResponse, PortfolioReadyResponse } from '../src/types/api';
import { formatUsd } from '../src/utils/display-values';
import { isNegativeExactUsd, isZeroExactUsd } from '../src/utils/exact-usd';

const evidenceDirectory = process.env.T0171_EVIDENCE_DIR;
const viewports = [
  { width: 1440, height: 1000 },
  { width: 390, height: 844 },
] as const;
const palettes = ['light', 'dark'] as const;
const focusedSyncViewport = { width: 375, height: 812 } as const;

test('t-0171: seeded Overview and Recommendations semantic states remain legible and scrollable', async ({
  seededApp,
  page,
}) => {
  if (evidenceDirectory) await mkdir(evidenceDirectory, { recursive: true });

  async function capture(
    state: string,
    palette: (typeof palettes)[number],
    viewport: { width: number; height: number },
  ) {
    await page.setViewportSize(viewport);
    await page.evaluate(
      (dark) => document.documentElement.classList.toggle('dark', dark),
      palette === 'dark',
    );
    await page.waitForTimeout(300); // Let shared control transitions finish after fixture-only palette changes.
    if (!state.startsWith('ready-review')) {
      await expect(
        page.getByRole('heading', { name: /^(Overview|Recommendations)$/, exact: true }).first(),
      ).toBeVisible();
    }
    const route = new URL(page.url()).hash.slice(2) || 'overview';
    const measurements = await page.evaluate(() => {
      const canvas = document.createElement('canvas');
      canvas.width = canvas.height = 1;
      const context = canvas.getContext('2d')!;
      const rgb = (value: string): number[] => {
        context.clearRect(0, 0, 1, 1);
        context.fillStyle = value;
        context.fillRect(0, 0, 1, 1);
        return [...context.getImageData(0, 0, 1, 1).data];
      };
      const over = (top: number[], bottom: number[]) => {
        const alpha = top[3]! / 255;
        return [0, 1, 2].map((index) =>
          Math.round(top[index]! * alpha + bottom[index]! * (1 - alpha)),
        );
      };
      const background = (element: Element): number[] => {
        const ancestors: Element[] = [];
        for (let node: Element | null = element; node; node = node.parentElement)
          ancestors.unshift(node);
        return ancestors.reduce(
          (result, node) => over(rgb(getComputedStyle(node).backgroundColor), result),
          [255, 255, 255],
        );
      };
      const contrast = (a: number[], b: number[]) => {
        const luminance = (value: number[]) =>
          [0.2126, 0.7152, 0.0722].reduce((sum, weight, index) => {
            const channel = value[index]! / 255;
            return (
              sum +
              weight * (channel <= 0.04045 ? channel / 12.92 : ((channel + 0.055) / 1.055) ** 2.4)
            );
          }, 0);
        const first = luminance(a);
        const second = luminance(b);
        return Number(
          ((Math.max(first, second) + 0.05) / (Math.min(first, second) + 0.05)).toFixed(2),
        );
      };
      const pairs: {
        key: string;
        foreground: number[];
        background: number[];
        ratio: number;
        minimum: number;
        sample: string | undefined;
      }[] = [];
      const add = (
        key: string,
        foreground: number[],
        backdrop: number[],
        minimum: number,
        sample?: string,
      ) =>
        pairs.push({
          key,
          foreground,
          background: backdrop,
          ratio: contrast(foreground, backdrop),
          minimum,
          sample,
        });
      const text = (key: string, selector: string) => {
        for (const element of document.querySelectorAll<HTMLElement>(selector)) {
          if (!element.getClientRects().length) continue;
          const backdrop = background(element);
          add(
            key,
            over(rgb(getComputedStyle(element).color), backdrop),
            backdrop,
            4.5,
            element.textContent?.trim().slice(0, 120),
          );
        }
      };
      text('body', 'body');
      text('muted-heading', 'body [class*="text-muted-foreground"]');
      text('positive-status', 'body .text-positive');
      text('negative-status', 'body .text-negative');
      text('warning-status', 'body .text-warning');
      text('positive-badge', '[data-slot="badge"][data-variant="positive"]');
      text('negative-badge', '[data-slot="badge"][data-variant="negative"]');
      text('positive-alert', '[data-slot="alert"].bg-positive-surface');
      text('negative-alert', '[data-slot="alert"].bg-negative-surface');
      text('warning-alert', '[data-slot="alert"].bg-warning-surface');
      text('info-alert', '[data-slot="alert"].bg-info-surface');
      const control = document.querySelector<HTMLElement>(
        '[data-slot="button"][data-variant="outline"]',
      );
      if (control) {
        const backdrop = background(control);
        add(
          'control-boundary',
          over(rgb(getComputedStyle(control).borderTopColor), backdrop),
          backdrop,
          3,
          control.textContent?.trim(),
        );
      }
      const swatch = document.querySelector('.allocation-swatch');
      if (swatch) {
        const canvasColor = background(swatch.parentElement!);
        add(
          'swatch-fill/canvas',
          over(rgb(getComputedStyle(swatch).backgroundColor), canvasColor),
          canvasColor,
          3,
        );
        add(
          'swatch-outline/canvas',
          over(
            rgb(getComputedStyle(document.documentElement).getPropertyValue('--foreground')),
            canvasColor,
          ),
          canvasColor,
          3,
        );
      }
      const progress = document.querySelector('.progress-track span');
      if (progress) {
        const track = background(progress.parentElement!);
        add(
          'progress-fill/track',
          over(rgb(getComputedStyle(progress).backgroundColor), track),
          track,
          3,
        );
        add(
          'progress-outline/canvas',
          rgb(getComputedStyle(document.documentElement).getPropertyValue('--foreground')),
          background(progress.parentElement!.parentElement!),
          3,
        );
      }
      const focus = document.activeElement;
      if (focus instanceof HTMLElement && focus.matches(':focus-visible')) {
        const style = getComputedStyle(focus);
        if (style.outlineStyle !== 'none' && style.outlineWidth !== '0px')
          add('keyboard-focus', rgb(style.outlineColor), background(focus), 3);
      }
      const rect = (element: HTMLElement) => {
        const bounds = element.getBoundingClientRect();
        return { left: bounds.left, right: bounds.right, width: bounds.width };
      };
      const pageHeader = document.querySelector<HTMLElement>('.overview-page .page-header');
      const pageHeading = pageHeader?.querySelector<HTMLElement>('.page-heading');
      const pageActions = pageHeader?.querySelector<HTMLElement>('.page-actions');
      const syncTrigger = pageActions?.querySelector<HTMLElement>('[data-slot="button"]');
      const syncBounds =
        pageHeader && pageHeading && pageActions && syncTrigger
          ? {
              header: rect(pageHeader),
              heading: rect(pageHeading),
              actions: rect(pageActions),
              trigger: rect(syncTrigger),
              clientWidth: syncTrigger.clientWidth,
              scrollWidth: syncTrigger.scrollWidth,
              text: syncTrigger.textContent?.trim() ?? '',
            }
          : null;
      const overflow = document.documentElement.scrollWidth - document.documentElement.clientWidth;
      const table = document.querySelector<HTMLElement>(
        '.recommendations-page [data-slot="table-container"]',
      );
      const dialog = document.querySelector<HTMLElement>(
        '[role="dialog"][data-slot="dialog-content"]',
      );
      const overlay = document.querySelector<HTMLElement>('[data-state="open"].inset-0');
      const overlayColor = overlay ? rgb(getComputedStyle(overlay).backgroundColor) : null;
      const main = document.querySelector<HTMLElement>('main');
      const overlayBackground = main ? background(main) : [255, 255, 255];
      return {
        pairs,
        syncBounds,
        overflow,
        overflowElements: [...document.querySelectorAll('body *')]
          .filter(
            (element) =>
              element.getBoundingClientRect().right > innerWidth + 1 &&
              !element.closest('.overflow-x-auto, .overflow-auto'),
          )
          .map((element) => ({
            tag: element.tagName,
            className: String(element.className).slice(0, 100),
            right: Math.round(element.getBoundingClientRect().right),
            text: element.textContent?.slice(0, 75),
          }))
          .sort((a, b) => b.right - a.right)
          .slice(0, 12),
        table: table ? { scrollWidth: table.scrollWidth, clientWidth: table.clientWidth } : null,
        dialog: dialog
          ? { scrollHeight: dialog.scrollHeight, clientHeight: dialog.clientHeight }
          : null,
        dialogOverlay: overlayColor
          ? {
              foreground: overlayColor,
              opacity: overlayColor[3]! / 255,
              background: overlayBackground,
              composite: over(overlayColor, overlayBackground),
            }
          : null,
        focus: focus?.outerHTML.slice(0, 180),
        url: location.href,
        rootVars: {
          secondary: getComputedStyle(document.documentElement).getPropertyValue('--secondary'),
          card: getComputedStyle(document.documentElement).getPropertyValue('--card'),
          background: getComputedStyle(document.documentElement).getPropertyValue('--background'),
        },
        statusLayers: (() => {
          const node = document.querySelector('.workspace-page .text-positive');
          const layers = [];
          for (let parent = node; parent; parent = parent.parentElement)
            layers.push({
              tag: parent.tagName,
              className: parent.className,
              cardVar: getComputedStyle(parent).getPropertyValue('--card'),
              secondaryVar: getComputedStyle(parent).getPropertyValue('--secondary'),
              background: getComputedStyle(parent).backgroundColor,
              opacity: getComputedStyle(parent).opacity,
              disabled: parent.getAttribute('disabled'),
            });
          return layers;
        })(),
      };
    });
    if (evidenceDirectory) {
      const name = `${state}-${palette}-${viewport.width}x${viewport.height}-${route.replaceAll('/', '-')}`;
      await writeFile(
        join(evidenceDirectory, `${name}.json`),
        JSON.stringify({ ...measurements, state, palette, viewport, route }, null, 2),
      );
      await page.screenshot({ path: join(evidenceDirectory, `${name}.png`), fullPage: true });
    }
    for (const pair of measurements.pairs)
      expect(
        pair.ratio,
        `${state}/${palette}/${route}: ${pair.key} ${pair.foreground} on ${pair.background}`,
      ).toBeGreaterThanOrEqual(pair.minimum);
    expect(
      measurements.overflow,
      `${state}/${palette}/${route}: document overflow`,
    ).toBeLessThanOrEqual(1);
    if (
      viewport.width <= 390 &&
      measurements.syncBounds &&
      (state.startsWith('ready-overview') || state === 'sync-attention')
    ) {
      expect(measurements.syncBounds.heading.right).toBeLessThanOrEqual(
        measurements.syncBounds.header.right + 1,
      );
      expect(measurements.syncBounds.actions.right).toBeLessThanOrEqual(
        measurements.syncBounds.header.right + 1,
      );
      expect(measurements.syncBounds.trigger.left).toBeGreaterThanOrEqual(
        measurements.syncBounds.actions.left - 1,
      );
      expect(measurements.syncBounds.trigger.right).toBeLessThanOrEqual(
        measurements.syncBounds.actions.right + 1,
      );
      expect(measurements.syncBounds.trigger.right).toBeLessThanOrEqual(viewport.width + 1);
      expect(measurements.syncBounds.scrollWidth).toBeLessThanOrEqual(
        measurements.syncBounds.clientWidth + 1,
      );
    }
    return measurements;
  }

  await page.goto(new URL('/', seededApp.baseUrl).toString());
  await expect(page.getByRole('heading', { name: 'Overview', exact: true })).toBeVisible();
  await expect(page.getByText('No confirmed recommendations are available.')).toBeVisible();
  for (const palette of palettes)
    for (const viewport of viewports) await capture('withheld', palette, viewport);

  const fractionalTimestamp = '2026-11-30T12:34:56.123456Z';
  const fractionalTimestampRoute = async (route: Route) => {
    if (route.request().method() !== 'GET') return route.continue();
    const response = await route.fetch();
    const body = (await response.json()) as PortfolioReadyResponse;
    await route.fulfill({
      response,
      json: body.status === 'ready' ? { ...body, as_of: fractionalTimestamp } : body,
    });
  };
  await page.route('**/api/v1/portfolio', fractionalTimestampRoute);
  const syncResponse = page.waitForResponse(
    (response) =>
      response.url().endsWith('/api/v1/portfolio/sync') && response.request().method() === 'POST',
  );
  await page.getByRole('button', { name: 'Sync Portfolio' }).click();
  expect((await syncResponse).ok()).toBe(true);
  await expect(page.getByRole('button', { name: /^As of/ })).toContainText(
    'Portfolio data current',
  );
  await expect(page.getByRole('button', { name: /^As of/ })).toContainText(fractionalTimestamp);
  await page.unroute('**/api/v1/portfolio', fractionalTimestampRoute);
  let normalizedBuyLegId: string | null = null;
  await page.route(
    '**/api/v1/optimizer/runs',
    async (route) => {
      if (route.request().method() !== 'POST') return route.continue();
      const response = await route.fetch();
      const body = (await response.json()) as OptimizerRecommendationsResponse;
      const ordinaryBuy = body.consolidated_legs.find(
        (leg) => leg.side === 'BUY' && leg.group_ids.length === 1,
      );
      if (ordinaryBuy) normalizedBuyLegId = ordinaryBuy.leg_id;
      await route.fulfill({
        response,
        json: ordinaryBuy
          ? {
              ...body,
              consolidated_legs: body.consolidated_legs.map((leg) =>
                leg.leg_id === ordinaryBuy.leg_id
                  ? { ...leg, net_st_realized_usd: null, net_lt_realized_usd: '0.000' }
                  : leg,
              ),
            }
          : body,
      });
    },
    { times: 1 },
  );
  const runResponse = page.waitForResponse(
    (response) =>
      response.url().endsWith('/api/v1/optimizer/runs') && response.request().method() === 'POST',
  );
  await page.getByRole('button', { name: 'Run Optimizer' }).click();
  const run = (await (await runResponse).json()) as OptimizerRecommendationsResponse;
  await expect(page.getByRole('button', { name: 'Review Basket' })).toBeEnabled();
  if (!normalizedBuyLegId) throw new Error('Seeded run must include an ordinary replacement BUY');
  const normalizedBuy = run.consolidated_legs.find((leg) => leg.leg_id === normalizedBuyLegId);
  if (!normalizedBuy) throw new Error('Normalized replacement BUY was not returned to the page');
  expect(normalizedBuy.net_st_realized_usd).toBeNull();
  expect(normalizedBuy.net_lt_realized_usd).toBe('0.000');
  const overviewTax = page
    .getByRole('region', { name: 'Current optimization outcomes' })
    .getByText('Estimated tax benefit', { exact: true })
    .locator('xpath=../following-sibling::*')
    .first();
  await expect(overviewTax).toContainText(formatUsd(run.estimated_tax_benefit_usd));

  for (const palette of palettes)
    for (const viewport of viewports) {
      await capture('ready-overview', palette, viewport);
      if (viewport.width === 390) {
        const syncTrigger = page.getByRole('button', { name: /^As of/ });
        await expect(syncTrigger).toBeVisible();
        await expect(syncTrigger).toContainText(fractionalTimestamp);
        await expect(syncTrigger).toContainText('Portfolio data current');
        await expect(syncTrigger).toHaveAttribute('aria-haspopup', 'dialog');
        await syncTrigger.click();
        await expect(syncTrigger).toHaveAttribute('aria-expanded', 'true');
        await expect(page.getByText('Portfolio sync status', { exact: true })).toBeVisible();
        await page.keyboard.press('Escape');
        await expect(syncTrigger).toHaveAttribute('aria-expanded', 'false');
        await page.setViewportSize(focusedSyncViewport);
        await expect(syncTrigger).toBeVisible();
        await expect(syncTrigger).toContainText(fractionalTimestamp);
        await expect(syncTrigger).toContainText('Portfolio data current');
        await expect(page.getByText('Portfolio data current', { exact: true })).toBeVisible();
        await capture('ready-overview-sync-375', palette, focusedSyncViewport);
        await page.setViewportSize(viewport);
      }
      await page.evaluate(() => {
        location.hash = '#/recommendations';
      });
      await expect(page.getByRole('heading', { name: 'Ranked trade groups' })).toBeVisible();
      const metrics = page.getByRole('region', { name: 'Run summary' });
      const st = metrics
        .getByText('Realized ST / LT', { exact: true })
        .locator('xpath=following-sibling::dd[1]/span')
        .first();
      await expect(st).toHaveText(formatUsd(run.estimated_realized_st_usd));
      const sign = isNegativeExactUsd(run.estimated_realized_st_usd);
      const zero = isZeroExactUsd(run.estimated_realized_st_usd);
      await expect(st).toHaveClass(
        zero === false && sign !== null
          ? sign
            ? /text-negative/
            : /text-positive/
          : /^(?!.*text-(negative|positive)).*$/,
      );
      const view = await capture('ready-recommendations', palette, viewport);
      if (viewport.width === 390) {
        const normalizedBuyRow = page
          .getByRole('row')
          .filter({ hasText: 'Replacement BUY' })
          .filter({ hasText: normalizedBuy.ticker ?? 'Unavailable' })
          .filter({ hasText: normalizedBuy.shares })
          .first();
        await expect(normalizedBuyRow).toBeVisible();
        await expect(normalizedBuyRow.getByRole('cell').nth(4)).toHaveText(normalizedBuy.shares);
        await expect(normalizedBuyRow.getByRole('cell').nth(5)).toHaveText('—');
      }
      if (viewport.width === 390 && view.table)
        expect(view.table.scrollWidth).toBeGreaterThan(view.table.clientWidth);
      if (viewport.width === 390) {
        const tableFrame = page
          .locator('.recommendations-page [data-slot="table-container"]')
          .first();
        const tableScrollLeft = await tableFrame.evaluate((element) => {
          const container = element as HTMLElement;
          container.scrollLeft = container.scrollWidth;
          return container.scrollLeft;
        });
        expect(tableScrollLeft).toBeGreaterThan(0);
        await tableFrame.evaluate((element) => {
          (element as HTMLElement).scrollLeft = 0;
        });
      }
      const trigger = page.getByRole('button', { name: 'Review Selected Trades' });
      await trigger.click();
      const dialog = page.getByRole('dialog', { name: 'Review selected trade orders' });
      await expect(
        dialog.getByRole('heading', { name: 'Review selected trade orders' }),
      ).toBeFocused();
      await expect(dialog.getByRole('status')).toContainText('No orders will be placed.');
      const dialogView = await capture('ready-review-dialog', palette, viewport);
      if (viewport.width === 390 && dialogView.dialog)
        expect(dialogView.dialog.scrollHeight).toBeGreaterThan(dialogView.dialog.clientHeight);
      if (viewport.width === 390) {
        const dialogScrollTop = await dialog.evaluate((element) => {
          const container = element as HTMLElement;
          container.scrollTop = container.scrollHeight;
          return container.scrollTop;
        });
        expect(dialogScrollTop).toBeGreaterThan(0);
        await dialog.evaluate((element) => {
          (element as HTMLElement).scrollTop = 0;
        });
      }
      await page.keyboard.press('Tab');
      await capture('ready-review-keyboard', palette, viewport);
      await page.keyboard.press('Escape');
      await expect(dialog).toBeHidden();
      await expect(trigger).toBeFocused();
      await page.evaluate(() => {
        location.hash = '#/';
      });
      await expect(page.getByRole('heading', { name: 'Overview', exact: true })).toBeVisible();
    }
  await page.evaluate(() => {
    location.hash = '#/recommendations';
  });
  await expect(page.getByRole('heading', { name: 'Ranked trade groups' })).toBeVisible();
  let releaseSelection!: () => void;
  const selectionHeld = new Promise<void>((resolve) => {
    releaseSelection = resolve;
  });
  await page.route(
    '**/api/v1/optimizer/runs/*/selection',
    async (route) => {
      const response = await route.fetch();
      await selectionHeld;
      await route.fulfill({ response });
    },
    { times: 1 },
  );
  const selectionResponse = page.waitForResponse(
    (response) => response.url().endsWith('/selection') && response.request().method() === 'POST',
  );
  await page
    .getByRole('checkbox', { name: /^Select group / })
    .first()
    .click();
  try {
    await expect(
      page.getByRole('status').filter({ hasText: 'Selection update is awaiting API confirmation' }),
    ).toBeVisible();
    for (const palette of palettes)
      for (const viewport of viewports) await capture('pending', palette, viewport);
  } finally {
    releaseSelection();
  }
  expect((await selectionResponse).ok()).toBe(true);
  await page.evaluate(() => {
    location.hash = '#/';
  });
  await expect(page.getByRole('heading', { name: 'Overview', exact: true })).toBeVisible();

  await page.getByRole('button', { name: 'Refresh ETF Look-Through' }).click();
  await expect(page.locator('footer.exposure-footer')).toContainText('refresh failed');
  for (const palette of palettes)
    for (const viewport of viewports) await capture('exposure-failure', palette, viewport);

  await page.evaluate(() => {
    location.hash = '#/recommendations';
  });
  await page.route(
    '**/api/v1/optimizer/runs',
    async (route) => {
      if (route.request().method() !== 'POST') return route.continue();
      const response = await route.fetch();
      const body = (await response.json()) as OptimizerRecommendationsResponse;
      await route.fulfill({
        response,
        json: { ...body, source_generation: body.source_generation + 1 },
      });
    },
    { times: 1 },
  );
  await page.getByRole('button', { name: 'Run Optimizer' }).click();
  await expect(page.getByText('This run is stale and read-only.')).toBeVisible();
  await expect(page.getByRole('button', { name: 'Review Selected Trades' })).toBeDisabled();
  for (const palette of palettes)
    for (const viewport of viewports) await capture('stale', palette, viewport);

  await page.route('**/api/v1/portfolio', async (route) => {
    if (route.request().method() !== 'GET') return route.continue();
    const response = await route.fetch();
    const body = (await response.json()) as PortfolioReadyResponse;
    await route.fulfill({
      response,
      json: {
        ...body,
        sync: { ...body.sync, complete: false, last_error_summary: 'Fixture sync incomplete' },
      },
    });
  });
  await page.goto(new URL('/', seededApp.baseUrl).toString());
  await expect(page.getByRole('button', { name: /^As of/ })).toContainText('Attention needed');
  await expect(page.getByText('Portfolio sync is incomplete.')).toBeVisible();
  for (const palette of palettes)
    for (const viewport of viewports) await capture('sync-attention', palette, viewport);
});
