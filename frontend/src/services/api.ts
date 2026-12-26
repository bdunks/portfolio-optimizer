import type {
  ActivityPageResponse,
  ExposureCacheTickerResponse,
  EtradeAuthStartResponse,
  EtradeAuthStatusResponse,
  EtradeAuthVerifyInput,
  ApiOperationName,
  ApiQuery,
  ApiRequest,
  ApiSuccessResponse,
  ErrorEnvelope,
  HealthResponse,
  LotPageResponse,
  OptimizerExportJSONResponse,
  OperationAccepted,
  FundingCheckResponse,
  OrderActivityResponse,
  PositionCheckResponse,
  OrderCheckResponse,
  OptimizerRecommendationsResponse,
  OptimizerRunInput,
  OptimizerSelectionInput,
  PolicyResponse,
  PolicySaveResponse,
  PolicyUpdateInput,
  PortfolioNotSyncedResponse,
  PortfolioReadyResponse,
  TransitionStartInput,
  TransitionEstimatePreviewInput,
  TransitionEstimateConfirmationInput,
  WashSalesResponse,
  JSONValue,
} from '../types/api';

export type PortfolioResponse = PortfolioNotSyncedResponse | PortfolioReadyResponse;
export type LotQuery = ApiQuery<'GET /api/v1/lots'>;
export type ActivityQuery = ApiQuery<'GET /api/v1/activity'>;
export type ExportFormat = 'csv' | 'json';

export interface ExportDownload {
  blob: Blob;
  filename: string;
  contentType: string;
  format: ExportFormat;
  json?: OptimizerExportJSONResponse;
}

export class ApiError extends Error {
  readonly code: string;
  readonly details: JSONValue;
  readonly correlationId: string | null;
  readonly status: number | null;

  constructor(
    code: string,
    message: string,
    details: JSONValue = {},
    correlationId: string | null = null,
    status: number | null = null,
  ) {
    super(message);
    this.name = 'ApiError';
    this.code = code;
    this.details = details;
    this.correlationId = correlationId;
    this.status = status;
  }
}

interface RequestSpec<K extends ApiOperationName> {
  operation: K;
  path: string;
  method: 'GET' | 'POST' | 'PATCH' | 'PUT' | 'DELETE';
  query?: ApiQuery<K>;
  body?: ApiRequest<K>;
  signal?: AbortSignal;
}

function assertLocalApiPath(path: string): void {
  if (
    path !== '/health' &&
    (!path.startsWith('/api/v1/') || path.startsWith('//') || path.includes('://'))
  ) {
    throw new ApiError('invalid_api_path', 'Only local application API routes are allowed');
  }
}

function buildUrl(path: string, query?: object): string {
  assertLocalApiPath(path);
  const params = new URLSearchParams();
  if (query) {
    for (const [key, value] of Object.entries(query)) {
      if (value === undefined || value === null || value === '') continue;
      params.set(key, String(value));
    }
  }
  const search = params.toString();
  return search ? `${path}?${search}` : path;
}

function errorEnvelope(value: unknown): ErrorEnvelope | null {
  if (
    typeof value === 'object' &&
    value !== null &&
    'code' in value &&
    typeof value.code === 'string' &&
    'message' in value &&
    typeof value.message === 'string' &&
    'correlation_id' in value &&
    typeof value.correlation_id === 'string' &&
    'details' in value
  ) {
    return value as ErrorEnvelope;
  }
  return null;
}

function jsonValue(value: unknown): JSONValue {
  return value as JSONValue;
}

function parseJson(text: string, status: number, operation: string): unknown {
  try {
    return JSON.parse(text) as unknown;
  } catch {
    if (status >= 400) {
      throw new ApiError(
        'http_error',
        `The API returned HTTP ${status} without a valid error response`,
        { status },
        null,
        status,
      );
    }
    throw new ApiError(
      'invalid_json',
      `The API returned invalid JSON for ${operation}`,
      { status },
      null,
      status,
    );
  }
}

function throwHttpError(status: number, payload: unknown): never {
  const envelope = errorEnvelope(payload);
  if (envelope) {
    throw new ApiError(
      envelope.code,
      envelope.message,
      envelope.details,
      envelope.correlation_id,
      status,
    );
  }
  throw new ApiError(
    'http_error',
    `The API request failed with HTTP ${status}`,
    jsonValue(payload),
    null,
    status,
  );
}

function safeRunId(runId: string): string {
  const safe = runId.replace(/[^A-Za-z0-9_-]/g, '_').replace(/^_+|_+$/g, '');
  return safe || 'saved-run';
}

