import { createSSRApp, h } from 'vue';
import { renderToString } from '@vue/server-renderer';
import { describe, expect, it } from 'vitest';

import ApiActionError from './ApiActionError.vue';
import { ApiError } from '@/services/api';

describe('ApiActionError', () => {
  it('presents wash-sale load failures as an accessible alert with the API reason', async () => {
    const html = await renderToString(
      createSSRApp({
        render: () =>
          h(ApiActionError, {
            error: new ApiError(
              'wash_sales_unavailable',
              'Wash-sale data unavailable',
              {},
              'fixture-correlation',
              503,
            ),
            title: 'Wash-sale data could not be loaded',
          }),
      }),
    );

    expect(html).toContain('role="alert"');
    expect(html).toContain('aria-live="assertive"');
    expect(html).toContain('Wash-sale data could not be loaded');
    expect(html).toContain('wash_sales_unavailable');
    expect(html).toContain('Wash-sale data unavailable');
    expect(html).toContain('fixture-correlation');
  });
});
