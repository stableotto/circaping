"""Tiny PDF builder that records where every labelled value lands.

Each `field_line` call draws one line of text and records an ExpectedFact with
the page, verbatim quote, and a normalized bbox (top-left origin), so truth
provenance comes from the same coordinates used to draw.
"""

from __future__ import annotations

import io
from typing import Any

from reportlab.lib.pagesizes import letter
from reportlab.pdfbase.pdfmetrics import stringWidth
from reportlab.pdfgen import canvas

from contracts.models import FactField
from golden.truth import ExpectedFact

PAGE_W, PAGE_H = letter
MARGIN = 54.0
BODY_FONT = "Helvetica"
BOLD_FONT = "Helvetica-Bold"


class PdfBuilder:
    def __init__(self, title: str):
        self._buf = io.BytesIO()
        # invariant=1 strips timestamps/random ids so bytes (and doc_id) are reproducible.
        self._c = canvas.Canvas(self._buf, pagesize=letter, invariant=1)
        self._c.setTitle(title)
        self.page = 1
        self.y = PAGE_H - MARGIN
        self.facts: list[ExpectedFact] = []

    # -- layout ------------------------------------------------------------
    def _need(self, height: float) -> None:
        if self.y - height < MARGIN:
            self.new_page()

    def new_page(self) -> None:
        self._footer()
        self._c.showPage()
        self.page += 1
        self.y = PAGE_H - MARGIN

    def _footer(self) -> None:
        self._c.setFont(BODY_FONT, 7)
        self._c.drawString(MARGIN, 30, f"Page {self.page}")

    def gap(self, pts: float = 8) -> None:
        self.y -= pts

    def heading(self, text: str, size: float = 13) -> None:
        self._need(size + 6)
        self._c.setFont(BOLD_FONT, size)
        self._c.drawString(MARGIN, self.y - size, text)
        self.y -= size + 6

    def text(self, text: str, size: float = 9.5, x: float = MARGIN) -> tuple[float, float, float, float]:
        self._need(size + 4)
        self._c.setFont(BODY_FONT, size)
        baseline = self.y - size
        self._c.drawString(x, baseline, text)
        width = stringWidth(text, BODY_FONT, size)
        top = self.y
        self.y -= size + 4
        x0, x1 = x / PAGE_W, min(1.0, (x + width) / PAGE_W)
        y0, y1 = (PAGE_H - top) / PAGE_H, (PAGE_H - baseline + 2) / PAGE_H
        return (round(x0, 4), round(y0, 4), round(x1, 4), round(min(1.0, y1), 4))

    def paragraph(self, text: str, size: float = 9, width_chars: int = 105) -> None:
        line = ""
        for word in text.split():
            if len(line) + len(word) + 1 > width_chars:
                self.text(line, size)
                line = word
            else:
                line = f"{line} {word}".strip()
        if line:
            self.text(line, size)

    # -- truth-recording lines ---------------------------------------------
    def field_line(self, text: str, policy_key: str, *fields: tuple[FactField, Any], size: float = 9.5) -> None:
        """Draw one line that states one or more facts (e.g. a policy period line states two dates)."""
        bbox = self.text(text, size)
        for field, value in fields:
            self.facts.append(
                ExpectedFact(policy_key=policy_key, field=field, value=value, page=self.page, quote=text, bbox=bbox)
            )

    def finish(self) -> bytes:
        self._footer()
        self._c.showPage()
        self._c.save()
        return self._buf.getvalue()


def money(cents: int) -> str:
    dollars, rem = divmod(cents, 100)
    return f"${dollars:,}" if rem == 0 else f"${dollars:,}.{rem:02d}"
