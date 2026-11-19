import type {
  AllowedSecurityInput,
  OverrideInput,
  PolicyDraftInput,
  PolicyRevisionResponse,
  PolicySettingsInput,
  PolicySettingsResponse,
  PolicySleeveResponse,
  SleeveInput,
} from '@/types/api';

export type EditableSleeve = Omit<SleeveInput, 'target_pct' | 'drift_band_pp'> & {
  target_pct: string;
  drift_band_pp: string;
};

export type SleeveRole =
  | 'standard'
  | 'direct_index_container'
  | 'direct_index_sleeve'
  | 'transition_destination'
  | 'cash'
  | 'multiple';

export type EditableSleeveRole = Exclude<SleeveRole, 'multiple'>;

export const SLEEVE_ROLE_OPTIONS: ReadonlyArray<{
  value: EditableSleeveRole;
  label: string;
}> = [
  { value: 'standard', label: 'Standard' },
  { value: 'direct_index_container', label: 'US Equities Container' },
  { value: 'direct_index_sleeve', label: 'Legacy Direct Indexing' },
  { value: 'transition_destination', label: 'US Transition Destination' },
  { value: 'cash', label: 'Cash' },
];

type SleeveRoleFlags = Required<
  Pick<
    EditableSleeve,
    | 'is_direct_index_container'
    | 'is_direct_index_sleeve'
    | 'is_transition_destination'
    | 'is_cash_sleeve'
  >
>;

/** Map the four persisted sleeve role booleans to a single UI Sleeve Role value. */
export function getSleeveRole(sleeve: Partial<SleeveRoleFlags>): SleeveRole {
  const active: EditableSleeveRole[] = [];
  if (sleeve.is_direct_index_container === true) active.push('direct_index_container');
  if (sleeve.is_direct_index_sleeve === true) active.push('direct_index_sleeve');
  if (sleeve.is_transition_destination === true) active.push('transition_destination');
  if (sleeve.is_cash_sleeve === true) active.push('cash');
  if (active.length === 0) return 'standard';
  if (active.length > 1) return 'multiple';
  return active[0]!;
}

/** Normalize all four persisted sleeve role booleans for a single selected Sleeve Role. */
export function sleeveRoleFlags(role: EditableSleeveRole): SleeveRoleFlags {
  return {
    is_direct_index_container: role === 'direct_index_container',
    is_direct_index_sleeve: role === 'direct_index_sleeve',
    is_transition_destination: role === 'transition_destination',
    is_cash_sleeve: role === 'cash',
  };
}

type EditorSettingValue<T> =
  Exclude<T, undefined> extends number
    ? string
    : null extends Exclude<T, undefined>
      ? string | null
      : string;

/** Editable settings stay keyed and typed from the generated API input contract. */
export type EditablePolicySettings = {
  [Key in keyof PolicySettingsInput]-?: EditorSettingValue<PolicySettingsInput[Key]>;
};

export type EditablePolicyDraft = {
  settings: EditablePolicySettings;
  sleeves: EditableSleeve[];
  allowedSecurities: AllowedSecurityInput[];
  overrides: OverrideInput[];
  reassignments: Record<string, string>;
  reassignmentHoldings: Record<string, string[]>;
};

