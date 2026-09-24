"""Synthetic golden dataset generator.

    python -m golden.generate --seed 7 --loans-per-family 20

Writes <out>/docs/<doc_id>.pdf and <out>/manifest.json (loans, documents, truth,
and the dev/validation/test split). Output is byte-for-byte deterministic for a
given seed and generator version, so doc_ids are stable across runs.

Fictional carriers, people, servicers, and addresses only.
"""

from __future__ import annotations

import argparse
import io
import random
import shutil
from pathlib import Path

from pypdf import PdfReader, PdfWriter

from contracts.models import RuleStatus, sha256_hex
from golden.scenarios import (
    ALL_RULES,
    DOC_TYPE_FOR_TERM,
    FAMILIES,
    LoanCase,
    ScenarioFactory,
    r04_status,
    received_at,
    render_dec_page,
)
from golden.truth import DocTruth, LoanTruth, Manifest, Split

GENERATOR_VERSION = "m0.1"
DEFAULT_SEED = 7
DEFAULT_LOANS_PER_FAMILY = 20
DEFAULT_OUT = Path(__file__).resolve().parent / "out"
CHANNELS = ["upload", "email", "carrier_feed", "fax", "mail_scan"]
SPLIT_FRACTIONS: list[tuple[Split, float]] = [("dev", 0.6), ("validation", 0.2), ("test", 0.2)]


def _rotate(pdf: bytes) -> bytes:
    reader = PdfReader(io.BytesIO(pdf))
    writer = PdfWriter()
    for page in reader.pages:
        page.rotate(90)
        writer.add_page(page)
    # Fixed trailer ID keeps the bytes (and so doc_id) deterministic.
    writer._ID = None  # noqa: SLF001 - pypdf generates a random ID otherwise
    buf = io.BytesIO()
    writer.write(buf)
    return buf.getvalue()


def _assign_splits(cases_by_family: dict[int, list[LoanCase]], rng: random.Random) -> dict[str, Split]:
    """60/20/20 by loan, stratified by family, so every split sees every family and no loan spans splits."""
    out: dict[str, Split] = {}
    for fam in sorted(cases_by_family):
        cases = list(cases_by_family[fam])
        rng.shuffle(cases)
        n = len(cases)
        cut1 = round(n * SPLIT_FRACTIONS[0][1])
        cut2 = cut1 + round(n * SPLIT_FRACTIONS[1][1])
        for i, case in enumerate(cases):
            out[case.loan.loan_id] = "dev" if i < cut1 else ("validation" if i < cut2 else "test")
    return out


def _check_case(case: LoanCase) -> None:
    """Guard scenario intent against arithmetic slips in the generator itself."""
    assert set(case.expected) == set(ALL_RULES), case.scenario
    in_force = case.terms[-1]
    if case.expected["R-04"][0] == RuleStatus.PASS:
        assert r04_status(in_force) == RuleStatus.PASS, case.scenario
    if case.expected["R-03"][0] == RuleStatus.PASS:
        assert case.loan.last_known_coverage_cents is not None
        assert in_force.dwelling_cents >= case.loan.last_known_coverage_cents, case.scenario
    for t in case.terms[1:]:
        assert t.is_renewal and t.effective <= case.as_of < t.expiration, case.scenario
    assert case.terms[-1].effective <= case.as_of < case.terms[-1].expiration, case.scenario


def generate(
    seed: int = DEFAULT_SEED,
    loans_per_family: int = DEFAULT_LOANS_PER_FAMILY,
    families: list[int] | None = None,
    out: Path = DEFAULT_OUT,
) -> Manifest:
    families = sorted(families or FAMILIES)
    rng = random.Random(seed)
    factory = ScenarioFactory(rng)

    cases_by_family: dict[int, list[LoanCase]] = {}
    for fam in families:
        cases_by_family[fam] = [FAMILIES[fam](factory) for _ in range(loans_per_family)]
    splits = _assign_splits(cases_by_family, random.Random(seed + 1))

    if out.exists():
        shutil.rmtree(out)
    (out / "docs").mkdir(parents=True)

    loans: list[LoanTruth] = []
    docs: list[DocTruth] = []
    for fam in families:
        for case in cases_by_family[fam]:
            _check_case(case)
            doc_ids: list[str] = []
            for term in case.terms:
                variant = rng.choices(["clean", "stray_page", "rotated"], weights=[6, 2, 2])[0]
                pdf, facts, pages = render_dec_page(term, stray_first_page=variant == "stray_page")
                if variant == "rotated":
                    pdf = _rotate(pdf)
                doc_id = sha256_hex(pdf)
                rel = f"docs/{doc_id}.pdf"
                (out / rel).write_bytes(pdf)
                doc_ids.append(doc_id)
                docs.append(DocTruth(
                    doc_id=doc_id, file=rel, loan_id=case.loan.loan_id, family=fam, variant=variant,
                    doc_type=DOC_TYPE_FOR_TERM, is_renewal=term.is_renewal,
                    renews_policy_key=term.renews_policy_key, received_at=received_at(term, rng),
                    channel=rng.choice(CHANNELS), page_count=pages, facts=facts,
                ))
            loans.append(LoanTruth(
                loan=case.loan, family=fam, scenario=case.scenario, split=splits[case.loan.loan_id],
                as_of=case.as_of, doc_ids=doc_ids, expected_findings=case.expected_findings(),
            ))

    manifest = Manifest(generator_version=GENERATOR_VERSION, seed=seed, families=families, loans=loans, docs=docs)
    (out / "manifest.json").write_text(manifest.model_dump_json(indent=1))
    return manifest


def load_manifest(root: Path = DEFAULT_OUT) -> Manifest:
    return Manifest.model_validate_json((root / "manifest.json").read_text())


def ensure_dataset(root: Path = DEFAULT_OUT, seed: int = DEFAULT_SEED,
                   loans_per_family: int = DEFAULT_LOANS_PER_FAMILY) -> Manifest:
    """Load the dataset at `root`, regenerating it if missing or from another generator version/seed."""
    path = root / "manifest.json"
    if path.exists():
        m = load_manifest(root)
        if m.generator_version == GENERATOR_VERSION and m.seed == seed:
            return m
    return generate(seed=seed, loans_per_family=loans_per_family, out=root)


def main(argv: list[str] | None = None) -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--seed", type=int, default=DEFAULT_SEED)
    ap.add_argument("--loans-per-family", type=int, default=DEFAULT_LOANS_PER_FAMILY)
    ap.add_argument("--families", type=lambda s: [int(x) for x in s.split(",")], default=None,
                    help="comma-separated family numbers (default: all implemented)")
    ap.add_argument("--out", type=Path, default=DEFAULT_OUT)
    args = ap.parse_args(argv)
    m = generate(args.seed, args.loans_per_family, args.families, args.out)
    by_split = {s: len(m.loans_in(s)) for s, _ in SPLIT_FRACTIONS}
    print(f"wrote {len(m.docs)} documents for {len(m.loans)} loans to {args.out} "
          f"(families {m.families}; loans by split {by_split})")


if __name__ == "__main__":
    main()
