import json

import pytest

from wiki_skill import loop as L
from wiki_skill import roles as r
from wiki_skill import workspace as w
from wiki_skill.bench import write_split
from wiki_skill.claude import ClaudeResult


class FakeBench:
    name, task_desc = "fake", "fake tasks for tests"

    def system_prompt(self, s):
        return "SYS\n" + s

    def prepare(self, ws, t, workdir):
        return None

    def user_prompt(self, t, workdir):
        return t["question"]

    def claude_opts(self, ws, workdir):
        return {"tools": []}

    def score(self, ws, t, resp, workdir):
        return (1.0 if resp == t["answer"] else 0.0), resp


def _ws(tmp_path, n_train=4, n_val=2):
    ws = tmp_path / "ws"
    w.init_workspace(ws)

    def mk(i):
        return {"id": f"t{i}", "question": f"q{i}", "choices": {}, "answer": "A"}

    write_split(ws / "dataset/train.jsonl", [mk(i) for i in range(n_train)])
    write_split(ws / "dataset/val.jsonl", [mk(100 + i) for i in range(n_val)])
    write_split(ws / "dataset/test.jsonl", [mk(200 + i) for i in range(3)])
    return ws


def _wire(monkeypatch, val_scores, proposals, maint=None):
    """val_scores: per validation rollout (baseline first) fraction correct; proposals: per iteration."""
    it = {"val": 0, "prop": 0}

    def fake_rollout(bench, ws, tasks, *, skills_text, model, parallel, out_dir):
        out_dir.mkdir(parents=True, exist_ok=True)
        if out_dir.name.startswith("val"):
            frac = val_scores[it["val"]]
            it["val"] += 1
        else:
            frac = 0.5
        n_ok = round(frac * len(tasks))
        trs = []
        for i, t in enumerate(tasks):
            resp = "A" if i < n_ok else "B"
            trs.append({"id": t["id"], "split": "x", "prompt": "p", "response": resp, "answer": resp,
                        "gold": "A", "score": bench.score(ws, t, resp, None)[0]})
        return trs

    def fake_propose(ws, k, traces, *, model, **kw):
        it["task_desc"] = kw.get("task_desc")
        p = proposals[it["prop"]]
        it["prop"] += 1
        return p

    monkeypatch.setattr(L, "rollout", fake_rollout)
    monkeypatch.setattr(L, "propose", fake_propose)
    monkeypatch.setattr(L, "maintain", maint or (lambda ws, sample, *, model, **kw: {
        "create_patterns": [{"name": "p.md", "content": "pat"}], "update_patterns": [],
        "update_index": "# idx\n- p", "append_log": "found p"}))
    return it


CREATE = {"action": "create", "name": "s1", "skill_md": "---\nname: s1\n---\nrule\n", "purpose_md": "why"}
PATCH = {"action": "patch", "name": "s1", "edits": [{"op": "append", "content": "rule2"}]}
QUIET = {"log": lambda *a: None, "gate": "strict"}  # the paper's rule; the default gate has its own tests below


def test_gate_accept_and_early_stop(monkeypatch, tmp_path):
    ws = _ws(tmp_path)
    _wire(monkeypatch, val_scores=[0.5, 1.0, 0.5], proposals=[CREATE, PATCH])
    st = L.evolve(ws, FakeBench(), model="m", iters=2, parallel=1, **QUIET)
    # iter 1: val 1.0 > 0.5 → Accepted and R_best hits 1.0 → the loop stops before iter 2
    assert st["r_best"] == 1.0 and st["stopped"] is True
    assert [h["outcome"] for h in st["history"]] == ["Accepted"]
    impact = (ws / "wiki/skill-impact.md").read_text()
    assert "— Accepted" in impact and "+rule" in impact
    assert (ws / "skills/s1/SKILL.md").read_text().endswith("rule\n")
    assert "accepted-1" in w.git(ws, "tag")
    # the tag names a tree that actually holds the accepted skill (a rollback restores it)
    assert "skills/s1/SKILL.md" in w.git(ws, "ls-tree", "-r", "--name-only", "accepted-1")
    assert (ws / "wiki/patterns/p.md").exists() and "found p" in (ws / "wiki/log.md").read_text()
    assert (ws / "raw/val-0").is_dir() and (ws / "raw/iter-1").is_dir() and (ws / "raw/val-1").is_dir()
    assert st["history"][0]["usage"]["calls"] == 0  # fakes write no traces; real runs sum raw/ usage
    assert "cost_usd" not in st["history"][0]  # subscription runs: consumption is tokens, not USD


