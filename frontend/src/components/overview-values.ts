import { formatPercent, formatUsd } from '@/utils/display-values';
import { exactUsdRatio } from '@/utils/exact-usd';
import type { PortfolioReadyResponse } from '@/types/api';

type Ratio = NonNullable<ReturnType<typeof exactUsdRatio>>;
export const absolute = (n: bigint) => (n < 0n ? -n : n);
export const ratio = (raw: string | null | undefined) => (raw == null ? null : exactUsdRatio(raw));

export function compareMagnitude(left: Ratio, right: Ratio): number {
  const difference =
    absolute(right.numerator) * left.denominator - absolute(left.numerator) * right.denominator;
  return difference < 0n ? -1 : difference > 0n ? 1 : 0;
}

export function shareOf(amount: string | null | undefined, total: string | null | undefined) {
  const part = ratio(amount);
  const whole = ratio(total);
  return formatPercent(
    part && whole && whole.numerator > 0n
      ? `${part.numerator * whole.denominator * 100n}/${part.denominator * whole.numerator}`
      : null,
  );
}

const countWord = (count: number) =>
  ['zero', 'one', 'two', 'three', 'four', 'five'][count] ?? String(count);
const capitalize = (text: string) => text.charAt(0).toUpperCase() + text.slice(1);

// For arbitrary saved labels, a colon avoids assuming the grammatical number of the name.
function describe(name: string, predicate: string) {
  if (/\b(equities|markets|bonds|stocks|funds)$/i.test(name)) return `${name} are ${predicate}`;
  if (/\bcash$/i.test(name)) return `${name} is ${predicate}`;
  return `${name}: ${capitalize(predicate)}`;
}

export function holdingAssignmentIssues(
  portfolio: PortfolioReadyResponse,
  assignmentsVerified: boolean,
) {
  const unsupported = portfolio.positions
    .filter((position) => position.asset_type === 'UNCLASSIFIED')
    .map((position) => position.ticker);
  return {
    unsupported,
    unassigned: assignmentsVerified
      ? portfolio.unassigned_tickers.filter((ticker) => !unsupported.includes(ticker))
      : [],
  };
}
export function portfolioFinding(
  portfolio: PortfolioReadyResponse,
  { unsupported, unassigned }: ReturnType<typeof holdingAssignmentIssues>,
  verified: boolean,
  qualify: boolean,
) {
  if (portfolio.portfolio_total_usd == null)
    return {
      title: 'Portfolio value is unavailable.',
      detail: 'The last sync still provides cash balances and position counts.',
    };
  if (unsupported.length) {
    const unsupportedDetail = `${unsupported.join(', ')} ${unsupported.length === 1 ? 'is' : 'are'} included in portfolio value but cannot be assigned to a sleeve.`;
    return {
      title: unassigned.length
        ? 'Some holdings cannot be allocated.'
        : unsupported.length === 1
          ? 'One holding has an unsupported security type.'
          : `${capitalize(countWord(unsupported.length))} holdings have unsupported security types.`,
      detail: unassigned.length
        ? `${unsupportedDetail} ${unassigned.join(', ')} ${unassigned.length === 1 ? 'has' : 'have'} no policy assignment, but ${unassigned.length === 1 ? 'is' : 'are'} also included in portfolio value.`
        : unsupportedDetail,
    };
  }
  if (unassigned.length)
    return {
      title:
        unassigned.length === 1
          ? 'One holding needs an allocation.'
          : `${capitalize(countWord(unassigned.length))} holdings need an allocation.`,
      detail: `${unassigned.join(', ')} ${unassigned.length === 1 ? 'is' : 'are'} included in portfolio value but ${unassigned.length === 1 ? 'has' : 'have'} no policy assignment.`,
    };
  const rows = verified ? portfolio.current_sleeves : null;
  const departures = (rows ?? []).flatMap((row) => {
    const amount = ratio(row.outside_band_usd);
    return amount ? [{ row, amount }] : [];
  });
  if (!rows?.length || departures.length !== rows.length)
    return {
      title: 'Policy range comparison is unavailable.',
      detail: 'A comparison needs saved policy ranges and a verified, positive portfolio value.',
    };
  const omitted = Boolean(portfolio.sync.omitted_tickers?.length);
  const breaches = departures
    .filter(({ amount }) => amount.numerator !== 0n)
    .sort((left, right) => compareMagnitude(left.amount, right.amount));
  if (breaches.length) {
    const single = breaches.length === 1;
    const scope = omitted
      ? 'outside range in the reported holdings'
      : qualify
        ? 'outside range using the last saved data'
        : `outside ${single ? 'its policy range' : 'their policy ranges'}`;
    return {
      title: `${capitalize(countWord(breaches.length))} ${single ? 'allocation is' : 'allocations are'} ${scope}.`,
      detail: breaches
        .slice(0, 2)
        .map(({ row, amount }, index) => {
          const dollars = formatUsd((row.outside_band_usd ?? '').replace(/^-/, ''));
          const direction =
            amount.numerator > 0n
              ? index
                ? 'above'
                : 'above range'
              : index
                ? 'below'
                : 'below range';
          return `${describe(row.display_name, `${dollars} ${direction}`)}.`;
        })
        .join(' '),
    };
  }
  if (omitted || qualify)
    return {
      title: 'The full policy range comparison is unconfirmed.',
      detail: omitted
        ? 'The comparison excludes holdings omitted from the last sync.'
        : 'The figures below use the last saved data.',
    };
  const furthest = rows
    .flatMap((row) => {
      const gap = ratio(row.target_gap_pp);
      return gap && gap.numerator !== 0n ? [{ row, gap }] : [];
    })
    .sort((a, b) => compareMagnitude(a.gap, b.gap))[0]?.row;
  return {
    title:
      rows.length === 1
        ? 'The allocation is within its policy range.'
        : rows.length === 2
          ? 'Both allocations are within their policy ranges.'
          : `All ${countWord(rows.length)} allocations are within their policy ranges.`,
    detail: furthest
      ? `${describe(furthest.display_name, `furthest from target, at ${formatPercent(furthest.weight_pct)} of the portfolio against a ${formatPercent(furthest.target_pct)} target`)}.`
      : 'Current weights match their policy targets.',
  };
}
