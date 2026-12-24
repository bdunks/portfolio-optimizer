import type {
  PolicyUpdateInput,
  PolicyDocument,
  PolicySettingsInput,
  PolicySettingsResponse,
  PolicySleeveResponse,
  SleeveInput,
} from '@/types/api';
import {
  fractionToPercentString,
  formatPolicyDecimal,
  equalPolicyDecimals,
  normalizeServerDecimalNotation,
  isNonnegativePolicyDecimal,
  percentToFractionString,
} from '@/utils/exact-usd';
export {
  decimalWithinBand,
  exactHundredComplement,
  fractionToPercentString,
  normalizeServerDecimalNotation,
  percentToFractionString,
  sumExactDecimals,
} from '@/utils/exact-usd';

export type EditableSleeve = Omit<SleeveInput, 'target_pct' | 'drift_band_pp'> & {
  target_pct: string;
  drift_band_pp: string;
};

export function compareSleeves(left: EditableSleeve, right: EditableSleeve): number {
  const orderDifference = left.sort_order - right.sort_order;
  if (orderDifference) return orderDifference;
  if (left.sleeve_key < right.sleeve_key) return -1;
  return left.sleeve_key > right.sleeve_key ? 1 : 0;
}

export function normalizePolicyTicker(value: string): string {
  // Match the API's Unicode whitespace trimming, including the four ASCII separators.
  // eslint-disable-next-line no-control-regex
  const edgeWhitespace = /^[\p{White_Space}\x1c-\x1f]+|[\p{White_Space}\x1c-\x1f]+$/gu;
  return value.replace(edgeWhitespace, '').toUpperCase();
}

type SleeveAssignments = Pick<
  PolicySleeveResponse,
  'sleeve_key' | 'is_direct_index_container' | 'is_cash_sleeve' | 'etfs'
>;

/** Rank, row order, names and numeric edits do not change holding assignments. */
export function sameSleeveAssignments(
  left: SleeveAssignments[],
  right: SleeveAssignments[],
): boolean {
  const assignments = (sleeves: SleeveAssignments[]) =>
    sleeves
      .flatMap((sleeve) => [
        ...(sleeve.is_direct_index_container ? [JSON.stringify(['US', sleeve.sleeve_key])] : []),
        ...(sleeve.is_cash_sleeve ? [JSON.stringify(['cash', sleeve.sleeve_key])] : []),
        ...sleeve.etfs.map((ticker) =>
          JSON.stringify(['ETF', normalizePolicyTicker(ticker), sleeve.sleeve_key]),
        ),
      ])
      .sort();
  return JSON.stringify(assignments(left)) === JSON.stringify(assignments(right));
}

/** Editable settings stay keyed and typed from the generated API input contract. */
export type EditablePolicySettings = {
  [Key in keyof PolicySettingsInput]-?: null extends PolicySettingsInput[Key]
    ? string | null
    : string;
};
export type PolicyValidationErrorResponse = {
  code?: string;
  section: 'sleeves' | 'allowed_securities' | 'settings';
  field: string;
  sleeve_key?: string;
  ticker?: string;
  message: string;
};

export type EditablePolicyForm = {
  settings: EditablePolicySettings;
  sleeves: EditableSleeve[];
  loadedTaxRates?: LoadedTaxRates;
};

export type LoadedTaxRates = Readonly<
  Pick<EditablePolicySettings, 'short_term_tax_rate' | 'long_term_tax_rate'>
>;

function snapshotTaxRates(settings: EditablePolicySettings): LoadedTaxRates {
  return {
    short_term_tax_rate: settings.short_term_tax_rate,
    long_term_tax_rate: settings.long_term_tax_rate,
  };
}