def _raw(inp, cache_w, cache_r, out, ms):
    return {"raw": {"usage": {"input_tokens": inp, "cache_creation_input_tokens": cache_w,
                              "cache_read_input_tokens": cache_r, "output_tokens": out},
                    "duration_api_ms": ms, "total_cost_usd": 99.0}}


def test_iteration_usage_sums_calls_tokens_and_api_time(tmp_path):
    ws = tmp_path / "ws"
    w.init_workspace(ws)
    for rel, rec in (("raw/iter-2/t0.json", _raw(10, 100, 1000, 500, 30_000)),
                     ("raw/iter-2/t1.json", _raw(1, 0, 0, 1500, 30_000)),
                     ("raw/val-2/v0.json", _raw(0, 0, 0, 2000, 60_000)),
                     ("raw/roles/iter-2-maintainer.json", _raw(5, 0, 0, 100, 6_000)),
                     ("raw/roles/iter-2-proposer.json", _raw(5, 0, 0, 900, 54_000)),
                     ("raw/iter-3/t0.json", _raw(9, 9, 9, 9, 9)),           # another iteration
                     ("raw/iter-2/t2.error.json", _raw(9, 9, 9, 9, 9))):    # a failed call, re-rolled later
        (ws / rel).parent.mkdir(parents=True, exist_ok=True)
        (ws / rel).write_text(json.dumps(rec))
    u = L.iteration_usage(ws, 2)
    assert u == {"calls": 5, "input_tokens": 1121, "output_tokens": 5000, "api_seconds": 180.0}


def test_usage_tolerates_records_without_raw_usage(tmp_path):
    f = tmp_path / "x.json"
    f.write_text(json.dumps({"id": "t0", "raw": {}}))
    assert L.usage_of([f]) == {"calls": 1, "input_tokens": 0, "output_tokens": 0, "api_seconds": 0.0}


def test_reject_rolls_back_skills_keeps_wiki(monkeypatch, tmp_path):
    ws = _ws(tmp_path)
    _wire(monkeypatch, val_scores=[0.5, 0.5, 1.0], proposals=[CREATE, CREATE])
    st = L.evolve(ws, FakeBench(), model="m", iters=2, parallel=1, **QUIET)
    assert [h["outcome"] for h in st["history"]] == ["Rejected", "Accepted"]
    impact = (ws / "wiki/skill-impact.md").read_text()
    assert impact.count("## iter") == 2 and "— Rejected" in impact and "+rule" in impact
    assert (ws / "wiki/patterns/p.md").exists()  # wiki never rolled back
    assert "accepted-0" in w.git(ws, "tag")
    # the rejected iter-1 commit carries an empty skills/ (rolled back before the commit)
    assert "SKILL.md" not in w.git(ws, "ls-tree", "-r", "--name-only", "accepted-0")
    rejected = w.git(ws, "log", "--format=%H", "--grep", "^iter 1: Rejected").split()
    assert len(rejected) == 1 and "SKILL.md" not in w.git(ws, "ls-tree", "-r", "--name-only", rejected[0])


def test_strict_gate_equal_is_rejected(monkeypatch, tmp_path):
    ws = _ws(tmp_path)
    _wire(monkeypatch, val_scores=[0.5, 0.5], proposals=[CREATE])
    st = L.evolve(ws, FakeBench(), model="m", iters=1, parallel=1, **QUIET)
    assert st["history"][0]["outcome"] == "Rejected" and not (ws / "skills/s1").exists()


