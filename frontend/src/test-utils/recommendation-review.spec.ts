import { renderToString } from '@vue/server-renderer';
import { createSSRApp } from 'vue';
import { expect, it } from 'vitest';
import RecommendationsPage from '@/pages/RecommendationsPage.vue';
import { prepareRecommendationReview } from './recommendation-review-workspace';

it('lists every sale funding both purchases beyond the 20-order limit', async () => {
  const { pinia, router } = await prepareRecommendationReview('full-portfolio');
  const html = await renderToString(createSSRApp(RecommendationsPage).use(pinia).use(router));
  const purchases = html.split(/Depends on 44 sales/).slice(1);
  expect(purchases).toHaveLength(2);
  for (const purchase of purchases) {
    const sales = purchase.match(/#\d+ · SELL QX[A-Z]{2}/g);
    expect(new Set(sales).size).toBe(44);
  }
});