function getFetch(override?: typeof fetch): typeof fetch {
  if (override) return override;
  return (input, init) => globalThis.fetch(input, init);
}

export function createApiClient(fetchOverride?: typeof fetch) {
  const fetcher = getFetch(fetchOverride);

  async function send<K extends ApiOperationName>(spec: RequestSpec<K>): Promise<Response> {
    const url = buildUrl(spec.path, spec.query);
    try {
      return await fetcher(url, {
        method: spec.method,
        credentials: 'same-origin',
        mode: 'same-origin',
        redirect: 'error',
        headers: {
          Accept: 'application/json',
          ...(spec.body === undefined ? {} : { 'Content-Type': 'application/json' }),
        },
        ...(spec.body === undefined ? {} : { body: JSON.stringify(spec.body) }),
        ...(spec.signal === undefined ? {} : { signal: spec.signal }),
      });
    } catch (error) {
      if (error instanceof Error && error.name === 'AbortError') throw error;
      const message = error instanceof Error ? error.message : 'The local API could not be reached';
      throw new ApiError('network_error', `Unable to reach the local API: ${message}`);
    }
  }

  async function jsonRequest<K extends ApiOperationName>(
    spec: RequestSpec<K>,
  ): Promise<ApiSuccessResponse<K>> {
    const response = await send(spec);
    let text: string;
    try {
      text = await response.text();
    } catch {
      throw new ApiError('network_error', 'The local API response could not be read');
    }
    const payload = parseJson(text, response.status, spec.operation);
    if (!response.ok) throwHttpError(response.status, payload);
    return payload as ApiSuccessResponse<K>;
  }

  async function emptyRequest<K extends ApiOperationName>(spec: RequestSpec<K>): Promise<void> {
    const response = await send(spec);
    if (response.ok) return;
    let text: string;
    try {
      text = await response.text();
    } catch {
      throw new ApiError('network_error', 'The local API response could not be read');
    }
    throwHttpError(response.status, parseJson(text, response.status, spec.operation));
  }

  async function getHealth(): Promise<HealthResponse> {
    return jsonRequest({ operation: 'GET /health', path: '/health', method: 'GET' });
  }

  async function getEtradeAuthStatus(): Promise<EtradeAuthStatusResponse> {
    return jsonRequest({
      operation: 'GET /api/v1/auth/etrade/status',
      path: '/api/v1/auth/etrade/status',
      method: 'GET',
    });
  }

  async function startEtradeAuth(): Promise<EtradeAuthStartResponse> {
    return jsonRequest({
      operation: 'POST /api/v1/auth/etrade/start',
      path: '/api/v1/auth/etrade/start',
      method: 'POST',
    });
  }

  async function verifyEtradeAuth(verifier: string): Promise<EtradeAuthStatusResponse> {
    const body: EtradeAuthVerifyInput = { verifier };
    return jsonRequest({
      operation: 'POST /api/v1/auth/etrade/verify',
      path: '/api/v1/auth/etrade/verify',
      method: 'POST',
      body,
    });
  }

  function syncPortfolio(id: string) {
    return jsonRequest({
      operation: 'POST /api/v1/portfolio/sync',
      path: '/api/v1/portfolio/sync',
      method: 'POST',
      body: { request_id: id },
    });
  }

  function getActiveSyncOperation() {
    return jsonRequest({
      operation: 'GET /api/v1/portfolio/sync/operations/active',
      path: '/api/v1/portfolio/sync/operations/active',
      method: 'GET',
    });
  }

  function getSyncOperation(id: string) {
    return jsonRequest({
      operation: 'GET /api/v1/portfolio/sync/operations/{operation_id}',
      path: `/api/v1/portfolio/sync/operations/${encodeURIComponent(id)}`,
      method: 'GET',
    });
  }

  async function refreshPrices() {
    return jsonRequest({
      operation: 'POST /api/v1/portfolio/refresh-prices',
      path: '/api/v1/portfolio/refresh-prices',
      method: 'POST',
    });
  }

  async function getPortfolio(): Promise<PortfolioResponse> {
    return jsonRequest({
      operation: 'GET /api/v1/portfolio',
      path: '/api/v1/portfolio',
      method: 'GET',
    });
  }

  async function getLots(filters: LotQuery = {}): Promise<LotPageResponse> {
    return jsonRequest({
      operation: 'GET /api/v1/lots',
      path: '/api/v1/lots',
      method: 'GET',
      query: filters,
    });
  }

  function getPolicy(): Promise<PolicyResponse> {
    return jsonRequest({
      operation: 'GET /api/v1/policy',
      path: '/api/v1/policy',
      method: 'GET',
    });
  }

  function savePolicy(body: PolicyUpdateInput): Promise<PolicySaveResponse> {
    return jsonRequest({
      operation: 'PUT /api/v1/policy',
      path: '/api/v1/policy',
      method: 'PUT',
      body,
    });
  }

  function getTransition() {
    return jsonRequest({
      operation: 'GET /api/v1/transition',
      path: '/api/v1/transition',
      method: 'GET',
    });
  }

  function startTransition(body: TransitionStartInput) {
    return jsonRequest({
      operation: 'POST /api/v1/transition/start',
      path: '/api/v1/transition/start',
      method: 'POST',
      body,
    });
  }

  function changeTransition(action: 'pause' | 'resume' | 'finish', expected_revision: number) {
    return jsonRequest({
      operation: 'POST /api/v1/transition/lifecycle/{action}',
      path: `/api/v1/transition/lifecycle/${action}`,
      method: 'POST',
      body: { expected_revision },
    });
  }

  function previewTransitionEstimate(body: TransitionEstimatePreviewInput) {
    return jsonRequest({
      operation: 'POST /api/v1/transition/estimate-preview',
      path: '/api/v1/transition/estimate-preview',
      method: 'POST',
      body,
    });
  }

  function confirmTransitionEstimate(body: TransitionEstimateConfirmationInput) {
    return jsonRequest({
      operation: 'POST /api/v1/transition/estimate-confirmation',
      path: '/api/v1/transition/estimate-confirmation',
      method: 'POST',
      body,
    });
  }

  async function createRun(input: OptimizerRunInput): Promise<OperationAccepted> {
    return jsonRequest({
      operation: 'POST /api/v1/optimizer/runs',
      path: '/api/v1/optimizer/runs',
      method: 'POST',
      body: input,
    });
  }

  async function getRecommendations(
    runId: string,
    revision?: number,
  ): Promise<OptimizerRecommendationsResponse> {
    return jsonRequest({
      operation: 'GET /api/v1/optimizer/runs/{run_id}/recommendations',
      path: `/api/v1/optimizer/runs/${encodeURIComponent(runId)}/recommendations`,
      method: 'GET',
      query: revision === undefined ? {} : { basket_revision: revision },
    });
  }

  async function recalculateSelection(
    runId: string,
    selection: OptimizerSelectionInput,
  ): Promise<OperationAccepted> {
    return jsonRequest({
      operation: 'POST /api/v1/optimizer/runs/{run_id}/selection',
      path: `/api/v1/optimizer/runs/${encodeURIComponent(runId)}/selection`,
      method: 'POST',
      body: selection,
    });
  }

  function getActiveOptimizerOperation() {
    return jsonRequest({
      operation: 'GET /api/v1/optimizer/operations/active',
      path: '/api/v1/optimizer/operations/active',
      method: 'GET',
    });
  }

  function getOptimizerOperation(id: string) {
    return jsonRequest({
      operation: 'GET /api/v1/optimizer/operations/{operation_id}',
      path: `/api/v1/optimizer/operations/${encodeURIComponent(id)}`,
      method: 'GET',
    });
  }

  function cancelOptimizerOperation(id: string) {
    return jsonRequest({
      operation: 'POST /api/v1/optimizer/operations/{operation_id}/cancel',
      path: `/api/v1/optimizer/operations/${encodeURIComponent(id)}/cancel`,
      method: 'POST',
    });
  }

  async function exportRun(
    runId: string,
    revision: number,
    format: ExportFormat = 'json',
  ): Promise<ExportDownload> {
    const response = await send({
      operation: 'GET /api/v1/optimizer/runs/{run_id}/export',
      path: `/api/v1/optimizer/runs/${encodeURIComponent(runId)}/export`,
      method: 'GET',
      query: { format, basket_revision: revision },
    });
    const contentType = response.headers.get('content-type') ?? 'application/octet-stream';
    const filename = `optimizer-run-${safeRunId(runId)}.${format}`;

    if (!response.ok) {
      let text: string;
      try {
        text = await response.text();
      } catch {
        throw new ApiError('network_error', 'The local API error response could not be read');
      }
      throwHttpError(response.status, parseJson(text, response.status, 'run export'));
    }

    if (format === 'csv') {
      try {
        return { blob: await response.blob(), filename, contentType, format };
      } catch {
        throw new ApiError('network_error', 'The local CSV export could not be read');
      }
    }

    let text: string;
    try {
      text = await response.text();
    } catch {
      throw new ApiError('network_error', 'The local JSON export could not be read');
    }
    const payload = parseJson(text, response.status, 'run export');
    const blob = new Blob([text], { type: contentType });
    return {
      blob,
      filename,
      contentType,
      format,
      json: payload as OptimizerExportJSONResponse,
    };
  }

  async function getExposureCache(): Promise<ExposureCacheTickerResponse[]> {
    return jsonRequest({
      operation: 'GET /api/v1/market-data/exposures/cache',
      path: '/api/v1/market-data/exposures/cache',
      method: 'GET',
    });
  }

  async function refreshExposureCache(): Promise<ExposureCacheTickerResponse[]> {
    return jsonRequest({
      operation: 'POST /api/v1/market-data/exposures/refresh',
      path: '/api/v1/market-data/exposures/refresh',
      method: 'POST',
    });
  }

  async function getWashSales(): Promise<WashSalesResponse> {
    return jsonRequest({
      operation: 'GET /api/v1/wash-sales',
      path: '/api/v1/wash-sales',
      method: 'GET',
    });
  }

  function reviewOrder(
    legId: string,
    body: ApiRequest<'POST /api/v1/orders/{leg_id}/review'>,
    signal: AbortSignal,
  ) {
    return jsonRequest({
      operation: 'POST /api/v1/orders/{leg_id}/review',
      path: `/api/v1/orders/${encodeURIComponent(legId)}/review`,
      method: 'POST',
      body,
      signal,
    });
  }
  function previewOrder(
    legId: string,
    body: ApiRequest<'POST /api/v1/orders/{leg_id}/preview'>,
    signal: AbortSignal,
  ) {
    return jsonRequest({
      operation: 'POST /api/v1/orders/{leg_id}/preview',
      path: `/api/v1/orders/${encodeURIComponent(legId)}/preview`,
      method: 'POST',
      body,
      signal,
    });
  }
  async function checkOrderActivity(orderId: string): Promise<OrderActivityResponse> {
    return jsonRequest({
      operation: 'POST /api/v1/orders/check-activity',
      path: '/api/v1/orders/check-activity',
      method: 'POST',
      query: { order_id: orderId },
    });
  }
  async function checkPosition(ticker: string): Promise<PositionCheckResponse> {
    return jsonRequest({
      operation: 'POST /api/v1/orders/check-position',
      path: '/api/v1/orders/check-position',
      method: 'POST',
      query: { ticker },
    });
  }
  async function checkFunding(ticker: string): Promise<FundingCheckResponse> {
    return jsonRequest({
      operation: 'POST /api/v1/orders/check-funding',
      path: '/api/v1/orders/check-funding',
      method: 'POST',
      query: { ticker },
    });
  }
  function getOrderSubmissions() {
    return jsonRequest({
      operation: 'GET /api/v1/orders/submissions',
      path: '/api/v1/orders/submissions',
      method: 'GET',
    });
  }
  async function checkOrders(): Promise<OrderCheckResponse> {
    return jsonRequest({
      operation: 'POST /api/v1/orders/check',
      path: '/api/v1/orders/check',
      method: 'POST',
    });
  }

  async function getActivity(filters: ActivityQuery = {}): Promise<ActivityPageResponse> {
    return jsonRequest({
      operation: 'GET /api/v1/activity',
      path: '/api/v1/activity',
      method: 'GET',
      query: filters,
    });
  }

  async function deleteActivity(): Promise<void> {
    return emptyRequest({
      operation: 'DELETE /api/v1/activity',
      path: '/api/v1/activity',
      method: 'DELETE',
    });
  }
  return {
    getHealth,
    getEtradeAuthStatus,
    startEtradeAuth,
    verifyEtradeAuth,
    getExposureCache,
    refreshExposureCache,
    syncPortfolio,
    getActiveSyncOperation,
    getSyncOperation,
    refreshPrices,
    getPortfolio,
    getLots,
    getPolicy,
    savePolicy,
    getTransition,
    startTransition,
    changeTransition,
    previewTransitionEstimate,
    confirmTransitionEstimate,
    createRun,
    getRecommendations,
    recalculateSelection,
    getActiveOptimizerOperation,
    getOptimizerOperation,
    cancelOptimizerOperation,

    exportRun,
    getWashSales,
    reviewOrder,
    previewOrder,
    checkOrderActivity,
    checkPosition,
    checkFunding,
    getOrderSubmissions,
    checkOrders,
    getActivity,
    deleteActivity,
  };
}

export type ApiClient = ReturnType<typeof createApiClient>;
export const api = createApiClient();
