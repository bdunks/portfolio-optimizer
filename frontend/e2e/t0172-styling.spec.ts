import { basename, resolve } from 'node:path';
import { existsSync } from 'node:fs';
import { readFile } from 'node:fs/promises';
import type { Locator, Page } from '@playwright/test';
import type { ActivityPageResponse, LotPageResponse, WashSalesResponse } from '../src/types/api';
import { formatUsd } from '../src/utils/display-values';
import { expect, test } from './fixtures';

const evidence = process.env.T0172_EVIDENCE_DIR;
const dist = resolve('dist/spa');

async function contrast(
  label: string,
  node: Locator,
  mode: 'text' | 'outline' | 'border' | 'fill' = 'text',
  minimum = mode === 'text' ? 4.5 : 3,
): Promise<void> {
  const colors = await node.evaluate((element, kind) => {
    const style = getComputedStyle(element);
    const ctx = document.createElement('canvas').getContext('2d')!;
    const ancestors: string[] = [];
    for (let parent = element.parentElement; parent; parent = parent.parentElement)
      ancestors.unshift(getComputedStyle(parent).backgroundColor);
    const paint = (layers: string[]): number[] => {
      ctx.clearRect(0, 0, 1, 1);
      for (const color of layers) {
        ctx.fillStyle = color;
        ctx.fillRect(0, 0, 1, 1);
      }
      return [...ctx.getImageData(0, 0, 1, 1).data].slice(0, 3);
    };
    const background = [...ancestors, style.backgroundColor];
    const base = kind === 'outline' || kind === 'fill' ? ancestors : background;
    const foreground =
      kind === 'outline'
        ? style.outlineColor
        : kind === 'border'
          ? style.borderTopColor
          : kind === 'fill'
            ? style.backgroundColor
            : style.color;
    const under = paint(base);
    const over = paint([...base, foreground]);
    const hex = (rgb: number[]) =>
      `#${rgb.map((part) => part.toString(16).padStart(2, '0')).join('')}`;
    const luminance = (rgb: number[]) =>
      rgb
        .map((part) => {
          const component = part / 255;
          return component <= 0.04045 ? component / 12.92 : ((component + 0.055) / 1.055) ** 2.4;
        })
        .reduce((sum, part, i) => sum + part * [0.2126, 0.7152, 0.0722][i]!, 0);
    const bright = Math.max(luminance(over), luminance(under));
    const dim = Math.min(luminance(over), luminance(under));
    return {
      foreground: hex(over),
      background: hex(under),
      ratio: (bright + 0.05) / (dim + 0.05),
      raw: foreground,
    };
  }, mode);
  console.log(
    `${label} ${mode}: ${colors.foreground}/${colors.background} = ${colors.ratio.toFixed(2)} (raw ${colors.raw}, threshold ${minimum})`,
  );
  expect(colors.ratio, `${label} ${mode}`).toBeGreaterThanOrEqual(minimum);
}

async function overlayComposite(label: string, node: Locator): Promise<void> {
  const samples = await node.evaluate((overlay) => {
    const ctx = document.createElement('canvas').getContext('2d')!;
    const paint = (layers: string[]): number[] => {
      ctx.clearRect(0, 0, 1, 1);
      for (const color of layers) {
        ctx.fillStyle = color;
        ctx.fillRect(0, 0, 1, 1);
      }
      return [...ctx.getImageData(0, 0, 1, 1).data].slice(0, 3);
    };
    const hex = (rgb: number[]) =>
      `#${rgb.map((part) => part.toString(16).padStart(2, '0')).join('')}`;
    const luminance = (rgb: number[]) =>
      rgb
        .map((part) => {
          const component = part / 255;
          return component <= 0.04045 ? component / 12.92 : ((component + 0.055) / 1.055) ** 2.4;
        })
        .reduce((sum, part, i) => sum + part * [0.2126, 0.7152, 0.0722][i]!, 0);
    const overlayColor = getComputedStyle(overlay).backgroundColor;
    const backgrounds = [
      getComputedStyle(document.body).backgroundColor,
      getComputedStyle(document.querySelector('[data-slot=card]') ?? document.body).backgroundColor,
    ];
    return backgrounds.map((background) => {
      const base = [getComputedStyle(document.body).backgroundColor, background];
      const plain = paint(base);
      const covered = paint([...base, overlayColor]);
      return {
        plain: hex(plain),
        covered: hex(covered),
        plainLuminance: luminance(plain),
        coveredLuminance: luminance(covered),
      };
    });
  });
  console.log(`${label} composited scrim/background + scrim/card: ${JSON.stringify(samples)}`);
  for (const sample of samples)
    expect(
      sample.coveredLuminance,
      `${label} scrim dims ${sample.plain} to ${sample.covered}`,
    ).toBeLessThan(sample.plainLuminance);
}

