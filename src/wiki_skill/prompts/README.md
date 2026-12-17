# Prompts

The four prompt files here are the prompts of Appendix E of:

Tang et al., "WikiSkill: Compiling Agent Experience into Persistent Knowledge for Skill Evolution",
arXiv:2608.27454, https://arxiv.org/abs/2608.27454 — licensed CC BY 4.0
(https://creativecommons.org/licenses/by/4.0/).

| file | Appendix E |
|---|---|
| `livemath.md` | E.1 inference prompt, LiveMathematicianBench |
| `spreadsheetbench.md` | E.1 inference prompt, SpreadsheetBench |
| `maintainer.md` | E.2 Wiki Maintainer |
| `proposer.md` | E.3 ReAct Skill Proposer |

Changes from the paper: the path aliases are replaced by this harness's workspace paths (for example
`raw/iter-<k>/<id>.json` for the trace files) and the skill section is a `{skill_section}`
placeholder the harness fills. The text is otherwise verbatim. The files carry no header because
their whole text is sent to the model.
