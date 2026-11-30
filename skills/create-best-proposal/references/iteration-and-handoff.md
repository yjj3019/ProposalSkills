# Iterative production, revalidation, and session handoff

Read when trying a new design or continuing long production while retaining existing phases A–E and submission gates.
Do not create separate record files or additional approval stages for ordinary short reviews.

## 1. Pilot uncertain designs with representative slides

For a new brand/template/font or unverified layout, inspect around 3 representative slides before filling the full body.
The count is not mandatory: use enough to expose risks. Examples: a body slide with lead/source, the densest
table/matrix, and actual architecture/process types. A simple content update to an approved template may skip this.
Include long REQ-ID lists and Gantt milestones to check bottom wrapping, page-number spacing, and text/bar contrast.

- Use the final `meta.output_profile`, `meta.output_spec`, palette, and template.
- Generate/check with existing `build_deck.py --strict` and `deck_check.py --stage draft --render`.
  Give `--png-dir`/`--emit-render` pilot-only paths so final evidence is not overwritten.
- Inspect PNG clipping/table overflow/overlap/font substitution/reading distance. Proceed to full production when
  there are no fixes, or when the requested user design decision has been obtained.
- Without rendering tools, leave visual validation `NOT INSPECTED`. A pilot pass does not establish full-deck
  review, visual approval, or submission status. Final artifacts still undergo every Phase D/E check.

## 2. Rerun checks according to the change

For each work unit, first specify target REQ-IDs/evaluation criteria, files/slides, and completion criteria.
Follow `write → applicable check → fix findings → recheck` and inspect actual results.
Record commands/exit codes/output paths with input/artifact versions or hashes.

| Change | Recheck |
|---|---|
| RFP/amendment/Q&A/evaluation sheet | Phase A source/bid decision and stale sweep → affected REQ-IDs/evaluation links/body/matrix |
| Amounts/terms/quantities/SLA | Update numerical ledger and related body/PT/appendices together → arithmetic/`check_numbers.py`/unified gate |
| Content/fonts/tables/layout/template | Regenerate PPTX → layout/render checks → changed and adjacent/split slides |
| Missing response/evidence-effect confusion | Compare RFP subconditions with actual PPTX → revise text/matrix together → inspect new render |
| Final document/attachments | New hashes → review/approval records for those files → regenerate audit → `unified_gate.py --doc ... --bundle ... --stage submission` |

Visual review of every final slide and existing approval conditions still apply.
Never copy old approval to a new hash or automatically set `visual_review_approved` true.
Review the changed actual files and check final render/package/attachment hashes identify the same candidate.
An `--audit-only` pass does not validate a changed file for submission.

Before retrying rendering, distinguish log/tool/font/input errors. After 3 fix/revalidation failures with the
same cause, stop automatic repetition and report hypothesis, attempts, failure evidence, blocker, and needed inputs.
Repeated execution does not resolve missing tools, eligibility evidence, or pending approval.
Never lower stage or remove check/requirement/evidence/approval fields to eliminate blocks.

## 3. Independent review and unavailable tools

For Red review of long proposals or high-risk commitments, use a different reviewer or independent context when
available. Limit inputs to current RFP/evaluation sheet/ledgers/actual submission candidate, target slides, and
check results. Do not supply the author's self-evaluation as the correct answer.
Record severity, REQ-ID/slide/evidence location, and minimum required action.
If delegation is unavailable, state that limitation and review directly without claiming independent review.
Agent opinions do not replace mechanical checks or required human visual/submission approvals.

## 4. Preserve state and lessons only for long work

For multiple sessions, prefer existing progress records in the user's working folder.
Never record customer material in installed skills/plugins or public repositories.
Update only at milestones, important decisions, blockers, and handoff.

Handoff records include:

- Current path (Full/Pink/Red/Gold, etc.)/Phase, last verified work unit, next minimum task.
- RFP/amendment priorities/versions, ledger/slides.json/meta/audit/candidate locations and versions/hashes.
- Actually executed commands/exit codes/result locations, failures/uninspected items, remaining Critical/Major findings.
- Open decisions/blockers/needed inputs/owners, approval scope, reviewed file hashes.

On resumption, compare records with actual files/hashes/latest amendments instead of assuming they are true.
Rerun affected checks if files changed or check evidence cannot be found.
Do not assume fixed context-usage percentages. Handoff through these records when requirements/judgment become unclear.

Accumulate only confirmed repeated-failure causes, solutions, and revalidation results briefly; read only relevant
entries on similar future work. Never promote one customer's exceptions, hypotheses, or failed remedies to universal rules.
These are project-operation records, not new audit approval fields or automatic-pass evidence.

## 5. Mechanical aids for long work (optional)

