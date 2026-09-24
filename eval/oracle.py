"""Oracle extractor: replays truth as Facts. Used only to self-test the harness."""

from __future__ import annotations

from contracts.clock import Clock
from contracts.models import Document, Fact, SourceRef, stable_id
from golden.truth import Manifest


class OracleExtractor:
    name = "oracle@m0"

    def __init__(self, manifest: Manifest):
        self._docs = {d.doc_id: d for d in manifest.docs}

    def extract(self, doc: Document, content: bytes, clock: Clock) -> list[Fact]:
        truth = self._docs[doc.doc_id]
        return [
            Fact(
                fact_id=stable_id("fact", doc.doc_id, f.policy_key, f.field, i),
                loan_id=truth.loan_id, policy_key=f.policy_key, field=f.field, value=f.value,
                source=SourceRef(doc_id=doc.doc_id, page=f.page, bbox=f.bbox, quote=f.quote),
                confidence=1.0, extracted_by=self.name, observed_at=clock.now(),
            )
            for i, f in enumerate(truth.facts)
        ]
