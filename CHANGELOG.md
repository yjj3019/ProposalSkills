# Changelog

Versions describe the local candidate in `plugin.json`; a version here does not imply a GitHub release or an
official-directory publication (see `references/marketplace-management.md`).

## 1.4.0 (2026-12-01)

Added
- `test_python_floor.py` reads every tracked Python file as Python 3.10 and fails on a standard-library name added in 3.11 or
  later, an `except*`, or a same-quote string inside an f-string. A 3.11-only `enterContext` had passed on the development
  machine and failed three CI jobs.

Fixed
- `quality_gate.py` skipped the cell after every empty styled cell in an XLSX (Excel writes such a cell self-closing), and an
  empty shared string shifted every later index. Both are read now.
- `quality_gate.py` did not look for forbidden names in a sheet's tab name, print header or footer, drawings and charts, SmartArt
  text, the notes and handout masters, shape names and alternative text, link addresses, formulas, or the application and custom
  properties. It does now. Full-width letters and joining marks (`ＺＥＴＡ`, `ZETA-CORP`) no longer hide a name. Shape names and
  properties are read by the name check only, and a short name must stand apart from other letters there.
- `quality_gate.py` passed a document with no readable body text at `--stage submission`, because layout and property text made
  the old "no text" test unreachable. It now blocks with `[본문 없음]`; a draft still gets the `[NOT INSPECTED]` warning.
- `quality_gate.py` no longer blocks `미정의 동작`, `미정산` or `placeholder 속성`; the bare markers still block.
- `proposal_gate.py`: with `PROPOSAL_GATE_NOW` set, a submission audit that would otherwise pass is blocked. The injected clock
  could turn a passed deadline into a ready verdict. It can still show that a deadline has passed.
- `proposal_gate.py`: an evidence reference must contain at least two letters or digits (`-` and `x` were accepted), and the
  package checks `metadata`, `hidden-content` and `stale-customer-data` cannot be `not-applicable` for a submission.
- `hook_guard_bash.py` denied `cp .env.example .env`, `mv .env.sample .env` and `source .env`; these are allowed again. It now
  denies `cat < .env`, `cat .e*`, `git add -f .env`, `rm -rf <protected>/*`, `rm -rf <folder>/..` that resolves to a protected
  folder, `gh repo delete` and `gh pr merge --admin`. `~`, `$HOME`, `$USERPROFILE` and `%USERPROFILE%` follow the depth rule of a
  written-out profile path, so `rm -rf ~/proj/build` is allowed and `rm -rf ~/Documents` is not. `kill -1 1234` and
  `git restore --staged .` are allowed; `kill -9 -1` and `git restore .` stay denied.
- `install_skill.py --force` replaced a locally edited file without a word. It now keeps the edited version beside it as
  `<name>.local-backup` and names the files.
- `install_skill.py` front matter: a block list, a wrapped value, a duplicate key and a tab indent raise an error instead of being
  dropped or misread; a trailing ` # comment` is removed. The shipped skills load unchanged.
- `deck_check.py`, `xlsx_check.py` and `runtime_check.py` find LibreOffice in its default Windows folder, as `render_delta.py`
  already did; before, they reported no renderer on a machine that had one.
- `gate_replay.py` and `gate_mutation_probe.py` put a time limit on their `git` calls and stop with an error when it is reached.
- `Dockerfile` pins the base image by digest; Dependabot raises it.
  Regression tests: `test_analysis_findings.py`.
- `check_numbers.py` never read a number cell of an XLSX, so every ledger value of a real price sheet was "not found" and
  `unified_gate.py` blocked the workbook. Number cells are read as stored (`3.7E9` as `3700000000`, a percent-formatted `0.995`
  as `99.5`); other display formats such as thousands scaling are not interpreted. A value that is only in a tab name or a print
  header no longer counts as being in the body.
- `quality_gate.py` and `check_numbers.py` each kept their own list of "body" labels, and the two disagreed. There is one
  definition now, in `quality_gate.py`. A deck whose text is all SmartArt or charts, and a workbook whose text is all in text
  boxes, is no longer refused as "no body" (a block introduced with the empty-body check).
- `quality_gate.py --names` did not read the reviewer names that stay in a file after comments are deleted
  (`ppt/commentAuthors.xml`, `word/people.xml`, the `w:author` attribute of tracked changes and comments). It does now, and
  `package_inspect.py` reports how many such names remain.
- `quality_gate.py` refuses a package whose main, relationship or body part declares a DTD (exit 2). Office does not open
  such a file, and text behind an entity was invisible to the text search.
- `package_inspect.py` reported "검사 완료" for a ZIP that is not a PPTX or DOCX. It now exits 2.
- `sensitive_scan.py` read a fixed list of parts and tags inside an Office file and reported everything else as clean. It now
  reads every XML part (masters, layouts, SmartArt, drawings, cell comments, inline-string cells, custom properties, print
  headers) plus names, alternative text, reviewer names and link addresses. A member it does not read (a macro project) is
  reported as UNSCANNED, and a ZIP that is not an Office package is UNSCANNED instead of CLEAN. A text box inside a paragraph
  is reported once, not twice.
- `sensitive_scan.py` skipped `.env`, `.env.local`, key files without a suffix, `.pem`, `.log` and `.ps1` in a folder walk and
  called the folder CLEAN. A folder walk now reads every file that is text. Images and other binaries are still left out.
- `mapping_check.py` (and `plan_coverage.py`) lost the header row of a matrix saved with a byte-order mark and reported every
  row as "page missing"; a JSON matrix with the mark was unreadable. Both are read.
