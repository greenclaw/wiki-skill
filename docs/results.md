# WikiSkill results

Measured runs of this harness (built inside engram as `engram evolve`; moved here unchanged in behaviour). Workspaces live outside the repository.

## first full run (2026-09-23)
`wiki-skill` (then `engram evolve`; arXiv:2608.27454), LiveMathematicianBench, split 35/18/124 seed 0, Claude Haiku 4.5
in all three roles, 8 iterations. Workspace: `livemath-haiku-s0`.

| | test (124) | meta-gold items (57) | other items (67) |
|---|---|---|---|
| no skills | 22.6% | 1.8% | 40.3% |
| WikiSkill (1 skill, 270 lines) | **58.1%** | 73.7% | 44.8% |

- Validation 0.278 → 0.722; 4 Accepted (iters 1, 3, 5, 7), 4 Rejected; every accepted step
  patched the same skill `recognize_meta_options`; a second skill (iter 4) was rejected.
- Paired test delta +35.5 pts (bootstrap 95% CI +24.2…+45.2): 52 items fixed, 8 broken.
- **Almost all of it is the benchmark shortcut.** The meta option is gold on 46% of items and never
  a distractor; the evolved skill picks it 42/57 times it is shown (vs 1/57 without skills). On the
  67 items without it the delta is +4.5 pts, CI −7.5…+16.4 — not distinguishable from zero.
- Consumption: 706 `claude -p` calls, 4.1M input / 6.7M output tokens, ~1050 API-minutes
  (≈ 3 h wall-clock at `--parallel 8`), on the claude.ai subscription.
- Caveat found later (2026-09-23): this run's Proposer could Read `raw/val-*` traces (validation
  answers) — its reads were not logged, so exposure is unknown. Fixed for later runs (explicit
  read-deny + streamed Proposer log); the test numbers are unaffected in mechanism (test traces did
  not exist during evolution) but the validation gate may have been fit.
- Takeaway: the harness works end to end and reproduces the paper's *shape* (large LiveMath gain);
  the size of the gain on this bench is not evidence of transferable reasoning skill. Next
  signal-bearing runs: a bench without a structural shortcut (SpreadsheetBench), or LiveMath scored
  on non-meta items only.

## SpreadsheetBench, Haiku (2026-09-24)
Verified 400, split 80/40/280 seed 0, Claude Haiku 4.5 in all roles, 8 iterations, sandboxed bash
agent. Workspace: `ssb-haiku-s0` (the Sonnet run will copy the same `ssb-s0`).

| test (280) | accuracy | vs no skill (paired, bootstrap 95% CI) |
|---|---|---|
| no skill | 31.1% | — |
| skill after iter 2 (checkpoint) | 68.9% | +37.9 pts [+31.4, +44.3] |
| **final skill (iter 4, R_best)** | **62.9%** | **+31.8 pts [+25.7, +37.9]** — 99 fixed, 10 broken |

- Validation 0.450 → 0.700; accepted iters 1, 2, 4 (all on one skill,
  `compute_cell_values_programmatically`, 544 lines at the end); iters 3, 5–8 rejected; 14 wiki patterns.
- The gain is a real environment procedure, not a benchmark shortcut: the dominant no-skill failure is
  an empty cell (formula written without a cached value — the grader reads cached values only), 174 of
  280 test verdicts; with the final skill 65. Same rule SkillOpt learned on GPT-5.5.
- **Gate overfitting**: iter 4 was accepted on +2 validation tasks (28 vs 26 of 40), yet on test it is
  6.1 pts *below* the iter-2 skill (CI [−11.4, −0.7]). The strict `>` gate on a 40-task split selects
  on noise — the paper's own Appendix B caveat; our run shows it on held-out data.
- Consumption: 1,856 `claude -p` calls, 164M input tokens (mostly cache reads), 11.2M output,
  ~1,800 API-minutes. Interruptions survived by resume: a network/DNS outage (57 calls re-rolled), a
  revoked subscription session overnight (26 calls re-rolled after `/login`), a machine sleep (runs now
  go under `caffeinate`). One extra test eval happened by accident (the iter-2 checkpoint above):
  after a restart the "no-skill eval" step evaluated the then-current skill — fixed in `ssb-run.sh`.

## SpreadsheetBench, Sonnet + cross-model transfer (2026-09-29)
Same split as the Haiku run (copy of `ssb-s0`), `sonnet` = `claude-sonnet-5-5`, 8 iterations.
Workspace: `ssb-sonnet-s0`.