async function widths(page: Page, route: string): Promise<void> {
  const dimensions = await page.evaluate(() => ({
    html: document.documentElement.scrollWidth,
    body: document.body.scrollWidth,
    viewport: innerWidth,
  }));
  console.log(
    `${route} document html/body/viewport ${dimensions.html}/${dimensions.body}/${dimensions.viewport}`,
  );
  expect(dimensions.html).toBeLessThanOrEqual(dimensions.viewport);
  expect(dimensions.body).toBeLessThanOrEqual(dimensions.viewport);
}

async function snapshot(page: Page, label: string): Promise<void> {
  if (evidence) await page.screenshot({ path: `${evidence}/${label}.png`, fullPage: false });
}

async function tabTo(page: Page, element: Locator): Promise<void> {
  for (let i = 0; i < 120; i += 1) {
    if (await element.evaluate((node) => document.activeElement === node)) return;
    await page.keyboard.press('Tab');
  }
  throw new Error(`Keyboard Tab did not reach ${element}`);
}

for (const dark of [false, true]) {
  test(`activity category wraps at 320px ${dark ? 'dark' : 'light'}`, async ({
    page,
    seededApp,
  }) => {
    await page.setViewportSize({ width: 320, height: 844 });
    if (process.env.T0172_USE_BUILT === '1') {
      expect(existsSync(`${dist}/index.html`)).toBe(true);
      await page.route(`${seededApp.baseUrl}/`, async (route) => {
        const html = await readFile(`${dist}/index.html`, 'utf8');
        await route.fulfill({
          contentType: 'text/html',
          body: dark ? html.replace('<html ', '<html class="dark" ') : html,
        });
      });
      await page.route(`${seededApp.baseUrl}/assets/*`, (route) =>
        route.fulfill({
          path: `${dist}/assets/${basename(new URL(route.request().url()).pathname)}`,
        }),
      );
    } else if (dark) {
      await page.route(`${seededApp.baseUrl}/`, async (route) => {
        const response = await route.fetch();
        await route.fulfill({
          response,
          body: (await response.text()).replace('<html ', '<html class="dark" '),
        });
      });
    }
    await page.route('**/api/v1/activity?**', async (route) => {
      const response = await route.fetch();
      const original = (await response.json()) as ActivityPageResponse;
      await route.fulfill({
        response,
        json: {
          ...original,
          total: 1,
          offset: 0,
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
      });
    });
    await page.goto(`${seededApp.baseUrl}/#/activity`);
    await expect(page.getByRole('heading', { name: 'Activity', level: 1 })).toBeVisible();
    const category = page.locator('.activity-category-badge');
    const status = page.locator('.event-card [role=status]');
    await expect(category).toHaveText('Recommendation selection');
    await expect(status).toHaveText('Completed');
    const geometry = await category.evaluate((badge) => {
      const bounds = badge.getBoundingClientRect();
      const range = document.createRange();
      range.selectNodeContents(badge);
      const text = [...range.getClientRects()].map(({ left, right, top, bottom }) => ({
        left,
        right,
        top,
        bottom,
      }));
      const status = badge
        .closest('.event-card')!
        .querySelector('[role=status]')!
        .getBoundingClientRect();
      return {
        badge: { left: bounds.left, right: bounds.right, top: bounds.top, bottom: bounds.bottom },
        status: { left: status.left, right: status.right, top: status.top, bottom: status.bottom },
        text,
        dimensions: {
          clientWidth: badge.clientWidth,
          scrollWidth: badge.scrollWidth,
          clientHeight: badge.clientHeight,
          scrollHeight: badge.scrollHeight,
          whiteSpace: getComputedStyle(badge).whiteSpace,
          maxWidth: getComputedStyle(badge).maxWidth,
        },
        clipped: badge.scrollWidth > badge.clientWidth || badge.scrollHeight > badge.clientHeight,
      };
    });
    console.log(
      `activity category geometry ${dark ? 'dark' : 'light'} 320px ${JSON.stringify(geometry)}`,
    );
    expect(geometry.text.length).toBeGreaterThan(0);
    expect(geometry.clipped).toBe(false);
    expect(
      geometry.text.every(
        (rect) =>
          rect.left >= geometry.badge.left &&
          rect.right <= geometry.badge.right &&
          rect.top >= geometry.badge.top &&
          rect.bottom <= geometry.badge.bottom,
      ),
    ).toBe(true);
    expect(
      geometry.badge.left < geometry.status.right &&
        geometry.status.left < geometry.badge.right &&
        geometry.badge.top < geometry.status.bottom &&
        geometry.status.top < geometry.badge.bottom,
    ).toBe(false);
    await widths(page, '/#/activity 320px');
    await snapshot(page, `activity-${dark ? 'dark' : 'light'}-320x844`);
  });
}

for (const dark of [false, true])
  for (const [width, height] of [
    [1440, 1000],
    [390, 844],
  ] as const) {
    const palette = dark ? 'forced-dark' : 'default-light';
    const label = `${palette}-${width}x${height}`;
    test(label, async ({ page, seededApp }) => {
      await page.setViewportSize({ width, height });
      if (process.env.T0172_USE_BUILT === '1') {
        expect(existsSync(`${dist}/index.html`)).toBe(true);
        await page.route(`${seededApp.baseUrl}/`, async (route) => {
          const html = await readFile(`${dist}/index.html`, 'utf8');
          await route.fulfill({
            contentType: 'text/html',
            body: dark ? html.replace('<html ', '<html class="dark" ') : html,
          });
        });
        await page.route(`${seededApp.baseUrl}/assets/*`, (route) =>
          route.fulfill({
            path: `${dist}/assets/${basename(new URL(route.request().url()).pathname)}`,
          }),
        );
      } else if (dark) {
        await page.route(`${seededApp.baseUrl}/`, async (route) => {
          const response = await route.fetch();
          await route.fulfill({
            response,
            body: (await response.text()).replace('<html ', '<html class="dark" '),
          });
        });
      }
      console.log(
        `${label} assets=${process.env.T0172_USE_BUILT === '1' ? 'built' : 'Vite dev'} fixture-backed`,
      );

      const signedValues = [
        '-0.00000000000000000001',
        '0.00000000000000000001',
        '-0.00',
        'invalid',
      ] as const;
      await page.route('**/api/v1/lots?**', async (route) => {
        const response = await route.fetch();
        const original = (await response.json()) as LotPageResponse;
        const seed = original.items[0];
        if (!seed) throw new Error('No seeded lot for the styling fixture');
        await route.fulfill({
          response,
          json: {
            ...original,
            total: 4,
            items: signedValues.map((value, index) => ({
              ...seed,
              broker_lot_id: `fixture-sign-${index}`,
              term: index % 2 === 0 ? 'ST' : 'LT',
              unrealized_pl_usd: value,
            })),
          } satisfies LotPageResponse,
        });
      });
      await page.goto(`${seededApp.baseUrl}/#/lots`);
      await expect(page.locator('.tax-lot-table tbody tr')).toHaveCount(4);
      await expect(page.getByRole('heading', { name: 'Tax Lots', level: 1 })).toBeVisible();
      expect(await page.evaluate(() => document.documentElement.classList.contains('dark'))).toBe(
        dark,
      );
      const tones = ['text-negative', 'text-positive', 'text-foreground', 'text-foreground'];
      for (let index = 0; index < signedValues.length; index += 1) {
        const row = page.locator('.tax-lot-table tbody tr').nth(index);
        const amount = row
          .locator('td')
          .filter({ hasText: /Financial review|Loss opportunity|Appreciated-lot|No unrealized/ })
          .locator('span')
          .first();
        await expect(amount).toHaveClass(new RegExp(tones[index]!));
        await expect(amount).toContainText(formatUsd(signedValues[index]!));
        await contrast(`/#/lots ${tones[index]} ${label}`, amount);
      }
      await contrast(
        `/#/lots source caption ${label}`,
        page.locator('.tax-lot-table tbody tr').first().locator('.text-muted-foreground').first(),
      );
      await contrast(
        `/#/lots ST holding term ${label}`,
        page.locator('.tax-lot-table [data-slot=badge]').first(),
      );
      const terms = page.locator('.tax-lot-table tbody tr [data-slot=badge]');
      await expect(terms.nth(0)).toHaveText('ST');
      await expect(terms.nth(0)).toHaveAttribute('data-variant', 'info');
      await expect(terms.nth(1)).toHaveText('LT');
      await expect(terms.nth(1)).toHaveAttribute('data-variant', 'outline');
      await contrast(`/#/lots LT holding term ${label}`, terms.nth(1));
      const lotsFrame = page.getByRole('region', { name: /Tax lots for/ }).first();
      await tabTo(page, lotsFrame);
      await contrast(`/#/lots table focus ${label}`, lotsFrame, 'outline');
      const edges = await lotsFrame.evaluate((node) => {
        const frame = node.getBoundingClientRect();
        const card = node.closest('.security-card')!.getBoundingClientRect();
        const padding =
          parseFloat(getComputedStyle(node).outlineWidth) +
          parseFloat(getComputedStyle(node).outlineOffset);
        return {
          top: frame.top - padding >= card.top,
          left: frame.left - padding >= card.left,
          right: frame.right + padding <= card.right,
          bottom: frame.bottom + padding <= card.bottom,
          width: node.clientWidth,
          scroll: node.scrollWidth,
        };
      });
      console.log(
        `/#/lots ${label} focus visible top/left/right/bottom ${edges.top}/${edges.left}/${edges.right}/${edges.bottom}; frame client/scroll ${edges.width}/${edges.scroll}`,
      );
      expect(edges).toMatchObject({ top: true, left: true, right: true, bottom: true });
      if (edges.scroll > edges.width) {
        await page.keyboard.press('ArrowRight');
        await expect.poll(() => lotsFrame.evaluate((node) => node.scrollLeft)).toBeGreaterThan(0);
      }
      await widths(page, '/#/lots');
      await snapshot(page, `${label}-lots`);

      const restriction = {
        run_id: null,
        ticker: 'VTI',
        trigger: 'loss_sale',
        loss_sale_date: '2026-01-10',
        source: 'fixture',
        next_eligible_purchase_date: '2026-02-09',
        validation: 'not_live_validated',
      };
      await page.route('**/api/v1/wash-sales', async (route) => {
        const response = await route.fetch();
        const original = (await response.json()) as WashSalesResponse;
        await route.fulfill({
          response,
          json: {
            ...original,
            current_restrictions: [restriction],
            proposed_restrictions: [
              { ...restriction, ticker: 'ITOT', trigger: 'proposed_loss_sale' },
            ],
            warnings: ['Fixture coverage is incomplete'],
          } satisfies WashSalesResponse,
        });
      });
      await page.goto(`${seededApp.baseUrl}/#/wash-sales`);
      await expect(page.getByRole('heading', { name: 'Wash Sales', level: 1 })).toBeVisible();
      const restrictions = page.getByRole('region', { name: 'Wash-sale purchase restrictions' });
      await expect(restrictions.getByRole('row')).toHaveCount(3);
      await expect(restrictions.getByText('Current', { exact: true })).toBeVisible();
      await expect(restrictions.getByText('Proposed', { exact: true })).toBeVisible();
      await contrast(
        `/#/wash-sales restriction warning ${label}`,
        restrictions.locator('[data-slot=badge]').first(),
      );
      await contrast(
        `/#/wash-sales coverage warning ${label}`,
        page
          .getByRole('status', { name: 'Wash-sale coverage limitations' })
          .locator('[data-slot=alert-description]'),
      );
      await tabTo(page, restrictions);
      await contrast(`/#/wash-sales table focus ${label}`, restrictions, 'outline');
      if (width === 390) {
        await page.keyboard.press('ArrowRight');
        await expect
          .poll(() => restrictions.evaluate((node) => node.scrollLeft))
          .toBeGreaterThan(0);
      }
      await expect(
        page.getByRole('heading', { name: 'Acquisition and transaction history' }),
      ).toBeVisible();
      const history = page.getByRole('region', { name: 'Wash-sale transaction history' });
      if (await history.count()) {
        await tabTo(page, history);
        await contrast(`/#/wash-sales history focus ${label}`, history, 'outline');
        console.log(
          `/#/wash-sales ${label} seeded transaction history table present, client/scroll ${await history.evaluate((node) => `${node.clientWidth}/${node.scrollWidth}`)}`,
        );
        await contrast(
          `/#/wash-sales historical kind ${label}`,
          history.locator('[data-slot=badge]').first(),
        );
      } else {
        await expect(page.getByText('The API returned no transaction-history rows.')).toBeVisible();
        console.log(`/#/wash-sales ${label} seeded transaction history explicitly empty`);
      }
      await widths(page, '/#/wash-sales');
      await snapshot(page, `${label}-wash`);

      await page.route('**/api/v1/activity?**', async (route) => {
        const response = await route.fetch();
        const original = (await response.json()) as ActivityPageResponse;
        await route.fulfill({
          response,
          json: {
            ...original,
            total: 3,
            items: ['complete', 'pending', 'failed'].map((status, index) => ({
              id: `fixture-event-${index}`,
              created_at: '2026-01-01T00:00:00Z',
              event_type: 'policy_saved',
              status,
              correlation_id: `fixture-${index}`,
              details: { message: 'Fixture-only event' },
            })),
          } satisfies ActivityPageResponse,
        });
      });
      await page.goto(`${seededApp.baseUrl}/#/activity`);
      await expect(page.getByRole('heading', { name: 'Activity', level: 1 })).toBeVisible();
      const events = page.locator('.event-card');
      await expect(events).toHaveCount(3);
      for (const [index, variant] of ['positive', 'info', 'destructive'].entries()) {
        const badge = events.nth(index).getByRole('status');
        await expect(badge).toHaveAttribute('data-variant', variant);
        await contrast(`/#/activity ${variant} ${label}`, badge);
      }
      await events
        .last()
        .getByText('Event details, including any returned error information')
        .click();
      await expect(events.last().locator('pre')).toContainText('Fixture-only event');
      await contrast(`/#/activity detail ${label}`, events.last().locator('pre'));
      const activitySelect = page.getByRole('combobox', { name: 'Quick category selection' });
      await tabTo(page, activitySelect);
      await contrast(`/#/activity control border ${label}`, activitySelect, 'border');
      await contrast(`/#/activity control focus ${label}`, activitySelect, 'outline');
      await widths(page, '/#/activity');
      await snapshot(page, `${label}-activity`);

      await page.goto(`${seededApp.baseUrl}/#/policy`);
      await expect(
        page.getByRole('heading', { name: 'Allocation Policy', level: 1 }),
      ).toBeVisible();
      await expect(page.getByText('Currently wash-sale restricted').first()).toBeVisible();
      await contrast(
        `/#/policy restricted ${label}`,
        page.getByText('Currently wash-sale restricted').first(),
      );
      const tax = page.getByRole('textbox', { name: 'Target retained net loss (USD)' });
      await tax.fill('');
      await tax.blur();
      await expect(
        page
          .locator('[data-policy-tax-settings-root]')
          .getByText(/retained net loss target is required/),
      ).toBeVisible();
      await contrast(
        `/#/policy validation ${label}`,
        page.locator('[data-policy-tax-settings-root] [data-slot=field-error]').first(),
      );
      await tabTo(page, tax);
      const taxGroup = tax.locator('xpath=ancestor::*[@data-slot="input-group"]');
      await contrast(`/#/policy invalid control border ${label}`, taxGroup, 'border');
      await contrast(`/#/policy invalid control focus ${label}`, taxGroup, 'outline');
      const advanced = page.getByRole('button', { name: 'Advanced Optimizer Settings' });
      await expect(advanced).toHaveAttribute('aria-expanded', 'false');
      await advanced.click();
      await expect(advanced).toHaveAttribute('aria-expanded', 'true');
      await expect(page.getByRole('textbox', { name: 'Minimum TLH loss (%)' })).toBeVisible();
      const editorTrigger = page.getByRole('button', { name: /Edit replacement ETFs for/ }).first();
      await editorTrigger.click();
      const dialog = page.getByRole('dialog', { name: /Replacement ETFs for/ });
      await expect(dialog).toBeVisible();
      const overlay = page.locator('.bg-overlay-scrim\\/50').first();
      await expect(overlay).toBeVisible();
      console.log(
        `/#/policy replacement overlay ${label} computed ${await overlay.evaluate((node) => getComputedStyle(node).backgroundColor)} (50% scrim over page)`,
      );
      await overlayComposite(`/#/policy replacement ${label}`, overlay);
      await contrast(
        `/#/policy dialog title ${label}`,
        dialog.getByRole('heading', { name: /Replacement ETFs for/ }),
      );
      await expect(dialog.getByRole('textbox', { name: /ETF ticker for/ })).toBeFocused();
      await widths(page, '/#/policy dialog');
      await snapshot(page, `${label}-policy-dialog`);
      await page.keyboard.press('Escape');
      await expect(dialog).toBeHidden();
      await expect(editorTrigger).toBeFocused();
      await snapshot(page, `${label}-policy`);
      await widths(page, '/#/policy');

      await page.goto(`${seededApp.baseUrl}/`);
      if (width === 390) {
        const trigger = page.locator('[data-sidebar=trigger]');
        await trigger.focus();
        await page.keyboard.press('Enter');
        const nav = page.getByRole('navigation', { name: 'Primary navigation' });
        await expect(nav).toBeVisible();
        const sheetOverlay = page.locator('[data-slot=sheet-overlay]');
        await expect(sheetOverlay).toBeVisible();
        console.log(
          `shared mobile sheet ${label} computed ${await sheetOverlay.evaluate((node) => getComputedStyle(node).backgroundColor)} blur ${await sheetOverlay.evaluate((node) => getComputedStyle(node).backdropFilter)} (10% scrim)`,
        );
        await overlayComposite(`/#/ mobile sheet ${label}`, sheetOverlay);
        await contrast(
          `/#/ mobile sheet nav ${label}`,
          nav.getByRole('link', { name: /Tax Lots/ }),
        );
        await widths(page, '/#/ mobile sheet');
        await snapshot(page, `${label}-sheet`);
        await page.keyboard.press('Escape');
        if ((await trigger.getAttribute('aria-expanded')) === 'true')
          await page.keyboard.press('Escape');
        await expect(nav).toBeHidden();
        await expect(trigger).toBeFocused();
      }
      await page.getByRole('button', { name: 'Sync portfolio' }).click();
      await expect(page.getByRole('button', { name: 'Run Optimizer' })).toBeEnabled();
      await page.getByRole('button', { name: 'Run Optimizer' }).click();
      const reviewTrigger = page.getByRole('button', { name: /Review Trades/ });
      await expect(reviewTrigger).toBeEnabled();
      await reviewTrigger.click();
      const review = page.getByRole('dialog', { name: 'Review selected trade orders' });
      await expect(review).toBeVisible();
      const reviewOverlay = page.locator('.bg-overlay-scrim\\/50').first();
      await expect(reviewOverlay).toBeVisible();
      console.log(
        `shared ReviewTradesModal dialog ${label} computed ${await reviewOverlay.evaluate((node) => getComputedStyle(node).backgroundColor)} (50% scrim)`,
      );
      await overlayComposite(`/#/ shared review ${label}`, reviewOverlay);
      await contrast(
        `/#/ shared review dialog title ${label}`,
        review.getByRole('heading', { name: 'Review selected trade orders' }),
      );
      await expect(
        review.getByRole('heading', { name: 'Review selected trade orders' }),
      ).toBeFocused();
      await widths(page, '/#/ shared dialog');
      await snapshot(page, `${label}-review-dialog`);
      await page.keyboard.press('Escape');
      await expect(review).toBeHidden();
      await expect(reviewTrigger).toBeFocused();
    });
  }