// Keep numeric inputs as exact strings; PUT /api/v1/policy remains authoritative.
const decimalPattern = /^[+-]?(?:\d+(?:\.\d*)?|\.\d+)$/;
const wholeIntegerPattern = /^[+-]?\d+$/;
const requiredDecimalFields = [
  ['Short-term loss carryforward', 'st_loss_carryforward_usd'],
  ['Long-term loss carryforward', 'lt_loss_carryforward_usd'],
  ['Short-term realized result', 'ytd_realized_st_usd'],
  ['Long-term realized result', 'ytd_realized_lt_usd'],
  ['Retained-loss target', 'target_retained_net_loss_usd'],
  ['Minimum loss as a share of sale value', 'min_tlh_loss_pct'],
  ['Minimum loss per lot', 'min_tlh_loss_usd'],
] as const satisfies ReadonlyArray<[string, keyof EditablePolicySettings]>;
const nullableDecimalFields = [
  ['Short-term tax rate', 'short_term_tax_rate'],
  ['Long-term tax rate', 'long_term_tax_rate'],
  ['Gross gains allowed', 'gain_budget_usd'],
  ['Maximum added tax', 'max_incremental_tax_cost_usd'],
] as const satisfies ReadonlyArray<[string, keyof EditablePolicySettings]>;
const decimalSettingKeys = new Set<keyof EditablePolicySettings>([
  ...requiredDecimalFields.map(([, key]) => key),
  ...nullableDecimalFields.map(([, key]) => key),
]);
export function policySettingLabel(field: string): string | undefined {
  return [...requiredDecimalFields, ...nullableDecimalFields].find(([, key]) => key === field)?.[0];
}
const maxNormalizedDecimalLength = 4096;
const ratePattern = /^([+-]?)(?:(\d+)(?:\.(\d*))?|\.(\d+))(?:[eE]([+-]?\d+))?$/;
/** Presentation only: never pass grouped amounts or display signs back to the draft. */
export function formatPolicySettingValue(value: string, unit: '$' | '%', signed = false): string {
  if (!value.trim()) return '';
  if (!isValidDecimalSyntax(value)) return value;
  const exact = formatPolicyDecimal(value);
  if (unit === '%') return exact;
  const sign = exact.startsWith('-') ? '−' : signed && !/^0\.00$/.test(exact) ? '+' : '';
  const [whole, fraction] = exact.replace(/^-/, '').split('.');
  return `${sign}$${whole!.replace(/\B(?=(\d{3})+(?!\d))/g, ',')}.${fraction}`;
}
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

export function createEmptyPolicySettings(
  defaults?: PolicySettingsResponse | null,
): EditablePolicySettings {
  if (defaults) return editableSettingsFromDocument(defaults);
  return {
    short_term_tax_rate: '',
    stock_exit: 'hold',
    long_term_tax_rate: '',
    st_loss_carryforward_usd: '',
    lt_loss_carryforward_usd: '',
    ytd_realized_st_usd: '',
    ytd_realized_lt_usd: '',
    target_retained_net_loss_usd: '',
    min_tlh_loss_pct: '',
    min_tlh_loss_usd: '',
    gain_budget_usd: '',
    max_incremental_tax_cost_usd: '',
  };
}

export function createEmptyPolicyForm(
  defaults?: PolicySettingsResponse | null,
): EditablePolicyForm {
  const settings = createEmptyPolicySettings(defaults);
  return {
    settings,
    sleeves: [],
    ...(defaults ? { loadedTaxRates: snapshotTaxRates(settings) } : {}),
  };
}

export function policyDocumentToForm(document: PolicyDocument): EditablePolicyForm {
  const settings = editableSettingsFromDocument(document.settings);
  return {
    settings,
    loadedTaxRates: snapshotTaxRates(settings),
    sleeves: editableSleevesFromDocument(document.sleeves),
  };
}

export function editableSettingsFromDocument(
  settings: PolicySettingsResponse,
): EditablePolicySettings {
  const editable = {} as EditablePolicySettings;
  for (const key of Object.keys(createEmptyPolicySettings()) as Array<keyof PolicySettingsInput>) {
    const value = settings[key];
    (editable as Record<string, unknown>)[key] =
      key === 'short_term_tax_rate' || key === 'long_term_tax_rate'
        ? fractionToPercentString(typeof value === 'string' ? value : null)
        : typeof value === 'string' && decimalSettingKeys.has(key)
          ? normalizeServerDecimalNotation(value)
          : value;
  }
  return editable;
}

