"""Scenario families and declarations-page rendering for the golden dataset.

Each family builder returns a LoanCase: the loan, the policy documents to render,
the as-of date, and the expected rule outcomes written from the scenario's intent.

Expected outcomes follow the rule logic in SPEC.md section 6 as written, with the
rule set in force on `as_of` (all as-of dates are on or after 2027-01-04, so the
post-SVC-2026-05 rules apply). If a rule's verified SOURCE changes the logic,
the scenario intent here must be revisited in the same PR.
"""

from __future__ import annotations

import json
import random
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, time, timedelta
from decimal import Decimal
from pathlib import Path

from contracts.models import (
    Address,
    Deductible,
    DeductiblePeril,
    DocType,
    FactField,
    Loan,
    LossSettlement,
    PolicyForm,
    RuleStatus,
    make_policy_key,
)
from golden.pdf import PdfBuilder, money
from golden.truth import ExpectedFact, ExpectedFinding

FIXTURES = Path(__file__).resolve().parent.parent / "fixtures"
_CATALOG = json.loads((FIXTURES / "carriers.json").read_text())
CARRIERS: list[dict] = _CATALOG["carriers"]
SERVICERS: list[str] = _CATALOG["servicers"]

FIRST = ["Jordan", "Casey", "Avery", "Morgan", "Riley", "Quinn", "Harper", "Rowan", "Emerson", "Sage",
         "Marlow", "Tatum", "Linden", "Reese", "Briar", "Arden", "Ellis", "Hollis", "Kendall", "Sloane"]
LAST = ["Pruitt", "Vantreese", "Okafor-Lind", "Castellane", "Whitlowe", "Drummond", "Halvorsen", "Quimby",
        "Tessaro", "Ashgrove", "Bellweather", "Marchetti-Cole", "Ostrander", "Penhallow", "Rutledge-Imai"]
STREETS = ["Quail Hollow Ln", "Cinder Creek Dr", "Maple Terrace Ct", "Old Mill Rd", "Larkspur Way",
           "Heron Point Blvd", "Juniper Bluff Ave", "Saddlebrook Trl", "Willow Fen St", "Copper Kettle Pl"]
CITIES = [("Fairhaven Springs", "TX", "75"), ("North Calloway", "FL", "32"), ("Ember Valley", "CA", "95"),
          ("Brightwater", "NC", "27"), ("Oak Hollow", "GA", "30"), ("Lantern Ridge", "CO", "80"),
          ("Millbrook Falls", "OH", "43"), ("Pine Crescent", "AZ", "85")]

AS_OF_START = date(2027, 1, 4)
AS_OF_DAYS = 175  # as-of dates fall in [2027-01-04, 2027-06-28)

ALL_RULES = ["R-01", "R-02", "R-03", "R-04", "R-05", "R-06", "R-07", "R-08", "R-09", "R-10"]


# ---------------------------------------------------------------------------
# Scenario data
# ---------------------------------------------------------------------------


@dataclass
class PolicyTerm:
    carrier: dict
    policy_number: str
    form: PolicyForm
    effective: date
    expiration: date
    named_insured: str
    address: Address
    mortgagee_name: str
    mortgagee_loan_number: str
    successors_assigns: bool
    dwelling_cents: int
    ls_dwelling: LossSettlement | None     # None = not stated on the document
    ls_roof: LossSettlement | None
    ded_all_perils_cents: int
    deductibles_other: list[Deductible]
    premium_cents: int
    is_renewal: bool = False
    renews_policy_key: str | None = None

    @property
    def policy_key(self) -> str:
        return make_policy_key(self.carrier["name"], self.policy_number)


@dataclass
class LoanCase:
    loan: Loan
    family: int
    scenario: str
    as_of: date
    terms: list[PolicyTerm]
    expected: dict[str, tuple[RuleStatus, list[str]]] = field(default_factory=dict)

    def expected_findings(self) -> list[ExpectedFinding]:
        return [ExpectedFinding(rule=r, status=s, reason_codes=c) for r, (s, c) in sorted(self.expected.items())]


# ---------------------------------------------------------------------------
# Formatting helpers
# ---------------------------------------------------------------------------