def test_no_action_and_invalid_proposal(monkeypatch, tmp_path):
    ws = _ws(tmp_path)
    it = _wire(monkeypatch, val_scores=[0.5],
               proposals=[{"action": "no_action"}, {"action": "patch", "name": "ghost", "edits": []}])
    st = L.evolve(ws, FakeBench(), model="m", iters=2, parallel=1, **QUIET)
    assert [h["outcome"] for h in st["history"]] == ["NoAction", "Invalid"]
    assert it["val"] == 1  # no validation rollouts spent
    impact = (ws / "wiki/skill-impact.md").read_text()
    assert "— NoAction" in impact and "— Invalid" in impact


def test_resume_from_state(monkeypatch, tmp_path):
    ws = _ws(tmp_path, n_val=4)  # 4 val tasks: fractions 0.5 / 0.75 / 1.0 are exactly representable
    it = _wire(monkeypatch, val_scores=[0.5, 0.75, 1.0], proposals=[CREATE, PATCH])
    L.evolve(ws, FakeBench(), model="m", iters=1, parallel=1, **QUIET)
    st = L.load_state(ws)
    assert st["iteration"] == 1 and st["r_best"] == 0.75
    L.evolve(ws, FakeBench(), model="m", iters=2, parallel=1, **QUIET)
    st = L.load_state(ws)
    assert st["iteration"] == 2 and st["r_best"] == 1.0 and it["val"] == 3
    assert (ws / "skills/s1/SKILL.md").read_text().endswith("rule\nrule2\n")
    assert "accepted-2" in w.git(ws, "tag")


def test_model_is_recorded_and_a_resume_with_another_model_is_refused(monkeypatch, tmp_path):
    ws = _ws(tmp_path)
    _wire(monkeypatch, val_scores=[0.5, 0.5, 0.5], proposals=[CREATE, CREATE])
    L.evolve(ws, FakeBench(), model="haiku", iters=1, parallel=1, **QUIET)
    assert L.load_state(ws)["model"] == "haiku"
    with pytest.raises(L.EvolveError, match="haiku"):
        L.evolve(ws, FakeBench(), model="sonnet", iters=2, parallel=1, **QUIET)
    assert L.load_state(ws)["iteration"] == 1


def test_role_error_is_invalid_not_crash(monkeypatch, tmp_path):
    ws = _ws(tmp_path)
    _wire(monkeypatch, val_scores=[0.5], proposals=[])

    def boom(ws, k, traces, *, model, **kw):
        raise r.RoleError("no output")

    monkeypatch.setattr(L, "propose", boom)
    st = L.evolve(ws, FakeBench(), model="m", iters=1, parallel=1, **QUIET)
    assert st["history"][0]["outcome"] == "Invalid"


def test_maintainer_error_aborts_iteration_cleanly(monkeypatch, tmp_path):
    ws = _ws(tmp_path)

    def boom(ws, sample, *, model, **kw):
        raise r.RoleError("no wiki output")

    _wire(monkeypatch, val_scores=[0.5], proposals=[CREATE], maint=boom)
    with pytest.raises(r.RoleError):
        L.evolve(ws, FakeBench(), model="m", iters=1, parallel=1, **QUIET)
    st = L.load_state(ws)
    assert st["iteration"] == 0 and st["r_best"] == 0.5  # baseline persisted; iteration 1 not recorded


