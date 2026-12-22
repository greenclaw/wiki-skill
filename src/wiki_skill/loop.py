"""Algorithm 1 of WikiSkill, line by line. The harness owns gating, rollback, skill-impact.md and the
git audit trail; the wiki is never rolled back. state.json makes every step resumable."""
from __future__ import annotations

import hashlib
import json
import math
import statistics
from fractions import Fraction
from pathlib import Path

from wiki_skill.bench import Bench, read_split
from wiki_skill.roles import (
    RoleError,
    maintain,
    mean_score,
    propose,
    rollout,
    sample_traces,
)
from wiki_skill.workspace import (
    ProposalError,
    append_impact,
    apply_maintainer,
    apply_proposal,
    commit_all,
    restore_skills,
    skill_section,
    skills_dir_section,
    tag,
)


class EvolveError(RuntimeError):
    """A run that would corrupt the experiment (e.g. resuming with a different model)."""


GATES = ("confirm", "strict")  # the first is the default of a new workspace; "strict" is Eq. 4 of the paper


def load_state(ws: Path) -> dict:
    p = ws / "state.json"
    if p.exists():
        return json.loads(p.read_text())
    return {"iteration": 0, "r_best": None, "history": [], "stopped": False}


def save_state(ws: Path, st: dict) -> None:
    (ws / "state.json").write_text(json.dumps(st, indent=1))


def _last_accepted_k(st: dict) -> int:
    return max((h["k"] for h in st["history"] if h["outcome"] == "Accepted"), default=0)


def _last_accepted(st: dict) -> str:
    return f"accepted-{_last_accepted_k(st)}"


def _fmt(x: float | None) -> str:
    return "n/a" if x is None else f"{x:.3f}"


def usage_of(files) -> dict:
    """Consumption of the claude calls recorded in `files` (trace or role logs): calls, input tokens
    (uncached + cache write + cache read), output tokens, API seconds. Deliberately not USD: on a
    subscription `total_cost_usd` is an API-equivalent estimate, not a charge — the constraint is
    usage limits, which track tokens. Error diagnostics are skipped (the retry is the counted call)."""
    u = {"calls": 0, "input_tokens": 0, "output_tokens": 0, "api_seconds": 0.0}
    for f in files:
        if f.name.endswith(".error.json"):
            continue
        raw = json.loads(f.read_text()).get("raw") or {}
        t = raw.get("usage") or {}
        u["calls"] += 1
        u["input_tokens"] += sum(int(t.get(key, 0)) for key in
                                 ("input_tokens", "cache_creation_input_tokens", "cache_read_input_tokens"))
        u["output_tokens"] += int(t.get("output_tokens", 0))
        u["api_seconds"] += float(raw.get("duration_api_ms", 0)) / 1000
    return u


def iteration_usage(ws: Path, k: int, outcome: str | None = None) -> dict:
    """usage_of iteration k: train + val traces and the Maintainer/Proposer role logs, plus the confirmation
    of a Rejected candidate (an accepted one is the train rollout of k+1 and counts there)."""
    dirs = [f"raw/iter-{k}", f"raw/val-{k}"] + ([f"raw/confirm-{k}"] if outcome == "Rejected" else [])
    return usage_of([f for d in dirs for f in (ws / d).glob("*.json")]
                    + [*(ws / "raw/roles").glob(f"iter-{k}-*.json")])


def confirm_gain(cand_val: dict, inc_val: dict, cand_train: dict, inc_trains: list[dict]) -> dict:
    """The verdict of the "confirm" gate on per-task scores (task id → score): the candidate's gain over
    validation and train tasks together must exceed its own standard error. The incumbent's train score is
    its mean over all its rollouts. Exact arithmetic: a single gained task gives m == se to the last digit,
    which float rounding would decide at random."""
    if cand_val.keys() != inc_val.keys() or any(t.keys() != cand_train.keys() for t in inc_trains):
        raise EvolveError("the candidate and the incumbent were scored on different tasks")
    val = [Fraction(s) - Fraction(inc_val[i]) for i, s in cand_val.items()]
    train = [Fraction(s) - statistics.mean(Fraction(t[i]) for t in inc_trains) for i, s in cand_train.items()]
    diffs = val + train
    m, se2 = statistics.mean(diffs), statistics.variance(diffs) / len(diffs)
    return {"val_diff": float(statistics.mean(val)), "train_diff": float(statistics.mean(train)),
            "m": float(m), "se": math.sqrt(se2), "accepted": m > 0 and m * m > se2}


