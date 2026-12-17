# Prompts

The four prompt files here are the prompts of Appendix E of:

Tang et al., "WikiSkill: Compiling Agent Experience into Persistent Knowledge for Skill Evolution",
arXiv:2608.27454, https://arxiv.org/abs/2608.27454 — licensed CC BY 4.0
(https://creativecommons.org/licenses/by/4.0/, full text: `LICENSES/CC-BY-4.0.txt` at the repository root).

| file | Appendix E |
|---|---|
| `livemath.md` | E.1 inference prompt, LiveMathematicianBench |
| `spreadsheetbench.md` | E.1 inference prompt, SpreadsheetBench |
| `maintainer.md` | E.2 Wiki Maintainer |
| `proposer.md` | E.3 ReAct Skill Proposer |

Changes from the paper, per file (the text is otherwise verbatim):

- `livemath.md`, `spreadsheetbench.md` (E.1): the skill section is a `{skill_section}` placeholder the
  harness fills.
- `maintainer.md` (E.2): `log.md` is named `wiki/log.md`, the path E.2 itself uses elsewhere.
- `proposer.md` (E.3):
  - the `read_file` tool is replaced by Claude Code's `Read` tool, with paths relative to the workspace root;
  - the `finish(proposal)` tool is replaced by a final message holding the proposal JSON, validated
    against a schema (`claude -p --json-schema`);
  - the `traces/<task_id>` alias is replaced by the real path `raw/iter-{iter}/<task_id>.json`;
  - `{task_desc}` (the bench's task description) and `{iter}` (the iteration number) are placeholders
    the harness fills.

The files carry no header because their whole text is sent to the model.
