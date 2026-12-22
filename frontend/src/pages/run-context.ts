import type { FrozenRunDisplayContextResponse } from '@/types/api';

export function frozenRunSleeveLabel(
  context: FrozenRunDisplayContextResponse | null,
  sleeveKey: string,
): string {
  if (!context?.available || context.sleeves === null) return 'Unavailable (frozen run context)';
  return (
    context.sleeves.find((sleeve) => sleeve.sleeve_key === sleeveKey)?.display_name ??
    'Unavailable (frozen sleeve label)'
  );
}