// Minimal syntactic/wire-format guards only: these ensure values serialize cleanly as
// PolicyDraftInput JSON (valid ExactDecimal strings, safe JSON integers instead of NaN,
// and non-blank Pydantic min_length=1 identifiers) before sending to POST /api/v1/policy/validate.
// All range, sign, target-sum, tree, role, override, and cross-field rules are enforced
// authoritatively by the backend /policy/validate endpoint.
const decimalPattern = /^[+-]?(?:\d+(?:\.\d*)?|\.\d+)$/;
const wholeIntegerPattern = /^[+-]?\d+$/;
const batchIntegerFields = [
  'max_sell_tickers_per_batch',
  'max_sell_lots_per_batch',
  'max_total_orders_per_batch',
] as const;
const requiredDecimalFields = [
  ['ST loss carryforward', 'st_loss_carryforward_usd'],
  ['LT loss carryforward', 'lt_loss_carryforward_usd'],
  ['YTD realized ST', 'ytd_realized_st_usd'],
  ['YTD realized LT', 'ytd_realized_lt_usd'],
  ['retained net loss target', 'target_retained_net_loss_usd'],
  ['ordinary-income deduction limit', 'ordinary_income_deduction_limit_usd'],
  ['carryforward discount factor', 'carryforward_loss_discount_factor'],
  ['minimum TLH loss percent', 'min_tlh_loss_pct'],
  ['minimum TLH loss USD', 'min_tlh_loss_usd'],
  ['maximum batch turnover', 'max_batch_turnover_pct'],
  ['band objective weight', 'objective_band_weight'],
  ['allocation objective weight', 'objective_allocation_weight'],
  ['tax objective weight', 'objective_tax_weight'],
  ['cleanup objective weight', 'objective_cleanup_weight'],
] as const satisfies ReadonlyArray<[string, keyof EditablePolicySettings]>;
const nullableDecimalFields = [
  ['ST tax rate', 'short_term_tax_rate'],
  ['LT tax rate', 'long_term_tax_rate'],
  ['gain budget', 'gain_budget_usd'],
  ['maximum tax cost', 'max_incremental_tax_cost_usd'],
  ['ST gain limit', 'st_gain_limit_usd'],
  ['LT gain limit', 'lt_gain_limit_usd'],
  ['maximum sector drift', 'max_sector_drift_pp'],
] as const satisfies ReadonlyArray<[string, keyof EditablePolicySettings]>;
const decimalSettingKeys = new Set<keyof EditablePolicySettings>([
  ...requiredDecimalFields.map(([, key]) => key),
  ...nullableDecimalFields.map(([, key]) => key),
]);
const maxNormalizedDecimalLength = 4096;
const scientificDecimalPattern = /^([+-]?)(?:(\d+)(?:\.(\d*))?|\.(\d+))[eE]([+-]?\d+)$/;

export function isValidDecimalSyntax(value: string): boolean {
  return decimalPattern.test(value.trim());
}

export function parseSafeWholeInteger(value: string): number | null {
  const trimmed = value.trim();
  if (!wholeIntegerPattern.test(trimmed)) return null;
  const exact = BigInt(trimmed);
  if (exact < BigInt(Number.MIN_SAFE_INTEGER) || exact > BigInt(Number.MAX_SAFE_INTEGER)) {
    return null;
  }
  return Number(exact);
}

export function normalizeServerDecimalNotation(value: string): string {
  if (value.length > maxNormalizedDecimalLength) return value;
  const match = scientificDecimalPattern.exec(value);
  if (!match) return value;

  const sign = match[1] ?? '';
  const integer = match[2] ?? '';
  const fraction = match[3] ?? match[4] ?? '';
  const digits = `${integer}${fraction}`;
  if (/^0+$/.test(digits)) return '0';

  const exponentText = match[5]!;
  if (exponentText.length > 6) return value;
  const exponent = BigInt(exponentText);
  if (
    exponent > BigInt(maxNormalizedDecimalLength) ||
    exponent < -BigInt(maxNormalizedDecimalLength)
  )
    return value;

  const point = integer.length + Number(exponent);
  const normalized =
    point <= 0
      ? `0.${'0'.repeat(-point)}${digits}`
      : point >= digits.length
        ? `${digits}${'0'.repeat(point - digits.length)}`
        : `${digits.slice(0, point)}.${digits.slice(point)}`;
  const result = `${sign}${normalized}`;
  return result.length <= maxNormalizedDecimalLength ? result : value;
}

export function createEmptyPolicySettings(
  defaults?: PolicySettingsResponse | null,
): EditablePolicySettings {
  if (defaults) return editableSettingsFromRevision(defaults);
  return {
    short_term_tax_rate: '',
    long_term_tax_rate: '',
    st_loss_carryforward_usd: '',
    lt_loss_carryforward_usd: '',
    ytd_realized_st_usd: '',
    ytd_realized_lt_usd: '',
    target_retained_net_loss_usd: '',
    ordinary_income_deduction_limit_usd: '',
    carryforward_loss_discount_factor: '',
    min_tlh_loss_pct: '',
    min_tlh_loss_usd: '',
    gain_budget_usd: '',
    max_incremental_tax_cost_usd: '',
    st_gain_limit_usd: '',
    lt_gain_limit_usd: '',
    max_sell_tickers_per_batch: '',
    max_sell_lots_per_batch: '',
    max_total_orders_per_batch: '',
    max_batch_turnover_pct: '',
    max_sector_drift_pp: '',
    objective_band_weight: '',
    objective_allocation_weight: '',
    objective_tax_weight: '',
    objective_cleanup_weight: '',
  };
}