def fmt_date(d: date, style: str) -> str:
    if style == "us":
        return d.strftime("%m/%d/%Y")
    if style == "long":
        return f"{d.strftime('%B')} {d.day}, {d.year}"
    return d.isoformat()


def fmt_address(a: Address) -> str:
    return f"{a.line1}, {a.city}, {a.state} {a.zip}"


def pct_str(p: Decimal) -> str:
    return f"{p.normalize():f}%"


DED_LABEL = {
    DeductiblePeril.WIND_HAIL: "Windstorm or Hail",
    DeductiblePeril.NAMED_STORM: "Named Storm",
    DeductiblePeril.HURRICANE: "Hurricane",
    DeductiblePeril.ROOF: "Roof Surface",
    DeductiblePeril.WILDFIRE: "Wildfire",
    DeductiblePeril.EARTHQUAKE: "Earthquake",
    DeductiblePeril.WATER_DAMAGE: "Water Damage",
    DeductiblePeril.OTHER: "Other",
}

LS_TEXT = {LossSettlement.REPLACEMENT_COST: "Replacement Cost", LossSettlement.ACV: "Actual Cash Value"}


def deductible_total_cents(term: PolicyTerm) -> Decimal:
    """Single-occurrence deductible sum per SPEC R-04 (all-perils + every peril-specific deductible)."""
    total = Decimal(term.ded_all_perils_cents)
    for d in term.deductibles_other:
        total += Decimal(d.amount_cents) if d.amount_cents is not None else d.pct * term.dwelling_cents / 100
    return total


def r04_status(term: PolicyTerm) -> RuleStatus:
    return RuleStatus.PASS if deductible_total_cents(term) * 100 <= 5 * term.dwelling_cents else RuleStatus.FAIL


# ---------------------------------------------------------------------------
# Declarations page rendering
# ---------------------------------------------------------------------------