def test_crash_after_apply_does_not_leak_candidate_into_next_run(monkeypatch, tmp_path):
    """Val rollout dies after the candidate skill was written: on resume the train rollout runs on
    S_{k-1} (skills restored from the last accepted tag), not on the un-gated candidate, and the
    stored proposal is re-applied and gated instead of asking the Proposer again."""
    ws = _ws(tmp_path)
    it = _wire(monkeypatch, val_scores=[0.5, 0.5], proposals=[CREATE, {"action": "no_action"}])
    real_rollout = L.rollout
    seen_train_skills = []

    crashed = {"done": False}

    def dying_rollout(bench, ws_, tasks, *, skills_text, model, parallel, out_dir):
        if out_dir.name == "val-1" and not crashed["done"]:
            crashed["done"] = True
            raise r.RoleError("2 of 2 rollouts failed")
        if out_dir.name.startswith("iter-"):
            seen_train_skills.append(skills_text)
        return real_rollout(bench, ws_, tasks, skills_text=skills_text, model=model, parallel=parallel,
                            out_dir=out_dir)

    monkeypatch.setattr(L, "rollout", dying_rollout)
    with pytest.raises(r.RoleError):
        L.evolve(ws, FakeBench(), model="m", iters=1, parallel=1, **QUIET)
    assert (ws / "skills/s1/SKILL.md").exists()  # the crash left the candidate on disk
    assert L.load_state(ws)["iteration"] == 0
    L.evolve(ws, FakeBench(), model="m", iters=1, parallel=1, **QUIET)
    st = L.load_state(ws)
    assert seen_train_skills == ["", ""]  # both attempts trained on S_0, never on the candidate
    assert it["prop"] == 1 and [h["outcome"] for h in st["history"]] == ["Rejected"]  # 0.5 is not > 0.5
    assert not (ws / "skills/s1").exists()


def test_resume_after_val_crash_does_not_rerun_maintainer_or_proposer(monkeypatch, tmp_path):
    """Val rollout fails loud mid-iteration; the re-run must reuse the persisted Maintainer step and
    the stored proposal — a second Maintainer pass would apply the same traces to the wiki twice."""
    ws = _ws(tmp_path)
    it = _wire(monkeypatch, val_scores=[0.5, 1.0], proposals=[CREATE])
    calls = {"maintain": 0}
    real_maintain = L.maintain

    def counting_maintain(ws_, sample, *, model, **kw):
        calls["maintain"] += 1
        return real_maintain(ws_, sample, model=model, **kw)

    monkeypatch.setattr(L, "maintain", counting_maintain)
    real_rollout, crashed = L.rollout, {"done": False}

    def crash_once(bench, ws_, tasks, *, skills_text, model, parallel, out_dir):
        if out_dir.name == "val-1" and not crashed["done"]:
            crashed["done"] = True
            raise r.RoleError("1 of 2 rollouts failed")
        return real_rollout(bench, ws_, tasks, skills_text=skills_text, model=model, parallel=parallel,
                            out_dir=out_dir)

    monkeypatch.setattr(L, "rollout", crash_once)
    with pytest.raises(r.RoleError):
        L.evolve(ws, FakeBench(), model="m", iters=1, parallel=1, **QUIET)
    st = L.evolve(ws, FakeBench(), model="m", iters=1, parallel=1, **QUIET)
    assert calls["maintain"] == 1 and it["prop"] == 1
    assert [h["outcome"] for h in st["history"]] == ["Accepted"] and "pending" not in st
    assert (ws / "wiki/log.md").read_text().count("## iter 1") == 1
    assert (ws / "skills/s1/SKILL.md").exists()


def test_crash_after_accept_before_state_leaves_a_valid_tag(monkeypatch, tmp_path):
    """The accepted-k tag must exist before state.json records the acceptance, otherwise the next
    iteration's restore points at a missing tag."""
    ws = _ws(tmp_path)
    _wire(monkeypatch, val_scores=[0.25, 0.5, 0.5, 0.75], proposals=[CREATE, PATCH])
    real_impact, boom = L.append_impact, {"armed": True}

    def impact_crash(ws_, k, p, *a, **kw):
        if boom["armed"] and k == 1:
            boom["armed"] = False
            raise OSError("disk full")
        return real_impact(ws_, k, p, *a, **kw)

    monkeypatch.setattr(L, "append_impact", impact_crash)
    with pytest.raises(OSError):
        L.evolve(ws, FakeBench(), model="m", iters=1, parallel=1, **QUIET)
    st = L.evolve(ws, FakeBench(), model="m", iters=2, parallel=1, **QUIET)
    assert [h["outcome"] for h in st["history"]][0] == "Accepted"
    assert "accepted-1" in w.git(ws, "tag")


