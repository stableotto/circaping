from collections import Counter

from pypdf import PdfReader

from contracts import RuleStatus, sha256_hex
from golden.generate import generate
from golden.scenarios import ALL_RULES


def test_deterministic(tmp_path):
    a = generate(seed=3, loans_per_family=2, out=tmp_path / "a")
    b = generate(seed=3, loans_per_family=2, out=tmp_path / "b")
    assert a == b
    c = generate(seed=4, loans_per_family=2, out=tmp_path / "c")
    assert {d.doc_id for d in a.docs} != {d.doc_id for d in c.docs}


def test_doc_id_is_file_hash_and_quotes_are_on_their_pages(small_dataset):
    root, m = small_dataset
    for d in m.docs:
        data = (root / d.file).read_bytes()
        assert sha256_hex(data) == d.doc_id
        reader = PdfReader(root / d.file)
        assert len(reader.pages) == d.page_count
        for f in d.facts:
            assert f.quote in reader.pages[f.page - 1].extract_text(), (d.doc_id, f.field, f.page)


def test_splits_are_disjoint_by_loan_and_stratified(small_dataset):
    _, m = small_dataset
    counts = Counter(lt.split for lt in m.loans)
    assert counts == {"dev": 30, "validation": 10, "test": 10}
    for fam in m.families:
        assert {lt.split for lt in m.loans if lt.family == fam} == {"dev", "validation", "test"}
    loan_split = {lt.loan.loan_id: lt.split for lt in m.loans}
    for d in m.docs:
        assert d.loan_id in loan_split
    assert len(loan_split) == len(m.loans)


def test_every_loan_has_full_expected_findings(small_dataset):
    _, m = small_dataset
    for lt in m.loans:
        assert sorted(lt.expected_by_rule) == ALL_RULES
        assert lt.doc_ids and all(any(d.doc_id == i for d in m.docs) for i in lt.doc_ids)


def test_family_scenarios_cover_the_spec(small_dataset):
    _, m = small_dataset
    scenarios = {lt.scenario for lt in m.loans}
    assert {"f1_clean_new", "f2_renewal_unchanged", "f3_renewal_decrease", "f3_lkca_missing",
            "f4_all_perils_over", "f4_wind_pct_over", "f4_boundary_5pct", "f5_dwelling_acv",
            "f5_roof_acv_only", "f5_ls_not_stated"} <= scenarios
    exp = {lt.scenario: lt.expected_by_rule for lt in m.loans}
    assert exp["f3_renewal_decrease"]["R-03"].reason_codes == ["LKCA_DECREASE"]
    assert exp["f3_lkca_missing"]["R-03"].reason_codes == ["LKCA_MISSING"]
    assert exp["f4_boundary_5pct"]["R-04"].status == RuleStatus.PASS
    assert exp["f4_wind_pct_over"]["R-04"].status == RuleStatus.FAIL
    assert exp["f5_dwelling_acv"]["R-02"].status == RuleStatus.FAIL
    assert exp["f5_roof_acv_only"]["R-02"].status == RuleStatus.PASS
    assert exp["f5_ls_not_stated"]["R-02"].status == RuleStatus.UNKNOWN


def test_renewals_link_to_prior_policy(small_dataset):
    _, m = small_dataset
    renewals = [d for d in m.docs if d.is_renewal]
    assert renewals
    keys = {f.policy_key for d in m.docs for f in d.facts}
    assert all(d.renews_policy_key in keys for d in renewals)