def _scores(ws: Path, name: str, tasks: list) -> dict:
    return {t["id"]: json.loads((ws / f"raw/{name}/{t['id']}.json").read_text())["score"] for t in tasks}


def _confirm(ws: Path, bench: Bench, st: dict, k: int, train: list, val: list, *, model: str, parallel: int) -> dict:
    """Second measurement of candidate k: one rollout on the train split, compared with every train
    rollout of the incumbent (accepted at iteration a, so it rolled iterations a+1..k)."""
    rollout(bench, ws, train, skills_text=skill_section(ws), model=model, parallel=parallel,
            out_dir=ws / f"raw/confirm-{k}")
    a = _last_accepted_k(st)
    return confirm_gain(_scores(ws, f"val-{k}", val), _scores(ws, f"val-{a}", val), _scores(ws, f"confirm-{k}", train),
                        [_scores(ws, f"iter-{i}", train) for i in range(a + 1, k + 1)])


def _reuse_confirmation(ws: Path, st: dict, k: int) -> None:
    """The confirmation of the skill accepted at k-1 IS the train rollout of iteration k."""
    src, dst = ws / f"raw/confirm-{k - 1}", ws / f"raw/iter-{k}"
    if _last_accepted_k(st) == k - 1 and src.is_dir() and not dst.exists():
        src.rename(dst)


def _resolve_gate(st: dict, gate: str | None) -> str:
    """One evolution = one acceptance rule. A state from before the field existed was gated strictly."""
    recorded = st.get("gate") or ("strict" if st["r_best"] is not None or st["history"] else None)
    if gate and recorded and gate != recorded:
        raise EvolveError(f"workspace was evolved with --gate {recorded}; resuming with {gate} would mix "
                          "acceptance rules in one run — use the same --gate or a new --ws")
    return recorded or gate or GATES[0]


def _baseline(ws: Path, bench: Bench, st: dict, val: list, *, model: str, parallel: int, log) -> None:
    """Algorithm 1 line 3: R_best = R(val) with S_0 = ∅. Tag before recording, so a state.json that
    names r_best always has its accepted-0 tag (a crash in between just re-reads the traces)."""
    r = mean_score(rollout(bench, ws, val, skills_text="", model=model, parallel=parallel, out_dir=ws / "raw/val-0"))
    commit_all(ws, "iter 0: baseline traces")
    tag(ws, "accepted-0")
    st["r_best"] = r
    save_state(ws, st)
    commit_all(ws, f"iter 0: baseline val {r:.3f}")
    log(f"baseline R_best={r:.3f}")


def _log(msg: str) -> None:
    print(msg, flush=True)  # stdout redirected to a file is block-buffered; progress must land per line


