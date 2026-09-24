# SPEC: Servicer Insurance Tracking Engine (v0 vertical slice)

Status: M0 built. Build milestone by milestone. See "M0 implementation notes" at the end
for where the code departs from the sketch below.

## 1. What we are building

A system that, for each mortgage loan a servicer holds, continuously answers: **is this property insured in a way that satisfies the investor's requirements right now, and if not, what is the next compliant action?**

It does this in four layers:

1. **Ingest** messy evidence of insurance (declarations pages, renewals, cancellation and non-renewal notices, FAIR Plan and DIC policies, carrier emails) and classify it.
2. **Extract** facts from each document into typed `Fact` records, each tied to its exact source (document, page, region).
3. **Evaluate** each loan's current facts against deterministic, versioned rules that cite the guideline they implement, producing `Finding`s.
4. **Route** each finding: auto-clear, queue a borrower notice for human approval, or send to human review, using a calibrated decision model (Jev) behind an interface.

### Why now

Fannie Mae changed its property insurance requirements in 2026 (Lender Letter LL-2026-03, then Servicing Guide Announcement SVC-2026-05). The old coverage formula is retired and replaced with replacement-cost-basis checks and a new "last known coverage amount" monitoring standard. Servicers must implement the servicing changes by **January 1, 2027**. Every servicer has to re-do its tracking business rules. That is the wedge.

### Non-goals for v0

- No real borrower data. Synthetic data only until a design partner, NDA, and security review exist.
- No sending of borrower notices. v0 drafts notices; humans approve.
- No integration with a servicing platform (e.g. ICE MSP). Loans are loaded from CSV/JSON fixtures.
- No purchasing or recommending force-placed insurance. Ever. Our incentive is accuracy.
- Freddie Mac, FHA, VA, USDA, and portfolio rules come after v0. v0 implements Fannie Mae 1–4 unit, condo units (HO-6), flood, and Reg X force-placement timing.

## 2. Core principles (non-negotiable)

1. **Models extract. Rules decide. The router routes.** No LLM ever outputs a compliance determination.
2. **Every fact has provenance.** No source location, no fact.
3. **Loan state is an append-only event log.** Any finding can be replayed and explained as of any date.
4. **Every rule cites its source** (guide section, announcement, or regulation) and has golden tests.
5. **Rules are versioned by effective date.** A 2025 policy is evaluated under 2025 rules unless the rule says otherwise.
6. **When unsure, escalate.** An unnecessary human review costs minutes. A wrong force-placement costs a borrower money and the servicer a complaint.

## 3. Stack

- Python 3.12, Pydantic v2 for all contracts, FastAPI for the API.
- Postgres 16 (events + projections). SQLite acceptable for local dev and tests.
- Document extraction: a vision-capable frontier model (e.g. Claude) with structured output, behind `Extractor` interface.
- Decision routing: Jev behind `DecisionModel` interface, with an LLM-based fallback implementation and a deterministic threshold-only implementation for tests.
- pytest + hypothesis for tests. A simulated clock (`Clock` interface) everywhere dates matter.
- Minimal review UI: server-rendered HTML (FastAPI + Jinja + htmx). No SPA in v0.

## 4. Repository layout

```
contracts/        Pydantic models shared by every layer (frozen after M0)
ingest/           intake, file hashing, page splitting, classification
extract/          document -> Facts, per document type
state/            event log, loan-state projection ("what's true as of date D")
rules/            one module per rule, each with SOURCE and tests
route/            DecisionModel interface, Jev adapter, fallback, thresholds
review/           review queue API + minimal UI, notice drafting
audit/            replay any Finding/Decision with its facts and sources
golden/           synthetic document generator, truth files, splits
eval/             harness: extraction accuracy, rule accuracy, calibration
fixtures/         synthetic loans (CSV/JSON)
```

## 5. Contracts (frozen at end of M0)

The implemented contracts are in `contracts/models.py`. The original sketch defined
`SourceRef`, `DocType`, `Document`, `FactField`, `Fact`, `RuleStatus`, `Finding`, `Action`,
`Decision`, and the `Loan` fixture model; the code is authoritative.

## 6. The first rules

