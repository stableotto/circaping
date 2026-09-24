"""Label-regex baseline over the PDF text layer.

Not the M1 extractor. It exists so the M0 harness has something real to score,
and as a floor the vision extractor must beat. It only understands text-layer
PDFs laid out like the golden generator's declarations pages, and it reports a
flat confidence, so it is not calibrated.
"""

from __future__ import annotations

import io
import re
from collections.abc import Callable
from datetime import date, datetime
from decimal import Decimal
from typing import Any

from pypdf import PdfReader

from contracts.clock import Clock
from contracts.models import (
    Address,
    Deductible,
    DeductiblePeril,
    Document,
    Fact,
    FactField,
    LossSettlement,
    PolicyForm,
    SourceRef,
    make_policy_key,
    stable_id,
)

F = FactField
MONEY = r"\$([\d,]+(?:\.\d{2})?)"
DATE = r"(\d{2}/\d{2}/\d{4}|\d{4}-\d{2}-\d{2}|[A-Z][a-z]+ \d{1,2}, \d{4})"


def parse_money(s: str) -> int:
    dollars, _, cents = s.replace(",", "").partition(".")
    return int(dollars) * 100 + int(cents or 0)


def parse_date(s: str) -> date:
    for fmt in ("%m/%d/%Y", "%Y-%m-%d", "%B %d, %Y"):
        try:
            return datetime.strptime(s, fmt).date()
        except ValueError:
            pass
    raise ValueError(s)


def parse_address(s: str) -> Address:
    m = re.match(r"(.+?), (.+?), ([A-Z]{2}) (\d{5}(?:-\d{4})?)$", s.strip())
    if not m:
        raise ValueError(s)
    return Address(line1=m[1], city=m[2], state=m[3], zip=m[4])


LS = {"replacement cost": LossSettlement.REPLACEMENT_COST, "actual cash value": LossSettlement.ACV}
DED_PERIL = {"windstorm or hail": DeductiblePeril.WIND_HAIL, "named storm": DeductiblePeril.NAMED_STORM,
             "hurricane": DeductiblePeril.HURRICANE, "roof surface": DeductiblePeril.ROOF,
             "wildfire": DeductiblePeril.WILDFIRE, "earthquake": DeductiblePeril.EARTHQUAKE}

# (pattern, [(field, parser(match) -> value)])
Parser = Callable[[re.Match], Any]
PATTERNS: list[tuple[re.Pattern, list[tuple[FactField, Parser]]]] = [
    (re.compile(r"^Policy Number: (\S+)"), [(F.POLICY_NUMBER, lambda m: m[1])]),
    (re.compile(r"^Insurer: (.+)$"), [(F.CARRIER_NAME, lambda m: m[1].strip())]),
    (re.compile(r"^NAIC Company Code: (\d{5})"), [(F.CARRIER_NAIC, lambda m: m[1])]),
    (re.compile(r"^Policy Form: (\S+)"), [(F.POLICY_FORM, lambda m: PolicyForm(m[1]))]),
    (re.compile(rf"^Policy Period: {DATE} to {DATE}"),
     [(F.EFFECTIVE_DATE, lambda m: parse_date(m[1])), (F.EXPIRATION_DATE, lambda m: parse_date(m[2]))]),
    (re.compile(r"^Named Insured: (.+)$"), [(F.NAMED_INSURED, lambda m: m[1].strip())]),
    (re.compile(r"^Residence Premises: (.+)$"), [(F.PROPERTY_ADDRESS, lambda m: parse_address(m[1]))]),
    (re.compile(rf"^Total Annual Premium: {MONEY}"), [(F.ANNUAL_PREMIUM_CENTS, lambda m: parse_money(m[1]))]),
    (re.compile(rf"^(?:Coverage A - Dwelling|Dwelling \(Cov\. A\)|Coverage A Dwelling Limit): {MONEY}"),
     [(F.DWELLING_COVERAGE_CENTS, lambda m: parse_money(m[1]))]),
    (re.compile(r"^Dwelling Loss Settlement: (.+)$"), [(F.LOSS_SETTLEMENT_DWELLING, lambda m: LS[m[1].strip().lower()])]),
    (re.compile(r"^Roof Surfacing Loss Settlement: (.+)$"), [(F.LOSS_SETTLEMENT_ROOF, lambda m: LS[m[1].strip().lower()])]),
    (re.compile(rf"^All Other Perils Deductible: {MONEY}"), [(F.DEDUCTIBLE_ALL_PERILS_CENTS, lambda m: parse_money(m[1]))]),
    (re.compile(r"^First Mortgagee: (.+?)(, its successors and/or assigns)?$"),
     [(F.MORTGAGEE_NAME, lambda m: m[1].strip()), (F.MORTGAGEE_SUCCESSORS_ASSIGNS, lambda m: m[2] is not None)]),
    (re.compile(r"^Loan Number: (\S+)"), [(F.MORTGAGEE_LOAN_NUMBER, lambda m: m[1])]),
]
OTHER_DED = re.compile(rf"^(.+?) Deductible: (?:([\d.]+)% of Coverage A|{MONEY})")


class TextBaselineExtractor:
    name = "text-baseline@m0"
    confidence = 0.95

    def extract(self, doc: Document, content: bytes, clock: Clock) -> list[Fact]:
        if doc.loan_id is None:
            raise ValueError("documents must be matched to a loan before extraction")
        reader = PdfReader(io.BytesIO(content))
        found: list[tuple[FactField, Any, int, str]] = []
        others: list[tuple[Deductible, int, str]] = []
        for page_no, page in enumerate(reader.pages, start=1):
            for raw in (page.extract_text() or "").splitlines():
                line = raw.strip()
                for pat, fields in PATTERNS:
                    m = pat.match(line)
                    if m:
                        for field, parse in fields:
                            try:
                                found.append((field, parse(m), page_no, line))
                            except (ValueError, KeyError):
                                pass
                        break
                else:
                    m = OTHER_DED.match(line)
                    if m and m[1].lower() in DED_PERIL:
                        peril = DED_PERIL[m[1].lower()]
                        ded = (Deductible(peril=peril, pct=Decimal(m[2])) if m[2]
                               else Deductible(peril=peril, amount_cents=parse_money(m[3])))
                        others.append((ded, page_no, line))
        if others:
            found.append((F.DEDUCTIBLES_OTHER, [d for d, _, _ in others], others[0][1], others[0][2]))

        values = {f: v for f, v, _, _ in found}
        if F.CARRIER_NAME not in values or F.POLICY_NUMBER not in values:
            return []  # cannot key facts to a policy
        policy_key = make_policy_key(values[F.CARRIER_NAME], values[F.POLICY_NUMBER])
        now = clock.now()
        return [
            Fact(
                fact_id=stable_id("fact", doc.doc_id, policy_key, field, self.name, i),
                loan_id=doc.loan_id,
                policy_key=policy_key,
                field=field,
                value=value,
                source=SourceRef(doc_id=doc.doc_id, page=page, quote=quote[:500]),
                confidence=self.confidence,
                extracted_by=self.name,
                observed_at=now,
            )
            for i, (field, value, page, quote) in enumerate(found)
        ]