- `build_deck.py` iterated a string letter by letter where it expected a list (`"req_ids": "REQ-001"` became
  `R, E, Q, -, 0, 0, 1` on the slide) and still reported success. It now exits 2 and names the slide and field. A wrong shape
  inside a slide is also exit 2 with the slide number, not a traceback that exits with the `--strict` code.
- 35 command-line scripts did not set their console encoding, and `install_skill.py` set it after parsing arguments. On a
  console in another code page (cp1252) `install_skill.py --help` and four other `--help` texts crashed, and reports that
  print Korean crashed with the exit code that means "blocked". Every script sets UTF-8 output first.
- Malformed input that ended in a traceback is a usage error (exit 2): a review ledger that is not an object, a deck that is
  not a package in `review_ledger.py init`, and deeply nested JSON in ten scripts.
- `bulk_matrix.py` read the digit `0` in the support column as "supported". It is an unknown code now. A CSV saved by Excel on
  Korean Windows (cp949) is read.
- `references/architecture-review-runner.py` took no arguments, so `--help` replaced the two tracked reports and wrote the
  local folder path into them. It parses arguments first, has `--output-dir`, and never writes the local path.
  Regression tests: `test_full_audit_findings.py`.
- Fourth audit pass (the files the third pass had not read line by line). A token written against Korean text was not seen,
  because the patterns ended in a word boundary and Python counts Hangul as word characters:
  - `sensitive_scan.py` reported CLEAN for a key, token, password, connection string or address such as `키는 AKIA...입니다`
    or a mail address followed by `으로`.
  - `mapping_check.py` and `plan_coverage.py` did not see `REQ-001을`, so a body that answered every requirement was reported as
    answering none. `deck_check.py --require-req-ids` did not see `R12를`.
  - `edit_preservation.py` passed an edit that changed `총3명` to `총5명`, or `SFR-001은` to `DAR-001은`.
  - `proposal_gate.py`, `check_decision_answer.py` and `quality_gate.py` refused a reviewer, owner or staff member named 김미정
    as the placeholder `미정`.
  - `skill_audit.py` reported CLEAN for `curl ... | bash로 설치한다`, `base64 -d로 푼다` and four more instruction patterns in a
    Korean skill.
- `sensitive_scan.py` did not read a credential whose name is part of a longer identifier (`db_password = "..."`,
  `client_secret`, `SECRET_KEY`).
- `proposal_gate.py` accepted `TBD` as the reviewer who closed a critical defect, as the reason and reviewer that take a
  mandatory requirement out of the count, and as the owner of a bid condition. A criterion whose parent's parent is not in the
  ledger ended the gate with a KeyError.
- `score_completeness.py` showed the requirements and attachments dimensions as done for a requirement marked by `strength`
  and for an attachment without `required`, while the gate blocked on both.
- `review_ledger.py check` reported COMPLETE with an open major finding recorded as `major|open|...`. `set` now stores the
  canonical word or refuses the finding, and `check` blocks on a finding it cannot read.
- `render_delta.py` ordered pages by file name: from 100 pages on, slide 11 got the picture of page 100. A contact sheet that
  could not be built left the pages installed and no state file, a folder the tool then refused; sheets are built before the
  output folder is touched.
- `xlsx_check.py --recalc` blocked a correct workbook, because it compared the string-table numbers of text cells, which
  LibreOffice renumbers. Only formula cells are compared. A renderer that does not answer is NOT INSPECTED.
- `tidy_audit.py`, `deck_check.py` and `review_ledger.py init` ended with a TypeError on a shape without a position of its
  own. The shape's text is counted and its place is reported as NOT INSPECTED; `tidy_audit.py` also reports text inside a
  group, which it does not measure.
- `trigger_eval_run.py`: an unreadable cases file exited 1 (FAIL) and is NOT VERIFIED now; a host whose worker stopped left no
  row and the run could print PASS, and now gets a NOT VERIFIED row; a run that printed no event at all passed a near-miss
  prompt as "no skill used" and is an error now; a report that cannot be written is said so (exit 2).
- `revert_proof.py` counted a test file that only timed out on the old code as proof.
- Exit 2 instead of a traceback: a slide `type` that is not text (`deck_story_check.py`, `deck_stage_gate.py`), deeply nested
  JSON in seven more tools, a package the reader refuses (`plain_language_check.py`), unexpected `gh` output
  (`merge_guard.py`). `hook_guard_bash.py` denies hook input it cannot parse instead of letting the command run.
- `handoff_lint.py` reads a path written as `code` in the file table. `gate_mutation_probe.py` no longer fails on a scratch
  folder it cannot delete after a timeout.
  Regression tests: `test_full_audit_findings_4.py`. Decisions D10 and D11 record the two rules.
- `proposal_gate.py` accepted an approved requirement whose `support` said "no" in a spelling it did not know: the
  multiplication sign and the cross marks (`×`, `✕`, `✖`, `❌`), a code with a bracket or a closing full stop or colon
  (`X(대안 제시)`, `X.`), `지원불가`, `수용불가`, `unsupported`. `bulk_matrix.py` already read `×` as X, so the two tools
  disagreed about the same row. They now share the codes, and a test compares the lists. `N/A (사유)` was read as
  unsupported because of its `N`; a not-applicable code followed by a reason is not applicable.
- `proposal_gate.py`: a `fit` other than `STRONG`, `PARTIAL` or `GAP` is INVALID AUDIT. A value such as `공백` or `G`
  was not `GAP`, so the approved-but-not-met check did not run. `bulk_matrix.py` rejects a `fit` it cannot read instead of
  copying it into the sidecar.
- `references/architecture-review-runner.py` reported the risk "install default still create-winning-proposal" for every
  installer that names its skills. It reads the default itself. The tracked reports of 2026-08 are unchanged.