def test_evaluate_cache_is_keyed_by_skill_content(monkeypatch, tmp_path):
    """No-skill eval → evolve → eval must not reuse the no-skill traces (same split, new skills)."""
    ws = _ws(tmp_path)
    dirs = []

    def fake_rollout(bench, ws_, tasks, *, skills_text, model, parallel, out_dir):
        dirs.append(out_dir.name)
        return [{"id": t["id"], "split": "test", "prompt": "", "response": "A", "answer": "A",
                 "gold": "A", "score": 1.0, "cost_usd": 0} for t in tasks]

    monkeypatch.setattr(L, "rollout", fake_rollout)
    L.evaluate(ws, FakeBench(), split="test", model="m", parallel=1)
    (ws / "skills/s1").mkdir()
    (ws / "skills/s1/SKILL.md").write_text("rule")
    L.evaluate(ws, FakeBench(), split="test", model="m", parallel=1)
    L.evaluate(ws, FakeBench(), split="test", model="m", parallel=1)
    assert dirs[0] == "eval-test-self-noskill" and dirs[1] != dirs[0] and dirs[1] == dirs[2]
    assert dirs[1].startswith("eval-test-self-")


def test_evaluate_self_and_transfer(monkeypatch, tmp_path):
    ws = _ws(tmp_path)
    seen = {}

    def fake_rollout(bench, ws_, tasks, *, skills_text, model, parallel, out_dir):
        seen["skills"], seen["out"] = skills_text, out_dir
        return [{"id": t["id"], "split": "test", "prompt": "", "response": "A", "answer": "A",
                 "gold": "A", "score": 1.0, "cost_usd": 0} for t in tasks]

    monkeypatch.setattr(L, "rollout", fake_rollout)
    assert L.evaluate(ws, FakeBench(), split="test", model="m", parallel=1) == 1.0
    assert seen["skills"] == "" and seen["out"].name == "eval-test-self-noskill"
    other = tmp_path / "other/skills/z"
    other.mkdir(parents=True)
    (other / "SKILL.md").write_text("Z")
    L.evaluate(ws, FakeBench(), split="test", model="m", parallel=1, skills_dir=other.parent)
    assert "Z" in seen["skills"] and seen["out"].name.startswith("eval-test-other-")


def test_default_log_flushes_so_progress_reaches_a_redirected_log(monkeypatch, tmp_path):
    """Full run 2026-09-22: stdout redirected to a file is block-buffered, so no iteration line
    reached the log until the whole `run` exited. The default logger must flush every line."""
    ws = _ws(tmp_path)
    _wire(monkeypatch, val_scores=[0.5, 0.5], proposals=[CREATE])
    calls = []
    monkeypatch.setattr(L, "print", lambda *a, **kw: calls.append(kw), raising=False)
    L.evolve(ws, FakeBench(), model="m", iters=1, parallel=1, gate="strict")
    assert calls and all(kw.get("flush") is True for kw in calls)


def test_proposer_is_told_the_bench_task(monkeypatch, tmp_path):
    ws = _ws(tmp_path)
    it = _wire(monkeypatch, val_scores=[0.5, 0.5], proposals=[CREATE])
    L.evolve(ws, FakeBench(), model="m", iters=1, parallel=1, **QUIET)
    assert it["task_desc"] == "fake tasks for tests"


# --- the default "confirm" gate: the real rollout, only roles.run_claude is faked ---

CONFIRM = {"model": "m", "parallel": 1, "log": lambda *a: None}
NO_ACTION = {"action": "no_action"}


class FakeClaude:
    """Answers every role. `wrong`: rollout dir → numbers of the tasks answered wrong (default none).
    `fail_once`: calls ("confirm-1/t3", "proposer") whose first attempt is a failed call."""

    def __init__(self, monkeypatch, wrong, proposals, fail_once=()):
        self.wrong, self.proposals, self.fail_once = wrong, list(proposals), set(fail_once)
        self.calls = []
        monkeypatch.setattr(r, "run_claude", self)

    def __call__(self, prompt, *, cwd, json_schema=None, **kw):
        role = {id(r.MAINTAINER_SCHEMA): "maintainer", id(r.PROPOSER_SCHEMA): "proposer"}.get(id(json_schema))
        key = role or f"{cwd.parent.name}/{cwd.name}"
        self.calls.append(key)
        text, out, err = "", None, key in self.fail_once
        if err:
            self.fail_once.remove(key)
            text = "usage limit reached"
        elif role == "maintainer":
            out = {"update_index": "# idx", "append_log": "found p"}
        elif role == "proposer":
            out = self.proposals.pop(0)
        else:
            text = "B" if int(cwd.name[1:]) in self.wrong.get(cwd.parent.name, ()) else "A"
        return ClaudeResult(text=text, structured=out, turns=1, cost_usd=0, is_error=err)

    def of(self, name):
        return [c for c in self.calls if c == name or c.startswith(name + "/")]


