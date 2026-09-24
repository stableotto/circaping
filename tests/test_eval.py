from datetime import date
from types import SimpleNamespace

import pytest
from hypothesis import given
from hypothesis import strategies as st

from contracts import Action, Decision
from eval.metrics import confusion, expected_calibration_error, values_match
from eval.run import format_report, main, run, score_routing
from rules.engine import rules_in_force


def test_values_match():
    assert values_match("Lakeshore  Loan Servicing", "lakeshore loan servicing")
    assert values_match(["wind", "fire"], ["fire", "wind"])
    assert not values_match(100, 101)
    assert not values_match(date(2027, 1, 1), date(2027, 1, 2))


def test_ece_perfect_and_miscalibrated():
    assert expected_calibration_error([1.0, 1.0], [True, True])[0] == 0.0
    ece, table = expected_calibration_error([0.9] * 10, [True] * 5 + [False] * 5)
    assert ece == pytest.approx(0.4)
    assert table[0].count == 10
    assert expected_calibration_error([], []) == (0.0, [])


@given(st.lists(st.tuples(st.floats(0, 1), st.booleans()), min_size=1, max_size=200))
def test_ece_bounded(rows):
    ece, table = expected_calibration_error([c for c, _ in rows], [k for _, k in rows])
    assert 0.0 <= ece <= 1.0
    assert sum(b.count for b in table) == len(rows)


def test_confusion():
    assert confusion([("pass", "pass"), ("fail", "pass"), ("fail", "fail")]) == {
        "fail": {"pass": 1, "fail": 1}, "pass": {"pass": 1}}


def test_oracle_scores_perfectly(small_dataset):
    root, m = small_dataset
    r = run("dev", "oracle", root, seed=m.seed)
    ex = r["extraction"]
    assert ex["key_field_accuracy"] == 1.0 and ex["source_page_accuracy"] == 1.0
    assert ex["spurious"] == 0 and not ex["provenance_violations"]
    assert r["routing"]["unsafe_auto_clears"] == 0
    assert "Targets" in format_report(r)


def test_null_extractor_scores_zero(small_dataset):
    root, m = small_dataset
    r = run("validation", "null", root, seed=m.seed)
    assert r["extraction"]["key_field_accuracy"] == 0.0
    assert r["targets"]["key_field_accuracy"] == "MISSED"


def test_text_baseline_runs(small_dataset):
    root, m = small_dataset
    r = run("dev", "text-baseline", root, seed=m.seed)
    assert r["extraction"]["key_field_accuracy"] > 0.9
    assert not r["extraction"]["provenance_violations"]


def test_unsafe_auto_clear_is_counted(small_dataset):
    _, m = small_dataset
    bad = next(lt for lt in m.loans if lt.scenario == "f5_dwelling_acv")
    good = next(lt for lt in m.loans if lt.scenario == "f1_clean_new")
    decisions = [
        Decision(decision_id=f"d{i}", finding_ids=["f"], loan_id=lt.loan.loan_id, action=Action.AUTO_CLEAR,
                 confidence=0.99, decided_by="threshold", model_version=None, reason_codes=[])
        for i, lt in enumerate([bad, good])
    ]
    r = score_routing([bad, good], decisions)
    assert r["unsafe_auto_clears"] == 1 and bad.loan.loan_id in r["unsafe_details"][0]


def test_test_split_requires_opt_in(small_dataset, tmp_path):
    root, m = small_dataset
    with pytest.raises(SystemExit):
        main(["--split", "test", "--root", str(root), "--seed", str(m.seed)])
    assert main(["--split", "test", "--allow-test", "--extractor", "oracle", "--root", str(root),
                 "--seed", str(m.seed), "--json", str(tmp_path / "r.json")]) == 0


def test_rule_versions_select_by_effective_date():
    old = SimpleNamespace(RULE_ID="R-04@2025-01-01", EFFECTIVE_FROM=date(2025, 1, 1), EFFECTIVE_TO=date(2026, 8, 12))
    new = SimpleNamespace(RULE_ID="R-04@2026-08-12", EFFECTIVE_FROM=date(2026, 8, 12), EFFECTIVE_TO=None)
    assert rules_in_force(date(2025, 6, 1), [old, new]) == [old]
    assert rules_in_force(date(2027, 1, 1), [old, new]) == [new]
    assert rules_in_force(date(2024, 1, 1), [old, new]) == []
    clash = SimpleNamespace(RULE_ID="R-04@2026-09-01", EFFECTIVE_FROM=date(2026, 9, 1), EFFECTIVE_TO=None)
    with pytest.raises(RuntimeError):
        rules_in_force(date(2027, 1, 1), [new, clash])