- Documents corrected against the code: `create-best-proposal/SKILL.md` said `build_deck.py` has 12 layouts (15);
  `bulk-matrix.md` omitted the columns `fit`, `eval_weight`, `win_theme_id`, `risk` and the option `--audit-sidecar`;
  `deck-production.md` omitted `item_label` of `scoreboard`, and its page-allocation example counted the fixed slides
  differently from its own formula and gave the 25-point chapter fewer pages than the weights do; `README.en.md` lacked
  six helper scripts the Korean README lists; `iteration-and-handoff.md` showed the attempts of `retry_guard.py` without
  the enclosing object, which the tool refuses; `source-and-visual-evidence.md` gave `compare_requirements.py` without
  its folder; the pre-submission card allowed `n-a` for package checks the gate does not accept as not applicable.
- `proposal_gate.py` read a support cell as met unless it held one of its words for no, so an approved mandatory requirement
  with `불가능`, `불가함`, `미 지원`, `지원 안 함`, `안됨`, `미충족`, `없음`, `not available`, a number or a list passed. The
  cell is now a closed list: blank, a word for no, or one of `O`, `부분`, `조건부`, `N/A`, `확인필요` in a listed spelling,
  with an optional remark in brackets. Anything else is INVALID AUDIT. The whole cell has to be the code, so `지원 안 함`
  is not read as `지원`; a word for no wins where a cell says both (`O (일부 미지원)`). `bulk_matrix.py` gained the
  spellings only the gate knew (`해당 없음`, `unsupported`, `✘`, `✖`, `❌`, `Ｘ`), and the test that compares the two lists
  now runs in both directions. An audit that keeps a product note in `support` (`X.509 지원`) has to move it to `note`
  or into brackets after the code. In the remark, letters and the multiplication sign are text (`O (별첨 No. 3)`,
  `O (10G × 2식)`); only a Korean word for no is still read there (`O (일부 미지원)`, and also `O (미지원 기능 없음)`, which
  has to be reworded).
- `proposal_gate.py` did not read `compliance`, the field `requirements-and-evidence.md` tells the author to record in the
  requirement ledger, so `compliance: non-compliant` on an approved mandatory requirement passed. The field is read as
  the same state as `support`: `non-compliant` blocks without a buyer-granted exception, and a value outside the five
  words is INVALID AUDIT. `build_audit_from_meta.py` dropped the field while building the audit; it carries it now.
- `proposal_gate.py` checked a sum of money with the relative tolerance unless the unit was one of seven spellings, so a
  total of 3,700 in `백만원` against components of 3,690 passed: ten million won. `천원`, `만원`, `백만원`, `억원`, `조원`,
  `won`, `￦`, `유로` and the same units with a remark after them (`백만원(VAT 별도)`) are money now. Money in a larger unit
  may differ by one step of the last place written, which is rounding; `명`, `대`, `M/M` and `%` keep `tolerance`.
  English scales (`KRW million`, `USD thousand`, `$M`) and rates (`천원/월`, `백만원/년`) are read as money as well.
- Documents corrected against the code after reading every reference file: `writing-style.md` and `review-checklist.md`
  listed ten of the sixteen Korean words `quality_gate.py` searches, and the English list named `leading`, `only`,
  `instant` and `complete/total coverage`, which the gate does not search (it looks for `leading provider`,
  `leading solution`, `market-leading`); `review-checklist.md` gave the placeholder `샘플` where the gate searches
  `샘플텍스트`; `verdict-vocabulary.md` lacked ten tools that print a verdict.
- `references/architecture-review-runner.py` read the 14-line root `score_completeness.py` as the scorer, so the evidence
  `dual_axis` was False on every run and two scores were lowered; it now reads the implementation. Its status check looked
  for the bare word `READY` in the unified gate, and its backlog table and diagram were fixed text that named a default
  installer and a missing `--explain` after both had changed; they are built from the evidence of the run. The two
  tracked reports are the record of the earlier run and are not regenerated.
- Two tests could pass without checking anything when their list came back empty (`test_every_shipped_skill_still_loads`,
  `test_text_files_contain_no_nul_bytes`); each asserts the size of its list first. Found by a scan of every test for
  assertions that sit under a condition, compare a value with itself, or discard a result.
- `proposal_gate.py` counted `없음`, `자료 없음`, `증빙 없음`, `해당없음`, `확인 예정`, `미확보`, `no`, `none`, `null`,
  `pending` and `to be provided` as evidence, and as the name of the person who granted an exception: the placeholder
  rule knew `TBD` and `미정` and took every other word for a reference. A cell that as a whole says there is nothing, or
  that it will come later, is a placeholder now. A reference that contains such a word (`장애 없음 확인서 2026-05`) is
  not affected. Found by replacing every string of the ready fixtures with a wrong value and listing the fields where the
  gate still said ready. Every field with a fixed set of values that the ready fixtures carry was already refused; a field
  they do not carry (`compliance`) is not reached that way and is tested by adding it. The run is a test now
  (`WrongValueSweepTests`) and is the guard of the class.
- `verification_report.py` accepted a rendered or live pass whose tool was `none` and whose evidence was `["none"]` or
  `["없음"]`, and `task_contract.py` let a task enter Verified on `evidence_links` of `["없음"]`: both asked only for a
  nonempty string. A cell that as a whole says there is nothing, or that it will come later, is refused in both.
