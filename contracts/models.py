"""Shared contracts for every layer.

FROZEN after M0. Changes go through an explicit contracts PR reviewed by a human
(SPEC.md section 10). Every model here is immutable and rejects unknown fields.

Conventions:
- Money is always integer cents. Never floats.
- Percentages are Decimal (e.g. Decimal("2") means 2%). Never floats.
- Datetimes must be timezone-aware. Dates are plain `date`.
- A Fact's `value` is validated against the type registered for its `field`
  in FACT_VALUE_TYPES, so downstream code can rely on the Python type.
"""

from __future__ import annotations

import hashlib
import re
from datetime import date
from decimal import Decimal
from enum import StrEnum
from typing import Annotated, Any, Literal

from pydantic import (
    AwareDatetime,
    BaseModel,
    ConfigDict,
    Field,
    TypeAdapter,
    ValidationInfo,
    field_validator,
    model_validator,
)

# ---------------------------------------------------------------------------
# Base
# ---------------------------------------------------------------------------


class Contract(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid", str_strip_whitespace=True)


Cents = Annotated[int, Field(ge=0, strict=False)]
Confidence = Annotated[float, Field(ge=0.0, le=1.0, allow_inf_nan=False)]
NonEmptyStr = Annotated[str, Field(min_length=1)]
ReasonCode = Annotated[str, Field(pattern=r"^[A-Z][A-Z0-9_]*$")]

SHA256_HEX = re.compile(r"^[0-9a-f]{64}$")


def sha256_hex(data: bytes) -> str:
    """doc_id for a file: sha256 of its bytes."""
    return hashlib.sha256(data).hexdigest()


def _check_sha256(v: str) -> str:
    if not SHA256_HEX.match(v):
        raise ValueError("doc_id must be a lowercase sha256 hex digest")
    return v


def stable_id(prefix: str, *parts: object) -> str:
    """Deterministic id from its inputs, so replays produce identical ids."""
    h = hashlib.sha256("\x1f".join(str(p) for p in parts).encode()).hexdigest()
    return f"{prefix}_{h[:24]}"


_NON_ALNUM = re.compile(r"[^A-Z0-9]")


def make_policy_key(carrier_name: str, policy_number: str) -> str:
    """Normalized carrier + policy number: 'BLUEBONNETMUTUAL:HO3123456'.

    Carrier normalization drops punctuation and common corporate suffixes so
    'Bluebonnet Mutual Ins. Co.' and 'BLUEBONNET MUTUAL INSURANCE COMPANY' agree.
    """
    words = re.sub(r"[^A-Za-z0-9 ]", " ", carrier_name).upper().split()
    drop = {"INS", "INSURANCE", "CO", "COMPANY", "CORP", "CORPORATION", "INC", "LLC", "OF", "THE", "GROUP"}
    carrier = "".join(w for w in words if w not in drop) or "".join(words)
    number = _NON_ALNUM.sub("", policy_number.upper())
    if not carrier or not number:
        raise ValueError("policy_key needs a carrier name and a policy number")
    return f"{carrier}:{number}"


# ---------------------------------------------------------------------------
# Shared value types
# ---------------------------------------------------------------------------


class Address(Contract):
    line1: NonEmptyStr
    line2: str | None = None
    city: NonEmptyStr
    state: Annotated[str, Field(pattern=r"^[A-Z]{2}$")]
    zip: Annotated[str, Field(pattern=r"^\d{5}(-\d{4})?$")]

    def normalized(self) -> str:
        parts = [self.line1, self.line2 or "", self.city, self.state, self.zip[:5]]
        return " ".join(" ".join(parts).upper().replace(".", "").replace(",", " ").split())


class PolicyForm(StrEnum):
    HO3 = "HO-3"
    HO5 = "HO-5"
    HO6 = "HO-6"
    HO8 = "HO-8"
    DP1 = "DP-1"
    DP2 = "DP-2"
    DP3 = "DP-3"
    FAIR = "FAIR"
    DIC = "DIC"
    WIND_POOL = "WIND_POOL"
    FLOOD_NFIP = "FLOOD_NFIP"
    FLOOD_PRIVATE = "FLOOD_PRIVATE"
    MASTER = "MASTER"
    OTHER = "OTHER"


class LossSettlement(StrEnum):
    REPLACEMENT_COST = "replacement_cost"
    ACV = "acv"
    UNKNOWN = "unknown"


class Peril(StrEnum):
    """Normalized peril vocabulary. Extractors map carrier wording onto these."""

    FIRE = "fire"
    LIGHTNING = "lightning"
    WINDSTORM = "windstorm"
    HAIL = "hail"
    NAMED_STORM = "named_storm"
    EXPLOSION = "explosion"
    RIOT = "riot"
    CIVIL_COMMOTION = "civil_commotion"
    AIRCRAFT = "aircraft"
    VEHICLES = "vehicles"
    SMOKE = "smoke"
    VANDALISM = "vandalism"
    THEFT = "theft"
    FALLING_OBJECTS = "falling_objects"
    WEIGHT_OF_ICE_SNOW = "weight_of_ice_snow"
    WATER_DAMAGE = "water_damage"
    FREEZING = "freezing"
    WILDFIRE = "wildfire"
    VOLCANIC_ERUPTION = "volcanic_eruption"
    EARTHQUAKE = "earthquake"
    FLOOD = "flood"
    OTHER = "other"


class DeductiblePeril(StrEnum):
    WIND_HAIL = "wind_hail"
    NAMED_STORM = "named_storm"
    HURRICANE = "hurricane"
    ROOF = "roof"
    WILDFIRE = "wildfire"
    EARTHQUAKE = "earthquake"
    WATER_DAMAGE = "water_damage"
    OTHER = "other"


class Deductible(Contract):
    """A peril-specific deductible: exactly one of amount_cents or pct."""

    peril: DeductiblePeril
    amount_cents: Cents | None = None
    pct: Annotated[Decimal, Field(gt=0, le=100, allow_inf_nan=False)] | None = None

    @model_validator(mode="after")
    def _exactly_one(self) -> "Deductible":
        if (self.amount_cents is None) == (self.pct is None):
            raise ValueError("Deductible needs exactly one of amount_cents or pct")
        return self


# ---------------------------------------------------------------------------
# Provenance and documents
# ---------------------------------------------------------------------------


class SourceRef(Contract):
    doc_id: str                # sha256 of file bytes
    page: Annotated[int, Field(ge=1)]  # 1-indexed
    bbox: tuple[float, float, float, float] | None = None  # normalized 0-1: x0, y0, x1, y1 (top-left origin)
    quote: Annotated[str, Field(min_length=1, max_length=500)] | None = None

    _check_doc_id = field_validator("doc_id")(classmethod(lambda cls, v: _check_sha256(v)))

    @field_validator("bbox")
    @classmethod
    def _bbox_normalized(cls, v: tuple[float, float, float, float] | None):
        if v is None:
            return v
        x0, y0, x1, y1 = v
        if not all(0.0 <= c <= 1.0 for c in v):
            raise ValueError("bbox coordinates must be normalized to [0, 1]")
        if not (x0 < x1 and y0 < y1):
            raise ValueError("bbox must satisfy x0 < x1 and y0 < y1")
        return v


class DocType(StrEnum):
    DEC_PAGE = "dec_page"                 # new or renewal declarations
    CANCELLATION = "cancellation_notice"
    NONRENEWAL = "nonrenewal_notice"
    EVIDENCE_OF_INSURANCE = "eoi"         # EOI / binder / ACORD-style evidence
    FLOOD_DEC = "flood_dec_page"
    MASTER_POLICY = "master_policy"       # condo/PUD association policy
    OTHER = "other"


Channel = Literal["upload", "email", "carrier_feed", "fax", "mail_scan"]


class Document(Contract):
    doc_id: str
    loan_id: str | None        # None until matched
    doc_type: DocType
    received_at: AwareDatetime
    channel: Channel
    classification_confidence: Confidence
    page_count: Annotated[int, Field(ge=1)] | None = None

    _check_doc_id = field_validator("doc_id")(classmethod(lambda cls, v: _check_sha256(v)))


# ---------------------------------------------------------------------------
# Facts
# ---------------------------------------------------------------------------


class FactField(StrEnum):
    POLICY_NUMBER = "policy_number"
    CARRIER_NAME = "carrier_name"
    CARRIER_NAIC = "carrier_naic"
    POLICY_FORM = "policy_form"                 # HO-3, HO-6, DP-1, DP-3, FAIR, DIC, flood...
    EFFECTIVE_DATE = "effective_date"
    EXPIRATION_DATE = "expiration_date"
    CANCELLATION_EFFECTIVE_DATE = "cancellation_effective_date"
    NAMED_INSURED = "named_insured"
    PROPERTY_ADDRESS = "property_address"
    MORTGAGEE_NAME = "mortgagee_name"
    MORTGAGEE_LOAN_NUMBER = "mortgagee_loan_number"
    MORTGAGEE_SUCCESSORS_ASSIGNS = "mortgagee_successors_assigns"  # bool
    DWELLING_COVERAGE_CENTS = "dwelling_coverage_cents"
    LOSS_SETTLEMENT_DWELLING = "loss_settlement_dwelling"  # replacement_cost | acv | unknown
    LOSS_SETTLEMENT_ROOF = "loss_settlement_roof"
    DEDUCTIBLE_ALL_PERILS_CENTS = "deductible_all_perils_cents"
    DEDUCTIBLES_OTHER = "deductibles_other"      # list of Deductible
    PERILS_COVERED = "perils_covered"            # normalized list of Peril
    PERILS_EXCLUDED = "perils_excluded"          # normalized list of Peril
    ANNUAL_PREMIUM_CENTS = "annual_premium_cents"
    FLOOD_BUILDING_COVERAGE_CENTS = "flood_building_coverage_cents"


FACT_VALUE_TYPES: dict[FactField, Any] = {
    FactField.POLICY_NUMBER: NonEmptyStr,
    FactField.CARRIER_NAME: NonEmptyStr,
    FactField.CARRIER_NAIC: Annotated[str, Field(pattern=r"^\d{5}$")],
    FactField.POLICY_FORM: PolicyForm,
    FactField.EFFECTIVE_DATE: date,
    FactField.EXPIRATION_DATE: date,
    FactField.CANCELLATION_EFFECTIVE_DATE: date,
    FactField.NAMED_INSURED: NonEmptyStr,
    FactField.PROPERTY_ADDRESS: Address,
    FactField.MORTGAGEE_NAME: NonEmptyStr,
    FactField.MORTGAGEE_LOAN_NUMBER: NonEmptyStr,
    FactField.MORTGAGEE_SUCCESSORS_ASSIGNS: bool,
    FactField.DWELLING_COVERAGE_CENTS: Cents,
    FactField.LOSS_SETTLEMENT_DWELLING: LossSettlement,
    FactField.LOSS_SETTLEMENT_ROOF: LossSettlement,
    FactField.DEDUCTIBLE_ALL_PERILS_CENTS: Cents,
    FactField.DEDUCTIBLES_OTHER: list[Deductible],
    FactField.PERILS_COVERED: list[Peril],
    FactField.PERILS_EXCLUDED: list[Peril],
    FactField.ANNUAL_PREMIUM_CENTS: Cents,
    FactField.FLOOD_BUILDING_COVERAGE_CENTS: Cents,
}
assert set(FACT_VALUE_TYPES) == set(FactField), "every FactField needs a value type"

_FACT_ADAPTERS: dict[FactField, TypeAdapter] = {f: TypeAdapter(t) for f, t in FACT_VALUE_TYPES.items()}

# Reject floats and numeric strings for money: "$1,200.50" must be parsed by the
# extractor into 120050, never coerced here.
_MONEY_FIELDS = {f for f, t in FACT_VALUE_TYPES.items() if t is Cents}


def coerce_fact_value(field: FactField, value: Any) -> Any:
    """Validate/coerce a raw value (e.g. from JSON) to the type for `field`."""
    if field in _MONEY_FIELDS and (isinstance(value, bool) or not isinstance(value, int)):
        raise ValueError(f"{field} must be integer cents, got {type(value).__name__}")
    return _FACT_ADAPTERS[field].validate_python(value)


class Fact(Contract):
    fact_id: NonEmptyStr
    loan_id: NonEmptyStr
    policy_key: NonEmptyStr    # make_policy_key(carrier, policy number)
    field: FactField
    value: Any
    source: SourceRef          # no source location, no fact
    confidence: Confidence     # extractor's calibrated confidence, 0-1
    extracted_by: NonEmptyStr  # "claude-<model>@prompt-v3"
    observed_at: AwareDatetime # when we learned it

    @field_validator("value", mode="before")
    @classmethod
    def _value_matches_field(cls, v: Any, info: ValidationInfo) -> Any:
        field = info.data.get("field")
        if field is None:  # field itself failed validation; that error is reported
            return v
        return coerce_fact_value(field, v)


# ---------------------------------------------------------------------------
# Rules and findings
# ---------------------------------------------------------------------------


class RuleStatus(StrEnum):
    PASS = "pass"
    FAIL = "fail"
    UNKNOWN = "unknown"        # required facts missing or low confidence
    NOT_APPLICABLE = "n/a"


RULE_ID_PATTERN = r"^[RG]-\d{2}@\d{4}-\d{2}-\d{2}$"  # e.g. "R-03@2026-08-12"


class Finding(Contract):
    finding_id: NonEmptyStr
    loan_id: NonEmptyStr
    rule_id: Annotated[str, Field(pattern=RULE_ID_PATTERN)]
    status: RuleStatus
    reason_codes: list[ReasonCode] = []  # e.g. LKCA_DECREASE, SERVICING_TRANSFER, MISSING_FACT
    explanation: NonEmptyStr   # deterministic template, not LLM prose
    fact_ids: list[str]
    source_citation: NonEmptyStr  # guideline section implemented
    evaluated_as_of: date


# ---------------------------------------------------------------------------
# Routing
# ---------------------------------------------------------------------------


class Action(StrEnum):
    AUTO_CLEAR = "auto_clear"
    DRAFT_BORROWER_NOTICE = "draft_borrower_notice"   # human approves before send
    REQUEST_DOCUMENT = "request_document"             # ask borrower/agent/carrier
    HUMAN_REVIEW = "human_review"


class Decision(Contract):
    decision_id: NonEmptyStr
    finding_ids: Annotated[list[str], Field(min_length=1)]
    loan_id: NonEmptyStr
    action: Action
    confidence: Confidence
    decided_by: Literal["jev", "llm_fallback", "threshold", "human"]
    model_version: str | None
    reason_codes: list[ReasonCode]

    @model_validator(mode="after")
    def _model_version_for_models(self) -> "Decision":
        if self.decided_by in ("jev", "llm_fallback") and not self.model_version:
            raise ValueError("model-made decisions must record model_version")
        return self


# ---------------------------------------------------------------------------
# Servicing data (received, not extracted)
# ---------------------------------------------------------------------------


class Loan(Contract):
    loan_id: NonEmptyStr
    servicer_name: NonEmptyStr              # current servicer, for mortgagee check
    prior_servicer_names: list[str] = []    # for servicing-transfer detection
    property_address: Address
    property_type: Literal["sfr_1_4", "condo_unit", "pud", "coop"]
    investor: Literal["fnma"]               # v0
    upb_cents: Cents
    escrowed: bool
    in_sfha: bool                           # from the loan's flood determination
    last_known_coverage_cents: Cents | None  # LKCA, see R-03