| test (280) | no skill | self-evolved skill | skill of the other model |
|---|---|---|---|
| Haiku 4.5 | 31.1% | 62.9% | **75.0%** (Sonnet's skill) |
| Sonnet 5.5 | 24.6% | **90.4%** | 57.5% (Haiku's skill) |

- Sonnet self-evolution: **+65.7 pts** [+60.0, +71.4] (186 fixed, 2 broken); validation 0.350 → 0.925;
  accepted iters 1, 2, 4, rejected 3 (tie), 5–7, no_action at 8. 4 of its 27 test failures are the
  benchmark's unsolvable tasks (ceiling 276/280). Empty-cell failures 201 → 5.
- **Gains grow with model capability** (the paper's headline): Sonnet is *worse* than Haiku without
  skills (−6.4 pts [−10.7, −2.1] — it writes formulas more eagerly, which the grader reads as empty
  cells), yet its self-evolved skill beats Haiku's by 27.5 pts.
- **Compact skills from the stronger model**: Sonnet's final skill is 44 lines vs Haiku's 544 (the paper
  sees the same: Gemini/Gemma compact, Qwen long).
- **Transfer (Table 2)** reproduces both of the paper's patterns:
  - strong → weak transfers *better than self-evolution*: Haiku with Sonnet's skill 75.0% vs its own
    62.9% (+12.1 pts [+5.7, +18.2]);
  - weak → strong is capped by the source: Sonnet with Haiku's skill gains +32.9 over no skill but is
    32.9 pts below its own skill — Haiku's long, low-level recipe constrains the stronger executor.
  Skill *discovery* and skill *execution* are separable capabilities, as the paper concludes.
- Consumption: Sonnet evolution + evals 1,536 calls, 42.8M input / **1.9M output** tokens (Haiku: 11.2M
  output); cross evals 560 calls. Sonnet's median task: 3 turns, ~1k output tokens, ~9 s API.
- Environment note: agents (Sonnet's iter-1 skill in particular) tried to recalc formulas with
  LibreOffice; under the sandbox it never produced a file (0 successful conversions in either run), hung,
  and opened desktop windows. `/Applications` is now denied in the agent sandbox (commit f67e3dd), so the attempt
  fails at once, as in the paper's Docker. No result depends on it.

## Acceptance rule (2026-12-22)
Why `run` no longer accepts on the validation score alone. Computed from the saved traces of the three
full runs above, without new model calls. The rule ("confirm", the default): a candidate below the
incumbent on validation is rejected; otherwise it is rolled out once on the train split and accepted only
when the mean per-task gain over validation and train together is larger than its standard error (se).
The incumbent's train score is its mean over all its train rollouts. `--gate strict` is the paper's rule.

- **Rerun noise.** Every iteration after a rejection rolls the same skill on the same train tasks again.
  Haiku: 12–19 of 80 tasks flip between two rollouts of one skill, and the scores of one skill range
  65.0–73.8%. That alone gives a one-shot 40-task validation difference a standard deviation of about
  0.07 (3 tasks). Sonnet: 2–5 of 80 flip, 0.03–0.04. LiveMath (18 validation tasks): 0.09–0.13.
- **The known wrong step.** Haiku iteration 4, accepted on +2 of 40, is −6.1 points on test. Its four
  train rollouts against the incumbent's mean: +1.5, −5.5, −0.5, −4.5 tasks.
- **Why not a stricter validation test.** A one-sided sign test at p < 0.05 on the validation split alone
  rejects Haiku iteration 1 (+6 −1, truly +35 points on train); a margin of 3 tasks rejects small real steps.
- **Replay on all ten accepted steps** of the three runs, each with every available train rollout of the
  accepted skill: "confirm" rejects Haiku iteration 4 on 4 of 4 rollouts, rejects the last LiveMath step
  (train −1 of 35; its true effect is unknown) and keeps the other eight on every rollout. Accepting any
  pooled gain above zero lets Haiku iteration 4 through on 2 of 4.

Real paired Haiku test traces (280 tasks), random 40 as validation and 80 as confirmation: share accepted,
by the observed test difference of the pair. There is one test rollout per skill, so this is not a known
true effect; the two 6.1 columns are one pair in both directions.

| rule | −6.1 pts | +6.1 pts | +12.1 pts | +38 pts |
|---|---|---|---|---|
| strict > (paper) | 12% | 77% | 93% | 100% |
| validation margin of 3 tasks | 2% | 50% | 77% | 100% |
| **confirm (this rule)** | 0% | 68% | 95% | 100% |

Simulated 8-iteration runs calibrated on Haiku's noise (4,000 per cell): final true accuracy / harmful
accepts per run. The three thresholds all use the screen that lets ties through.

| proposals after the first | strict | gain > 0 | gain > 0.5 se | gain > 1 se (this rule) |
|---|---|---|---|---|
| mostly harmful | 68.1% / 0.56 | 69.2% / 0.41 | 69.4% / 0.26 | 69.4% / 0.12 |
| mostly harmful, overfitted to train | 68.2% / 0.56 | 68.7% / 0.59 | 69.1% / 0.44 | 69.4% / 0.24 |
| neutral | 71.6% / 0.45 | 72.8% / 0.37 | 72.7% / 0.20 | 72.1% / 0.11 |
| neutral, overfitted to train | 71.6% / 0.45 | 72.8% / 0.51 | 72.8% / 0.38 | 72.5% / 0.22 |
| neutral, wide spread | 78.4% / 0.35 | 80.5% / 0.26 | 80.3% / 0.15 | 79.6% / 0.07 |
| mostly helpful | 77.7% / 0.25 | 79.7% / 0.24 | 79.0% / 0.12 | 77.3% / 0.06 |

- **Cost**: about 120–190 extra calls per run, 8–12% of a clean SpreadsheetBench run (about 1,580 calls).
- **Why 1 standard error.** The real proposals after iteration 2 were on average 5 points worse than the
  incumbent on validation for Haiku, and about neutral or slightly harmful for Sonnet and LiveMath. There
  1 se is as accurate as the looser thresholds and has the fewest harmful accepts.
- **Limits.**
  - The data clearly separate rules with a second measurement from rules on validation alone; they do not
    settle the threshold. Looser thresholds are up to 2.4 points better when proposals are mostly helpful.
  - Of the three thresholds only 1 se rejects the known wrong step on every rollout, but there is only one
    such step, and on the rollout that actually followed it the margin was thin (0.94 standard errors).
  - The training tasks are not held out: the Proposer sees them, so the confirmation leans towards the
    candidate.
  - The expected change in final accuracy is small, −0.4 to +1.3 points; what the rule buys is fewer
    harmful accepts.