def evolve(ws: Path, bench: Bench, *, model: str, iters: int, parallel: int, gate: str | None = None,
           log=_log) -> dict:
    """Run Algorithm 1 up to iteration `iters`. `gate`: None = the recorded one, else "confirm" (_resolve_gate).
    Resumable at every step: traces resume from raw/, and st["pending"] records a finished Maintainer step and the stored proposal of the running
    iteration, so a crash (e.g. a failed val or confirmation rollout) never re-applies the wiki or re-proposes."""
    train, val = read_split(ws / "dataset/train.jsonl"), read_split(ws / "dataset/val.jsonl")
    st = load_state(ws)
    if st.setdefault("model", model) != model:  # one evolution = one model (self-evolution, §4.1)
        raise EvolveError(f"workspace was evolved with --model {st['model']}; resuming with {model} would "
                          "mix models in one run — use the same --model or a new --ws")
    st["gate"] = _resolve_gate(st, gate)
    if st["r_best"] is None:
        save_state(ws, st)  # model and gate hold from the first call, even if the baseline fails
        _baseline(ws, bench, st, val, model=model, parallel=parallel, log=log)
    roles = ws / "raw/roles"
    for k in range(st["iteration"] + 1, iters + 1):
        if st["r_best"] >= 1.0:  # line 5: early stop
            st["stopped"] = True
            save_state(ws, st)
            log("R_best = 1.0 — early stop")
            break
        pend = st.get("pending") if (st.get("pending") or {}).get("k") == k else None
        restore_skills(ws, _last_accepted(st))  # S_{k-1} exactly, even after a crash mid-iteration
        _reuse_confirmation(ws, st, k)
        traces = rollout(bench, ws, train, skills_text=skill_section(ws), model=model, parallel=parallel,
                         out_dir=ws / f"raw/iter-{k}")  # line 8
        log(f"iter {k}: train R={mean_score(traces):.3f}")
        if pend is None:
            out = maintain(ws, sample_traces(traces), model=model, log_to=roles / f"iter-{k}-maintainer.json")
            skipped = apply_maintainer(ws, out, k)  # lines 9–10
            pend = st["pending"] = {"k": k, "proposal": None}
            save_state(ws, st)
            commit_all(ws, f"iter {k}: wiki" + (f" ({len(skipped)} patches skipped)" if skipped else ""))
        entry = {"k": k, "action": None, "name": None, "r_val": None, "r_best": st["r_best"], "outcome": None}
        p, diff, r_val, gain = {"action": "invalid", "name": ""}, "", None, None
        try:
            p = pend["proposal"] or propose(ws, k, traces, model=model, task_desc=bench.task_desc,
                                            log_to=roles / f"iter-{k}-proposer.json")
            pend["proposal"] = p  # line 11 — stored, so a crash below never re-proposes
            save_state(ws, st)
            entry["action"], entry["name"] = p.get("action"), p.get("name")
            if p["action"] == "no_action":
                entry["outcome"] = "NoAction"
            else:
                diff, _ = apply_proposal(ws, p)  # line 12
                if not diff and st["gate"] == "confirm":  # e.g. every edit missed: a gain could only be noise
                    raise ProposalError("the proposal leaves the skill unchanged")
        except (RoleError, ProposalError) as e:  # a bad proposal; failed calls (CallError, rollouts) propagate
            entry["outcome"] = "Invalid"
            log(f"iter {k}: invalid proposal: {e}")
            restore_skills(ws, _last_accepted(st))
        if entry["outcome"] is None:
            r_val = mean_score(rollout(bench, ws, val, skills_text=skill_section(ws), model=model,
                                       parallel=parallel, out_dir=ws / f"raw/val-{k}"))  # line 13
            if st["gate"] == "strict":
                accepted = r_val > st["r_best"]  # line 14: strict improvement
            elif accepted := r_val >= st["r_best"]:  # a tie is worth the second measurement, a loss is not
                gain = entry["confirm"] = _confirm(ws, bench, st, k, train, val, model=model, parallel=parallel)
                accepted = gain["accepted"]
            if accepted:
                commit_all(ws, f"iter {k}: accept {p.get('name')}")
                tag(ws, f"accepted-{k}")  # before state.json records it: the tag must exist and hold the skill
                st["r_best"] = r_val
                entry["outcome"] = "Accepted"
            else:
                restore_skills(ws, _last_accepted(st))  # line 17: skills only, wiki retained
                entry["outcome"] = "Rejected"
        entry["r_val"], entry["r_best"], entry["usage"] = r_val, st["r_best"], iteration_usage(ws, k, entry["outcome"])
        append_impact(ws, k, p, diff, r_val, st["r_best"], entry["outcome"], gain)  # line 19
        st.pop("pending", None)
        st["history"].append(entry)
        st["iteration"] = k
        save_state(ws, st)
        commit_all(ws, f"iter {k}: {entry['outcome']} val={_fmt(r_val)} best={st['r_best']:.3f}")
        log(f"iter {k}: {entry['outcome']} val={_fmt(r_val)} best={st['r_best']:.3f}")
    return st


def evaluate(ws: Path, bench: Bench, *, split: str, model: str, parallel: int,
             skills_dir: Path | None = None) -> float:
    """R(T_split) for the active skills, or for another workspace's skills/ (Table 2 transfer).
    The trace cache is keyed by skill CONTENT: a later eval with evolved skills never reuses the
    no-skill traces of an earlier eval of the same split."""
    tasks = read_split(ws / f"dataset/{split}.jsonl")
    source = skills_dir.parent.name if skills_dir else "self"
    skills = skills_dir_section(skills_dir) if skills_dir else skill_section(ws)
    key = hashlib.sha256(skills.encode()).hexdigest()[:10] if skills else "noskill"
    return mean_score(rollout(bench, ws, tasks, skills_text=skills, model=model, parallel=parallel,
                              out_dir=ws / f"raw/eval-{split}-{source}-{key}"))
