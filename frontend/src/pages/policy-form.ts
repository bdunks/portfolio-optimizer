import type {
  PolicyUpdateInput,
  PolicyDocument,
  PolicySettingsInput,
  PolicySettingsResponse,
  PolicySleeveResponse,
  SleeveInput,
} from '@/types/api';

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

// Minimal syntactic guards: serialize complete PolicyUpdateInput fields as exact decimal strings,
// safe JSON integers, and nonblank identifiers. Range, target-sum, tree, role and cross-field
// validation is authoritative in PUT /api/v1/policy.
const decimalPattern = /^[+-]?(?:\d+(?:\.\d*)?|\.\d+)$/;
const wholeIntegerPattern = /^[+-]?\d+$/;
const batchIntegerFields = [
  'max_sell_tickers_per_batch',
  'max_sell_lots_per_batch',
  'max_total_orders_per_batch',
] as const;
const requiredDecimalFields = [
  ['US ETF target percent', 'us_etf_target_pct'],
  ['ST loss carryforward', 'st_loss_carryforward_usd'],
  ['LT loss carryforward', 'lt_loss_carryforward_usd'],
  ['YTD realized ST', 'ytd_realized_st_usd'],
  ['YTD realized LT', 'ytd_realized_lt_usd'],
  ['retained net loss target', 'target_retained_net_loss_usd'],
  ['minimum TLH loss percent', 'min_tlh_loss_pct'],
  ['minimum TLH loss USD', 'min_tlh_loss_usd'],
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
] as const satisfies ReadonlyArray<[string, keyof EditablePolicySettings]>;
const decimalSettingKeys = new Set<keyof EditablePolicySettings>([
  ...requiredDecimalFields.map(([, key]) => key),
  ...nullableDecimalFields.map(([, key]) => key),
]);
const maxNormalizedDecimalLength = 4096;
const scientificDecimalPattern = /^([+-]?)(?:(\d+)(?:\.(\d*))?|\.(\d+))[eE]([+-]?\d+)$/;
const ratePattern = /^([+-]?)(?:(\d+)(?:\.(\d*))?|\.(\d+))(?:[eE]([+-]?\d+))?$/;
function shiftRate(value: string, places: number): string {
  const raw = value.trim();
  const match = ratePattern.exec(raw);
  if (!match) return raw;

  const integerPart = match[2] ?? '';
  const fractionalPart = match[3] ?? match[4] ?? '';
  const exponentText = match[5] ?? '0';
  const digits = `${integerPart}${fractionalPart}`;
  if (/^0+$/.test(digits)) return '0';

  const exponent = BigInt(exponentText);
  const exactPoint = BigInt(integerPart.length) + exponent + BigInt(places);
  const bound = BigInt(maxNormalizedDecimalLength);
  if (match[5] !== undefined && (exactPoint > bound || BigInt(digits.length) - exactPoint > bound))
    return `${match[1]}${integerPart || '0'}${fractionalPart ? `.${fractionalPart}` : ''}E${exponent + BigInt(places)}`;
  const decimalPoint = Number(exactPoint);

  const whole =
    decimalPoint <= 0
      ? '0'
      : decimalPoint >= digits.length
        ? `${digits}${'0'.repeat(decimalPoint - digits.length)}`
        : digits.slice(0, decimalPoint);
  const fraction =
    decimalPoint <= 0
      ? `${'0'.repeat(-decimalPoint)}${digits}`
      : decimalPoint >= digits.length
        ? ''
        : digits.slice(decimalPoint);
  const normalizedWhole = whole.replace(/^0+(?=\d)/, '') || '0';
  const normalizedFraction = fraction.replace(/0+$/, '');
  return `${match[1] === '-' ? '-' : ''}${normalizedWhole}${normalizedFraction ? `.${normalizedFraction}` : ''}`;
}
export function fractionToPercentString(value: string | null | undefined): string {
  return value == null || !value.trim() ? '' : shiftRate(value, 2);
}
export function percentToFractionString(value: string | null | undefined): string | null {
  return value == null || !value.trim() ? null : shiftRate(value, -2);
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
  if (defaults) return editableSettingsFromDocument(defaults);
  return {
    short_term_tax_rate: '',
    us_etf_target_pct: '100',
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
    max_sell_tickers_per_batch: '',
    max_sell_lots_per_batch: '',
    max_total_orders_per_batch: '',
    objective_band_weight: '',
    objective_allocation_weight: '',
    objective_tax_weight: '',
    objective_cleanup_weight: '',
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
        : typeof value === 'number'
          ? String(value)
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

function decimalParts(value: string): { coefficient: bigint; scale: number } | null {
  const match = /^([+-]?)(\d*)(?:\.(\d*))?$/.exec(value.trim());
  if (!match || (!match[2] && !match[3])) return null;
  const fraction = match[3] ?? '';
  const integer = match[2] || '0';
  const coefficient = BigInt(`${match[1] === '-' ? '-' : ''}${integer}${fraction}`);
  return { coefficient, scale: fraction.length };
}

export function decimalWithinBand(current: string, target: string, band: string): boolean | null {
  const values = [current, target, band].map(decimalParts);
  if (values.some((value) => value === null)) return null;
  const [c, t, b] = values as [
    { coefficient: bigint; scale: number },
    { coefficient: bigint; scale: number },
    { coefficient: bigint; scale: number },
  ];
  if (t.coefficient < 0n || b.coefficient < 0n) return null;
  const scale = Math.max(c.scale, t.scale, b.scale);
  const scaled = (value: { coefficient: bigint; scale: number }) =>
    value.coefficient * 10n ** BigInt(scale - value.scale);
  const difference = scaled(c) - scaled(t);
  return (difference < 0n ? -difference : difference) <= scaled(b);
}

/** Return an exact 100-minus-target decimal string, preserving the input scale. */
export function sumExactDecimals(values: readonly string[]): string | null {
  if (!values.length) return null;
  const parts = values.map(decimalParts);
  if (parts.some((part) => part === null)) return null;
  const exact = parts as Array<{ coefficient: bigint; scale: number }>;
  const scale = Math.max(...exact.map((part) => part.scale));
  const total = exact.reduce(
    (sum, part) => sum + part.coefficient * 10n ** BigInt(scale - part.scale),
    0n,
  );
  const factor = 10n ** BigInt(scale);
  const negative = total < 0n;
  const absolute = negative ? -total : total;
  const whole = absolute / factor;
  if (scale === 0) return `${negative ? '-' : ''}${whole}`;
  const fraction = (absolute % factor).toString().padStart(scale, '0');
  return `${negative ? '-' : ''}${whole}.${fraction}`;
}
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

function batchInteger(value: string, label: string): { value: number | null; issue?: string } {
  const parsed = parseSafeWholeInteger(value);
  return parsed === null
    ? { value: null, issue: `${label} must be a safe whole number.` }
    : { value: parsed };
}

export function policySettingErrors(
  settings: EditablePolicySettings,
  loadedTaxRates?: LoadedTaxRates,
): Partial<Record<keyof EditablePolicySettings, string>> {
  const errors: Partial<Record<keyof EditablePolicySettings, string>> = {};
  for (const [label, key] of requiredDecimalFields) {
    const value = settings[key];
    if (typeof value !== 'string' || !value.trim()) {
      errors[key] = `${label} is required; blank values are not changed to zero.`;
    } else if (!isValidDecimalSyntax(value)) {
      errors[key] = `${label} must be an exact decimal string.`;
    }
  }
  if (
    errors.us_etf_target_pct === undefined &&
    exactHundredComplement(settings.us_etf_target_pct) === null
  ) {
    errors.us_etf_target_pct = 'US ETF target percent must be an exact decimal from 0 to 100.';
  }
  for (const [label, key] of nullableDecimalFields) {
    const value = settings[key];
    const raw = typeof value === 'string' ? value.trim() : '';
    if (!raw) continue;

    if (key === 'short_term_tax_rate' || key === 'long_term_tax_rate') {
      if (raw === loadedTaxRates?.[key]?.trim() && ratePattern.test(raw)) continue;

      if (raw.length > maxNormalizedDecimalLength) {
        errors[key] = `${label} must be at most ${maxNormalizedDecimalLength} characters.`;
        continue;
      }
    }

    if (!isValidDecimalSyntax(raw)) {
      errors[key] = `${label} must be an exact decimal string or blank (null).`;
      continue;
    }
  }
  for (const key of batchIntegerFields) {
    const parsed = batchInteger(settings[key], key.replaceAll('_', ' '));
    if (parsed.issue) errors[key] = parsed.issue;
  }
  return errors;
}

export function policySettingsValidationIssues(
  settings: EditablePolicySettings,
  loadedTaxRates?: LoadedTaxRates,
): string[] {
  return Object.values(policySettingErrors(settings, loadedTaxRates));
}

export function policySettingsToInput(
  settings: EditablePolicySettings,
  loadedTaxRates?: LoadedTaxRates,
): {
  value: PolicySettingsInput | null;
  issues: string[];
} {
  const issues = policySettingsValidationIssues(settings, loadedTaxRates);
  if (issues.length) return { value: null, issues };
  const nullable = (value: string | null): string | null => (!value?.trim() ? null : value.trim());
  const required = (value: string): string => value.trim();
  const parsedIntegers = batchIntegerFields.map((key) => batchInteger(settings[key], key));
  if (parsedIntegers.some((item) => item.value === null)) {
    return { value: null, issues: ['Batch limits must be safe whole numbers.'] };
  }
  const integers = parsedIntegers.map((item) => item.value as number);
  const value: PolicySettingsInput = {
    short_term_tax_rate: nullable(percentToFractionString(settings.short_term_tax_rate)),
    us_etf_target_pct: required(settings.us_etf_target_pct),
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
    max_sell_tickers_per_batch: integers[0]!,
    max_sell_lots_per_batch: integers[1]!,
    max_total_orders_per_batch: integers[2]!,
    objective_band_weight: required(settings.objective_band_weight),
    objective_allocation_weight: required(settings.objective_allocation_weight),
    objective_tax_weight: required(settings.objective_tax_weight),
    objective_cleanup_weight: required(settings.objective_cleanup_weight),
  };
  return { value, issues: [] };
}

export function policyFormToPayload(form: EditablePolicyForm): {
  payload: PolicyUpdateInput | null;
  issues: string[];
} {
  const settings = policySettingsToInput(form.settings, form.loadedTaxRates);
  const issues = [...settings.issues];
  if (form.sleeves.some((sleeve) => !sleeve.sleeve_key.trim() || !sleeve.display_name.trim()))
    issues.push('Each sleeve needs a key and display name before sending.');
  for (const sleeve of form.sleeves) {
    if (!sleeve.target_pct.trim() || !isValidDecimalSyntax(sleeve.target_pct))
      issues.push('Sleeve targets must be exact decimal strings.');
    if (!sleeve.drift_band_pp.trim() || !isValidDecimalSyntax(sleeve.drift_band_pp))
      issues.push('Sleeve drift bands must be exact decimal strings.');
  }

  if (issues.length || !settings.value) return { payload: null, issues: [...new Set(issues)] };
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
        etfs: sleeve.etfs.map((ticker) => ticker.trim().toUpperCase()),
      })),
    },
    issues: [],
  };
}