These turn the rules above into checks. None adds an approval field, and none replaces the gates.

- **Stop rule**: record each fix-and-recheck attempt as `{"failures": [...], "passed": [...]}` inside
  `{"attempts": [...]}` (a bare list is invalid input; `max_attempts` and `same_cause_limit` are optional, default 3) and run
  `scripts/retry_guard.py attempts.json`. It stops on a regression (a check that passed now fails), on the same
  failure three times in a row, or when the attempt budget is spent, then asks you to report instead of repeating.
- **Tamper-evident check log**: `scripts/evidence_chain.py append LOG --command "..." --exit-code N --artifact FILE`
  after each real check; `verify LOG --check-artifacts` later shows a removed, edited or re-ordered record, or a file
  that changed after it was checked. Keep the printed `head` hash in the hand-off note, because cutting records off the
  end of the log is not visible from the file alone. Concurrent cooperating appends are refused via a sibling lock;
  if interrupted, confirm the writer has stopped before removing its stale lock. It is tamper-evidence, not authentication.
- **Hand-off note**: use these labeled fields and a hash table, then run `scripts/handoff_lint.py HANDOFF.md --root .`
  on resumption. A `STALE` row means the file changed after the note, so rerun the affected checks.

  ```markdown
  - **Path/Phase**: Full / Phase C
  - **Last verified**: numbers check, exit 0 (log entry 12)
  - **Next task**: matrix slides for REQ-020 to REQ-031
  - **Open items**: buyer Q&A answer on SLA window (owner: PM)

  | path | sha256 |
  |---|---|
  | slides.json | <64 hex> |
  ```
- **Lessons log** (`handoff_lint.py HANDOFF.md --lessons LESSONS.md`): each `###` entry carries Issue, Root cause,
  Resolution and Revalidation. Record structural lessons only; never put customer names, figures or excerpts in it.
- **Task contract and states**: `scripts/task_contract.py validate|advance` records the goal, scope, non-goals, allowed
  actions (outward-facing ones need a named approver), write boundary, test oracle, attempt and time budgets, and the state
  (Planned, Running, Verifying, Verified, Failed, Blocked, Not Verified). It refuses `Verified` without evidence and a
  passing result for every oracle check, and refuses another retry once `max_attempts` is used up. `Verified` is a
  declared state, not proof of execution or submission approval. Optionally use `task_contract.py check-report CONTRACT REPORT`
  to compare oracle names with a hash-bound verification report; this still does not authenticate its claims. The optional
  `document_policy` records outbound text, endpoint, cache, asset download and installation intentions; it enforces none
  of them and its approval fields are not authorization. Use host controls and actual user approvals.
- **Anchor the log**: write the `head=` hash and record count that `verify` prints into the hand-off note, and next time run
  `evidence_chain.py verify LOG --expect-head HASH --expect-count N`; a truncated or rebuilt log then fails.
- **Recheck outstanding work**: `evidence_chain.py rerun LOG` lists failed checks, checks without artifact proof and
  checks whose artifacts changed. `--seconds` and `--cost` on `append` total recorded values only; absent values are unknown.
- **Same facts in every format**: `cross_format_numbers.py DOC... --audit audit.json` runs the numbers ledger on each
  delivered PPTX/DOCX/XLSX/HWPX and flags values found in some files but missing from others; `xlsx_check.py` reports
  error cells, `#REF!`, never-calculated formulas and (with `--recalc`) stored formula results that differ from a recalculation.
  Both `check_numbers.py` and `cross_format_numbers.py` reject ledger JSON with duplicate object keys, including nested entries, as ambiguous input.
- **Comparing two workflows**: `eval_metrics.py runs.json` aggregates recorded runs of a baseline and a candidate on the
  same tasks and conditions (verified success, false completion, cost per verified task, regression). It refuses unpaired
  input and counts unverified runs against success; it makes no significance claim. A `planned` task list can detect
  tasks missing from both arms. Missing cost or time is unavailable, not zero; paired counts show gains and regressions.
  Optional attempt lists need unique IDs and an explicit retry policy; they remain declarations.
  Structured conditions can additionally record budget, tools and prompt; legacy conditions are reported as incomplete.
  Recorded conditions and results are declarations, not authenticated observations.
- **Verdict words**: see [verdict-vocabulary.md](verdict-vocabulary.md) for PASS / FAIL / BLOCKED / NOT VERIFIED across tools.
- **Repository guardrails**: `merge_guard.py PR` (all checks `pass`, none skipped; advisory only, branch protection is the
  enforcing boundary) and `hook_guard_bash.py`, an opt-in Claude Code hook that denies a short list of destructive
  commands. It is a lexical guard, not a sandbox; setup is in the script's docstring and nothing is installed
  automatically.
