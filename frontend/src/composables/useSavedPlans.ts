import { onScopeDispose, shallowReadonly, shallowRef, watch } from 'vue';
import { ApiError, type ApiClient } from '../services/api';
import type { JSONValue, OptimizerRecommendationsResponse } from '../types/api';

const freshEvent = 'production_optimizer_run';
const selectionEvent = 'production_recommendation_selection';
const pageLimit = 25;

type SavedPlanCandidate = Readonly<{
  runId: string;
  eventId: string;
  eventKind: typeof freshEvent | typeof selectionEvent;
  recordedAt: string;
  createdAt: string | null;
  eventRevision: number | null;
  eventFingerprint: string | null;
  original?: { runId: string; revision: number; createdAt: string | null };
}>;

type SavedPlanRead = {
  candidate: SavedPlanCandidate;
  expectedRevision: number | null;
} & (
  | { status: 'confirmed'; plan: OptimizerRecommendationsResponse }
  | { status: 'deleted' | 'mismatched' | 'unknown'; error?: ApiError }
  | { status: 'superseded'; storedRevision: number | null }
);

function objectDetails(value: JSONValue) {
  return value && typeof value === 'object' && !Array.isArray(value) ? value : null;
}

function revision(value: unknown): number | null {
  return typeof value === 'number' && Number.isSafeInteger(value) && value > 0 ? value : null;
}

export function createSavedPlanReads(
  client: Pick<ApiClient, 'getActivity' | 'getRecommendations'>,
) {
  async function list(): Promise<readonly SavedPlanCandidate[]> {
    const pages = await Promise.all(
      ([freshEvent, selectionEvent] as const).map((event_type) =>
        client.getActivity({ event_type, status: 'complete', offset: 0, limit: pageLimit }),
      ),
    );
    // The API serializes these instants in UTC. Strip the suffix for exact fractional ordering.
    const time = (value: string) => value.replace(/(?:Z|\+00:00)$/, '');
    const events = pages
      .flatMap((page) => page.items)
      .sort((a, b) => {
        const aTime = time(a.created_at);
        const bTime = time(b.created_at);
        if (aTime !== bTime) return aTime > bTime ? -1 : 1;
        if (a.event_type === b.event_type) return 0;
        return a.event_type === selectionEvent ? -1 : 1;
      });
    const createdAt = new Map<string, string>();
    for (const event of events) {
      if (event.event_type !== freshEvent || event.status !== 'complete') continue;
      const runId = objectDetails(event.details)?.run_id;
      if (typeof runId === 'string' && !createdAt.has(runId))
        createdAt.set(runId, event.created_at);
    }
    const candidates = new Map<string, SavedPlanCandidate>();
    for (const event of events) {
      if (event.status !== 'complete') continue;
      const kind = event.event_type;
      if (kind !== freshEvent && kind !== selectionEvent) continue;
      const details = objectDetails(event.details);
      const runId = details?.run_id;
      if (typeof runId !== 'string' || !runId.trim() || candidates.has(runId)) continue;
      const originalId = details?.source_run_id;
      const originalRevision = revision(details?.source_basket_revision);
      const original =
        kind === freshEvent &&
        typeof originalId === 'string' &&
        originalId &&
        originalId !== runId &&
        originalRevision !== null
          ? {
              runId: originalId,
              revision: originalRevision,
              createdAt: createdAt.get(originalId) ?? null,
            }
          : null;
      candidates.set(runId, {
        runId,
        eventId: event.id,
        eventKind: kind,
        recordedAt: event.created_at,
        createdAt: createdAt.get(runId) ?? null,
        // Every fresh publication starts at 1; a selection event carries intent, not a revision.
        eventRevision: kind === freshEvent ? 1 : null,
        eventFingerprint:
          kind === freshEvent && typeof details?.input_fingerprint === 'string'
            ? details.input_fingerprint
            : null,
        ...(original ? { original } : {}),
      });
      if (candidates.size === pageLimit) break;
    }
    return [...candidates.values()];
  }

  async function read(
    candidate: SavedPlanCandidate,
    knownRevision?: number,
  ): Promise<SavedPlanRead> {
    const expectedRevision = knownRevision ?? candidate.eventRevision;
    const evidence = { candidate, expectedRevision };
    try {
      const plan = await client.getRecommendations(candidate.runId, expectedRevision ?? undefined);
      if (plan.run_id !== candidate.runId) return { ...evidence, status: 'mismatched' };
      if (revision(plan.basket_revision) === null) return { ...evidence, status: 'unknown' };
      if (candidate.eventKind === selectionEvent && plan.basket_revision === 1) {
        return { ...evidence, status: 'mismatched' };
      }
      if (expectedRevision !== null && plan.basket_revision !== expectedRevision) {
        return { ...evidence, status: 'mismatched' };
      }
      if (candidate.eventFingerprint && candidate.eventFingerprint !== plan.input_fingerprint) {
        return { ...evidence, status: plan.input_fingerprint ? 'mismatched' : 'unknown' };
      }
      return { ...evidence, status: 'confirmed', plan };
    } catch (error) {
      if (error instanceof ApiError) {
        if (error.code === 'run_not_found') return { ...evidence, status: 'deleted', error };
        if (error.code === 'stale_optimizer_basket') {
          return {
            ...evidence,
            status: 'superseded',
            storedRevision: revision(objectDetails(error.details)?.basket_revision),
          };
        }
        return { ...evidence, status: 'unknown', error };
      }
      return { ...evidence, status: 'unknown' };
    }
  }

  return { list, read };
}

