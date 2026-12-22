# wiki-skill

A deterministic harness for **WikiSkill** (Tang et al., [arXiv:2608.27454](https://arxiv.org/abs/2608.27454)):
skill evolution with a persistent wiki. An inference agent rolls out on training tasks, a Wiki
Maintainer compiles the traces into a persistent `wiki/` of patterns, a ReAct Skill Proposer reads the
wiki and proposes one skill change, and a validation gate keeps it only if the validation score does
not drop and a second measurement on the training tasks confirms the gain (`--gate strict` is the paper's
rule: any higher validation score) — the wiki is never rolled back. Every LLM role is a headless
`claude -p` call with the paper's Appendix E prompt.

Benches: **LiveMathematicianBench** and **SpreadsheetBench** (Verified 400; the agent edits real
workbooks with Python in a sandboxed bash shell).

It was built inside [cogscribe](https://github.com/greenclaw/cogscribe), then called engram, as
`engram evolve` and moved here with its history; `wiki-skill <sub>` replaces `engram evolve <sub>` one
for one and reads the existing workspaces.

## Install

Needs Python 3.11+, [uv](https://docs.astral.sh/uv/) and the `claude` CLI (logged in).

```sh
uv sync                       # in a clone, then: uv run wiki-skill --help
uv tool install .             # or a global `wiki-skill` on PATH
```

## Commands

```sh
wiki-skill init   --ws <dir> --bench livemath|spreadsheetbench --seed 0   # workspace + frozen split
wiki-skill probe  --ws <dir> [--model haiku]                    # check the agent sandbox before a costly run
wiki-skill run    --ws <dir> --model haiku --iters 8 [--parallel 8] [--gate confirm|strict]   # Algorithm 1, resumable
wiki-skill eval   --ws <dir> --split test [--skills <other-ws>]          # score the active (or another ws's) skills
wiki-skill status --ws <dir>                                    # iteration history and usage
```

A workspace (`--ws`) is its own git repo with three layers (`raw/ wiki/ skills/`); each accepted skill is
tagged `accepted-<k>`, and a rejected one is rolled back on `skills/` only. `wiki/skill-impact.md` is
written by the harness only. A failed `claude` call fails its rollout loud (`<id>.error.json`) and a re-run
retries only those; `run` resumes mid-iteration; `eval` traces are cached per skill content.

Usage is reported in calls, tokens and API minutes, never USD: `claude -p` runs on the subscription, so
`total_cost_usd` is only an API-equivalent. Measured on the full LiveMath run with Haiku, per inference
call (medians): ~7.5k output tokens, input 1.2k without skills and 5.5k with the evolved 270-line skill,
~70–80 s; Maintainer and Proposer calls ~115k input.

## Results and caveats

Full numbers: [docs/results.md](docs/results.md). In short:

- **LiveMath, Haiku**: test 22.6% → 58.1%, but almost all of it is a benchmark shortcut — the meta option
  "…a stronger result can be proven" is gold on 46% of items and never a distractor, and the Proposer
  finds it. On the items without it the gain is not distinguishable from zero.
- **SpreadsheetBench**, 280 test tasks: Haiku gains 31.4 to 40.0 points over no skill on three split seeds
  (seed 0: 31.1% → 62.9%). These are not independent repeats (the test sets share 189–198 of 280 tasks), and
  machine-wide hooks ran inside the agents of seeds 1 and 2. Sonnet, one seed: 24.6% → 90.4%. On seed 0, strong → weak skill transfer beats
  self-evolution (Haiku with Sonnet's skill: 75.0%). The grader is a port of the official
  `compare_workbooks` (0 disagreements on 800 comparisons, ceiling 396/400).
- The paper's strict `>` gate on a 40-task validation split can select on noise (seen on held-out data).
  The default gate now measures a candidate a second time, on the training tasks, and accepts only a gain
  above its own standard error. The paper's rule is still available as `--gate strict`; the runs above used
  it, except Haiku seeds 1 and 2.

Design: [docs/superpowers/specs/2026-09-22-wikiskill-design.md](docs/superpowers/specs/2026-09-22-wikiskill-design.md),
[SpreadsheetBench](docs/superpowers/specs/2026-09-23-wikiskill-spreadsheetbench-design.md).

## License

Apache-2.0 ([LICENSE](LICENSE)), with two third-party parts ([NOTICE](NOTICE)):
`src/wiki_skill/sb_grader.py` is adapted from [SpreadsheetBench](https://github.com/RUCKBReasoning/SpreadsheetBench)
and stays under CC BY-SA 4.0 ([LICENSES/CC-BY-SA-4.0.txt](LICENSES/CC-BY-SA-4.0.txt)); the prompts in
`src/wiki_skill/prompts/` are from the WikiSkill paper (CC BY 4.0, [LICENSES/CC-BY-4.0.txt](LICENSES/CC-BY-4.0.txt), [what changed](src/wiki_skill/prompts/README.md)).