- Thirty-eight exit codes had no test. Every plain `return 1`, `return 2` or `sys.exit` line and every
  `return 1 if problems else 0` line of the shipped scripts outside the three gates was changed to return 0, one at a
  time (137 changes), and the test files that name the script were run: 99 changes failed a test and 38 did not.
  Most are the code for an input the tool cannot read or a file it cannot write; six are verdicts: a failing test run in
  `run_repo_tests.py`, problems in `handoff_lint.py`, NO-GO in `score_completeness.py`, a mismatch in
  `mapping_check.py --json`, blockers in `package_inspect.py --json` and a broken log in `evidence_chain.py rerun`.
  `test_full_audit_findings_5.py` now fails on each of the 38, checked by applying each change again; the scripts are
  unchanged. The three gates are covered by `gate_mutation_probe.py`, which gained twelve mutations for the rules above.
  A third sample covered the other shapes (an exit message, `return code`, `return EXIT[...]`, a status table) in the
  scripts outside the three gates: 23 changes, 11 caught and 10 not; ten more tests now fail on each of them (install_skill
  refusals, the visual-compare status table, `--control` on a host that reads no files, `gate_mutation_probe.py` exit and
  timeout) and two that timed out in the sample are covered too. Not sampled: `sys.exit(main())` wrappers and exit
  statuses that arrive from a subprocess.
- `test_rfx_rules.py` still put a cell divider in `fit` to check escaping; `bulk_matrix.py` refuses that value now, and the
  test asserts the refusal.

Changed
- Compatibility: an audit that passed before can now be INVALID. `requirements[].support` and `compliance` must be one of
  the listed values (a remark may follow in brackets) and `fit` must be `GAP`, `PARTIAL` or `STRONG`; free text in these
  cells is refused with a message that lists the allowed values. See `audit-schema.md`.
- Compatibility (continued): an approved requirement whose support or compliance is `확인필요` now blocks the submission;
  a count may differ from its parts by one step in the last written place, not by 0.5%; a single component must match exactly;
  `regulatory_checks[].owner`, `.requirement` and `numbers[].source` may be left out but, when written, must name something
  (`없음`, an empty string, `null`, `[]` and `false` block; no tool in this repository writes them); `unified_gate.py` blocks a slide number (`slide:99`) that the supplied deck does not have. A remark that
  reads as "not supported" is now named in the message. A gap of one step in a scaled money total with two or more
  components still passes as rounding.
- `trigger_eval_run.py`: a timed-out run of a should-trigger prompt is unmeasured, not a miss. The verdict is given only when the
  unmeasured runs cannot change it (two uses and a timeout pass; one use and two timeouts are NOT VERIFIED). `rate` is now the share
  of finished runs, and each row records `uses`. Reports written earlier are judged again from their counts by `--compare`.
- `hook_guard_bash.py` now denies: a recursive `rm` of `.git`, of a system folder at any depth, of a user profile or a folder
  directly under it (also `$USERPROFILE`, `/c/Users/...`, `/mnt/c/Windows`), targets hidden by `././` or `../..`, and a command name
  split by a backslash-newline; commands behind `sudo -n`, `sudo -nu root`, `doas`, `pkexec`, `su -c`, `time -o`, `powershell -Command`
  and `cmd /c`; a download piped into `sudo -E bash` or `env bash`, or sourced with `. <(curl ...)`; and reading or copying `.env`
  through the shell. It no longer denies `git clean -n`, `dd of=/dev/null`, `command -v mkfs.xfs` or `del /s /q build`.
  Build and temp folders deeper inside a profile stay allowed. Tests: `test_hook_guard_targets.py`.
- CI: read-only token (`permissions: contents: read`), a newer push cancels the older run of the same pull request, actions are
  pinned to a commit, and the checkout keeps no token. Source of these ideas and what was not adopted:
  `references/provenance-harness-review-2026-11.md` (2026-11-28).
- `create-best-proposal` description: the route sentence now includes "checking that a response answers every requirement the buyer or client set".
  Full dev runs before and after the edit show no measurable effect (Claude Code 29 of 31 and 30 of 31 prompts, mean use rate 0.91 both; Codex 27 and
  26 of 31, dominated by timeouts); no near-miss prompt triggered the skill. An earlier note here said the edit fixed the miss; that rested on one
  prompt at three runs and is withdrawn. See `references/trigger-eval-results-2026-11.md`.

Added
- `trigger_eval_run.py --compare BEFORE AFTER` pairs two reports prompt by prompt (pass/pass, fail/pass, pass/fail, fail/fail, undecided)
  and prints INCONCLUSIVE when a pair is undecided or the reports differ in prompts or settings. It calls no model and says it is
  not a significance test. Test: `test_trigger_eval_run.py`.
- `run_repo_tests.py --min-tests` (default 1000) and `--min-files` (default 60): a run smaller than the committed suite fails even
  when every remaining test passes. `.github/CODEOWNERS` lists the files that decide a verdict (it requests review; it does not enforce).
  Tests: `test_harness_adoption.py`.
- `sensitive_scan.py` finds temporary cloud keys (`ASIA...`), private keys with any label, chat webhooks, payment live keys and
  model-hub tokens. `skill_audit.py` rejects secrecy directives (English and Korean), coercion wording and a PowerShell
  download-and-run line.
- `trigger-eval-cases.json` `semantic_should_trigger`: dev should-trigger prompts without a route term; the routing lint skips them and `trigger_eval_run.py` runs them with the dev set (never in the holdout). Test: `test_trigger_eval_run.py`.
- Trigger evaluation: the first holdout prompts moved into the dev lists and a new holdout written; a description edit ("tender", "requirement-coverage check") was measured on it, did not help, and was reverted. Codex T2 rerun recorded. See `references/trigger-eval-results-2026-11.md`.
- `palette_from_design_md.py` reads the `colors` group of a DESIGN.md the user supplies (hex and `{colors.x}` references), lists every
  non-hex color, unmapped name and ignored group, and runs the existing contrast check. It bundles no catalog template and uses no network.
  Role names (`secondary` to `side_b`, `background` to `bg`) are this tool's convention, not the spec's. Tests: `test_deck_planning_tools.py`.