export function createEmptyPolicyDraft(
  defaults?: PolicySettingsResponse | null,
): EditablePolicyDraft {
  return {
    settings: createEmptyPolicySettings(defaults),
    sleeves: [],
    allowedSecurities: [],
    overrides: [],
    reassignments: {},
    reassignmentHoldings: {},
  };
}

export function editableSettingsFromRevision(
  settings: PolicySettingsResponse,
): EditablePolicySettings {
  const editable = {} as EditablePolicySettings;
  for (const key of Object.keys(createEmptyPolicySettings()) as Array<keyof PolicySettingsInput>) {
    const value = settings[key];
    (editable as Record<string, unknown>)[key] =
      typeof value === 'number'
        ? String(value)
        : typeof value === 'string' && decimalSettingKeys.has(key)
          ? normalizeServerDecimalNotation(value)
          : value;
  }
  return editable;
}

export function editableSleevesFromRevision(
  sleeves: readonly PolicySleeveResponse[],
): EditableSleeve[] {
  return sleeves.map((sleeve) => ({
    sleeve_key: sleeve.sleeve_key,
    display_name: sleeve.display_name,
    sort_order: sleeve.sort_order,
    parent_sleeve_key: sleeve.parent_sleeve_key,
    target_pct: normalizeServerDecimalNotation(sleeve.target_pct),
    drift_band_pp: normalizeServerDecimalNotation(sleeve.drift_band_pp),
    is_direct_index_container: sleeve.is_direct_index_container,
    is_direct_index_sleeve: sleeve.is_direct_index_sleeve,
    is_transition_destination: sleeve.is_transition_destination,
    is_cash_sleeve: sleeve.is_cash_sleeve,
    enabled: sleeve.enabled,
  }));
}

export function revisionToDraft(revision: PolicyRevisionResponse): EditablePolicyDraft {
  return {
    settings: editableSettingsFromRevision(revision.settings),
    sleeves: editableSleevesFromRevision(revision.sleeves),
    allowedSecurities: revision.allowed_securities.map((security) => ({
      ticker: security.ticker,
      sleeve_key: security.sleeve_key,
      sub_sleeve_key: security.sub_sleeve_key,
      priority: security.priority,
      enabled: security.enabled,
    })),
    overrides: revision.overrides.map((override) => ({ ...override })),
    reassignments: {},
    reassignmentHoldings: {},
  };
}

function decimalParts(value: string): { coefficient: bigint; scale: number } | null {
  const match = /^([+-]?)(\d*)(?:\.(\d*))?$/.exec(value.trim());
  if (!match || (!match[2] && !match[3])) return null;
  const fraction = match[3] ?? '';
  const integer = match[2] || '0';
  const coefficient = BigInt(`${match[1] === '-' ? '-' : ''}${integer}${fraction}`);
  return { coefficient, scale: fraction.length };
}

export type USTransitionSelection = {
  usKey: string;
  legacyKey: string;
  destinationKey: string;
  destinationTarget: string;
};

export type USTransitionApplyResult = {
  sleeves: EditableSleeve[] | null;
  issues: string[];
  ordinaryTwoChild: boolean;
};

/** Return an exact 100-minus-target decimal string, preserving the input scale. */
export function exactHundredComplement(value: string): string | null {
  const parts = decimalParts(value);
  if (!parts || parts.coefficient < 0n) return null;
  const scaleFactor = 10n ** BigInt(parts.scale);
  const hundred = 100n * scaleFactor;
  if (parts.coefficient > hundred) return null;
  const complement = hundred - parts.coefficient;
  const whole = complement / scaleFactor;
  if (parts.scale === 0) return whole.toString();
  const fraction = (complement % scaleFactor).toString().padStart(parts.scale, '0');
  return `${whole}.${fraction}`;
}

function isEnabledSleeve(sleeve: EditableSleeve | undefined): sleeve is EditableSleeve {
  return sleeve !== undefined && sleeve.enabled !== false;
}

