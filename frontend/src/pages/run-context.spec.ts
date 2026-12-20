import { describe, expect, it } from 'vitest';
import type { FrozenRunDisplayContextResponse } from '@/types/api';
import { completeFrozenRunSleeveLabels, frozenRunSleeveLabel } from './run-context';

const frozenContext: FrozenRunDisplayContextResponse = {
  available: true,
  source: 'frozen_input_bundle',
  policy_revision_id: 'policy-historical',
  revision_number: 3,
  created_at: '2024-01-01T00:00:00Z',
  activated_at: '2024-01-02T00:00:00Z',
  sleeves: [
    {
      sleeve_key: 'us',
      display_name: 'Historical US sleeve',
      sort_order: 1,
      target_pct: '63.0000',
      drift_band_pp: '5.0000',
      is_direct_index_container: true,
      is_cash_sleeve: false,
    },
  ],
  settings: { target_retained_net_loss_usd: '3210.00' },
  allowed_securities: [],
  unavailable_reason: null,
};

describe('frozen run sleeve labels', () => {
  it('renders missing or unavailable frozen labels as unavailable, never from active policy data', () => {
    const unavailable: FrozenRunDisplayContextResponse = {
      ...frozenContext,
      available: false,
      source: null,
      sleeves: null,
      settings: null,
      allowed_securities: null,
      unavailable_reason: 'exact policy revision was not retained',
    };

    expect(frozenRunSleeveLabel(null, 'us')).toContain('Unavailable');
    expect(frozenRunSleeveLabel(unavailable, 'us')).toContain('Unavailable');
    expect(completeFrozenRunSleeveLabels(unavailable, ['us'])).toEqual({
      us: 'Unavailable (frozen run context)',
    });
    expect(frozenRunSleeveLabel(frozenContext, 'us')).toBe('Historical US sleeve');
  });
});
