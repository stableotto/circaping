"""DecisionModel interface. The router answers bounded questions; it never decides compliance.

Implementations (M3): Jev adapter (production), LLM fallback, and a deterministic
threshold-only model for tests. Every probability must be calibrated on the
golden dev split before thresholds in thresholds.yaml are trusted.
"""

from __future__ import annotations

from typing import Protocol

from contracts.models import DocType, Document, Fact, Finding, Loan


class DecisionModel(Protocol):
    name: str
    version: str

    def classify_document(self, text: str) -> dict[DocType, float]:
        """Probability for each DocType (sums to 1)."""
        ...

    def is_renewal_of(self, doc_facts: list[Fact], prior_facts: list[Fact]) -> float:
        """P(document A renews policy B)."""
        ...

    def mortgagee_refers_to(self, mortgagee: str, servicer: str) -> float:
        """P(mortgagee string names this servicer). Used by R-07 fuzzy matching."""
        ...

    def belongs_to_loan(self, doc: Document, doc_facts: list[Fact], loan: Loan) -> float:
        """P(document belongs to loan)."""
        ...

    def escalation_safe(self, findings: list[Finding], facts: list[Fact]) -> float:
        """Score that automated handling is safe for this loan's current findings."""
        ...
