# CLAUDE.md

Guidance for agents working in this repository.

## What this is

**wiki-skill** — WikiSkill (Tang et al., arXiv:2608.27454) skill evolution, Algorithm 1 as a deterministic
harness. Moved out of engram (`engram evolve`) with its history; behaviour unchanged.

## Commands

Python via **uv** (never pip). CI runs `uv sync --locked`.
- `uv sync`; `uv run pytest -q`; `uvx ruff check .`
- `uv run wiki-skill init --ws <dir> --bench livemath|spreadsheetbench --seed 0` / `run --ws <dir> --model haiku --iters 8 [--gate confirm|strict]` / `eval --ws <dir> --split test [--skills <other-ws>]` / `status --ws <dir>` / `probe --ws <dir>`.
- `probe`: run before any costly run. One agent session through the bench's real `claude_opts` executes a harness-written script; PASS only if the bench's must-succeed commands work (e.g. the venv's python3 imports openpyxl) and reads/writes outside the workdir, network and /Applications are denied (SKIP on a host without /Applications); verdicts from files, not the model's report.

## Rules

- Three-layer workspace (`raw/ wiki/ skills/`), its own git repo. Inference Agent / Wiki Maintainer / ReAct Skill Proposer are headless `claude -p` with the Appendix E prompts (`src/wiki_skill/prompts/`). Validation gate with skills-only rollback via `accepted-<k>` tags; `wiki/skill-impact.md` is written by the harness only.
- Gate `confirm` (default, departs from Eq. 4): a candidate not below the incumbent on validation is rolled out once on train (`raw/confirm-<k>`) and accepted only when the mean per-task gain over both splits exceeds its standard error (`loop.confirm_gain`); an accepted confirmation is renamed to the next `raw/iter-<k+1>`. `--gate strict` is the paper's rule. The gate is recorded in `state.json`; a resume with another one is refused, and an old state without the field is `strict`. Why: `docs/results.md` §Acceptance rule.
- Failed `claude` calls fail the rollout loud (`<id>.error.json`; a re-run retries only those); a failed Proposer call stops the run with the iteration open (a completed call without a usable proposal is Invalid; under `confirm` so is a proposal that leaves the skill unchanged); `run` resumes mid-iteration without re-running the Maintainer or Proposer (`state.json` `pending`); `eval` traces are cached per skill content.
- `status` is read-only and must keep rendering histories written by older versions.
- Prompt files are sent to the model verbatim: never add headers or comments to them (attribution lives in `prompts/README.md` and NOTICE).
- `src/wiki_skill/sb_grader.py` is CC BY-SA 4.0 (adapted from the official SpreadsheetBench grader); keep its header and keep the official semantics.
- Consumption is reported in calls / tokens / API minutes, never USD (`claude -p` runs on the subscription; `total_cost_usd` is only an API-equivalent). Measured on the full LiveMath run with Haiku, per inference call (medians): ~7.5k output tokens, input 1.2k without skills and 5.5k with the evolved 270-line skill injected, ~70–80 s; Maintainer/Proposer calls ~115k input.
- LiveMath caveat: the meta option "…a stronger result can be proven" is the gold answer on 46% of items and never a distractor — a shortcut the Proposer finds (spec §Known benchmark property).
- **SpreadsheetBench** (Verified 400, 80/40/280): the agent runs Python in a Claude Code bash sandbox (denyRead ~/; allowRead = task workdir + agent venv + the whole uv interpreter root, or the venv's python3 falls through to /usr/bin/python3); graded by a port of the official `compare_workbooks` (0 disagreements on 800 comparisons, ceiling 396/400); the Proposer's Read is denied val/eval traces, splits and golden data.
- Specs: `docs/superpowers/specs/2026-09-22-wikiskill-design.md`, `docs/superpowers/specs/2026-09-23-wikiskill-spreadsheetbench-design.md`. Results: `docs/results.md`.