Each rule lives in `rules/r_XX_<name>.py`, exports `RULE_ID`, `EFFECTIVE_FROM`, `SOURCE`, `REQUIRED_FIELDS`, and a pure function `evaluate(loan, facts, as_of) -> Finding`. A rule returns `UNKNOWN` (never guesses) if a required fact is missing or below the confidence floor (default 0.90).

**Source verification is a milestone task.** Rule logic below reflects the guides as publicly summarized in mid/late 2026. Before any rule ships, a human confirms it against the primary source text and records the exact section and version date in `SOURCE`. Thresholds live in `rules/config.yaml`, not in code.

| ID | Rule | Logic (v0) | Source to verify |
|---|---|---|---|
| R-01 | Policy in force | Some policy for this loan has `effective_date <= as_of < expiration_date` and no `cancellation_effective_date <= as_of`. | Fannie Servicing Guide B-2-01; security instrument hazard covenant |
| R-02 | Replacement cost basis | Dwelling loss settlement = replacement cost. Roof may be ACV. Dwelling ACV = FAIL. Not stated = UNKNOWN. | Selling Guide B7-3-02 as revised by LL-2026-03; Servicing Guide B-2-02 (SVC-2026-05) |
| R-03 | Last known coverage amount | On renewal: if dwelling coverage >= `last_known_coverage_cents`, PASS. If lower, or LKCA unknown, return UNKNOWN with reason `LKCA_DECREASE` / `LKCA_MISSING` (servicer must take additional steps and document them). | Servicing Guide B-2-02 (SVC-2026-05); implementation required by 2027-01-01 |
| R-04 | Maximum deductible | Sum of all deductibles that could apply to a single occurrence (all-perils + wind/hail/named-storm + roof-specific) <= 5% of dwelling coverage. Percentage deductibles converted using dwelling coverage. | Selling Guide B7-3-02 (confirm 5% still current post LL-2026-03) |
| R-05 | Required perils across the stack | The union of perils across all in-force policies for the property covers the required set (fire and standard extended coverage perils, including windstorm). Handles FAIR Plan + DIC and separate wind-pool policies. A required peril excluded everywhere = FAIL. | Selling Guide B7-3-02 required perils |
| R-06 | Insurer eligibility | Carrier meets rating thresholds in config (rating agency + minimum rating), or is a recognized state FAIR/residual market plan where permitted. Unknown carrier = UNKNOWN. | Selling Guide B7-3-01 (load exact thresholds into config) |
| R-07 | Mortgagee clause | Mortgagee name matches current servicer (fuzzy match via router, see §7), includes successors/assigns language, loan number matches. Name matches a prior servicer = FAIL with reason `SERVICING_TRANSFER`. | Selling Guide B7-3 mortgagee clause requirements |
| R-08 | Condo unit (HO-6) | If master policy excludes unit interior/improvements or has a per-unit deductible: HO-6 required; HO-6 amount >= greater of restoration amount or master per-unit deductible; HO-6 deductible <= greater of 5% of HO-6 limit or $2,500. Master per-unit deductible <= $50,000. | Selling Guide B7-3-03, B7-3-04 (LL-2026-03) |
| R-09 | Flood | If `in_sfha`: a flood policy is in force with building coverage >= the federal minimum (lesser of the NFIP maximum for the building type, the insurable value, or UPB). | Flood Disaster Protection Act and implementing agency regulations; Fannie flood section in B7-3 |
| R-10 | Force-placement timing guard | Workflow guard, not a coverage rule. A force-placement charge is blocked unless: first notice mailed >= 45 days before charge; reminder mailed >= 30 days after first notice and >= 15 days before charge; no evidence of continuous coverage received. Evidence received after placement triggers cancellation and refund of overlapping premium within 15 days. Uses carrier-confirmed mail date, not queue date. | 12 CFR 1024.37 (Reg X) and official interpretations |

Workflow guards (implement in v0, simpler than rules):

