import { computed, ref, watch, type Ref } from 'vue';
import { selectableSellGroups } from '@/pages/recommendations-state';
import type { OptimizerRecommendationsResponse, OptimizerSelectionInput } from '@/types/api';

type Selection = Pick<OptimizerSelectionInput, 'selected_group_ids'>;

export function usePlanAdjustment(
  run: Readonly<Ref<OptimizerRecommendationsResponse | null>>,
  canEdit: Readonly<Ref<boolean>>,
  recalculate: (selection: Selection) => Promise<unknown>,
) {
  const groups = computed(() =>
    run.value ? selectableSellGroups(run.value).sort((left, right) => left.rank - right.rank) : [],
  );
  const available = computed(() => canEdit.value && groups.value.length > 0);
  const draft = ref<Set<string> | null>(null);
  const discarded = ref(false);
  const changes = computed(() => {
    const selected = draft.value;
    return selected
      ? groups.value.filter((group) => selected.has(group.group_id) !== group.selected).length
      : 0;
  });

  watch(
    [() => run.value?.run_id, () => run.value?.basket_revision, available],
    () => {
      if (!draft.value) return;
      draft.value = null;
      discarded.value = true;
    },
    { flush: 'sync' },
  );

  function begin() {
    if (!available.value || draft.value) return;
    discarded.value = false;
    draft.value = new Set(
      groups.value.filter((group) => group.selected).map((group) => group.group_id),
    );
  }

  function choose(groupId: string, selected: boolean | 'indeterminate') {
    if (
      !draft.value ||
      !available.value ||
      selected === 'indeterminate' ||
      !groups.value.some((group) => group.group_id === groupId)
    )
      return;
    if (selected) draft.value.add(groupId);
    else draft.value.delete(groupId);
  }

  function cancel() {
    draft.value = null;
  }

  async function apply() {
    const selected = draft.value;
    if (!selected || !available.value || !changes.value) return;
    const selected_group_ids = groups.value
      .filter((group) => selected.has(group.group_id))
      .map((group) => group.group_id);
    // Close the draft before starting the revision-guarded request; it cannot be applied twice.
    cancel();
    await recalculate({ selected_group_ids });
  }

  return { groups, available, draft, discarded, changes, begin, choose, cancel, apply };
}
