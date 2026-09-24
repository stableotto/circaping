---
description: Run the golden-set eval harness and summarize the report
argument-hint: "[--split dev|validation|test] [--extractor text-baseline|null|oracle] [--allow-test] [--strict]"
---

Run the eval harness from the repo root:

```
.venv/bin/python -m eval.run $ARGUMENTS
```

(If `.venv` does not exist, create it first: `python3.12 -m venv .venv && .venv/bin/pip install -e ".[dev]"`.)

Then report back:
1. Each line of the Targets section and whether it was MET, MISSED, FAILED, or n/a.
2. Any nonzero unsafe auto-clears, provenance errors, or spurious facts, with the details.
3. The fields with the lowest accuracy and the rules with the lowest status accuracy, with their confusion matrices.
4. Compared with the previous run, if one appears earlier in this conversation: what moved.

Never tune anything against the `test` split. Report on it only when explicitly asked (`--allow-test`).
