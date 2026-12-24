import { createSSRApp } from 'vue';
import { renderToString } from '@vue/server-renderer';
import { expect, it } from 'vitest';
import type { EditableSleeve } from '@/pages/policy-form';
import PolicyReplacementSetsEditor from './PolicyReplacementSetsEditor.vue';

it.each([
  ['2027-01-08', /Do not buy through <time datetime="2027-01-07"[^>]*>2027-01-07<\/time>/],
  ['2027-01-10', 'Loss sale date: 2026-12-08. Reported next eligible date: 2027-01-10.'],
])('scopes the supplied restriction dates (%s) to the ranked ticker', async (next, expected) => {
  const sleeve: EditableSleeve = {
    sleeve_key: 'us',
    display_name: 'US equities',
    sort_order: 0,
    target_pct: '100',
    drift_band_pp: '2',
    is_cash_sleeve: false,
    is_direct_index_container: true,
    etfs: ['VTI', 'ITOT'],
  };
  const html = await renderToString(
    createSSRApp(PolicyReplacementSetsEditor, {
      sleeve,
      sleeves: [sleeve],
      issues: [],
      washRestrictions: [
        {
          ticker: ' itot ',
          trigger: 'synthetic loss sale',
          source: 'fixture',
          validation: 'fixture',
          loss_sale_date: '2026-12-08',
          next_eligible_purchase_date: next,
        },
      ],
    }),
  );
  const [vti, itot] = Array.from(html.matchAll(/<li\b[^>]*>([\s\S]*?)<\/li>/g), ([, row]) => row);
  expect(vti).toContain('Rank 1: ');
  expect(vti).not.toContain('restricted');
  expect(itot).toContain('Rank 2: ');
  expect(itot).toContain('ITOT restricted.');
  if (typeof expected === 'string') {
    expect(itot).toContain(expected);
    expect(itot).not.toContain('Do not buy through');
  } else {
    expect(itot).toMatch(expected);
    expect(itot).toMatch(/Eligible again <time datetime="2027-01-08"[^>]*>2027-01-08<\/time>/);
  }
});
