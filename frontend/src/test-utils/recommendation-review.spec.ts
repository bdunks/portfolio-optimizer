import { renderToString } from '@vue/server-renderer';
import { createSSRApp } from 'vue';
import { expect, it } from 'vitest';
import RecommendationsPage from '@/pages/RecommendationsPage.vue';
import { prepareRecommendationReview } from './recommendation-review-workspace';

async function render(...args: Parameters<typeof prepareRecommendationReview>) {
  const { pinia, router } = await prepareRecommendationReview(...args);
  const html = await renderToString(createSSRApp(RecommendationsPage).use(pinia).use(router));
  return html.replaceAll(/<!--[^>]*-->/g, '');
}

it.each([
  ['orders-20', 19, 92, '#17 · SELL QXAQ', '$995.00', '−$199.00', 7],
  ['full-portfolio', 46, 155, '#44 · SELL QXBR', '$1,640.00', '−$328.00', 15],
] as const)(
  'renders the confirmed %s review at scale',
  async (example, orders, lots, lastSell, stockReduction, loss, exits) => {
    const html = await render(example);
    expect(html).toContain('Current API-confirmed plan');
    expect(html).toContain(example === 'orders-20' ? '20-order maximum' : 'Full portfolio');
    expect(html).toContain(
      `${stockReduction} proposed reduction in individual stocks, with no projected gross gains.</h2>`,
    );
    expect(html).toContain(`${exits} positions would fully close.`);
    expect(html).toMatch(/Verify settlement before using sale proceeds to fund\s+2\s+purchases\./);
    expect(html).toMatch(
      new RegExp(
        `Proposed orders</dt><dd[^>]*>${example === 'orders-20' ? '19 of 20' : '46'}</dd>`,
      ),
    );
    expect(html).toContain(`>${loss}</dd>`);
    expect(html).toMatch(/Estimated tax benefit \(modeled\)<\/dt><dd[^>]*>\$0\.00<\/dd>/);
    expect(html).toContain('Strongest loss-first / Funded no-gain / Confirmed basket');
    expect(html).toContain(`${orders} orders · ${orders - 2} SELL · 2 BUY · ${lots} SELL lots`);
    const sequence = [
      ...html.matchAll(/class="order-side"[^>]*>[^<]*<span[^>]*>#(\d+)<\/span>\s*(?:BUY|SELL)/g),
    ].map(([, number]) => Number(number));
    expect(sequence).toEqual(Array.from({ length: orders }, (_, index) => index + 1));
    expect(html).toMatch(
      /aria-expanded="false"[^>]*aria-label="Show 13 SELL lots for QXAA \(#1\)"/,
    );
    expect(html).not.toContain('QXAA SELL lots for order #1');
    const fundingLists = [
      ...html.matchAll(/<summary[^>]*>Depends on (\d+) sales<\/summary>\s*<ul[^>]*>(.*?)<\/ul>/g),
    ];
    expect(fundingLists).toHaveLength(2);
    for (const [, count, list] of fundingLists) {
      expect(Number(count)).toBe(orders - 2);
      expect(list!.match(/#\d+ · SELL QX[A-Z]{2}/g)).toHaveLength(orders - 2);
      expect(list).toContain('#1 · SELL QXAA');
      expect(list).toContain(lastSell);
    }
    expect(html).toContain(lastSell);
    expect(html.match(/IVV comparison unavailable\. For a future plan/g)).toHaveLength(1);
    expect(html).not.toContain('Direct-stock comparison unavailable for this run.');
    expect(html.match(/This plan passed validation\./g) ?? []).toHaveLength(
      example === 'full-portfolio' ? 1 : 0,
    );
    if (example === 'full-portfolio') {
      expect(html).toContain('This plan passed validation.');
      expect(html).toContain('so a better plan may exist');
      expect(html).not.toContain('Confirmed best-found basket ready');
      expect(html).toMatch(
        /Strongest loss-first[\s\S]*?46 \/ 155[\s\S]*?Funded no-gain[\s\S]*?46 \/ 155/,
      );
      const comparisons = [...html.matchAll(/<table\b[^>]*>[\s\S]*?<\/table>/g)].map(
        ([table]) => table,
      );
      for (const caption of ['Basket comparison', 'Original basket comparison']) {
        const table = comparisons.find((fragment) => fragment.includes(`>${caption}</caption>`));
        expect(table).toMatch(/scope="col"[^>]*>Total modeled tax benefit<\/th>/);
        expect(table).toMatch(
          /<span aria-hidden="true"[^>]*>Total modeled tax benefit<\/span>\s*\$0\.00/,
        );
      }
    }
  },
);

it('renders two selectable groups with a shared purchase and distinct wash evidence', async () => {
  const html = await render('shared-buy');
  expect(html).toContain('3 orders · 2 SELL · 1 BUY · 3 SELL lots');
  expect(html).not.toContain('Start trade checklist');
  expect(html).not.toContain('role="checkbox"');
  expect(html.match(/>#3<\/span>\s*BUY<\/span>\s*<strong[^>]*>QXFU</g)).toHaveLength(1);
  const orders = html.split('aria-labelledby="orders-title"')[1]?.split('</section>')[0];
  expect(orders).toMatch(/<button[^>]*id="adjust-plan"[^>]*>\s*Adjust plan\s*<\/button>/);
  expect(orders).toContain('Shared by group priorities: 1, 2');
  expect(orders).not.toMatch(/review-[12]/);
  expect(html.match(/<summary[^>]*>Depends on 2 sales<\/summary>/g)).toHaveLength(1);
  expect(html).toMatch(/Depends on 2 sales[\s\S]*?#1 · SELL QXAA[\s\S]*?#2 · SELL QXAB/);
  expect(html).toContain('2026-07-06 through 2026-07-10');
  expect(html.match(/QXAA loss SELL/g)).toHaveLength(1);
  expect(html.match(/QXFU BUY/g)).toHaveLength(2);
  expect(html).not.toContain('QXAB loss SELL');
});

it('renders the full-portfolio fixture as a read-only saved plan with one export trigger', async () => {
  const html = await render('full-portfolio', 'saved');
  expect(html).toContain('Historical saved run');
  expect(html).toContain('46 orders · 44 SELL · 2 BUY · 155 SELL lots');
  expect(html).toMatch(/<button\b[^>]*aria-haspopup="menu"[^>]*>\s*Export\s*</);
  expect(html).not.toContain('Export CSV');
  expect(html).not.toContain('Export JSON');
  expect(html).toContain('Revision 1');
  expect(html).toMatch(/<button[^>]*aria-pressed="true"[^>]*>\s*20 orders\s*<\/button>/);
  expect(html).toMatch(/<button[^>]*aria-pressed="false"[^>]*>\s*Full portfolio\s*<\/button>/);
  expect(html).not.toContain('Adjust plan');
});