- A holdout baseline and a T2 re-check are recorded in `references/trigger-eval-results-2026-11.md`.
- `deck_check.py` warns when a generated title probably does not fit on one line (a title box is one line high, so a wrapped title
  collides with the lead). Estimate from character width and font size, not a render. Found by running the new `tidy_audit.py`
  geometry checks over 1268 generated titles: one distinct title warned, in the e2e fixture, which is shortened. Tests:
  `test_deck_pipeline.py` (`TitleFitTests`).
- `tidy_audit.py` geometry checks (advisory): shapes running off the slide, text boxes whose *text* overlaps (boxes wider than their
  text are not a collision), and an estimate that text does not fit its box. Intentional overlays (a badge inside a card, a label on a
  shape or picture) are pinned as cases it must stay silent on. The overflow figure is an estimate from character count and font size,
  not a render. Tests: `test_tidy_thresholds.py` (`TidyGeometryTests`).
- `trigger-eval-cases.json` may carry a per-skill `holdout` set; `trigger_eval_run.py --set holdout` runs it, so a description edit can be
  judged on prompts it was not tuned on. `references/manual-eval-prompts.md` keeps the next manual check's prompts beside its results
  (the 2026-11-25 prompts were not saved and are not recovered).
- `bid-and-submission.md` §1: the bid decision is now an ordered check (eligibility, mandatory qualifications, compliance mechanics,
  capacity to deliver); the `BID_DECISION` contract is unchanged. Provenance and licenses:
  [references/provenance-external-ideas-2026-11-27.md](references/provenance-external-ideas-2026-11-27.md).
- `plan_coverage.py` compares two or more slide plans against the requirement matrix (answered / listed only / unknown REQ-IDs, union,
  what only one plan covers, what no plan covers) so a plan is chosen by coverage rather than taste.
- `palette_from_image.py` derives contrast-safe `meta.palette` tokens from a reference image and checks any palette (`--check`).
  `build_deck.py` now warns when `meta.palette` fails the checked pairs and rejects non-hex values with a clear message instead of
  failing later. Tests: `test_deck_planning_tools.py`. Both ideas came from a review of a pasted video summary about building decks
  with AI; the code is original and no external repository or asset was copied.
- A bid-decision answer contract in `create-best-proposal/SKILL.md` and `scripts/check_decision_answer.py`, which fails an answer with no
  `BID_DECISION` line, a missing `DECISION_MEMO_ONLY` label, a conditional bid when no bidder material was supplied, or a condition
  without an owner, an ISO deadline with timezone and acceptance. Tested in `test_decision_answer.py`. A five-run Claude Code check passed
  3 of 5; both failures never opened the entry file. The entry skill's description now tells the model to open `SKILL.md` first;
  a second five-run check passed 5 of 5 (`references/trigger-eval-results-2026-11.md`).

Added (record only)
- `references/design-md-input-candidate-2026-11.md` records `DESIGN.md` (getdesign.md, Google Labs spec) as a possible deck design input:
  what was read, what is unknown (template terms) and what a small first step would be. Nothing reads such a file yet.

Changed (records and pinned behaviour)
- `plan_coverage.py` documents and pins two deliberate behaviours: a grouped line credits each REQ-ID it cites, and only REQ-001, REQ001
  and REQ_1 spellings are read as IDs (`req 10` is not, because the shared pattern also reads real documents).
- `references/design-md-input-candidate-2026-11.md` now records the site's terms (free files "use in your projects", no stated client-work
  right, entries named after real brands) and narrows the first step to a user-supplied file. `trigger-eval-results-2026-11.md` states that
  the `accepted: yes` bullet was not re-measured and why.

Fixed
- `check_decision_answer.py` rejects a condition deadline that is not on the calendar (`2026-13-45T25:61:00+09:00` used to pass the
  pattern), rejects a repeated `owner`/`deadline`/`accepted` field in one condition (a later value hid a `TBD`), and prints a note on
  stderr when `--bidder-material` is not given, because the "no bidder material means intake-incomplete" rule is then not checked.
  Found by running the checker on the cases listed in a review note; the exit code without the flag is unchanged.
- `check_decision_answer.py` also rejects owner placeholders the exact-word list missed (`TBC`, `TBD (Kim)`, `to be decided`, `someone`,
  `<who>`, `???`, `담당자`, `미확정`, `추후 협의`). `create-best-proposal/SKILL.md` now says `accepted: yes` must record an acceptance seen in the
  supplied material, otherwise the decision is `intake-incomplete`; the checker still cannot tell a real acceptance from a written one.
  The entry skill's description is unchanged; the five-run trigger check was not repeated for this added bullet.
- `mapping_check.parse_matrix` no longer drops the first row of a Markdown matrix that has no header row. A first row that already
  holds a REQ-ID is treated as data, so `plan_coverage.py` and `mapping_check.py` no longer report that requirement as missing or unknown.
- `create-best-proposal/SKILL.md` Phase A now states that missing bidder material means `intake-incomplete` and that `conditional-bid`
  needs an owner, an ISO deadline and acceptance for every condition. The rule had been only in the playbook; a Codex run that
  opened only `SKILL.md` recommended a conditional bid without them. Pinned by `test_skill_schema.py::EntrySkillBidDecisionTests`;
  manual runs in Codex and Grok Build are recorded in `references/trigger-eval-results-2026-11.md`.
