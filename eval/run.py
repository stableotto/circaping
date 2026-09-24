"""Eval harness: the verifier. Nothing is "done" until it passes here.

    python -m eval.run                          # dev split, text-baseline extractor
    python -m eval.run --extractor oracle       # harness self-test: must score 100%
    python -m eval.run --split test --allow-test

Scores extraction (per-field exact match, source-page accuracy, calibration),
rule status accuracy for every implemented rule, and routing safety. Exits 2 if
any loan whose truth is FAIL/UNKNOWN was auto-cleared; with --strict, exits 1
if any applicable target is missed.
"""

from __future__ import annotations

import argparse
import json
import sys
from collections import defaultdict
from dataclasses import asdict
from pathlib import Path
from typing import Any

from contracts.clock import SimulatedClock
from contracts.models import Action, Decision, Document, Fact, RuleStatus
from eval import targets
from eval.metrics import confusion, expected_calibration_error, values_match
from eval.oracle import OracleExtractor
from extract.base import Extractor, NullExtractor
from extract.text_baseline import TextBaselineExtractor
from golden.generate import DEFAULT_OUT, DEFAULT_SEED, ensure_dataset
from golden.truth import DocTruth, LoanTruth, Manifest
from rules.base import rule_code
from rules.engine import evaluate_loan, implemented_rule_codes

REPORT_DIR = Path(__file__).resolve().parent / "reports"
EXTRACTORS = ("text-baseline", "null", "oracle")


def make_extractor(name: str, manifest: Manifest) -> Extractor:
    if name == "null":
        return NullExtractor()
    if name == "oracle":
        return OracleExtractor(manifest)
    if name == "text-baseline":
        return TextBaselineExtractor()
    raise ValueError(f"unknown extractor {name!r}; choose from {EXTRACTORS}")


# ---------------------------------------------------------------------------
# Extraction
# ---------------------------------------------------------------------------


def run_extraction(extractor: Extractor, docs: list[DocTruth], root: Path) -> tuple[dict[str, list[Fact]], list[str]]:
    """Returns facts by doc_id, plus provenance violations."""
    out: dict[str, list[Fact]] = {}
    violations: list[str] = []
    for d in docs:
        doc = Document(
            doc_id=d.doc_id, loan_id=d.loan_id, doc_type=d.doc_type, received_at=d.received_at,
            channel=d.channel, classification_confidence=1.0, page_count=d.page_count,
        )  # M0: classification and loan matching come from truth; M1 scores them.
        facts = extractor.extract(doc, (root / d.file).read_bytes(), SimulatedClock(d.received_at))
        for f in facts:
            if f.source.doc_id != d.doc_id or f.source.page > d.page_count or f.loan_id != d.loan_id:
                violations.append(f"{f.fact_id}: source {f.source.doc_id[:12]} p{f.source.page} "
                                  f"not within doc {d.doc_id[:12]} ({d.page_count} pages)")
        out[d.doc_id] = facts
    return out, violations


def _key(doc: DocTruth, multi_policy: bool, policy_key: str, field: str) -> tuple:
    return (doc.doc_id, policy_key, field) if multi_policy else (doc.doc_id, field)


def score_extraction(docs: list[DocTruth], predicted: dict[str, list[Fact]]) -> dict[str, Any]:
    per_field: dict[str, dict[str, int]] = defaultdict(lambda: defaultdict(int))
    confidences: list[float] = []
    correct_flags: list[bool] = []
    policy_key_hits = policy_key_total = 0

    for d in docs:
        multi = len({f.policy_key for f in d.facts}) > 1
        truth = {_key(d, multi, f.policy_key, f.field): f for f in d.facts}
        preds: dict[tuple, list[Fact]] = defaultdict(list)
        for p in predicted.get(d.doc_id, []):
            preds[_key(d, multi, p.policy_key, p.field)].append(p)
            if not multi and d.facts:
                policy_key_total += 1
                policy_key_hits += p.policy_key == d.facts[0].policy_key

        for key, t in truth.items():
            stats = per_field[t.field.value]
            stats["truth"] += 1
            ps = preds.get(key, [])
            if not ps:
                stats["missing"] += 1
                continue
            ok = all(values_match(p.value, t.value) for p in ps)
            if len(ps) > 1:
                stats["duplicate"] += 1
            if ok:
                stats["value_correct"] += 1
                stats["page_correct"] += all(p.source.page == t.page for p in ps)
            else:
                stats["wrong"] += 1
            for p in ps:
                confidences.append(p.confidence)
                correct_flags.append(values_match(p.value, t.value))
        for key, ps in preds.items():
            if key not in truth:
                per_field[ps[0].field.value]["spurious"] += len(ps)
                confidences.extend(p.confidence for p in ps)
                correct_flags.extend(False for _ in ps)

    def acc(fields: set[str] | None) -> tuple[float | None, int]:
        rows = [s for f, s in per_field.items() if fields is None or f in fields]
        n = sum(s["truth"] for s in rows)
        return (sum(s["value_correct"] for s in rows) / n if n else None), n

    key_acc, key_n = acc({f.value for f in targets.KEY_FIELDS})
    all_acc, all_n = acc(None)
    n_correct = sum(s["value_correct"] for s in per_field.values())
    page_acc = sum(s["page_correct"] for s in per_field.values()) / n_correct if n_correct else None
    ece, table = expected_calibration_error(confidences, correct_flags)
    return {
        "key_field_accuracy": key_acc, "key_field_count": key_n,
        "all_field_accuracy": all_acc, "all_field_count": all_n,
        "source_page_accuracy": page_acc,
        "policy_key_accuracy": policy_key_hits / policy_key_total if policy_key_total else None,
        "spurious": sum(s["spurious"] for s in per_field.values()),
        "calibration_ece": ece if confidences else None,
        "reliability": [asdict(b) for b in table],
        "per_field": {f: dict(s) for f, s in sorted(per_field.items())},
    }