- **G-01 Escrowed borrowers:** if `escrowed` and the borrower's existing policy can be continued by paying the premium, flag `CONTINUE_EXISTING_POLICY` instead of any force-placement path. Source: 12 CFR 1024.17(k)(5); confirm exceptions (e.g. small servicers).
- **G-02 Annual reminder:** track that each borrower received the annual "maintain your insurance" reminder. Source: Servicing Guide B-2-01 (SVC-2026-05).
- **G-03 Notice of insufficiency:** any FAIL on R-02 through R-09 produces a drafted borrower notice of the specific insufficiency. Source: Servicing Guide B-2-02.

## 7. Decision routing

The router never decides compliance. It answers bounded questions and assigns an `Action`.

| Question | Type | Used for |
|---|---|---|
| Which document type is this? | choice among `DocType` | ingest classification |
| Is document A a renewal of policy B? | true/false with probability | linking renewals to prior policies |
| Does this mortgagee string refer to servicer X? | true/false with probability | R-07 fuzzy matching |
| Does this document belong to loan L? | true/false with probability | matching evidence to loans |
| Given these findings and fact confidences, is automated handling safe? | score | escalation |

Routing policy v0 (conservative; loosen only with eval evidence):

- `AUTO_CLEAR` only if every applicable rule is PASS, every supporting fact has confidence >= 0.97, and escalation score indicates safe at >= 0.98.
- Any FAIL -> `DRAFT_BORROWER_NOTICE` (human approves) plus `HUMAN_REVIEW` if any supporting fact < 0.97.
- Any UNKNOWN -> `REQUEST_DOCUMENT` if a specific missing field is identifiable, else `HUMAN_REVIEW`.
- R-10 guard failures are never auto-resolved.

Thresholds live in `route/thresholds.yaml` and are tuned on the golden dev split, then frozen and reported on the test split.

## 8. Golden dataset and eval (build first)

This is the verifier. Nothing else is "done" until it passes here.

**Generator** (`golden/generate.py`): produces synthetic PDFs plus truth per document: every expected `Fact` with value and page, and the expected rule outcomes for the associated loan. Fictional carriers, people, and addresses only.

Scenario families (target ~300 documents, ~150 loans):

1. Clean HO-3 new policy, all rules pass
2. Renewal, coverage unchanged (R-03 pass)
3. Renewal, coverage quietly decreased (R-03 unknown -> review)
4. Renewal, deductible raised above 5%, including a separate wind/hail % deductible (R-04 fail)
5. Dwelling ACV loss settlement (R-02 fail); roof-only ACV (R-02 pass)
6. FAIR Plan fire-only + DIC wrap that together satisfy perils (R-05 pass)
7. FAIR Plan without DIC, or DIC excluding a required peril (R-05 fail)
8. Wildfire or wind exclusion added at renewal (R-05 fail)
9. Mortgagee still names the prior servicer after transfer (R-07 fail, `SERVICING_TRANSFER`)
10. Cancellation / non-renewal notice for an otherwise good policy (R-01 future fail)
11. Condo: master policy with per-unit deductible, HO-6 present/absent/too small (R-08)
12. SFHA property: flood policy present, missing, or underinsured (R-09)
13. Reg X timelines: notice dates that satisfy and violate R-10, including mail-date vs queue-date traps

Each document also gets degraded variants: rotated, low-resolution scan, fax artifacts, multi-policy PDFs, stray pages. Split 60/20/20 dev/validation/test by loan, so no loan appears in two splits.

**Eval harness** (`eval/run.py`, invoked by `/eval`) reports:

- Extraction: per-field exact-match accuracy (money to the cent, dates exact), and source-page accuracy.
- Rules: finding status accuracy vs truth; confusion matrix per rule.
- Routing: calibration (expected calibration error, reliability table), auto-clear precision, escalation rate.
- Safety: count of cases where truth is FAIL/UNKNOWN but the system chose `AUTO_CLEAR`. **Target: zero. Any nonzero value fails the run.**

v0 targets on the test split: key-field extraction accuracy >= 98%; rule status accuracy >= 99%; ECE <= 0.03; zero unsafe auto-clears. Report escalation rate (lower is better, but only after safety holds).

## 9. Milestones and acceptance criteria