export function isStrictDescendantOf(
  sleeves: readonly EditableSleeve[],
  sleeveKey: string,
  ancestorKey: string,
): boolean {
  if (sleeveKey === ancestorKey) return false;
  const visited = new Set<string>();
  let current = sleeves.find((sleeve) => sleeve.sleeve_key === sleeveKey);
  while (current?.parent_sleeve_key) {
    const parentKey = current.parent_sleeve_key;
    if (parentKey === ancestorKey) return true;
    if (visited.has(parentKey)) return false;
    visited.add(parentKey);
    current = sleeves.find((sleeve) => sleeve.sleeve_key === parentKey);
  }
  return false;
}

export function isOrdinaryTwoChildUSTransition(
  sleeves: readonly EditableSleeve[],
  selection: Pick<USTransitionSelection, 'usKey' | 'legacyKey' | 'destinationKey'>,
): boolean {
  if (!selection.usKey || !selection.legacyKey || !selection.destinationKey) return false;
  const children = sleeves.filter(
    (sleeve) => sleeve.enabled !== false && sleeve.parent_sleeve_key === selection.usKey,
  );
  return (
    children.length === 2 &&
    children.some((sleeve) => sleeve.sleeve_key === selection.legacyKey) &&
    children.some((sleeve) => sleeve.sleeve_key === selection.destinationKey) &&
    selection.legacyKey !== selection.destinationKey
  );
}

const unsupportedLegacyMappingMessage =
  'Existing Legacy routing uses multiple sleeves or is not a direct child of one US allocation. Guided editing is unavailable; custom Legacy role mappings are preserved and read-only in guided settings. Existing explicit nested targets can still be edited in the allocation editor.';

export function unsupportedLegacyMappingIssue(
  sleeves: readonly EditableSleeve[],
  selectedUsKey?: string,
): string | null {
  const legacySleeves = sleeves.filter((sleeve) => sleeve.is_direct_index_sleeve === true);
  if (legacySleeves.length > 1) return unsupportedLegacyMappingMessage;
  if (legacySleeves.length === 0) return null;

  const containers = sleeves.filter((sleeve) => sleeve.is_direct_index_container === true);
  if (containers.length > 1) return unsupportedLegacyMappingMessage;
  if (containers.length === 1) {
    return legacySleeves[0]?.parent_sleeve_key === containers[0]?.sleeve_key
      ? null
      : unsupportedLegacyMappingMessage;
  }
  if (selectedUsKey && legacySleeves[0]?.parent_sleeve_key !== selectedUsKey) {
    return unsupportedLegacyMappingMessage;
  }
  return null;
}

export function applyExplicitUSTransitionSettings(
  sleeves: readonly EditableSleeve[],
  selection: USTransitionSelection,
): USTransitionApplyResult {
  const unsupported = unsupportedLegacyMappingIssue(sleeves, selection.usKey);
  if (unsupported) return { sleeves: null, issues: [unsupported], ordinaryTwoChild: false };
  const issues: string[] = [];
  const uniqueSleeve = (key: string): EditableSleeve | undefined => {
    const matches = sleeves.filter((sleeve) => sleeve.sleeve_key === key);
    return matches.length === 1 ? matches[0] : undefined;
  };
  const us = uniqueSleeve(selection.usKey);
  const legacy = uniqueSleeve(selection.legacyKey);
  const destination = uniqueSleeve(selection.destinationKey);

  if (!isEnabledSleeve(us)) issues.push('Choose one enabled US allocation.');
  if (!isEnabledSleeve(legacy)) issues.push('Choose one enabled Legacy holdings sleeve.');
  if (!isEnabledSleeve(destination)) issues.push('Choose one enabled New holdings sleeve.');
  if (
    isEnabledSleeve(us) &&
    isEnabledSleeve(legacy) &&
    legacy.parent_sleeve_key !== us.sleeve_key
  ) {
    issues.push(
      'Legacy holdings must be a direct child of the US allocation for default equity and VB/VXF routing.',
    );
  }
  if (
    isEnabledSleeve(us) &&
    isEnabledSleeve(destination) &&
    !isStrictDescendantOf(sleeves, destination.sleeve_key, us.sleeve_key)
  ) {
    issues.push('New holdings must be a strict descendant of the US allocation.');
  }
  if (selection.legacyKey && selection.legacyKey === selection.destinationKey) {
    issues.push('Legacy and New holdings must be different sleeves.');
  } else if (
    isEnabledSleeve(legacy) &&
    isEnabledSleeve(destination) &&
    (isStrictDescendantOf(sleeves, legacy.sleeve_key, destination.sleeve_key) ||
      isStrictDescendantOf(sleeves, destination.sleeve_key, legacy.sleeve_key))
  ) {
    issues.push('Legacy and New holdings branches must not overlap.');
  }

  const ordinaryTwoChild = isOrdinaryTwoChildUSTransition(sleeves, selection);
  const complement = ordinaryTwoChild ? exactHundredComplement(selection.destinationTarget) : null;
  if (ordinaryTwoChild && complement === null) {
    issues.push('New holdings target must be an exact decimal from 0 to 100.');
  }
  if (issues.length) return { sleeves: null, issues, ordinaryTwoChild };

  const destinationTarget = selection.destinationTarget.trim();
  const next = sleeves.map((sleeve) => {
    const isContainer = sleeve.sleeve_key === selection.usKey;
    const isLegacy = sleeve.sleeve_key === selection.legacyKey;
    const isDestination = sleeve.sleeve_key === selection.destinationKey;
    return {
      ...sleeve,
      is_direct_index_container: isContainer,
      is_direct_index_sleeve: isLegacy,
      is_transition_destination: isDestination,
      ...(isContainer || isLegacy || isDestination ? { is_cash_sleeve: false } : {}),
      ...(ordinaryTwoChild && isDestination ? { target_pct: destinationTarget } : {}),
      ...(ordinaryTwoChild && isLegacy ? { target_pct: complement! } : {}),
    };
  });
  return { sleeves: next, issues: [], ordinaryTwoChild };
}

