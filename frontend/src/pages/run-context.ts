import type { FrozenRunDisplayContextResponse } from '@/types/api';
export function frozenRunSleeveLabels(
  context: FrozenRunDisplayContextResponse | null,
): Record<string, string> {
  if (!context?.available || context.sleeves === null) return {};
  return Object.fromEntries(
    context.sleeves.map((sleeve) => [sleeve.sleeve_key, sleeve.display_name]),
  );
}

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

export function completeFrozenRunSleeveLabels(
  context: FrozenRunDisplayContextResponse | null,
  sleeveKeys: Iterable<string>,
): Record<string, string> {
  return Object.fromEntries(
    [...new Set(sleeveKeys)].map((key) => [key, frozenRunSleeveLabel(context, key)]),
  );
}