# ---------------------------------------------------------------------------
# Rules and routing
# ---------------------------------------------------------------------------


def score_rules(loans: list[LoanTruth], facts_by_loan: dict[str, list[Fact]]) -> dict[str, Any]:
    pairs: dict[str, list[tuple[str, str]]] = defaultdict(list)
    reason_misses: list[str] = []
    implemented: set[str] = set()
    expected_total = 0
    for lt in loans:
        codes = implemented_rule_codes(lt.as_of)
        implemented |= codes
        expected = lt.expected_by_rule
        expected_total += len(expected)
        findings = {rule_code(f.rule_id): f for f in evaluate_loan(lt.loan, facts_by_loan.get(lt.loan.loan_id, []), lt.as_of)}
        for code in sorted(codes & set(expected)):
            want = expected[code]
            got = findings[code]
            pairs[code].append((want.status.value, got.status.value))
            if not set(want.reason_codes) <= set(got.reason_codes):
                reason_misses.append(f"{lt.loan.loan_id} {code}: want {want.reason_codes} got {got.reason_codes}")
    scored = sum(len(v) for v in pairs.values())
    hits = sum(t == p for v in pairs.values() for t, p in v)
    return {
        "implemented_rules": sorted(implemented),
        "expected_findings": expected_total,
        "scored_findings": scored,
        "status_accuracy": hits / scored if scored else None,
        "reason_code_misses": reason_misses,
        "per_rule": {code: {"accuracy": sum(t == p for t, p in v) / len(v), "n": len(v), "confusion": confusion(v)}
                     for code, v in sorted(pairs.items())},
    }


def score_routing(loans: list[LoanTruth], decisions: list[Decision]) -> dict[str, Any]:
    by_loan = {lt.loan.loan_id: lt for lt in loans}
    unsafe = []
    auto = [d for d in decisions if d.action == Action.AUTO_CLEAR]
    for d in auto:
        bad = [f.rule for f in by_loan[d.loan_id].expected_findings
               if f.status in (RuleStatus.FAIL, RuleStatus.UNKNOWN)]
        if bad:
            unsafe.append(f"{d.loan_id}: auto-cleared but truth has {bad}")
    return {
        "router_implemented": False,
        "decisions": len(decisions),
        "auto_clear_count": len(auto),
        "escalation_rate": (1 - len(auto) / len(loans)) if decisions and loans else None,
        "unsafe_auto_clears": len(unsafe),
        "unsafe_details": unsafe,
    }


# ---------------------------------------------------------------------------
# Report
# ---------------------------------------------------------------------------


def _target(value: float | None, target: float, higher_is_better: bool = True) -> str:
    if value is None:
        return "n/a"
    ok = value >= target if higher_is_better else value <= target
    return "MET" if ok else "MISSED"


def run(split: str = "dev", extractor_name: str = "text-baseline", root: Path = DEFAULT_OUT,
        seed: int = DEFAULT_SEED) -> dict[str, Any]:
    manifest = ensure_dataset(root, seed=seed)
    loans = manifest.loans_in(split)  # type: ignore[arg-type]
    docs = manifest.docs_for(loans)
    extractor = make_extractor(extractor_name, manifest)

    predicted, violations = run_extraction(extractor, docs, root)
    extraction = score_extraction(docs, predicted)
    extraction["provenance_violations"] = violations

    facts_by_loan: dict[str, list[Fact]] = defaultdict(list)
    for d in docs:
        facts_by_loan[d.loan_id].extend(predicted[d.doc_id])
    rules_report = score_rules(loans, facts_by_loan)
    routing = score_routing(loans, decisions=[])  # M3 wires the router in here

    report = {
        "split": split, "extractor": extractor.name, "seed": manifest.seed,
        "generator_version": manifest.generator_version, "families": manifest.families,
        "loans": len(loans), "documents": len(docs),
        "extraction": extraction, "rules": rules_report, "routing": routing,
    }
    report["targets"] = {
        "key_field_accuracy": _target(extraction["key_field_accuracy"], targets.KEY_FIELD_ACCURACY),
        "provenance": "MET" if not violations else "MISSED",
        "rule_status_accuracy": _target(rules_report["status_accuracy"], targets.RULE_STATUS_ACCURACY),
        "routing_ece": "n/a",  # M3: calibration of the router's escalation score
        "unsafe_auto_clears": "MET" if routing["unsafe_auto_clears"] <= targets.MAX_UNSAFE_AUTO_CLEARS else "FAILED",
    }
    return report