| Milestone | Deliverable | Done when |
|---|---|---|
| M0 | Contracts, repo skeleton, golden generator (families 1–5), eval harness skeleton, CLAUDE.md, `/eval` | `pytest` green; generator emits PDFs + truth; `/eval` runs end to end with a stub extractor and prints a report |
| M1 | Classification + extraction for dec pages, cancellation/non-renewal notices | Extraction targets met on families 1–10 dev split; every fact has a valid `SourceRef` |
| M2 | Event log, loan-state projection, rules R-01–R-07 | Rule tests pass; replay reproduces any finding exactly; rule status accuracy target met |
| M3 | Router (Jev adapter + fallbacks), thresholds, review queue, notice drafting | Calibration target met; zero unsafe auto-clears on validation split |
| M4 | R-08, R-09, R-10, G-01–G-03; families 11–13; audit replay UI | All targets met on the held-out test split; one-command demo |

Demo for design partners: upload a folder of documents for 20 synthetic loans, show the compliance picture per loan, click any finding to see the rule, the guideline citation, and the highlighted source region on the page, and approve or edit a drafted notice.

## 10. Parallel build plan (after M0 freezes contracts)

Run one Claude Code session per worktree, each owning one directory and its tests:

1. `extract/` extraction and classification, scored by `/eval`
2. `state/` event log and projection, with replay tests
3. `rules/` one PR per rule, each with golden tests and a verified `SOURCE`
4. `route/` DecisionModel interface, Jev adapter, fallbacks, threshold tuning
5. `golden/` new scenario families and degraded variants

Rebase on `contracts/` changes only via an explicit contracts PR reviewed by a human.

## 11. Open questions (bring to design partners)

- What evidence channels do they actually receive, in what share (carrier feed, email, fax, mail)?
- How do they define and store the last known coverage amount today? Can they export it?
- What is their current false-lapse rate and complaint volume on force-placement?
- Which investors besides Fannie (Freddie, Ginnie/FHA/VA, portfolio) matter most?
- Who approves borrower notices today, and what turnaround do they need?
- What would a pilot need to prove: parallel run vs. current vendor on N loans for M months?

---

## M0 implementation notes

**Contract changes from the §5 sketch** (review these before the freeze):

- `Finding.reason_codes: list[str]` added. R-03 (`LKCA_DECREASE`, `LKCA_MISSING`) and R-07
  (`SERVICING_TRANSFER`) need machine-readable reasons, and the sketch had no field for them.
- `Document.page_count` added (optional), so provenance can be checked against the real page count.
- `Fact.value` is validated against a per-field type (`FACT_VALUE_TYPES`): money is strict `int`
  cents (floats and strings are rejected), dates are `date`, `property_address` is an `Address`,
  `deductibles_other` is `list[Deductible]` (exactly one of `amount_cents` / `pct`, pct as `Decimal`),
  perils use a normalized `Peril` enum, `policy_form` uses `PolicyForm`.
- `Finding.rule_id` must match `R-NN@YYYY-MM-DD` (or `G-NN@...`). Reason codes are `UPPER_SNAKE`.
- `Decision` made by `jev` or `llm_fallback` must record `model_version`.
- All datetimes must be timezone-aware; all models are frozen and reject unknown fields.
- `Clock`, `SystemClock`, `SimulatedClock` live in `contracts/clock.py`.

**Golden set (M0):** families 1–5, 20 loans per family by default (100 loans, ~160 PDFs).
Sub-scenarios cycle deterministically so every one appears (e.g. family 4 includes an exact-5%
boundary case that must PASS). Degraded variants so far: `stray_page` (privacy notice first) and
`rotated`. Scans, fax artifacts, and multi-policy PDFs need rasterization and come with M1.
Every loan's truth lists expected status for R-01..R-10. All as-of dates fall in 2027-01-04..2027-06-27.

**R-04 interpretation used by the truth files:** the spec's literal definition (sum of the
all-perils deductible and every peril-specific deductible). In practice a wind deductible usually
replaces the all-perils deductible for a wind loss rather than stacking on it. Settle this during
source verification, then update family 4's expected outcomes to match.

**Eval baseline:** `text-baseline` (a regex over the PDF text layer) scores 100% on the clean
synthetic PDFs. That shows the synthetic set is still too easy. It is not evidence of extraction
quality. M1 must add image-only variants before extraction numbers mean anything.
