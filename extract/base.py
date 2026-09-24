"""Extractor interface: document bytes -> Facts with provenance.

Models extract; rules decide. An extractor never emits a compliance judgement,
and never emits a Fact without a SourceRef pointing into the document it read.
"""

from __future__ import annotations

from typing import Protocol

from contracts.clock import Clock
from contracts.models import Document, Fact


class Extractor(Protocol):
    name: str  # recorded as Fact.extracted_by, e.g. "claude-<model>@prompt-v3"

    def extract(self, doc: Document, content: bytes, clock: Clock) -> list[Fact]:
        """Return every fact found in `content`.

        `doc.loan_id` must be set (documents are matched to a loan before extraction).
        Every returned Fact must have source.doc_id == doc.doc_id and a page within the document.
        """
        ...


class NullExtractor:
    """Finds nothing. Floor for the eval harness."""

    name = "null@m0"

    def extract(self, doc: Document, content: bytes, clock: Clock) -> list[Fact]:
        return []
