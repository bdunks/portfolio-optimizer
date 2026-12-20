import { describe, expect, it, vi } from 'vitest';
import { ApiError, createApiClient } from './api';

function jsonResponse(value: unknown, status = 200, headers: HeadersInit = {}): Response {
  return new Response(JSON.stringify(value), {
    status,
    headers: { 'Content-Type': 'application/json', ...headers },
  });
}

function bodyJson(init?: RequestInit): unknown {
  if (typeof init?.body !== 'string') throw new Error('Expected a serialized JSON request body');
  return JSON.parse(init.body) as unknown;
}

describe('typed local API transport', () => {
  it('encodes IDs and omits empty filters while preserving false and zero', async () => {
    const fetcher = vi.fn<typeof fetch>(() => Promise.resolve(jsonResponse({ run_id: 'ignored' })));
    const client = createApiClient(fetcher);

    await client.getRecommendations('run/with space');
    await client.getLots({ ticker: '', term: null, fractional: false, offset: 0, limit: 50 });

    expect(fetcher.mock.calls[0]?.[0]).toBe(
      '/api/v1/optimizer/runs/run%2Fwith%20space/recommendations',
    );
    expect(fetcher.mock.calls[0]?.[1]).toMatchObject({
      credentials: 'omit',
      mode: 'same-origin',
      redirect: 'error',
    });
    expect(fetcher.mock.calls[1]?.[0]).toBe('/api/v1/lots?fractional=false&offset=0&limit=50');
  });

  it('sends the UUID, mode and explicit empty selection with no deadline', async () => {
    const request_id = 'b29693c1-8aba-4f6a-b899-322eaf8c0f49';
    const status_url = `/api/v1/optimizer/operations/${request_id}`;
    const fetcher = vi.fn<typeof fetch>(() =>
      Promise.resolve(jsonResponse({ operation_id: request_id, status_url }, 202)),
    );
    const client = createApiClient(fetcher);

    await expect(client.createRun({ request_id, mode: 'full_portfolio' })).resolves.toEqual({
      operation_id: request_id,
      status_url,
    });
    await client.recalculateSelection('run/1', {
      request_id,
      selected_group_ids: [],
      basket_revision: 2,
    });
    await client.getOptimizerOperation(request_id);
    await client.cancelOptimizerOperation(request_id);
    await client.getRecommendations('run/1', 3);

    expect(bodyJson(fetcher.mock.calls[0]?.[1])).toEqual({ request_id, mode: 'full_portfolio' });
    expect(bodyJson(fetcher.mock.calls[1]?.[1])).toEqual({
      request_id,
      selected_group_ids: [],
      basket_revision: 2,
    });
    expect(fetcher.mock.calls.map(([url, init]) => [url, init?.method])).toEqual([
      ['/api/v1/optimizer/runs', 'POST'],
      ['/api/v1/optimizer/runs/run%2F1/selection', 'POST'],
      [status_url, 'GET'],
      [`${status_url}/cancel`, 'POST'],
      ['/api/v1/optimizer/runs/run%2F1/recommendations?basket_revision=3', 'GET'],
    ]);
  });

  it('surfaces backend error details and correlation IDs', async () => {
    const client = createApiClient(
      vi.fn<typeof fetch>(() =>
        Promise.resolve(
          jsonResponse(
            {
              code: 'policy_invalid',
              message: 'Targets must sum exactly to 100%',
              details: [{ code: 'target_sum', message: 'Sum is 99.9%' }],
              correlation_id: 'corr-123',
            },
            422,
          ),
        ),
      ),
    );

    await expect(client.getPolicy()).rejects.toMatchObject({
      name: 'ApiError',
      code: 'policy_invalid',
      message: 'Targets must sum exactly to 100%',
      correlationId: 'corr-123',
      status: 422,
    });
  });

  it('fails clearly for network and invalid JSON responses', async () => {
    const networkClient = createApiClient(
      vi.fn<typeof fetch>(() => Promise.reject(new TypeError('offline'))),
    );
    const invalidJsonClient = createApiClient(
      vi.fn<typeof fetch>(() =>
        Promise.resolve(new Response('<html>not json</html>', { status: 200 })),
      ),
    );

    await expect(networkClient.getHealth()).rejects.toMatchObject({
      code: 'network_error',
      message: expect.stringContaining('Unable to reach the local API'),
    });
    await expect(invalidJsonClient.getHealth()).rejects.toMatchObject({
      code: 'invalid_json',
      message: expect.stringContaining('invalid JSON'),
    });
  });

  it('returns typed exports as blobs with safe filenames', async () => {
    const fetcher = vi.fn<typeof fetch>((_input, init) => {
      if (init?.method !== 'GET') return Promise.reject(new Error('unexpected method'));
      return Promise.resolve(
        new Response('run_id,record_type\nrun_1,metadata\n', {
          status: 200,
          headers: {
            'Content-Type': 'text/csv; charset=utf-8',
            'Content-Disposition': 'attachment; filename="../../unsafe.csv"',
          },
        }),
      );
    });
    const client = createApiClient(fetcher);

    const exported = await client.exportRun('run/1', 2, 'csv');

    expect(fetcher.mock.calls[0]?.[0]).toBe(
      '/api/v1/optimizer/runs/run%2F1/export?format=csv&basket_revision=2',
    );
    expect(exported.filename).toBe('optimizer-run-run_1.csv');
    expect(exported.contentType).toContain('text/csv');
    expect(await exported.blob.text()).toContain('run_id,record_type');
    expect(exported.json).toBeUndefined();
  });

  it('does not convert API failures into empty data', async () => {
    const client = createApiClient(
      vi.fn<typeof fetch>(() => Promise.resolve(jsonResponse({ message: 'bad response' }, 503))),
    );
    await expect(client.getPortfolio()).rejects.toBeInstanceOf(ApiError);
  });

  it('returns the generated policy envelopes with only a validated quoted UUID ETag token', async () => {
    const policyResponse = {
      policy: null,
      defaults: {
        settings: {
          short_term_tax_rate: null,
          us_etf_target_pct: '100',
          long_term_tax_rate: null,
          st_loss_carryforward_usd: '0',
          lt_loss_carryforward_usd: '0',
          ytd_realized_st_usd: '0',
          ytd_realized_lt_usd: '0',
          target_retained_net_loss_usd: '3000.00',
          min_tlh_loss_pct: '3.0',
          min_tlh_loss_usd: '100.00',
          gain_budget_usd: null,
          max_incremental_tax_cost_usd: null,
          max_sell_tickers_per_batch: 10,
          max_sell_lots_per_batch: 20,
          max_total_orders_per_batch: 12,
          objective_band_weight: '1.0',
          objective_allocation_weight: '1.0',
          objective_tax_weight: '1.0',
          objective_cleanup_weight: '1.0',
        },
        sleeves: [],
        allowed_securities: [],
      },
    };
    const token = '8d8064d4-dbd1-4b91-936f-c7ac327658db';
    const fetcher = vi.fn<typeof fetch>(() =>
      Promise.resolve(jsonResponse(policyResponse, 200, { ETag: `"${token}"` })),
    );
    const client = createApiClient(fetcher);
    const result = await client.getPolicy();
    expect(result).toEqual({ ...policyResponse, policyToken: token });
    expect(fetcher.mock.calls[0]?.[0]).toBe('/api/v1/policy');
    expect(fetcher.mock.calls[0]?.[1]?.method).toBe('GET');

    const malformed = createApiClient(
      vi.fn<typeof fetch>(() =>
        Promise.resolve(jsonResponse(policyResponse, 200, { ETag: 'W/"' + token + '"' })),
      ),
    );
    await expect(malformed.getPolicy()).resolves.toMatchObject({ policyToken: null });
    const payload = {
      settings: policyResponse.defaults.settings,
      sleeves: [],
      allowed_securities: [],
    };
    const saveFetcher = vi.fn<typeof fetch>(() =>
      Promise.resolve(
        jsonResponse({ policy: policyResponse.defaults }, 200, { ETag: `"${token}"` }),
      ),
    );
    const saved = await createApiClient(saveFetcher).savePolicy(payload);
    expect(saved).toEqual({ policy: policyResponse.defaults, policyToken: token });
    expect(saveFetcher.mock.calls[0]?.[1]?.method).toBe('PUT');
    expect(bodyJson(saveFetcher.mock.calls[0]?.[1])).toEqual(payload);
  });
  it('uses only local E*TRADE OAuth endpoints and submits the one-time verifier', async () => {
    const unauthenticated = {
      status: 'unauthenticated',
      available: true,
      authenticated: false,
      account_id_key: null,
      phase: 3,
      message: 'Ready for authorization',
    };
    const pending = { ...unauthenticated, status: 'pending', message: 'Authorization pending' };
    const authenticated = { ...unauthenticated, status: 'authenticated', authenticated: true };
    const authorizeUrl =
      'https://us.etrade.com/e/t/etws/authorize?key=synthetic-key&token=request-token';
    const fetcher = vi
      .fn<typeof fetch>()
      .mockResolvedValueOnce(jsonResponse(unauthenticated))
      .mockResolvedValueOnce(jsonResponse({ authorize_url: authorizeUrl }))
      .mockResolvedValueOnce(jsonResponse(pending))
      .mockResolvedValueOnce(jsonResponse(authenticated));
    const client = createApiClient(fetcher);

    await client.getEtradeAuthStatus();
    expect(await client.startEtradeAuth()).toEqual({ authorize_url: authorizeUrl });
    await client.getEtradeAuthStatus();
    await client.verifyEtradeAuth('123456');

    expect(fetcher.mock.calls.map(([url, init]) => [url, init?.method])).toEqual([
      ['/api/v1/auth/etrade/status', 'GET'],
      ['/api/v1/auth/etrade/start', 'POST'],
      ['/api/v1/auth/etrade/status', 'GET'],
      ['/api/v1/auth/etrade/verify', 'POST'],
    ]);
    expect(bodyJson(fetcher.mock.calls[3]?.[1])).toEqual({ verifier: '123456' });
    expect(fetcher.mock.calls[3]?.[1]).toMatchObject({
      credentials: 'omit',
      mode: 'same-origin',
      redirect: 'error',
    });
  });
  it('deletes all activity without filters or a request body', async () => {
    const fetcher = vi.fn<typeof fetch>(() => Promise.resolve(new Response(null, { status: 204 })));
    const client = createApiClient(fetcher);

    await client.deleteActivity();

    expect(fetcher.mock.calls[0]?.[0]).toBe('/api/v1/activity');
    expect(fetcher.mock.calls[0]?.[1]).toMatchObject({ method: 'DELETE' });
    expect(fetcher.mock.calls[0]?.[1]?.body).toBeUndefined();
  });
});
