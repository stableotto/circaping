"""Discovers rule modules and evaluates the version of each rule in force on as_of."""

from __future__ import annotations

import importlib
import pkgutil
from datetime import date
from types import ModuleType

import rules
from contracts.models import Fact, Finding, Loan
from rules.base import rule_code, validate_rule_module


def load_rules() -> list[ModuleType]:
    mods = []
    for info in pkgutil.iter_modules(rules.__path__):
        if info.name.startswith(("r_", "g_")):
            mod = importlib.import_module(f"rules.{info.name}")
            validate_rule_module(mod)
            mods.append(mod)
    return sorted(mods, key=lambda m: m.RULE_ID)


def rules_in_force(as_of: date, mods: list[ModuleType] | None = None) -> list[ModuleType]:
    mods = load_rules() if mods is None else mods
    active: dict[str, ModuleType] = {}
    for m in mods:
        end = getattr(m, "EFFECTIVE_TO", None)
        if m.EFFECTIVE_FROM <= as_of and (end is None or as_of < end):
            code = rule_code(m.RULE_ID)
            if code in active:
                raise RuntimeError(f"two versions of {code} in force on {as_of}")
            active[code] = m
    return [active[c] for c in sorted(active)]


def implemented_rule_codes(as_of: date) -> set[str]:
    return {rule_code(m.RULE_ID) for m in rules_in_force(as_of)}


def evaluate_loan(loan: Loan, facts: list[Fact], as_of: date) -> list[Finding]:
    return [m.evaluate(loan, facts, as_of) for m in rules_in_force(as_of)]
