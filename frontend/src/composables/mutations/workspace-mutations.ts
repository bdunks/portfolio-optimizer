import { useMutation, type QueryClient } from '@tanstack/vue-query';
import type {
  OptimizerLotReviewIntentInput,
  OptimizerRecommendationsResponse,
  OptimizerRunInput,
  OptimizerSelectionInput,
  PolicyUpdateInput,
  PolicySaveResponse,
  SyncResponseDTO,
} from '../../types/api';
import type { ApiClient, ExportDownload, ExportFormat } from '../../services/api';
import type { WorkspaceAction } from '../../stores/workspace-store';
import type { WorkspaceReviewController } from './workspace-review-controller';
import { workspaceQueryKeys } from '../queries/workspace-queries';

type Perform = <T>(action: WorkspaceAction, operation: () => Promise<T>) => Promise<T>;
type MutationsOptions = {
  client: ApiClient;
  queryClient: QueryClient;
  perform: Perform;
  reviewController: WorkspaceReviewController;
  refreshWorkspace: () => Promise<void>;
  acceptPolicySave: (result: PolicySaveResponse & { policyToken: string | null }) => void;
  observeSourceGeneration: (generation: number | null) => void;
  beginPortfolioSync: () => number;
  isCurrentPortfolioSync: (sequence: number) => boolean;
};

export function createWorkspaceMutations(options: MutationsOptions) {
  const syncPortfolioMutation = useMutation({
    mutationKey: ['workspace', 'syncPortfolio'],
    mutationFn: () => options.client.syncPortfolio(),
    networkMode: 'always',
    retry: false,
  });
  const savePolicyMutation = useMutation({
    mutationKey: ['workspace', 'savePolicy'],
    mutationFn: (payload: PolicyUpdateInput) => options.client.savePolicy(payload),
    networkMode: 'always',
    retry: false,
  });
  const createRunMutation = useMutation({
    mutationKey: ['workspace', 'optimizer', 'createRun'],
    mutationFn: (input: OptimizerRunInput) => options.client.createRun(input),
    networkMode: 'always',
    retry: false,
  });
  const recommendationsMutation = useMutation({
    mutationKey: ['workspace', 'optimizer', 'openSavedRecommendations'],
    mutationFn: (runId: string) => options.client.getRecommendations(runId),
    networkMode: 'always',
    retry: false,
  });
  const recalculateSelectionMutation = useMutation({
    mutationKey: ['workspace', 'optimizer', 'recalculateSelection'],
    mutationFn: ({ runId, selection }: { runId: string; selection: OptimizerSelectionInput }) =>
      options.client.recalculateSelection(runId, selection),
    networkMode: 'always',
    retry: false,
  });
  const applyLotReviewIntentMutation = useMutation({
    mutationKey: ['workspace', 'optimizer', 'applyLotReviewIntent'],
    mutationFn: ({ runId, intent }: { runId: string; intent: OptimizerLotReviewIntentInput }) =>
      options.client.applyLotReviewIntent(runId, intent),
    networkMode: 'always',
    retry: false,
  });
  const exportRunMutation = useMutation({
    mutationKey: ['workspace', 'optimizer', 'exportRun'],
    mutationFn: ({ runId, format }: { runId: string; format: ExportFormat }) =>
      options.client.exportRun(runId, format),
    networkMode: 'always',
    retry: false,
  });

  function syncPortfolio(): Promise<SyncResponseDTO> {
    const sequence = options.beginPortfolioSync();
    return options.perform('syncPortfolio', async () => {
      const result = await syncPortfolioMutation.mutateAsync();
      if (options.isCurrentPortfolioSync(sequence)) {
        options.queryClient.setQueryData(workspaceQueryKeys.lastSync, result);
        options.observeSourceGeneration(result.generation);
        await options.refreshWorkspace();
      }
      return result;
    });
  }

  function savePolicy(
    payload: PolicyUpdateInput,
  ): Promise<PolicySaveResponse & { policyToken: string | null }> {
    return options.perform('savePolicy', async () => {
      const result = await savePolicyMutation.mutateAsync(payload);
      options.acceptPolicySave(result);
      await options.refreshWorkspace().catch(() => undefined);
      return result;
    });
  }

  function runOptimizer(input: OptimizerRunInput = {}): Promise<OptimizerRecommendationsResponse> {
    return options.reviewController.runOptimizer(input, (request) =>
      createRunMutation.mutateAsync(request),
    );
  }

  function openSavedRun(runId: string): Promise<OptimizerRecommendationsResponse> {
    return options.reviewController.openSavedRun(runId, (requestedRunId) =>
      recommendationsMutation.mutateAsync(requestedRunId),
    );
  }

  function recalculateSelection(
    selection: OptimizerSelectionInput,
  ): Promise<OptimizerRecommendationsResponse> {
    return options.reviewController.recalculateSelection(selection, (runId, request) =>
      recalculateSelectionMutation.mutateAsync({ runId, selection: request }),
    );
  }

  function applyLotReviewIntent(): Promise<OptimizerRecommendationsResponse> {
    return options.reviewController.applyLotReviewIntent((runId, intent) =>
      applyLotReviewIntentMutation.mutateAsync({ runId, intent }),
    );
  }

  function exportRun(runId: string, format: ExportFormat = 'json'): Promise<ExportDownload> {
    return options.reviewController.exportRun(runId, format, (id, requestedFormat) =>
      exportRunMutation.mutateAsync({ runId: id, format: requestedFormat }),
    );
  }

  return {
    syncPortfolio,
    savePolicy,

    runOptimizer,
    openSavedRun,
    recalculateSelection,
    applyLotReviewIntent,
    exportRun,
  };
}