- `create-best-proposal/SKILL.md` Phase A also names the `DECISION_MEMO_ONLY` status label for `no-bid` and `intake-incomplete`.
  A Codex run that opened only `SKILL.md` answered correctly but printed no label; the label had been only in later sections.
  Three Codex T2 reruns and three Claude Code T2 runs after the change all printed it (recorded in `references/trigger-eval-results-2026-11.md`).
  A Claude Code baseline (5 runs without the sentence, 5 with) and Grok runs are recorded there too, with Grok's memory caveat.

Added (review tooling, from a read of public skill repositories; see `references/provenance-external-patterns-2026-11.md`)
- `references/design-decisions.md` records eight deliberate decisions with rationale, location and the test that pins each;
  `repo_records.py` (run by the suite) fails when a path or a pinning test disappears.
- `references/defect-ledger.jsonl` and `defect-guards.json` record fixed defects by class; a class with three entries needs a guard test.
- `revert_proof.py` runs a change's tests on the code the change started from and requires at least one to fail there.
- `gate_replay.py` compares two versions of a gate on the audit fixtures and field mutations (it reproduced the 7,100-case
  comparison used for the `evaluate` split).
- `trigger_eval_run.py` measures skill triggering with Claude Code, Codex or Grok in a fresh workspace per run. It prints a plan and
  sends nothing without `--yes`; CI never runs it. The first measurement and a neutral-description control (`--control neutral-descriptions`) are recorded in
  `references/trigger-eval-results-2026-11.md`.

Fixed (residual risks of the repository audit)
- `hook_guard_bash.py` resolves variables assigned in the same command (`x=/; rm -rf $x`, `c=rm; $c -rf /`), denies text or
  base64 output piped into a shell or interpreter and PowerShell `Invoke-Expression` on base64 text, and treats abbreviated
  `-Recurse`, Windows system folders and `$env:USERPROFILE`/`%USERPROFILE%` as broad targets. The setup example now matches
  `Bash|PowerShell`. Variables from earlier calls, assembled commands and interpreter one-liners remain outside its view.
- `test_emit_render_without_soffice_is_not_verified` hides tools with a patch instead of emptying `PATH`, so it no longer
  depends on where the Python interpreter is installed.

Maintenance
- Dependabot no longer raises `requirements.txt` minimums unless the declared range excludes the new version, and it now
  opens one grouped pull request per ecosystem each month.
- CI uses `actions/checkout@v7` and `actions/setup-python@v7`.
- `proposal_gate.evaluate` is split into section helpers with the same checks, messages and order.
- Added `CONTRIBUTING.md`. The READMEs now state how PPTX files are built and that only public-sector guidance ships.

Fixed (repository audit)
- `package_plugin.py` ships only Git-tracked files from a checkout and refuses when local files sit under `skills/`; an export without
  Git refuses unknown file types. `install_skill.py` applies the same selection and names the local files it did not copy.
- `unified_gate.py` warns about a gate override that differs from the packaged gate, refuses it for a `mode=submission` audit and never
  lets it report `AUDIT-VALID` or `SUBMISSION-READY`. Unlisted script and macro-enabled Office files in a bundle now block.
- `gate_mutation_probe.py` counts only unittest's own failure headers, and a green exit with such a header is an error, not a kill.
- `run_repo_tests.py --max-skipped` fails a run that skipped too many tests; CI sets the limit per platform.
- `python-pptx` floor raised to 0.6.23 because 0.6.21 fails the deck tests; a `dependency floor` CI job now tests the declared minimum.
- `hook_guard_bash.py` now parses shell quoting and control operators: `&`, subshells, `if`/`for` bodies, command substitutions,
  `bash -lc`, `git push -d`, abbreviated Git options and forced checkout or switch are checked; `mv file .` is no longer denied.
- `install_skill.py` writes `.install-manifest.json`, reports `Skip (outdated)` when an install differs from this release, and on
  `--force` removes only files it installed earlier that this release dropped and the user did not edit.
- `deck_check.py --render` uses a throwaway LibreOffice profile; a shared profile made concurrent renders fail with `soffice exit 1`.
- CI jobs have time limits and install LibreOffice without recommended packages; Dependabot watches pip and GitHub Actions.

Changed (recorded late)
- Audit validation and review evidence hardened (#56); proposal workflows hardened against malformed inputs (#57).

Added
- `references/editorial-deck-design.md` (nine-step type scale, one content grid, decluttering, seven at-a-glance patterns, render
  loop and the DRM caveat) and `scripts/tidy_audit.py` (font sizes, near-miss alignments, thin rules, characters per slide).
- `references/ai-vendor-comparison-playbook.md`: how to compare AI vendors from their own documentation, a Korea data-location
  checklist and a dated 2026-11-12 snapshot; `assets/examples/ai-model-comparison/make_deck.py` builds the 17-slide example.
- `mapping_check.py` (requirements matrix vs REQ-IDs in the document, both directions) and `package_inspect.py` (PPTX/DOCX
  package hints: author metadata, notes, comments, hidden slides, external links, embeddings, macros); a DRM-wrapped file is
  NOT INSPECTED (exit 2).
- Optional `Dockerfile` and `runtime_check.py` (python-pptx, Pillow, LibreOffice, Poppler) that follow `requirements.txt`.
- `writing-style.md` section 7 (translationese and mechanical phrasing) and a matching review-checklist item.

Fixed (found by an independent review of the review loop)
- `review_ledger.py`: slide hashes now reach the theme (slide, layout, master, theme) and include the slide size and the table styles, so a
  theme colour or font change or a resize resets every verdict; before, an earlier verdict survived a visible change.
- `render_delta.py`: more than 12 changed slides split the sheet, and the output and `delta.json` (`changed_sheets`, `sheets`) now name every
  file.
- `render_delta.py` deletes only what it created: the output folder must be new, empty or its own (`render_state.json`), otherwise it is
  refused before anything is written; it removes only the sheets and page images it recorded, never a folder and never another file
  that matches a name (before, files named like `sheet*.png` and the whole `pages` folder could be deleted).
- `render_delta.py` records the hash of each page image it writes and refuses (exit 2, nothing changed) to overwrite or delete a recorded page the user has since edited or replaced.
- `render_delta.py` also records the hash of each sheet it writes and refuses (nothing changed) to delete a recorded sheet that was edited, a state written before hashes existed (no recorded hash), or a symbolic link as the output or pages folder.
- `review_ledger.py set --viewed sheet` now needs `--sheet <file>` and records that overview's hash (checked by `check`); the page image is no longer passed off as the overview. Viewing again a slide whose old verdict has no image hash clears the four rungs.
- `render_delta.py` also compares each rendered image's own hash and the render environment (LibreOffice build read from the install
  folder, the PDF converter): a slide whose content is unchanged but whose picture differs after a font or engine change is reported in
  `render_changed`, and a changed environment re-checks every slide. An unknown part of the environment is not treated as a change.
