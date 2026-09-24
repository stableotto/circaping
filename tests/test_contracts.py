from datetime import UTC, date, datetime, timedelta
from decimal import Decimal

import pytest
from hypothesis import given
from hypothesis import strategies as st
from pydantic import ValidationError

from contracts import (
    Action,
    Address,
    Decision,
    Deductible,
    Document,
    Fact,
    FactField,
    Finding,
    Loan,
    LossSettlement,
    RuleStatus,
    SimulatedClock,
    SourceRef,
    make_policy_key,
    sha256_hex,
)

DOC = sha256_hex(b"doc")
NOW = datetime(2027, 1, 5, 12, tzinfo=UTC)


def fact(field, value, **kw):
    base = dict(fact_id="f1", loan_id="L1", policy_key="ACME:1", field=field, value=value,
                source=SourceRef(doc_id=DOC, page=1), confidence=0.99, extracted_by="t@1", observed_at=NOW)
    base.update(kw)
    return Fact(**base)


class TestSourceRef:
    def test_valid(self):
        s = SourceRef(doc_id=DOC, page=2, bbox=(0.1, 0.2, 0.3, 0.4), quote="Coverage A: $1")
        assert s.page == 2

    @pytest.mark.parametrize("kw", [
        {"doc_id": "not-a-hash"},
        {"doc_id": DOC.upper()},
        {"page": 0},
        {"bbox": (0.5, 0.1, 0.4, 0.2)},   # x0 > x1
        {"bbox": (0.1, 0.1, 1.2, 0.2)},   # out of range
    ])
    def test_rejects(self, kw):
        with pytest.raises(ValidationError):
            SourceRef(**{"doc_id": DOC, "page": 1, **kw})

    def test_frozen(self):
        s = SourceRef(doc_id=DOC, page=1)
        with pytest.raises(ValidationError):
            s.page = 3  # type: ignore[misc]


class TestFactValues:
    def test_money_must_be_int_cents(self):
        assert fact(FactField.DWELLING_COVERAGE_CENTS, 41_200_000).value == 41_200_000
        for bad in (412000.5, "412000", True, -1):
            with pytest.raises(ValidationError):
                fact(FactField.DWELLING_COVERAGE_CENTS, bad)

    def test_dates_parse_from_json(self):
        f = fact(FactField.EFFECTIVE_DATE, "2027-01-15")
        assert f.value == date(2027, 1, 15)
        with pytest.raises(ValidationError):
            fact(FactField.EFFECTIVE_DATE, "01/15/2027")

    def test_enums_and_structures(self):
        assert fact(FactField.LOSS_SETTLEMENT_DWELLING, "acv").value is LossSettlement.ACV
        ded = fact(FactField.DEDUCTIBLES_OTHER, [{"peril": "wind_hail", "pct": "2"}]).value
        assert ded == [Deductible(peril="wind_hail", pct=Decimal("2"))]
        with pytest.raises(ValidationError):
            fact(FactField.PERILS_EXCLUDED, ["fire", "zombies"])
        with pytest.raises(ValidationError):
            fact(FactField.POLICY_FORM, "HO-99")

    def test_address(self):
        v = fact(FactField.PROPERTY_ADDRESS, {"line1": "1 Main St", "city": "X", "state": "TX", "zip": "75001"}).value
        assert isinstance(v, Address)
        with pytest.raises(ValidationError):
            fact(FactField.PROPERTY_ADDRESS, {"line1": "1 Main St", "city": "X", "state": "Texas", "zip": "75001"})

    def test_requires_aware_datetime_and_valid_confidence(self):
        with pytest.raises(ValidationError):
            fact(FactField.POLICY_NUMBER, "P1", observed_at=datetime(2027, 1, 1))
        with pytest.raises(ValidationError):
            fact(FactField.POLICY_NUMBER, "P1", confidence=1.2)

    def test_json_round_trip(self):
        f = fact(FactField.DEDUCTIBLES_OTHER, [{"peril": "roof", "amount_cents": 100_000}])
        assert Fact.model_validate_json(f.model_dump_json()) == f

    @given(st.integers(min_value=0, max_value=10**13))
    def test_money_round_trip(self, cents):
        f = fact(FactField.ANNUAL_PREMIUM_CENTS, cents)
        assert Fact.model_validate_json(f.model_dump_json()).value == cents


def test_deductible_needs_exactly_one_amount():
    with pytest.raises(ValidationError):
        Deductible(peril="wind_hail")
    with pytest.raises(ValidationError):
        Deductible(peril="wind_hail", pct=Decimal("2"), amount_cents=100)
    with pytest.raises(ValidationError):
        Deductible(peril="wind_hail", pct=Decimal("0"))


def test_finding_rule_id_is_versioned():
    base = dict(finding_id="x", loan_id="L", status=RuleStatus.PASS, explanation="ok", fact_ids=[],
                source_citation="B-2-01", evaluated_as_of=date(2027, 1, 1))
    Finding(rule_id="R-03@2026-08-12", reason_codes=["LKCA_DECREASE"], **base)
    for bad in ("R-03", "R3@2026-08-12", "X-03@2026-08-12"):
        with pytest.raises(ValidationError):
            Finding(rule_id=bad, **base)
    with pytest.raises(ValidationError):
        Finding(rule_id="R-03@2026-08-12", reason_codes=["lower"], **base)


def test_decision_model_version_required_for_models():
    base = dict(decision_id="d", finding_ids=["f"], loan_id="L", action=Action.HUMAN_REVIEW,
                confidence=0.5, reason_codes=[])
    Decision(decided_by="threshold", model_version=None, **base)
    with pytest.raises(ValidationError):
        Decision(decided_by="jev", model_version=None, **base)
    with pytest.raises(ValidationError):
        Decision(decided_by="human", model_version=None, **{**base, "finding_ids": []})


def test_document_and_loan():
    Document(doc_id=DOC, loan_id=None, doc_type="dec_page", received_at=NOW, channel="fax",
             classification_confidence=0.8)
    with pytest.raises(ValidationError):
        Document(doc_id=DOC, loan_id=None, doc_type="dec_page", received_at=NOW, channel="pigeon",
                 classification_confidence=0.8)
    addr = Address(line1="1 Main St", city="X", state="TX", zip="75001")
    loan = Loan(loan_id="1", servicer_name="S", property_address=addr, property_type="sfr_1_4",
                investor="fnma", upb_cents=1, escrowed=True, in_sfha=False, last_known_coverage_cents=None)
    assert loan.prior_servicer_names == []


def test_policy_key_normalization():
    a = make_policy_key("Bluebonnet Mutual Ins. Co.", "HO3-123 456")
    b = make_policy_key("BLUEBONNET MUTUAL INSURANCE COMPANY", "ho3123456")
    assert a == b == "BLUEBONNETMUTUAL:HO3123456"
    with pytest.raises(ValueError):
        make_policy_key("Acme", "--")


def test_simulated_clock():
    c = SimulatedClock(NOW)
    c.advance(timedelta(days=45))
    assert c.today() == date(2027, 2, 19)
    with pytest.raises(ValueError):
        c.advance(timedelta(days=-1))
    with pytest.raises(ValueError):
        SimulatedClock(datetime(2027, 1, 1))