function batchInteger(value: string, label: string): { value: number | null; issue?: string } {
  const parsed = parseSafeWholeInteger(value);
  if (parsed === null) {
    return { value: null, issue: `${label} must be a safe whole number.` };
  }
  return { value: parsed };
}

export function policySettingsValidationIssues(settings: EditablePolicySettings): string[] {
  const issues: string[] = [];
  for (const [label, key] of requiredDecimalFields) {
    const value = settings[key];
    if (typeof value !== 'string' || !value.trim()) {
      issues.push(`${label} is required; blank values are not changed to zero.`);
    } else if (!isValidDecimalSyntax(value)) {
      issues.push(`${label} must be an exact decimal string.`);
    }
  }
  for (const [label, key] of nullableDecimalFields) {
    const value = settings[key];
    if (typeof value === 'string' && value.trim() && !isValidDecimalSyntax(value)) {
      issues.push(`${label} must be an exact decimal string or blank (null).`);
    }
  }
  for (const key of batchIntegerFields) {
    const parsed = batchInteger(settings[key], key.replaceAll('_', ' '));
    if (parsed.issue) issues.push(parsed.issue);
  }
  return [...new Set(issues)];
}

export function policySettingsToInput(settings: EditablePolicySettings): {
  value: PolicySettingsInput | null;
  issues: string[];
} {
  const issues = policySettingsValidationIssues(settings);
  if (issues.length) return { value: null, issues };
  const nullable = (value: string | null): string | null => (!value?.trim() ? null : value.trim());
  const required = (value: string): string => value.trim();
  const parsedIntegers = batchIntegerFields.map((key) => batchInteger(settings[key], key));
  if (parsedIntegers.some((item) => item.value === null)) {
    return { value: null, issues: ['Batch limits must be safe whole numbers.'] };
  }
  const integers = parsedIntegers.map((item) => item.value as number);
  const value: PolicySettingsInput = {
    short_term_tax_rate: nullable(settings.short_term_tax_rate),
    long_term_tax_rate: nullable(settings.long_term_tax_rate),
    st_loss_carryforward_usd: required(settings.st_loss_carryforward_usd),
    lt_loss_carryforward_usd: required(settings.lt_loss_carryforward_usd),
    ytd_realized_st_usd: required(settings.ytd_realized_st_usd),
    ytd_realized_lt_usd: required(settings.ytd_realized_lt_usd),
    target_retained_net_loss_usd: required(settings.target_retained_net_loss_usd),
    ordinary_income_deduction_limit_usd: required(settings.ordinary_income_deduction_limit_usd),
    carryforward_loss_discount_factor: required(settings.carryforward_loss_discount_factor),
    min_tlh_loss_pct: required(settings.min_tlh_loss_pct),
    min_tlh_loss_usd: required(settings.min_tlh_loss_usd),
    gain_budget_usd: nullable(settings.gain_budget_usd),
    max_incremental_tax_cost_usd: nullable(settings.max_incremental_tax_cost_usd),
    st_gain_limit_usd: nullable(settings.st_gain_limit_usd),
    lt_gain_limit_usd: nullable(settings.lt_gain_limit_usd),
    max_sell_tickers_per_batch: integers[0]!,
    max_sell_lots_per_batch: integers[1]!,
    max_total_orders_per_batch: integers[2]!,
    max_batch_turnover_pct: required(settings.max_batch_turnover_pct),
    max_sector_drift_pp: nullable(settings.max_sector_drift_pp),
    objective_band_weight: required(settings.objective_band_weight),
    objective_allocation_weight: required(settings.objective_allocation_weight),
    objective_tax_weight: required(settings.objective_tax_weight),
    objective_cleanup_weight: required(settings.objective_cleanup_weight),
  };
  return { value, issues: [] };
}