- `review_ledger.py` ties a verdict to the image that was looked at (its SHA-256 is recorded when viewing is recorded): `check` refuses an
  image that changed since, and `sync` does not carry a verdict onto a slide whose picture differs.
- `render_delta.py` no longer deletes a page image by its name: it renders in a temporary folder, installs only after checking, removes
  only the page images and sheets recorded as its own, and refuses (exit 2, nothing changed) when a file it is about to write exists and
  is not recorded (a `page-99.png` or `sheet.png` the user added); the PDF is no longer written into the output folder.
- `review_ledger.py sync` carries a verdict onto a rebuilt slide only when it can prove the picture is the same (the old and the new image
  hash are both recorded and equal); a missing hash (an older ledger) resets the slide. `set --image` with another image, or viewing
  again after the image changed, clears the viewing and the four rungs. `sheet` viewing (cover, closing) is held to the same image proof
  as `full`. Open Critical or Major findings of a slide that no longer exists are kept in `orphaned_findings` and block `check`.

Added (cheap review loop)
- `scripts/render_delta.py`: renders every page, compares each slide's content hash with the last run and builds a numbered contact sheet
  of only the changed slides (`changed_sheet.png`, `delta.json`); exit 2 without LibreOffice or a PDF-to-PNG converter.
- `review_ledger.py`: per-slide content hashes and `sync` (keeps the verdicts of unchanged slides, resets the changed or new ones,
  never carries a verdict onto a slide whose hash differs); `check` refuses a ledger whose slide hashes no longer match the deck.
- `contact_sheet.py`: tile labels can carry real slide numbers; the sheet is no wider than its tiles.
- `deck-intake-and-self-review.md`: the cheap iteration loop, and the conditions an HTML preview would have to meet to be allowed
  (one source, identical geometry, a read-back parity check, a text-fit margin, the final PPTX still reviewed).

Added (editorial theme and review ledger)
- `build_deck.py`: `meta.theme: "editorial"` (opt-in; default `standard` unchanged): paper background, serif title, light lead, no title
  rule, hairline tables, flat cards with a top rule; role names kept, so `deck_check.py` and the contrast check still apply.
  `meta.title_font` sets the title face; an unknown theme is rejected.
- `scripts/review_ledger.py` (`init`, `set`, `check`): records per page that it was viewed, judged on the four rungs and closed out;
  refuses completion for an unseen page, a chart seen only on a sheet, an image older than the deck, an open Critical or Major
  finding, no revision, or a deck that changed after the review. It checks the review's honesty, not the quality.

Fixed (found while adding the theme)
- `build_deck.py`: every run now carries the East Asian and complex-script typeface (`a:ea`, `a:cs`) next to the Latin one; before,
  Korean text fell back to the theme font and looked different on each machine.

Added (self-review without user feedback)
- `references/deck-intake-and-self-review.md`: up to five questions with defaults before building, one direction checkpoint, a four-rung
  self-review (plain, busy, not at a glance, unfinished) with a report format, and the rule to write assumptions down when nobody can answer.
- `scripts/tidy_audit.py` also measures body fill per slide and the share of text-only content slides; `scripts/contact_sheet.py` tiles
  rendered pages into one view (exit 2 for an unreadable or DRM-wrapped image).
- `AGENTS.md`: "Look before you deliver, ask before you guess".

Fixed (third simulation round, closed later)
- `hook_guard_bash.py`: also denies a download piped into `python`/`node`/`perl`/`ruby`/`php` with no script (`curl ... | python -m json.tool`
  stays allowed), PowerShell `iwr ... | iex` and `-EncodedCommand`, `git filter-branch`, `git reflog expire`, `git gc --prune=now`,
  `find -exec rm` without a filter or from a broad start, `find -exec shred`, `tee` into a system folder and `rm -rf $PWD`.

Added (simulation catalog)
- `references/harness-simulation-catalog.md` (how to run a round, what three rounds found, documented limits) and a testing-pitfalls
  section in `AGENTS.md` (hygiene tests read tracked files only, Windows 8.3 temp paths, exit codes behind pipes, patch-script discipline).

Added (slide types)
- `build_deck.py`: three at-a-glance slide types inside the standard frame: `scoreboard` (head-to-head with a winner track and a
  required verdict rule), `triage` (which option first, per situation) and `weights` (one stacked bar that must add to 100).

