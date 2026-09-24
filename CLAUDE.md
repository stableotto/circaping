# Servicer Insurance Tracking Engine

For each mortgage loan, answer: is the property insured in a way that satisfies the
investor's requirements right now, and if not, what is the next compliant action?
The full spec is in `SPEC.md`. Current milestone: **M0 done; next is M1** (classification + extraction).

Note: `check.py`, `config.json`, `requirements.txt` and `.github/workflows/check.yml` are an
unrelated legacy script that predates this project. Leave them alone.

## Non-negotiables

1. Models extract. Rules decide. The router routes. No LLM output is ever a compliance determination.
2. Every Fact has a `SourceRef` (doc, page, optional bbox + quote). No source, no fact.
3. Loan state is an append-only event log (M2). Any finding must replay exactly as of any date.
4. Every rule cites its source in `SOURCE` and has golden tests. A human verifies `SOURCE`
   against the primary text before the rule ships. Never mark a rule verified yourself.
5. Rules are versioned by effective date (`RULE_ID = "R-03@2026-08-12"`, `EFFECTIVE_FROM`/`EFFECTIVE_TO`).
6. When unsure, return UNKNOWN / escalate. Never guess.
7. Synthetic data only. Fictional carriers, people, servicers, addresses. No real borrower data.
8. No sending borrower notices (drafts only) and no force-placed insurance recommendations. Ever.

## Commands

```
python3.12 -m venv .venv && .venv/bin/pip install -e ".[dev]"   # setup
.venv/bin/python -m pytest                                        # tests
.venv/bin/python -m golden.generate                               # regenerate golden set -> golden/out/
.venv/bin/python -m eval.run                                      # /eval: dev split, text-baseline
.venv/bin/python -m eval.run --extractor oracle                   # harness self-test (must be 100%)
```

`/eval` wraps `eval.run`. The eval exits 2 on any unsafe auto-clear. Never tune on `--split test`.

## Layout

- `contracts/` Pydantic models + `Clock`. **Frozen.** Change only through a separate contracts PR a human reviews.
- `golden/` synthetic PDF generator (`scenarios.py` families, `pdf.py` builder that records truth
  coordinates, `truth.py` schema, `generate.py` CLI + 60/20/20 split by loan, stratified by family).
- `eval/` harness (`run.py`), metrics (ECE, confusion), targets, oracle extractor.
- `extract/` `Extractor` protocol, `NullExtractor`, `TextBaselineExtractor` (regex floor, not M1).
- `rules/` `base.py` module contract, `engine.py` discovery + effective-date selection, `config.yaml` thresholds.
- `route/` `DecisionModel` protocol, `thresholds.yaml`.
- `ingest/ state/ review/ audit/` placeholders for later milestones. `fixtures/carriers.json` fictional catalog.

## Conventions

- Money is `int` cents everywhere; the contracts reject floats and strings for money fields.
  Percentages are `Decimal`. Datetimes are timezone-aware. Use `Clock`, never `datetime.now()`.
- IDs that feed replay are deterministic: `stable_id(prefix, *parts)`. `doc_id` = sha256 of file bytes.
- `policy_key` = `make_policy_key(carrier_name, policy_number)`.
- Thresholds live in YAML (`rules/config.yaml`, `route/thresholds.yaml`), never in code.
- Rule modules: `rules/r_XX_<name>.py` exporting `RULE_ID`, `EFFECTIVE_FROM`, `SOURCE`,
  `REQUIRED_FIELDS`, and pure `evaluate(loan, facts, as_of) -> Finding`. Use `rules.base.make_finding`
  and `usable_facts` (applies the confidence floor). The engine picks them up automatically.
- Golden truth is written from scenario intent, never by calling rule code. When a rule's verified
  source changes the logic, update the scenario's expected outcomes in the same PR.
- Generator output is byte-deterministic (`invariant=1`); bump `GENERATOR_VERSION` when output changes.