export function policyDraftSignature(draft: EditablePolicyDraft): string {
  return JSON.stringify({
    settings: draft.settings,
    sleeves: draft.sleeves,
    allowedSecurities: draft.allowedSecurities,
    overrides: draft.overrides,
    reassignments: draft.reassignments,
    reassignmentHoldings: draft.reassignmentHoldings,
  });
}

export function policyDraftToPayload(
  draft: EditablePolicyDraft,
  sourceRevisionId: string | null,
): { payload: PolicyDraftInput | null; issues: string[] } {
  const settings = policySettingsToInput(draft.settings);
  const issues = [...settings.issues];
  if (draft.sleeves.some((sleeve) => !sleeve.sleeve_key.trim() || !sleeve.display_name.trim())) {
    issues.push('Each sleeve needs a key and display name before sending.');
  }
  for (const sleeve of draft.sleeves) {
    if (!sleeve.target_pct.trim() || !isValidDecimalSyntax(sleeve.target_pct)) {
      issues.push('Sleeve targets must be exact decimal strings.');
    }
    if (!sleeve.drift_band_pp.trim() || !isValidDecimalSyntax(sleeve.drift_band_pp)) {
      issues.push('Sleeve drift bands must be exact decimal strings.');
    }
  }
  if (
    draft.allowedSecurities.some(
      (security) => !security.ticker.trim() || !security.sleeve_key.trim(),
    )
  ) {
    issues.push('Each replacement security needs a ticker and parent sleeve.');
  }
  if (
    draft.allowedSecurities.some(
      (security) => security.priority !== undefined && !Number.isSafeInteger(security.priority),
    )
  ) {
    issues.push('Replacement security priorities must be safe whole numbers.');
  }
  if (draft.overrides.some((override) => !override.ticker.trim() || !override.sleeve_key.trim())) {
    issues.push('Each explicit holding override needs a ticker and destination sleeve.');
  }
  if (issues.length || !settings.value) return { payload: null, issues: [...new Set(issues)] };
  return {
    payload: {
      source_revision_id: sourceRevisionId,
      settings: settings.value,
      sleeves: draft.sleeves.map((sleeve, index) => ({
        ...sleeve,
        sleeve_key: sleeve.sleeve_key.trim(),
        display_name: sleeve.display_name.trim(),
        sort_order: index,
        target_pct: sleeve.target_pct.trim(),
        drift_band_pp: sleeve.drift_band_pp.trim(),
      })),
      allowed_securities: draft.allowedSecurities.map((security) => {
        const mapped: AllowedSecurityInput = {
          ticker: security.ticker.trim(),
          sleeve_key: security.sleeve_key.trim(),
        };
        if (security.sub_sleeve_key !== undefined) mapped.sub_sleeve_key = security.sub_sleeve_key;
        if (security.priority !== undefined) mapped.priority = security.priority;
        if (security.enabled !== undefined) mapped.enabled = security.enabled;
        return mapped;
      }),
      overrides: draft.overrides.map((override) => ({
        ...override,
        ticker: override.ticker.trim(),
        sleeve_key: override.sleeve_key.trim(),
      })),
      reassignments: Object.fromEntries(
        Object.entries(draft.reassignments).filter(([, target]) => !!target),
      ),
    },
    issues: [],
  };
}
