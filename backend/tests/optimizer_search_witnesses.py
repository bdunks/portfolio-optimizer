"""Fixed C2 probes, not timed worker recoveries or fractional optima."""

from dataclasses import asdict, replace
from decimal import Decimal as D
from json import dumps

from app.domain.portfolio_accounting import ConsolidatedLeg, LotAllocation
from app.optimizer.validation import validate_candidate
from tests.optimizer_search_cases import requests
from tests.optimizer_search_trial import economics


def record() -> None:
    cases = requests()

    def probe(
        case: str,
        label: str,
        legs: tuple[ConsolidatedLeg, ...],
        loss_first: tuple[ConsolidatedLeg, ...] | None = None,
    ) -> None:
        x = cases[case].inputs
        owner = validate_candidate(x, legs, loss_first_legs=loss_first)
        evidence = {
            "case": case,
            "sha": x.source_checksum,
            "label": label,
            "legs": [asdict(l) for l in legs],
            "reasons": owner.reasons,
            "owner": economics(x, owner) if owner.accepted else None,
        }
        print(dumps(evidence, default=str))

    def pair(lt: str, st: str) -> tuple[ConsolidatedLeg, ...]:
        qty = D(lt) + D(st)
        lots = tuple(
            LotAllocation("synthetic-" + term, D(q)) for term, q in (("lt", lt), ("st", st)) if D(q)
        )
        return (
            ConsolidatedLeg("sale", "SELL", "AAPL", qty, D(100), lots),
            ConsolidatedLeg(
                "buy",
                "BUY",
                "NEWETF",
                qty - D(10),
                D(100),
                depends_on_leg_ids=("sale",),
                sequence=1,
            ),
        )

    loss = pair("50", "0")
    probe("zero-tax", "loss-first", loss)
    probe("zero-tax", "at-cap", pair("48", "16"), loss)
    probe("zero-tax", "over-cap", pair("48", "16.01"), loss)
    probe("zero-tax", "below-cap", pair("50", "16.66"), loss)
    probe("zero-gains", "offset-still-gross", pair("48", "16"), loss)
    main = ConsolidatedLeg("main", "BUY", "NEWETF", D(90), D(100), sequence=1)
    tiny = ConsolidatedLeg("tiny", "BUY", "SATETF", D(".01"), D(100), sequence=1)
    for case in ("tiny-B", "tiny-D"):
        probe(case, "keep", (main, tiny))
        probe(case, "omit", (main,))
        probe(case, "reinvest", (replace(main, shares=D("90.01")),))
    sale = ConsolidatedLeg(
        "sale", "SELL", "SATETF", D(".014"), D(100), (LotAllocation("sat-loss", D(".014")),)
    )
    replacement = replace(tiny, ticker="SATALT", depends_on_leg_ids=("sale",))
    probe("tiny-R", "replace", (sale, main, replacement))
    probe("tiny-R", "orphan", (sale, main))
    probe("tiny-R", "remove-swap", (main,))
    source = ConsolidatedLeg(
        "fund", "SELL", "FUND", D(10), D(100), (LotAllocation("loss-lot", D(10)),)
    )
    buy = replace(main, shares=D(10), depends_on_leg_ids=("fund",))
    probe("swap", "token", (source, replace(buy, shares=D(".01"))))
    probe("neutral", "no-value", (source, buy))
    probe("clearance", "missing-recent", (source, buy))
    probe("one-slot", "both-orders", (source, buy))


if __name__ == "__main__":
    record()