def test_confirm_rejects_a_validation_gain_that_train_does_not_confirm(monkeypatch, tmp_path):
    ws = _ws(tmp_path, n_train=8, n_val=4)
    c = FakeClaude(monkeypatch, {"val-0": {100, 101}, "val-1": {100}, "iter-1": {0, 1}, "confirm-1": {0, 1, 2}}, [CREATE])
    st = L.evolve(ws, FakeBench(), iters=1, **CONFIRM)
    h = st["history"][0]
    assert h["outcome"] == "Rejected" and h["r_val"] == 0.75 and st["r_best"] == 0.5 and st["gate"] == "confirm"
    assert not (ws / "skills/s1").exists()
    assert h["confirm"]["val_diff"] == 0.25 and h["confirm"]["train_diff"] == -0.125
    assert h["confirm"]["m"] == 0.0 and h["confirm"]["se"] > 0
    lines = [x for x in (ws / "wiki/skill-impact.md").read_text().splitlines() if x.startswith("- confirmation:")]
    assert len(lines) == 1 and "+0.250" in lines[0] and "-0.125" in lines[0]
    assert json.loads((ws / "raw/confirm-1/t0.json").read_text())["split"] == "train"
    assert h["usage"]["calls"] == len(c.calls) - 4 == 8 + 4 + 8 + 2  # all but the baseline


def test_confirmed_gain_is_accepted_and_reused_as_the_next_train_rollout(monkeypatch, tmp_path):
    ws = _ws(tmp_path, n_train=8, n_val=4)
    c = FakeClaude(monkeypatch, {"val-0": {100, 101}, "val-1": {100}, "iter-1": {0, 1, 2, 3}, "confirm-1": {0}},
                   [CREATE, NO_ACTION])
    st = L.evolve(ws, FakeBench(), iters=1, **CONFIRM)
    assert st["history"][0]["outcome"] == "Accepted" and st["r_best"] == 0.75
    assert "accepted-1" in w.git(ws, "tag") and (ws / "raw/confirm-1").is_dir()
    assert st["history"][0]["usage"]["calls"] == 8 + 4 + 2  # the confirmation belongs to iteration 2
    st = L.evolve(ws, FakeBench(), iters=2, **CONFIRM)
    assert c.of("iter-2") == [] and len(c.of("confirm-1")) == 8
    assert not (ws / "raw/confirm-1").exists() and len(list((ws / "raw/iter-2").glob("*.json"))) == 8
    assert st["history"][1]["outcome"] == "NoAction" and "confirm" not in st["history"][1]
    assert sum(h["usage"]["calls"] for h in st["history"]) == len(c.calls) - 4  # nothing counted twice


def test_confirm_screen_ties_go_on_and_losses_do_not(monkeypatch, tmp_path):
    ws = _ws(tmp_path, n_train=8, n_val=4)
    c = FakeClaude(monkeypatch, {"val-0": {100}, "val-1": {100, 101}, "val-2": {101}, "iter-1": {0, 1, 2, 3},
                                 "iter-2": {0, 1, 2, 3}}, [CREATE, CREATE])
    st = L.evolve(ws, FakeBench(), iters=2, **CONFIRM)
    assert [h["outcome"] for h in st["history"]] == ["Rejected", "Accepted"]
    assert c.of("confirm-1") == [] and "confirm" not in st["history"][0]
    assert len(c.of("confirm-2")) == 8 and st["history"][1]["confirm"]["val_diff"] == 0.0


