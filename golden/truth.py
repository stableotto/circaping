"""Truth file schema for the golden dataset.

Truth is written by the generator from scenario intent. It is never computed by
calling rule code, so the golden set stays an independent check on the rules.
"""

from __future__ import annotations

from datetime import date
from typing import Annotated, Any, Literal

from pydantic import AwareDatetime, Field, ValidationInfo, field_validator

from contracts.models import (
    Channel,
    Contract,
    DocType,
    FactField,
    Loan,
    ReasonCode,
    RuleStatus,
    coerce_fact_value,
)

Split = Literal["dev", "validation", "test"]
Variant = Literal["clean", "stray_page", "rotated"]

RULE_CODE_PATTERN = r"^[RG]-\d{2}$"


class ExpectedFact(Contract):
    policy_key: str
    field: FactField
    value: Any
    page: Annotated[int, Field(ge=1)]
    quote: str
    bbox: tuple[float, float, float, float]

    @field_validator("value", mode="before")
    @classmethod
    def _typed(cls, v: Any, info: ValidationInfo) -> Any:
        field = info.data.get("field")
        return v if field is None else coerce_fact_value(field, v)


class DocTruth(Contract):
    doc_id: str
    file: str                       # path relative to the dataset root
    loan_id: str
    family: int
    variant: Variant
    doc_type: DocType
    is_renewal: bool = False
    renews_policy_key: str | None = None
    received_at: AwareDatetime
    channel: Channel
    page_count: int
    facts: list[ExpectedFact]


class ExpectedFinding(Contract):
    rule: Annotated[str, Field(pattern=RULE_CODE_PATTERN)]  # "R-04" (version-agnostic)
    status: RuleStatus
    reason_codes: list[ReasonCode] = []


class LoanTruth(Contract):
    loan: Loan
    family: int
    scenario: str                   # e.g. "f4_wind_hail_pct_over"
    split: Split
    as_of: date
    doc_ids: list[str]
    expected_findings: list[ExpectedFinding]

    @property
    def expected_by_rule(self) -> dict[str, ExpectedFinding]:
        return {f.rule: f for f in self.expected_findings}


class Manifest(Contract):
    generator_version: str
    seed: int
    families: list[int]
    loans: list[LoanTruth]
    docs: list[DocTruth]

    def loans_in(self, split: Split) -> list[LoanTruth]:
        return [lt for lt in self.loans if lt.split == split]

    def docs_for(self, loans: list[LoanTruth]) -> list[DocTruth]:
        ids = {lt.loan.loan_id for lt in loans}
        return [d for d in self.docs if d.loan_id in ids]