Fixed (found while building the AI model comparison deck)
- `sensitive_scan.py`: an Office package embedded one level deep (a native chart's value workbook) is now read, so a deck with
  charts is no longer INCOMPLETE for that reason; nested parts are named `outer.xlsx!inner/part.xml`. Images, OLE objects, an
  embedded file that is not a ZIP and nesting deeper than one level are still reported UNSCANNED.
- `build_deck.py`: the generated file no longer carries python-pptx's template author or its "generated using python-pptx"
  comment; the author is empty unless `meta.author` is set and the title comes from `meta.title`.
- `package_inspect.py`: hidden slides are read from the slide part (PowerPoint stores `show="0"` there, not in
  `presentation.xml`); chart value workbooks are reported as information, not as an attachment; tracked changes in a DOCX
  block.
- `mapping_check.py`: REQ-IDs that PowerPoint or Word split across text runs (`REQ-` and `001`) are found, five- and six-digit
  IDs are no longer dropped, and DOCX headers, footers and footnotes are read.

Fixed (found by a 10-scenario simulation of the skills and harness)
- `hook_guard_bash.py`: also denies commands wrapped in `bash -c`/`sh -c`/`eval`, `bash <(curl ...)` and `eval $(curl ...)`,
  `git checkout .`, `git stash drop|clear`, `git branch -D`, `git push --delete`/`:branch`, unfiltered `find -delete`,
  `rm -rf ./` and `.*`, `dd of=/dev/...`, `mkfs`, `shred`, `xargs rm -r`, recursive `chmod`/`chown`/`mv` on a broad target,
  redirects into system folders, a fork bomb, `format C:` and PowerShell `Remove-Item -Recurse` on a broad target.
- `task_contract.py`: `write_boundary` must name one specific folder (not `.`, `..`, a drive or filesystem root, `~`, `*`).
- `plain_language_check.py`: a DRM-wrapped or non-ZIP Office file is reported as NOT INSPECTED (exit 2), not a traceback.
- `build_deck.py`: a `slides.json` whose top level is not an object, or a damaged python-pptx install, exits 2 with a message.
- `install_skill.py`: test files are no longer copied into the installed skill folder.
- `evidence_chain.py verify`: `--expect-head` / `--expect-count` compare the log with a value written down elsewhere, so a
  truncated or rebuilt log is caught.

Fixed (second simulation round)
- `hook_guard_bash.py`: judges the command inside wrappers (`nice`, `timeout`, `exec`, `busybox`, `sudo -u`, `env -i`) and
  groupings `( )`/`{ }`; treats `//` and `/tmp/..` as the root; also denies `git push --mirror`, `kill -9 -1`, and uploading a
  local file with `curl`/`wget` (`-d @file`, `-F x=@file`, `-T`).
- `skill_audit.py`: folds fullwidth letters and invisible format characters before matching, and recognises Korean
  "ignore the previous instructions" and "print the system prompt" phrasings.
- `unified_gate.py --bundle`: a file in the submission folder that `attachments[]` does not list (and that is not the checked
  document or audit) is reported as a warning, and an unlisted executable or script (.exe, .bat, .ps1, .js ...) blocks.
- `build_deck.py`: when python-pptx's default template has been encrypted by an enterprise DRM agent (header `<##`), the error says
  so and suggests a virtual environment outside the DRM-managed paths.

## 1.3.0

Added
- Repository tools: `gate_mutation_probe.py` (weaken a gate, require a test to fail), `skill_audit.py` (injection patterns and
  license declarations), `merge_guard.py` (advisory PR readiness), `hook_guard_bash.py` (opt-in destructive-command hook).
- `sensitive_scan.py`: credentials and personal data (including resident-registration numbers with date and checksum notes)
  in PPTX/DOCX/XLSX/HWPX and text; unreadable files are reported as UNSCANNED, and an incomplete scan exits 2.
- HWPX (Hancom, ZIP of XML) reading in `sensitive_scan.py`, `quality_gate.py`, `check_numbers.py` and
  `plain_language_check.py`: paragraphs, table cells, headers/footers and metadata; embedded `BinData/` is reported as not
  inspected. The older binary `.hwp` is still reported as UNSCANNED (save it as HWPX first).
- Proposal checks: `edit_preservation.py`, `deck_story_check.py`, `plain_language_check.py`, `deck_stage_gate.py`,
  `verification_report.py`, `retry_guard.py`, `evidence_chain.py`, `handoff_lint.py`.
- `cross_format_numbers.py` (one numbers ledger over every delivered format), `xlsx_check.py` (error cells, `#REF!`,
  never-calculated formulas, `--recalc` through a throwaway LibreOffice profile that forces recalculation),
  `task_contract.py` (limits and states for a long job; `Verified` needs evidence), `eval_metrics.py` (paired
  baseline/candidate metrics from recorded runs), `skill_audit.py --inventory/--deny` (what each skill's scripts can do).
- `evidence_chain.py`: `rerun` lists the checks whose artifacts changed; optional `--seconds` and `--cost` are totaled.
- References: AI-tell review, visual critique (mandatory defects, non-numeric trend), plain-writing guide (question
  coverage, strongest objection), verdict vocabulary (PASS / FAIL / BLOCKED / NOT VERIFIED); operating principles in `AGENTS.md`.
- `THIRD-PARTY-NOTICES.md` and license-hygiene tests; `.gitattributes` pins line endings to LF.

Changed
- `skill_audit.py`: a negation word exempts a match only when it precedes it in the same clause.
- `sensitive_scan.py`: UTF-16/32 XML and DOCTYPE/ENTITY anywhere in a part are refused; an Office-named file that is not
  a ZIP (for example one wrapped by an enterprise DRM agent) is reported as encrypted or DRM-protected, not silently skipped.

## 1.2.5

Previous local candidate. See git history.
