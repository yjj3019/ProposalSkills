# ProposalSkills

[한국어](README.md)

A Korean IT proposal plugin for RFP analysis, editable PPTX authoring, review, and submission checks.
Shared instructions, operational guides, and code explanations are in English. README.md provides a Korean quick start.

## Install

### Codex · ChatGPT desktop

Register the marketplace and install with the Codex CLI.

```bash
codex plugin marketplace add yjj3019/ProposalSkills --ref main
codex plugin add proposal-skills@proposal-skills-marketplace
```

Restart the app and start a new conversation after installation.

### Claude Code

```text
/plugin marketplace add yjj3019/ProposalSkills
/plugin install proposal-skills@proposal-skills-marketplace
```

All three skills install together. See the [management guide](references/marketplace-management.md) for updates, direct installation, and ZIP packaging.

## Use

Provide the RFP, amendments, evaluation criteria, required templates, and available evidence, then ask:

> Use create-best-proposal to write a proposal for the attached RFP.
> Map requirements and evidence, create the PPTX, and review numbers and slide quality.

Start with `$create-best-proposal` in Codex or `/proposal-skills:create-best-proposal` in the Claude plugin.
In supported ChatGPT environments, select the installed skill.

## Included skills

| Skill | Role |
|---|---|
| [Unified proposal workflow](skills/create-best-proposal/SKILL.md) | Unified entry for authoring, review, and submission checks |
| [Proposal content and slides](skills/create-proposal-document/SKILL.md) | Content, writing style, and PPTX generation |
| [Evidence and submission review](skills/create-winning-proposal/SKILL.md) | Requirements, evidence, and approval validation |

The unified entry uses the two internal skills; name them explicitly for standalone work.

## Runtime and verification

PPTX generation and inspection require Python 3.10+ and `python-pptx`; automated rendering requires LibreOffice and Poppler.
Installing the plugin does not install these tools. Automated checks do not replace factual review, visual review, or submission approval.
PPTX files are generated from `slides.json` by `build_deck.py` and inspected by `deck_check.py`. Slides use a fixed set of types; there is no dedicated master, so pass a company template with `--template`.
Buyer-specific guidance is currently provided only for the public sector.
Keep customer materials and generated output outside this public repository.
Both submission checks reject duplicate JSON object keys, including duplicates in nested objects and duplicates with identical values.
Each eligibility entry in a submission audit must identify its qualification with a nonblank, non-placeholder `criterion` string.

[Authoring and review](skills/create-proposal-document/references/quality-first-authoring.md) ·
[Slide specifications](skills/create-proposal-document/references/deck-production.md) ·
[Submission checks](skills/create-winning-proposal/references/audit-schema.md) ·
[Development and contribution](CONTRIBUTING.md)

## Helper checks

Standard-library scripts; each prints what it did not check and never replaces review. See each script's docstring for exit codes.

| Script | Purpose |
|---|---|
| [`sensitive_scan.py`](skills/create-best-proposal/scripts/sensitive_scan.py) | Find credentials and personal data in PPTX/DOCX/XLSX/HWPX and text before sharing; unreadable files are reported, not skipped |
| [`edit_preservation.py`](skills/create-proposal-document/scripts/edit_preservation.py) | Block a wording edit that lost or invented a figure, date, ID, link, quote or hedge |
| [`deck_story_check.py`](skills/create-proposal-document/scripts/deck_story_check.py) | Print the titles-only "ghost deck"; flag duplicate titles and unsourced figures |
| [`plain_language_check.py`](skills/create-proposal-document/scripts/plain_language_check.py) | Long sentences, unexpanded acronyms, self-narration, filler, passive stacks |
| [`mapping_check.py`](skills/create-proposal-document/scripts/mapping_check.py) | Requirement matrix (MD/JSON) against the REQ-IDs in the body, both ways; rows without a page |
| [`tidy_audit.py`](skills/create-proposal-document/scripts/tidy_audit.py) | Measure how orderly a deck is: number of font sizes, near-miss alignment, thin rules, characters per slide (needs python-pptx) |
| [`render_delta.py`](skills/create-proposal-document/scripts/render_delta.py) | Render a deck and put **only the slides that changed** since the last render on one numbered sheet (per-slide content hash; needs LibreOffice) |
| [`review_ledger.py`](skills/create-proposal-document/scripts/review_ledger.py) | Per-page review record: every slide seen, the four rungs judged (plain, busy, at a glance, finished), open major findings, revision history and the deck hash; refuses to report complete when one is missing (it records that the review happened, not that the deck is good) |
| [`contact_sheet.py`](skills/create-proposal-document/scripts/contact_sheet.py) | Tile the rendered slide images into one sheet (or a few) to see the balance of the whole deck (needs Pillow) |
| [`package_inspect.py`](skills/create-proposal-document/scripts/package_inspect.py) | PPTX/DOCX package hints: author metadata, notes, comments, hidden slides, external links, embedded files, macros |
| [`deck_stage_gate.py`](skills/create-proposal-document/scripts/deck_stage_gate.py) | Gate a deck workspace: approved design spec bound to its hash, plan matches `slides.json` |
| [`verification_report.py`](skills/create-best-proposal/scripts/verification_report.py) | Validate that a check report matches the delivered file and does not overstate its depth |
| [`retry_guard.py`](skills/create-best-proposal/scripts/retry_guard.py), [`evidence_chain.py`](skills/create-best-proposal/scripts/evidence_chain.py), [`handoff_lint.py`](skills/create-best-proposal/scripts/handoff_lint.py) | Stop rule for fix-and-recheck loops, tamper-evident check log, hand-off note lint |
| [`cross_format_numbers.py`](skills/create-proposal-document/scripts/cross_format_numbers.py), [`xlsx_check.py`](skills/create-proposal-document/scripts/xlsx_check.py) | Run the numbers ledger over every delivered PPTX/DOCX/XLSX/HWPX and flag disagreements; spreadsheet error cells, `#REF!`, never-calculated formulas, stale stored values (`--recalc`) |
| [`task_contract.py`](skills/create-best-proposal/scripts/task_contract.py), [`eval_metrics.py`](skills/create-best-proposal/scripts/eval_metrics.py) | Written limits and states for a long proposal job (no `Verified` without evidence); paired baseline-versus-candidate metrics from recorded runs |
| `gate_mutation_probe.py`, `skill_audit.py`, `merge_guard.py`, `hook_guard_bash.py` | Repository tools: weaken-a-gate probe, skill safety, license and capability audit, advisory PR readiness, opt-in destructive-command hook |
| `revert_proof.py`, `gate_replay.py`, `repo_records.py`, `trigger_eval_run.py` | Change-review tools: prove a change's tests fail on the old code, compare a gate's decisions before and after a refactor, check the decision register and defect ledger, measure skill triggering with Claude Code, Codex and Grok (local only; CI does not run them) |

Release notes: [CHANGELOG.md](CHANGELOG.md).

## License

[MIT](LICENSE)

[Third-party notices](THIRD-PARTY-NOTICES.md)