def test_confirm_compares_with_the_mean_of_every_incumbent_train_rollout(monkeypatch, tmp_path):
    ws = _ws(tmp_path, n_train=8, n_val=4)
    FakeClaude(monkeypatch, {"val-0": {100}, "val-1": {100}, "confirm-1": {0, 1, 2, 3},
                             "iter-2": {0, 1, 2, 3}, "val-2": {100}, "confirm-2": {0}}, [CREATE, CREATE])
    st = L.evolve(ws, FakeBench(), iters=2, **CONFIRM)
    # incumbent S_0: 8/8 in iter-1, 4/8 in iter-2 → mean 0.75; the candidate has 7/8
    assert st["history"][1]["confirm"]["train_diff"] == 0.125
    # after an acceptance the older skill's rollouts no longer count
    ws2 = _ws(tmp_path / "b", n_train=8, n_val=4)
    FakeClaude(monkeypatch, {"iter-1": {0, 1, 2, 3, 4, 5}, "val-0": {100}, "val-1": {100}, "confirm-1": {0},
                             "val-2": {100}, "confirm-2": {0, 1}}, [CREATE, PATCH])
    st = L.evolve(ws2, FakeBench(), iters=2, **CONFIRM)
    assert [h["outcome"] for h in st["history"]] == ["Accepted", "Rejected"]
    assert st["history"][1]["confirm"]["train_diff"] == -0.125


def test_confirm_gain_numbers_and_exact_boundary():
    g = L.confirm_gain({"v": 1.0}, {"v": 0.0}, {"a": 1.0, "b": 1.0, "c": 0.0},
                       [{"a": 1.0, "b": 0.0, "c": 0.0}, {"a": 0.0, "b": 0.0, "c": 0.0}])
    assert g["val_diff"] == 1.0 and g["train_diff"] == 0.5  # differences 1, 0.5, 1, 0
    assert g["m"] == 0.625 and g["se"] == pytest.approx(0.239357) and g["accepted"] is True
    # one task gained and nothing else: m == se == 1/n exactly, so never accepted, whatever floats round to
    for n in range(2, 130):
        zeros = {str(i): 0.0 for i in range(n)}
        assert L.confirm_gain({"v": 1.0}, {"v": 0.0}, zeros, [zeros])["accepted"] is False
    same = {"a": 0.0, "b": 0.0}
    assert L.confirm_gain({"v": 0.0}, {"v": 0.0}, same, [same])["accepted"] is False  # se = 0, m = 0
    assert L.confirm_gain({"v": 1.0}, {"v": 0.0}, {"a": 1.0, "b": 1.0}, [same])["accepted"] is True  # se = 0, m > 0
    with pytest.raises(L.EvolveError):
        L.confirm_gain({"v": 1.0}, {"v": 0.0}, {"a": 1.0}, [same])


@pytest.mark.parametrize("confirm_wrong, outcome", [({0}, "Accepted"), ({0, 1, 2, 3, 4}, "Rejected")])
def test_crash_inside_the_confirmation_resumes_with_the_same_verdict(monkeypatch, tmp_path, confirm_wrong, outcome):
    wrong = {"val-0": {100, 101}, "val-1": {100}, "iter-1": {0, 1, 2, 3}, "confirm-1": confirm_wrong}
    clean = _ws(tmp_path / "clean", n_train=8, n_val=4)
    FakeClaude(monkeypatch, wrong, [CREATE])
    expected = L.evolve(clean, FakeBench(), iters=1, **CONFIRM)["history"]
    ws = _ws(tmp_path, n_train=8, n_val=4)
    c = FakeClaude(monkeypatch, wrong, [CREATE], fail_once=["confirm-1/t3", "confirm-1/t5"])
    with pytest.raises(r.RoleError, match="2 of 8 rollouts failed in confirm-1"):
        L.evolve(ws, FakeBench(), iters=1, **CONFIRM)
    assert L.load_state(ws)["history"] == []
    before = len(c.calls)
    st = L.evolve(ws, FakeBench(), iters=1, **CONFIRM)
    assert c.calls[before:] == ["confirm-1/t3", "confirm-1/t5"]
    assert st["history"] == expected and expected[0]["outcome"] == outcome