export function editableSleevesFromDocument(
  sleeves: readonly PolicySleeveResponse[],
): EditableSleeve[] {
  return sleeves.map((sleeve) => ({
    ...sleeve,
    etfs: [...sleeve.etfs],
    target_pct: normalizeServerDecimalNotation(sleeve.target_pct),
    drift_band_pp: normalizeServerDecimalNotation(sleeve.drift_band_pp),
  }));
}

export function policySettingErrors(
  settings: EditablePolicySettings,
  loadedTaxRates?: LoadedTaxRates,
): Partial<Record<keyof EditablePolicySettings, string>> {
  const errors: Partial<Record<keyof EditablePolicySettings, string>> = {};
  for (const [, key] of requiredDecimalFields) {
    const value = settings[key];
    if (typeof value !== 'string' || !isValidDecimalSyntax(value)) {
      errors[key] = key === 'min_tlh_loss_pct' ? 'Enter a percentage.' : 'Enter a dollar amount.';
    }
  }
  for (const [, key] of nullableDecimalFields) {
    const value = settings[key];
    const raw = typeof value === 'string' ? value.trim() : '';
    if (!raw) continue;

    if (key === 'short_term_tax_rate' || key === 'long_term_tax_rate') {
      if (raw === loadedTaxRates?.[key]?.trim() && ratePattern.test(raw)) continue;

      if (raw.length > maxNormalizedDecimalLength) {
        errors[key] = `Enter a percentage using at most ${maxNormalizedDecimalLength} characters.`;
        continue;
      }
    }

    if (!isValidDecimalSyntax(raw)) {
      errors[key] =
        key === 'short_term_tax_rate' || key === 'long_term_tax_rate'
          ? 'Enter a percentage or leave blank if unknown.'
          : 'Enter a dollar amount or leave blank for no limit.';
      continue;
    }
  }
  return errors;
}

export function policySettingsToInput(
  settings: EditablePolicySettings,
  loadedTaxRates?: LoadedTaxRates,
): {
  value: PolicySettingsInput | null;
  issues: PolicyValidationErrorResponse[];
} {
  const issues = Object.entries(policySettingErrors(settings, loadedTaxRates)).map(
    ([field, message]): PolicyValidationErrorResponse => ({ section: 'settings', field, message }),
  );
  if (issues.length) return { value: null, issues };
  const nullable = (value: string | null): string | null => (!value?.trim() ? null : value.trim());
  const required = (value: string): string => value.trim();
  const value: PolicySettingsInput = {
    short_term_tax_rate: nullable(percentToFractionString(settings.short_term_tax_rate)),
    stock_exit: settings.stock_exit === 'full' ? 'full' : 'hold',
    long_term_tax_rate: nullable(percentToFractionString(settings.long_term_tax_rate)),
    st_loss_carryforward_usd: required(settings.st_loss_carryforward_usd),
    lt_loss_carryforward_usd: required(settings.lt_loss_carryforward_usd),
    ytd_realized_st_usd: required(settings.ytd_realized_st_usd),
    ytd_realized_lt_usd: required(settings.ytd_realized_lt_usd),
    target_retained_net_loss_usd: required(settings.target_retained_net_loss_usd),
    min_tlh_loss_pct: required(settings.min_tlh_loss_pct),
    min_tlh_loss_usd: required(settings.min_tlh_loss_usd),
    gain_budget_usd: nullable(settings.gain_budget_usd),
    max_incremental_tax_cost_usd: nullable(settings.max_incremental_tax_cost_usd),
  };
  return { value, issues: [] };
}