def render_dec_page(term: PolicyTerm, stray_first_page: bool) -> tuple[bytes, list[ExpectedFact], int]:
    c = term.carrier
    ds = c["date_style"]
    tpl = c["template"]
    pk = term.policy_key
    kind = "RENEWAL DECLARATIONS" if term.is_renewal else "NEW BUSINESS DECLARATIONS"
    b = PdfBuilder(f"{c['name']} {term.policy_number}")
    F = FactField

    if stray_first_page:
        b.heading("Important Notice About Your Privacy")
        b.paragraph(
            "We collect nonpublic personal information about you from applications and other forms. We do not "
            "disclose any nonpublic personal information about our customers or former customers to anyone, "
            "except as permitted by law. This notice is provided for your records and requires no action."
        )
        b.new_page()

    if tpl == "C":
        b.heading(c["name"])
        b.text(fmt_date(term.effective - timedelta(days=30), ds))
        b.gap(10)
        b.text(f"Dear {term.named_insured.split(' and ')[0]},")
        b.paragraph(
            "Thank you for choosing us to protect your home. Enclosed are your policy declarations. Please "
            "review them carefully and contact your agent with any questions. Keep this document with your "
            "important papers."
        )
        b.new_page()

    # --- summary -----------------------------------------------------------
    b.heading(c["name"])
    b.heading(f"HOMEOWNERS POLICY {kind}", size=11)
    b.gap()
    b.field_line(f"Policy Number: {term.policy_number}", pk, (F.POLICY_NUMBER, term.policy_number))
    b.field_line(f"Insurer: {c['name']}", pk, (F.CARRIER_NAME, c["name"]))
    b.field_line(f"NAIC Company Code: {c['naic']}", pk, (F.CARRIER_NAIC, c["naic"]))
    b.field_line(f"Policy Form: {term.form.value} Special Form", pk, (F.POLICY_FORM, term.form))
    b.field_line(
        f"Policy Period: {fmt_date(term.effective, ds)} to {fmt_date(term.expiration, ds)} "
        "12:01 AM standard time at the residence premises",
        pk, (F.EFFECTIVE_DATE, term.effective), (F.EXPIRATION_DATE, term.expiration),
    )
    b.field_line(f"Named Insured: {term.named_insured}", pk, (F.NAMED_INSURED, term.named_insured))
    b.field_line(f"Residence Premises: {fmt_address(term.address)}", pk, (F.PROPERTY_ADDRESS, term.address))
    b.field_line(f"Total Annual Premium: {money(term.premium_cents)}", pk, (F.ANNUAL_PREMIUM_CENTS, term.premium_cents))
    if tpl in ("A", "C"):
        b.new_page()
    else:
        b.gap(12)

    # --- coverages ---------------------------------------------------------
    b.heading("SECTION I - PROPERTY COVERAGES", size=11)
    dw = term.dwelling_cents
    dw_label = {"A": "Coverage A - Dwelling", "B": "Dwelling (Cov. A)", "C": "Coverage A Dwelling Limit"}[tpl]
    b.field_line(f"{dw_label}: {money(dw)}", pk, (F.DWELLING_COVERAGE_CENTS, dw))
    b.text(f"Coverage B - Other Structures: {money(dw // 10)}")
    b.text(f"Coverage C - Personal Property: {money(dw // 2)}")
    b.text(f"Coverage D - Loss of Use: {money(dw // 5)}")
    b.gap()
    if term.ls_dwelling is not None:
        b.field_line(f"Dwelling Loss Settlement: {LS_TEXT[term.ls_dwelling]}", pk,
                     (F.LOSS_SETTLEMENT_DWELLING, term.ls_dwelling))
    if term.ls_roof is not None:
        b.field_line(f"Roof Surfacing Loss Settlement: {LS_TEXT[term.ls_roof]}", pk,
                     (F.LOSS_SETTLEMENT_ROOF, term.ls_roof))
    if tpl == "B":
        b.new_page()
    else:
        b.gap(12)

    # --- deductibles -------------------------------------------------------
    b.heading("DEDUCTIBLES", size=11)
    b.field_line(f"All Other Perils Deductible: {money(term.ded_all_perils_cents)}", pk,
                 (F.DEDUCTIBLE_ALL_PERILS_CENTS, term.ded_all_perils_cents))
    if term.deductibles_other:
        parts = []
        for d in term.deductibles_other:
            if d.amount_cents is not None:
                parts.append(f"{DED_LABEL[d.peril]} Deductible: {money(d.amount_cents)}")
            else:
                equiv = int(d.pct * dw / 100)
                parts.append(f"{DED_LABEL[d.peril]} Deductible: {pct_str(d.pct)} of Coverage A ({money(equiv)})")
        # One fact spans all peril-specific deductibles; each is drawn on its own line and
        # the first line is the cited source.
        b.field_line(parts[0], pk, (F.DEDUCTIBLES_OTHER, term.deductibles_other))
        for p in parts[1:]:
            b.text(p)
    else:
        b.text("Peril-specific deductibles: None")
    if tpl == "C":
        b.new_page()
    else:
        b.gap(12)

    # --- mortgagee ---------------------------------------------------------
    b.heading("MORTGAGEE / ADDITIONAL INTERESTS", size=11)
    suffix = ", its successors and/or assigns" if term.successors_assigns else ""
    fields: list = [(F.MORTGAGEE_NAME, term.mortgagee_name)]
    fields.append((F.MORTGAGEE_SUCCESSORS_ASSIGNS, term.successors_assigns))
    b.field_line(f"First Mortgagee: {term.mortgagee_name}{suffix}", pk, *fields)
    b.field_line(f"Loan Number: {term.mortgagee_loan_number}", pk, (F.MORTGAGEE_LOAN_NUMBER, term.mortgagee_loan_number))
    b.text("P.O. Box 7700, Servicing Center")
    b.gap(12)
    b.heading("FORMS AND ENDORSEMENTS", size=10)
    for form in ["HO 00 03 Homeowners 3 - Special Form", "HO 04 16 Premises Alarm Credit",
                 "HO 04 96 No Section II Liability Coverage for Home Day Care"]:
        b.text(form, size=8.5)
    b.gap()
    b.paragraph("These declarations together with the policy form and endorsements complete your policy. "
                "Countersigned by an authorized representative.", size=8)
    data = b.finish()
    return data, b.facts, b.page


# ---------------------------------------------------------------------------
# Family builders
# ---------------------------------------------------------------------------