def test_old_state_resumes_as_strict_and_a_gate_mismatch_is_refused(monkeypatch, tmp_path):
    ws = _ws(tmp_path)
    c = FakeClaude(monkeypatch, {"iter-1": {0, 1, 2}}, [])
    L.save_state(ws, {"iteration": 0, "r_best": 0.5, "history": [], "stopped": False, "model": "m"})
    w.tag(ws, "accepted-0")
    with pytest.raises(L.EvolveError, match="strict"):
        L.evolve(ws, FakeBench(), iters=1, gate="confirm", **CONFIRM)
    assert c.calls == [] and "gate" not in L.load_state(ws)
    c.proposals, c.wrong["val-1"] = [CREATE], {100}  # a tie at 0.5
    st = L.evolve(ws, FakeBench(), iters=1, **CONFIRM)
    assert st["gate"] == "strict" and st["history"][0]["outcome"] == "Rejected" and c.of("confirm-1") == []
    ws2 = _ws(tmp_path / "new")
    FakeClaude(monkeypatch, {"val-0": {100}}, [NO_ACTION, NO_ACTION])
    assert L.evolve(ws2, FakeBench(), iters=1, **CONFIRM)["gate"] == "confirm"
    with pytest.raises(L.EvolveError, match="confirm"):
        L.evolve(ws2, FakeBench(), iters=2, gate="strict", **CONFIRM)
    assert L.evolve(ws2, FakeBench(), iters=2, gate="confirm", **CONFIRM)["iteration"] == 2


def test_gate_and_model_are_recorded_before_the_baseline(monkeypatch, tmp_path):
    ws = _ws(tmp_path)
    c = FakeClaude(monkeypatch, {"val-0": {100}}, [NO_ACTION], fail_once=["val-0/t101"])
    with pytest.raises(r.RoleError):
        L.evolve(ws, FakeBench(), iters=1, gate="strict", **CONFIRM)
    with pytest.raises(L.EvolveError, match="strict"):
        L.evolve(ws, FakeBench(), iters=1, gate="confirm", **CONFIRM)
    assert L.evolve(ws, FakeBench(), iters=1, **CONFIRM)["gate"] == "strict" and len(c.of("val-0")) == 3


def test_confirm_never_measures_a_proposal_that_changes_nothing(monkeypatch, tmp_path):
    """A patch whose edits all miss leaves the skill as it was: any measured gain would be noise."""
    miss = {"action": "patch", "name": "s1", "edits": [{"op": "replace", "target": "absent", "content": "x"}]}
    ws = _ws(tmp_path, n_train=8, n_val=4)
    c = FakeClaude(monkeypatch, {"val-0": {100}, "val-1": {100}, "iter-1": {0, 1, 2, 3, 4, 5}}, [CREATE, miss])
    st = L.evolve(ws, FakeBench(), iters=2, **CONFIRM)
    assert [h["outcome"] for h in st["history"]] == ["Accepted", "Invalid"]
    assert c.of("val-2") == [] and c.of("confirm-2") == [] and (ws / "skills/s1/SKILL.md").exists()


def test_failed_proposer_call_leaves_the_iteration_open(monkeypatch, tmp_path):
    ws = _ws(tmp_path)
    c = FakeClaude(monkeypatch, {"val-0": {100}}, [NO_ACTION, None], fail_once=["proposer"])
    with pytest.raises(r.CallError, match="usage limit reached"):
        L.evolve(ws, FakeBench(), iters=1, **CONFIRM)
    st = L.load_state(ws)
    assert st["iteration"] == 0 and st["history"] == [] and st["pending"] == {"k": 1, "proposal": None}
    before = len(c.calls)
    st = L.evolve(ws, FakeBench(), iters=1, **CONFIRM)
    assert c.calls[before:] == ["proposer"] and st["history"][0]["outcome"] == "NoAction"
    st = L.evolve(ws, FakeBench(), iters=2, **CONFIRM)  # a completed call without a proposal
    assert st["history"][1]["outcome"] == "Invalid"