export function policyFormToPayload(form: EditablePolicyForm): {
  payload: PolicyUpdateInput | null;
  issues: PolicyValidationErrorResponse[];
} {
  const settings = policySettingsToInput(form.settings, form.loadedTaxRates);
  const issues: PolicyValidationErrorResponse[] = settings.issues;
  for (const sleeve of form.sleeves) {
    const issue = (field: string, message: string) =>
      issues.push({ section: 'sleeves', sleeve_key: sleeve.sleeve_key, field, message });
    if (!sleeve.sleeve_key.trim() || !sleeve.display_name.trim())
      issue('display_name', 'Enter a sleeve name.');
    if (!isValidDecimalSyntax(sleeve.target_pct)) issue('target_pct', 'Enter a target percentage.');
    else if (!isNonnegativePolicyDecimal(sleeve.target_pct))
      issue('target_pct', 'Enter a target of 0% or more.');
    if (!isValidDecimalSyntax(sleeve.drift_band_pp))
      issue('drift_band_pp', 'Enter a band in percentage points.');
    else if (!isNonnegativePolicyDecimal(sleeve.drift_band_pp))
      issue('drift_band_pp', 'Enter a band of 0 pp or more.');
  }

  if (issues.length || !settings.value) return { payload: null, issues };
  return {
    payload: {
      settings: settings.value,
      sleeves: [...form.sleeves].sort(compareSleeves).map((sleeve, index) => ({
        ...sleeve,
        sleeve_key: sleeve.sleeve_key.trim(),
        display_name: sleeve.display_name.trim(),
        sort_order: index,
        target_pct: sleeve.target_pct.trim(),
        drift_band_pp: sleeve.drift_band_pp.trim(),
        etfs: sleeve.etfs.map(normalizePolicyTicker),
      })),
    },
    issues: [],
  };
}

export function samePolicyPayload(left: PolicyUpdateInput, right: PolicyUpdateInput): boolean {
  return (
    (Object.keys(left.settings) as (keyof PolicySettingsInput)[]).every((key) =>
      equalPolicyDecimals(left.settings[key] ?? null, right.settings[key] ?? null),
    ) &&
    left.sleeves.length === right.sleeves.length &&
    left.sleeves.every((sleeve, index) => {
      const other = right.sleeves[index];
      return (
        other &&
        sleeve.sleeve_key === other.sleeve_key &&
        sleeve.display_name === other.display_name &&
        sleeve.is_direct_index_container === other.is_direct_index_container &&
        sleeve.is_cash_sleeve === other.is_cash_sleeve &&
        equalPolicyDecimals(String(sleeve.target_pct), String(other.target_pct)) &&
        equalPolicyDecimals(String(sleeve.drift_band_pp), String(other.drift_band_pp)) &&
        JSON.stringify(sleeve.etfs) === JSON.stringify(other.etfs)
      );
    })
  );
}

export function policySleeveControlId(key: string, field: string): string {
  return `policy-sleeve-${encodeURIComponent(key)}-${field}`;
}

const policyCorrections: Record<string, string> = {
  invalid_tax_rate: 'Enter a percentage from 0 to 100.',
  invalid_tax_rate_order: 'Enter a short-term rate at least as high as the long-term rate.',
  invalid_nonnegative_setting: 'Enter an amount of zero or more.',
  invalid_min_tlh_loss_pct: 'Enter a percentage from 0 to 100.',
  invalid_min_tlh_loss_usd: 'Enter a dollar amount of zero or more.',
  invalid_policy_settings: 'Review your tax and harvesting settings.',
  top_level_target_sum: 'Adjust the target percentages to total 100%.',
  duplicate_sleeve_sort_order: 'Review the sleeve order.',
  duplicate_sleeve: 'Review the duplicate sleeves.',
  missing_top_level_sleeves: 'Add a sleeve.',
  direct_index_container_count: 'Choose a US equities sleeve.',
  cash_sleeve_count: 'Choose at most one cash sleeve.',
  conflicting_sleeve_roles: 'Choose a different sleeve for cash.',
  duplicate_allowed_security: 'Remove the duplicate ETF.',
  ambiguous_allowed_security: 'Keep this ETF in only one sleeve.',
  reserved_direct_index_security: 'Remove this completion fund from the replacement list.',
  invalid_allowed_security: 'This security is not classified as an ETF. Remove it from the list.',
  unassigned_holding:
    'This holding has no sleeve. Check its classification and assign it to a sleeve if it is an eligible ETF.',
};

export function policyCorrection(
  issue: PolicyValidationErrorResponse,
): PolicyValidationErrorResponse {
  if (issue.code === 'negative_sleeve_value') {
    return {
      ...issue,
      message:
        issue.field === 'target_pct'
          ? 'Enter a target of zero or more.'
          : 'Enter a band of zero or more.',
    };
  }
  return { ...issue, message: policyCorrections[issue.code ?? ''] ?? issue.message };
}
