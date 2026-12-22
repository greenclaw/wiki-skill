import argparse
import json

from wiki_skill import bench as bench_mod
from wiki_skill import cli as wcli
from wiki_skill import workspace as w


def test_parser_wired():
    p = wcli.build_parser()
    a = p.parse_args(["run", "--ws", "x", "--iters", "3"])
    assert a.cmd == "run" and a.iters == 3 and a.model == "haiku" and a.parallel == 8
    assert a.gate is None and p.parse_args(["run", "--ws", "x", "--gate", "strict"]).gate == "strict"
    a = p.parse_args(["eval", "--ws", "x", "--skills", "y"])
    assert a.split == "test" and a.skills == "y"


def test_main_dispatches(monkeypatch):
    called = {}
    monkeypatch.setattr(wcli, "run", lambda args: called.update(cmd=args.cmd) or 0)
    assert wcli.main(["status", "--ws", "x"]) == 0
    assert called["cmd"] == "status"


def test_init_writes_splits(monkeypatch, tmp_path):
    recs = [{"no": i, "month": "202606", "mcq": {"question": f"q{i}", "correct_choice": {"label": "A", "text": "r"},
             "choices": [{"label": lab, "text": "d"} for lab in "BCDE"]}} for i in range(200)]
    monkeypatch.setattr(bench_mod.LiveMath, "download_records", lambda self, cache_dir: recs)
    ws = tmp_path / "ws"
    rc = wcli.run(argparse.Namespace(cmd="init", ws=str(ws), bench="livemath", seed=0))
    assert rc == 0
    assert len((ws / "dataset/train.jsonl").read_text().splitlines()) == 35
    assert len((ws / "dataset/test.jsonl").read_text().splitlines()) == 124
    assert json.loads((ws / "dataset/meta.json").read_text())["bench"] == "livemath"
    gi = (ws / ".gitignore").read_text()
    assert all(d in gi for d in (".hf-cache/", ".data/", "work/", ".venv/"))
    assert w.git(ws, "status", "--porcelain").strip() == ""


def test_init_refuses_existing_workspace(monkeypatch, tmp_path, capsys):
    recs = [{"no": i, "month": "202606", "mcq": {"question": f"q{i}", "correct_choice": {"label": "A", "text": "r"},
             "choices": [{"label": lab, "text": "d"} for lab in "BCDE"]}} for i in range(200)]
    monkeypatch.setattr(bench_mod.LiveMath, "download_records", lambda self, cache_dir: recs)
    ws = tmp_path / "ws"
    assert wcli.run(argparse.Namespace(cmd="init", ws=str(ws), bench="livemath", seed=0)) == 0
    before = (ws / "dataset/train.jsonl").read_text()
    assert wcli.run(argparse.Namespace(cmd="init", ws=str(ws), bench="livemath", seed=1)) == 2
    assert (ws / "dataset/train.jsonl").read_text() == before
    assert "already initialized" in capsys.readouterr().err


def test_status_prints_history(tmp_path, capsys):
    ws = tmp_path / "ws"
    w.init_workspace(ws)
    (ws / "dataset/meta.json").write_text(json.dumps({"bench": "livemath", "seed": 0}))
    (ws / "state.json").write_text(json.dumps({"iteration": 1, "r_best": 0.5, "stopped": False,
        "history": [{"k": 1, "action": "create", "name": "s", "r_val": 0.5, "r_best": 0.5, "outcome": "Accepted"}]}))
    assert wcli.run(argparse.Namespace(cmd="status", ws=str(ws))) == 0
    out = capsys.readouterr().out
    assert "Accepted" in out and "0.500" in out


def test_status_reports_tokens_not_usd(tmp_path, capsys):
    ws = tmp_path / "ws"
    w.init_workspace(ws)
    (ws / "dataset/meta.json").write_text(json.dumps({"bench": "livemath", "seed": 0}))
    (ws / "raw/iter-1").mkdir(parents=True)
    (ws / "raw/iter-1/t0.json").write_text(json.dumps({"raw": {
        "usage": {"input_tokens": 1000, "output_tokens": 8000}, "duration_api_ms": 60_000, "total_cost_usd": 0.04}}))
    (ws / "state.json").write_text(json.dumps({"iteration": 1, "r_best": 0.5, "stopped": False, "history": [
        {"k": 1, "action": "create", "name": "s", "r_val": 0.5, "r_best": 0.5, "outcome": "Accepted",
         "cost_usd": 3.24}]}))  # a history written by the old code must still render
    assert wcli.run(argparse.Namespace(cmd="status", ws=str(ws))) == 0
    out = capsys.readouterr().out
    assert "calls" in out and "out_tok" in out and "8000" in out and "1.0" in out  # 1 call, 8000 out, 1.0 api min
    assert "usd" not in out.lower() and "3.24" not in out and "0.04" not in out
    assert "total" in out


def test_run_passes_the_gate(monkeypatch, tmp_path):
    ws = tmp_path / "ws"
    w.init_workspace(ws)
    (ws / "dataset/meta.json").write_text(json.dumps({"bench": "livemath", "seed": 0}))
    seen = {}
    monkeypatch.setattr(wcli, "evolve", lambda ws_, bench, **kw: seen.update(kw) or
                        {"iteration": 0, "r_best": 0.5, "stopped": False})
    assert wcli.main(["run", "--ws", str(ws), "--gate", "strict"]) == 0 and seen["gate"] == "strict"
    assert wcli.main(["run", "--ws", str(ws)]) == 0 and seen["gate"] is None


def test_status_counts_only_a_rejected_confirmation(tmp_path, capsys):
    ws = tmp_path / "ws"
    w.init_workspace(ws)
    (ws / "dataset/meta.json").write_text(json.dumps({"bench": "livemath", "seed": 0}))
    for k in (1, 2):
        (ws / f"raw/confirm-{k}").mkdir(parents=True)
        (ws / f"raw/confirm-{k}/t0.json").write_text(json.dumps({"raw": {"usage": {"output_tokens": 7}}}))
    hist = [{"k": k, "action": "create", "name": "s", "r_val": 0.5, "r_best": 0.5, "outcome": o}
            for k, o in ((1, "Rejected"), (2, "Accepted"))]
    (ws / "state.json").write_text(json.dumps({"iteration": 2, "r_best": 0.5, "stopped": False, "history": hist}))
    assert wcli.run(argparse.Namespace(cmd="status", ws=str(ws))) == 0
    rows = [x.split("\t") for x in capsys.readouterr().out.splitlines()]
    assert [row[6] for row in rows[2:4]] == ["1", "0"]  # calls
    assert rows[-1][6] == "2"


def test_eval_resolves_skills_dir(monkeypatch, tmp_path, capsys):
    ws = tmp_path / "ws"
    w.init_workspace(ws)
    (ws / "dataset/meta.json").write_text(json.dumps({"bench": "livemath", "seed": 0}))
    other = tmp_path / "other"
    (other / "skills").mkdir(parents=True)
    seen = {}

    def fake_eval(ws_, bench, *, split, model, parallel, skills_dir=None):
        seen["skills_dir"] = skills_dir
        return 0.25

    monkeypatch.setattr(wcli, "evaluate", fake_eval)
    rc = wcli.run(argparse.Namespace(cmd="eval", ws=str(ws), split="test", model="haiku",
                                            parallel=2, skills=str(other)))
    assert rc == 0 and seen["skills_dir"] == other / "skills"
    assert "R(test) = 0.250 (skills: other)" in capsys.readouterr().out