/** One Recommendations view's read state; never owns the workspace review or optimizer. */
export function useSavedPlans(
  workspace: {
    activityHistoryRevision: number;
    savedPlanReads: ReturnType<typeof createSavedPlanReads>;
  },
  location: () => string,
) {
  const recentPlans = shallowRef<readonly SavedPlanCandidate[] | null>(null);
  const recentSummaries = shallowRef<readonly SavedPlanRead[] | null>(null);
  const comparedPlans = shallowRef<readonly [SavedPlanRead, SavedPlanRead] | null>(null);
  const knownRevisions = new Map<string, number>();
  let listRequest = 0;
  let pairRequest = 0;
  let disposed = false;

  function clearVerifiedReads() {
    ++pairRequest;
    knownRevisions.clear();
    comparedPlans.value = null;
    recentSummaries.value = null;
  }

  watch(
    [location, () => workspace.activityHistoryRevision],
    () => {
      ++listRequest;
      recentPlans.value = null;
      clearVerifiedReads();
    },
    { flush: 'sync' },
  );
  onScopeDispose(() => {
    disposed = true;
    recentPlans.value = null;
    clearVerifiedReads();
  });

  async function loadRecentPlans() {
    if (disposed) return null;
    const request = ++listRequest;
    try {
      const plans = await workspace.savedPlanReads.list();
      if (disposed || request !== listRequest) return null;
      clearVerifiedReads();
      recentPlans.value = plans;
      return plans;
    } catch (error) {
      if (disposed || request !== listRequest) return null;
      throw error;
    }
  }

  // shortcut: only enrich the three visible rows; use Activity for older runs.
  async function loadRecentSummaries() {
    const pending = loadRecentPlans();
    const request = listRequest;
    const plans = await pending;
    if (!plans || disposed || request !== listRequest) return;
    const visible = plans.slice(0, 3);
    // Keep the source of a recent adjustment comparable even if it aged out of the list.
    for (const { original, ...candidate } of [...visible]) {
      if (!original || visible.some((row) => row.runId === original.runId)) continue;
      const saved = plans.find((row) => row.runId === original.runId);
      visible.push({
        ...(saved ?? candidate),
        runId: original.runId,
        createdAt: original.createdAt,
        eventKind: freshEvent,
        eventRevision: original.revision,
        eventFingerprint: candidate.eventFingerprint,
      });
    }
    const summaries = await Promise.all(
      visible.map((candidate) => workspace.savedPlanReads.read(candidate)),
    );
    if (disposed || request !== listRequest) return;
    for (const row of summaries) {
      if (row.status === 'confirmed') {
        knownRevisions.set(row.candidate.runId, row.plan.basket_revision);
      }
    }
    recentSummaries.value = summaries;
  }

  async function loadPair(leftId: string, rightId: string) {
    if (disposed || leftId === rightId) return null;
    const candidateFor = (id: string) =>
      recentSummaries.value?.find((row) => row.candidate.runId === id)?.candidate ??
      recentPlans.value?.find((plan) => plan.runId === id);
    const left = candidateFor(leftId);
    const right = candidateFor(rightId);
    if (!left || !right) return null;
    const request = ++pairRequest;
    comparedPlans.value = null;
    const pair = await Promise.all([
      workspace.savedPlanReads.read(left, knownRevisions.get(leftId)),
      workspace.savedPlanReads.read(right, knownRevisions.get(rightId)),
    ]);
    if (disposed || request !== pairRequest) return null;
    for (const result of pair) {
      if (result.status === 'confirmed') {
        knownRevisions.set(result.candidate.runId, result.plan.basket_revision);
      }
    }
    comparedPlans.value = pair;
    return comparedPlans.value;
  }

  return {
    recentPlans: shallowReadonly(recentPlans),
    recentSummaries: shallowReadonly(recentSummaries),
    loadRecentSummaries,
    comparedPlans: shallowReadonly(comparedPlans),
    loadRecentPlans,
    loadPair,
  };
}
