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

  it('keeps a recommendation error actionable with the original diagnosis in details', async () => {
    const html = await renderToString(
      createSSRApp({
        render: () =>
          h(ApiActionError, {
            title: 'Saved run could not be opened',
            recovery: 'Return to Activity to check whether the saved plan is still listed.',
            error: new ApiError(
              'optimizer_run_not_found',
              'Run not found',
              null,
              'fixture-run-error',
              404,
            ),
          }),
      }),
    );
    expect(html).toContain('role="alert"');
    const [alert, technical] = html.split('<details');
    expect(alert).toContain('Saved run could not be opened');
    expect(alert).toContain('Return to Activity');
    expect(alert).not.toContain('optimizer_run_not_found');
    expect(alert).not.toContain('fixture-run-error');
    expect(technical).toContain('Request technical details');
    expect(technical).toContain('optimizer_run_not_found');
    expect(technical).toContain('Run not found');
    expect(technical).toContain('fixture-run-error');
  });
});
