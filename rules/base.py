"""Rule module contract.

Each rule lives in rules/r_XX_<name>.py and exports:

    RULE_ID: str               # "R-03@2026-08-12": rule code @ version date
    EFFECTIVE_FROM: date       # first as-of date this version applies to
    EFFECTIVE_TO: date | None  # exclusive; None = current
    SOURCE: str                # verified guide section + version date (human-confirmed)
    REQUIRED_FIELDS: frozenset[FactField]
    def evaluate(loan: Loan, facts: list[Fact], as_of: date) -> Finding

Rules are pure: no I/O, no clock, no model calls. A rule returns UNKNOWN (never
guesses) when a required fact is missing or below the confidence floor.
"""

from __future__ import annotations

from datetime import date
from functools import cache
from pathlib import Path
from types import ModuleType
from typing import Any

import yaml

from contracts.models import Fact, FactField, Finding, Loan, RuleStatus, stable_id

CONFIG_PATH = Path(__file__).with_name("config.yaml")
REQUIRED_EXPORTS = ("RULE_ID", "EFFECTIVE_FROM", "SOURCE", "REQUIRED_FIELDS", "evaluate")


@cache
def config() -> dict[str, Any]:
    return yaml.safe_load(CONFIG_PATH.read_text())


def confidence_floor() -> float:
    return float(config()["confidence_floor"])


def rule_code(rule_id: str) -> str:
    """'R-03@2026-08-12' -> 'R-03'."""
    return rule_id.split("@", 1)[0]


def validate_rule_module(mod: ModuleType) -> None:
    missing = [name for name in REQUIRED_EXPORTS if not hasattr(mod, name)]
    if missing:
        raise TypeError(f"{mod.__name__} is missing {missing}")
    if not mod.SOURCE.strip():
        raise TypeError(f"{mod.__name__} has an empty SOURCE")


def usable_facts(facts: list[Fact], field: FactField) -> list[Fact]:
    floor = confidence_floor()
    return [f for f in facts if f.field == field and f.confidence >= floor]


def make_finding(loan: Loan, rule_id: str, source: str, status: RuleStatus, explanation: str,
                 facts: list[Fact], as_of: date, reason_codes: list[str] | None = None) -> Finding:
    fact_ids = sorted(f.fact_id for f in facts)
    return Finding(
        finding_id=stable_id("finding", loan.loan_id, rule_id, as_of, *fact_ids),
        loan_id=loan.loan_id, rule_id=rule_id, status=status, reason_codes=reason_codes or [],
        explanation=explanation, fact_ids=fact_ids, source_citation=source, evaluated_as_of=as_of,
    )