class ScenarioFactory:
    def __init__(self, rng: random.Random):
        self.rng = rng
        self._loan_seq = 0
        self._family_count: dict[int, int] = {}

    def _next_sub(self, family: int, subs: list[str]) -> str:
        """Cycle through sub-scenarios so every one is represented, not left to chance."""
        n = self._family_count.get(family, 0)
        self._family_count[family] = n + 1
        return subs[n % len(subs)]

    # -- primitives ---------------------------------------------------------
    def _address(self) -> Address:
        r = self.rng
        city, state, zp = r.choice(CITIES)
        return Address(line1=f"{r.randint(100, 9899)} {r.choice(STREETS)}", city=city, state=state,
                       zip=f"{zp}{r.randint(100, 999):03d}")

    def _insured(self) -> str:
        r = self.rng
        last = r.choice(LAST)
        if r.random() < 0.5:
            return f"{r.choice(FIRST)} {chr(65 + r.randint(0, 25))}. {last}"
        return f"{r.choice(FIRST)} {last} and {r.choice(FIRST)} {last}"

    def _dwelling(self) -> int:
        return self.rng.randrange(180, 900) * 1000 * 100

    def _as_of(self) -> date:
        return AS_OF_START + timedelta(days=self.rng.randrange(AS_OF_DAYS))

    def _policy_number(self, carrier: dict) -> str:
        n = self.rng.randint(1_000_000, 9_999_999)
        return f"HO3-{n}" if carrier["template"] != "B" else f"{carrier['naic'][-2:]}H{n}"

    def _normal_deductibles(self, dwelling: int) -> tuple[int, list[Deductible]]:
        """Compliant deductibles with headroom: total <= 2.5% of dwelling, so R-04 still passes
        after a family-3 coverage decrease of up to 25%."""
        r = self.rng
        while True:
            aop = r.choice([1000, 1500, 2500, 5000]) * 100
            other: list[Deductible] = []
            roll = r.random()
            if roll < 0.35:
                other.append(Deductible(peril=DeductiblePeril.WIND_HAIL, pct=Decimal(r.choice(["0.5", "1"]))))
            elif roll < 0.5:
                other.append(Deductible(peril=DeductiblePeril.NAMED_STORM, amount_cents=r.choice([1000, 2500]) * 100))
            total = Decimal(aop) + sum(
                Decimal(d.amount_cents) if d.amount_cents is not None else d.pct * dwelling / 100 for d in other)
            if total * 1000 <= 25 * dwelling:
                return aop, other

    def _loan(self, address: Address, dwelling: int, lkca: int | None) -> Loan:
        r = self.rng
        self._loan_seq += 1
        servicer = r.choice(SERVICERS)
        return Loan(
            loan_id=f"{7_100_000_000 + self._loan_seq}",
            servicer_name=servicer,
            prior_servicer_names=[s for s in SERVICERS if s != servicer][: r.randint(0, 1)],
            property_address=address,
            property_type="sfr_1_4",
            investor="fnma",
            upb_cents=int(dwelling * r.uniform(0.4, 0.95)) // 100 * 100,
            escrowed=r.random() < 0.7,
            in_sfha=False,
            last_known_coverage_cents=lkca,
        )

    def _term(self, loan: Loan, carrier: dict, effective: date, dwelling: int, insured: str, **kw) -> PolicyTerm:
        aop, other = self._normal_deductibles(dwelling)
        base = dict(
            carrier=carrier,
            policy_number=self._policy_number(carrier),
            form=PolicyForm.HO3,
            effective=effective,
            expiration=effective.replace(year=effective.year + 1) if not (effective.month == 2 and effective.day == 29)
            else date(effective.year + 1, 3, 1),
            named_insured=insured,
            address=loan.property_address,
            mortgagee_name=loan.servicer_name,
            mortgagee_loan_number=loan.loan_id,
            successors_assigns=True,
            dwelling_cents=dwelling,
            ls_dwelling=LossSettlement.REPLACEMENT_COST,
            ls_roof=self.rng.choice([None, LossSettlement.REPLACEMENT_COST]),
            ded_all_perils_cents=aop,
            deductibles_other=other,
            premium_cents=int(dwelling * self.rng.uniform(0.004, 0.012)),
        )
        base.update(kw)
        return PolicyTerm(**base)

    def _renewal_of(self, prior: PolicyTerm, **kw) -> PolicyTerm:
        r = self.rng
        number = prior.policy_number if r.random() < 0.7 else f"{prior.policy_number}-R1"
        base = dict(prior.__dict__)
        base.update(
            policy_number=number,
            effective=prior.expiration,
            expiration=prior.expiration.replace(year=prior.expiration.year + 1),
            premium_cents=int(prior.premium_cents * r.uniform(1.03, 1.25)),
            is_renewal=True,
            renews_policy_key=prior.policy_key,
        )
        base.update(kw)
        return PolicyTerm(**base)

    @staticmethod
    def _baseline_expected(case: LoanCase) -> None:
        """Outcomes that hold for every family-1..5 loan unless the family overrides them."""
        P, NA = RuleStatus.PASS, RuleStatus.NOT_APPLICABLE
        case.expected.update({
            "R-01": (P, []), "R-02": (P, []), "R-03": (NA, []), "R-04": (P, []),
            "R-05": (P, []),   # HO-3 special form: open perils incl. windstorm, no exclusions stated
            "R-06": (P, []),   # all family 1-5 carriers are rated at or above config thresholds
            "R-07": (P, []), "R-08": (NA, []), "R-09": (NA, []), "R-10": (NA, []),
        })

    def _single_term_case(self, family: int, scenario: str, **term_kw) -> LoanCase:
        as_of = self._as_of()
        effective = as_of - timedelta(days=self.rng.randint(1, 300))
        dwelling = term_kw.pop("dwelling", None) or self._dwelling()
        address = self._address()
        loan = self._loan(address, dwelling, lkca=dwelling)
        term = self._term(loan, self.rng.choice(CARRIERS), effective, dwelling, self._insured(), **term_kw)
        case = LoanCase(loan=loan, family=family, scenario=scenario, as_of=as_of, terms=[term])
        self._baseline_expected(case)
        return case

    def _renewal_case(self, family: int, scenario: str, lkca_missing: bool = False,
                      renewal_kw: dict | None = None) -> tuple[LoanCase, PolicyTerm, PolicyTerm]:
        as_of = self._as_of()
        renewal_eff = as_of - timedelta(days=self.rng.randint(5, 200))
        prior_eff = date(renewal_eff.year - 1, renewal_eff.month, min(renewal_eff.day, 28))
        renewal_eff = date(renewal_eff.year, renewal_eff.month, min(renewal_eff.day, 28))
        dwelling = self._dwelling()
        address = self._address()
        loan = self._loan(address, dwelling, lkca=None if lkca_missing else dwelling)
        prior = self._term(loan, self.rng.choice(CARRIERS), prior_eff, dwelling, self._insured())
        renewal = self._renewal_of(prior, **(renewal_kw or {}))
        case = LoanCase(loan=loan, family=family, scenario=scenario, as_of=as_of, terms=[prior, renewal])
        self._baseline_expected(case)
        case.expected["R-03"] = (RuleStatus.PASS, [])
        return case, prior, renewal

    # -- families ------------------------------------------------------------
    def family_1(self) -> LoanCase:
        """Clean HO-3 new policy; all rules pass (R-03 n/a: not a renewal)."""
        return self._single_term_case(1, "f1_clean_new")

    def family_2(self) -> LoanCase:
        """Renewal with coverage unchanged or increased (inflation guard): R-03 pass."""
        if self._next_sub(2, ["unchanged", "unchanged", "increase"]) == "unchanged":
            case, _, _ = self._renewal_case(2, "f2_renewal_unchanged")
        else:
            case, prior, renewal = self._renewal_case(2, "f2_renewal_inflation_increase")
            renewal.dwelling_cents = (prior.dwelling_cents * self.rng.randint(103, 108) // 100) // 100_000 * 100_000
        return case

    def family_3(self) -> LoanCase:
        """Renewal where coverage quietly decreased (or LKCA unknown): R-03 unknown -> review."""
        if self._next_sub(3, ["decrease", "decrease", "decrease", "missing"]) == "decrease":
            case, prior, renewal = self._renewal_case(3, "f3_renewal_decrease")
            renewal.dwelling_cents = (prior.dwelling_cents * self.rng.randint(75, 95) // 100) // 100_000 * 100_000
            case.expected["R-03"] = (RuleStatus.UNKNOWN, ["LKCA_DECREASE"])
        else:
            case, _, _ = self._renewal_case(3, "f3_lkca_missing", lkca_missing=True)
            case.expected["R-03"] = (RuleStatus.UNKNOWN, ["LKCA_MISSING"])
        return case

    def family_4(self) -> LoanCase:
        """Renewal with deductibles raised; mostly R-04 fail, with an exact-5% boundary pass."""
        r = self.rng
        sub = self._next_sub(4, ["all_perils_over", "wind_pct_over", "named_storm_over", "roof_stack_over",
                                 "boundary_5pct"])
        case, prior, renewal = self._renewal_case(4, f"f4_{sub}")
        dw = renewal.dwelling_cents
        pct = Decimal
        if sub == "all_perils_over":
            renewal.ded_all_perils_cents = (dw * r.randint(55, 80) // 1000) // 10_000 * 10_000 + 50_000
            renewal.deductibles_other = []
        elif sub == "wind_pct_over":
            renewal.ded_all_perils_cents = 250_000
            renewal.deductibles_other = [Deductible(peril=DeductiblePeril.WIND_HAIL, pct=pct(r.choice(["5", "10"])))]
        elif sub == "named_storm_over":
            renewal.ded_all_perils_cents = 500_000
            renewal.deductibles_other = [Deductible(peril=DeductiblePeril.NAMED_STORM,
                                                    amount_cents=(dw * 5 // 100) // 100_000 * 100_000)]
        elif sub == "roof_stack_over":
            renewal.ded_all_perils_cents = (dw * 2 // 100) // 100 * 100
            renewal.deductibles_other = [Deductible(peril=DeductiblePeril.WIND_HAIL, pct=pct("2.5")),
                                         Deductible(peril=DeductiblePeril.ROOF, amount_cents=(dw // 100) // 100 * 100)]
        else:  # exactly 5%: 2.5% all perils + 2.5% wind/hail
            renewal.ded_all_perils_cents = dw * 25 // 1000
            renewal.deductibles_other = [Deductible(peril=DeductiblePeril.WIND_HAIL, pct=pct("2.5"))]
        status = r04_status(renewal)
        want = RuleStatus.PASS if sub == "boundary_5pct" else RuleStatus.FAIL
        assert status == want, (sub, status, deductible_total_cents(renewal), dw)
        case.expected["R-04"] = (want, [])
        return case

    def family_5(self) -> LoanCase:
        """Loss settlement: dwelling ACV fails; roof-only ACV passes; not stated is unknown."""
        sub = self._next_sub(5, ["dwelling_acv", "roof_acv_only", "dwelling_acv", "roof_acv_only", "not_stated"])
        if sub == "dwelling_acv":
            case = self._single_term_case(5, "f5_dwelling_acv", ls_dwelling=LossSettlement.ACV,
                                          ls_roof=self.rng.choice([None, LossSettlement.ACV]))
            case.expected["R-02"] = (RuleStatus.FAIL, [])
        elif sub == "roof_acv_only":
            case = self._single_term_case(5, "f5_roof_acv_only", ls_roof=LossSettlement.ACV)
        else:
            case = self._single_term_case(5, "f5_ls_not_stated", ls_dwelling=None, ls_roof=None)
            case.expected["R-02"] = (RuleStatus.UNKNOWN, [])
        return case


FAMILIES = {1: ScenarioFactory.family_1, 2: ScenarioFactory.family_2, 3: ScenarioFactory.family_3,
            4: ScenarioFactory.family_4, 5: ScenarioFactory.family_5}

DOC_TYPE_FOR_TERM = DocType.DEC_PAGE


def received_at(term: PolicyTerm, rng: random.Random) -> datetime:
    lead = rng.randint(-10, 35) if term.is_renewal else rng.randint(-5, 3)
    d = term.effective - timedelta(days=lead)
    return datetime.combine(d, time(rng.randint(7, 18), rng.randint(0, 59)), tzinfo=UTC)