def _pct(v: float | None) -> str:
    return "  n/a" if v is None else f"{100 * v:6.2f}%"


def format_report(r: dict[str, Any]) -> str:
    ex, ru, ro = r["extraction"], r["rules"], r["routing"]
    lines = [
        f"== eval: split={r['split']} extractor={r['extractor']} seed={r['seed']} "
        f"generator={r['generator_version']} families={r['families']}",
        f"   {r['loans']} loans, {r['documents']} documents",
        "",
        "-- Extraction",
        f"   key-field accuracy   {_pct(ex['key_field_accuracy'])}  (n={ex['key_field_count']}, "
        f"target >= {targets.KEY_FIELD_ACCURACY:.0%})",
        f"   all-field accuracy   {_pct(ex['all_field_accuracy'])}  (n={ex['all_field_count']})",
        f"   source-page accuracy {_pct(ex['source_page_accuracy'])}  (of correctly valued facts)",
        f"   policy-key accuracy  {_pct(ex['policy_key_accuracy'])}",
        f"   spurious facts       {ex['spurious']}",
        f"   provenance errors    {len(ex['provenance_violations'])}",
        f"   confidence ECE       {'  n/a' if ex['calibration_ece'] is None else f'{ex['calibration_ece']:.4f}'}"
        "  (informational; extractor calibration)",
        "",
        f"   {'field':32} {'truth':>6} {'ok':>6} {'page':>6} {'miss':>6} {'wrong':>6} {'spur':>6}",
    ]
    for f, s in ex["per_field"].items():
        lines.append(f"   {f:32} {s.get('truth', 0):6} {s.get('value_correct', 0):6} {s.get('page_correct', 0):6} "
                     f"{s.get('missing', 0):6} {s.get('wrong', 0):6} {s.get('spurious', 0):6}")
    lines += ["", "-- Rules"]
    if not ru["implemented_rules"]:
        lines.append(f"   0 rules implemented; {ru['expected_findings']} expected findings unscored (M2)")
    else:
        lines.append(f"   implemented: {', '.join(ru['implemented_rules'])}")
        lines.append(f"   status accuracy {_pct(ru['status_accuracy'])} over {ru['scored_findings']} findings "
                     f"(target >= {targets.RULE_STATUS_ACCURACY:.0%})")
        for code, s in ru["per_rule"].items():
            lines.append(f"   {code}: {_pct(s['accuracy'])} n={s['n']} confusion(truth->pred)={s['confusion']}")
        for m in ru["reason_code_misses"][:10]:
            lines.append(f"   reason-code miss: {m}")
    lines += ["", "-- Routing"]
    if not ro["router_implemented"]:
        lines.append("   router not implemented (M3); no decisions made, so zero auto-clears is vacuous")
    lines.append(f"   unsafe auto-clears: {ro['unsafe_auto_clears']} (target 0; nonzero fails the run)")
    for u in ro["unsafe_details"]:
        lines.append(f"   UNSAFE {u}")
    lines += ["", "-- Targets"]
    lines += [f"   {k:24} {v}" for k, v in r["targets"].items()]
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--split", choices=["dev", "validation", "test"], default="dev")
    ap.add_argument("--extractor", choices=EXTRACTORS, default="text-baseline")
    ap.add_argument("--root", type=Path, default=DEFAULT_OUT, help="golden dataset directory")
    ap.add_argument("--seed", type=int, default=DEFAULT_SEED)
    ap.add_argument("--allow-test", action="store_true", help="required to score the held-out test split")
    ap.add_argument("--strict", action="store_true", help="exit 1 if any applicable target is missed")
    ap.add_argument("--json", type=Path, default=None, help="write the full report here "
                    "(default eval/reports/latest-<split>.json)")
    args = ap.parse_args(argv)

    if args.split == "test" and not args.allow_test:
        ap.error("the test split is held out; pass --allow-test to report on it (do not tune against it)")

    report = run(args.split, args.extractor, args.root, args.seed)
    print(format_report(report))
    out = args.json or REPORT_DIR / f"latest-{args.split}.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(report, indent=1, default=str))
    print(f"\nfull report: {out}")

    if report["routing"]["unsafe_auto_clears"] > targets.MAX_UNSAFE_AUTO_CLEARS:
        return 2
    if args.strict and any(v in ("MISSED", "FAILED") for v in report["targets"].values()):
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
