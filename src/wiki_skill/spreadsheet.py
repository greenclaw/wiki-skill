"""SpreadsheetBench (Verified 400) as a WikiSkill bench: the agent edits a real .xlsx with Python in a
sandboxed bash shell (E.1 SpreadsheetBench prompt, Table 6: 80 / 40 / 280), graded by a port of the
official `compare_workbooks` — cached cell values only, no formula recalculation."""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import tarfile
from pathlib import Path

import openpyxl

from wiki_skill.bench import PROMPTS, make_splits
from wiki_skill.sb_grader import grade

HF_REPO, TARBALL = "KAKA22/SpreadsheetBench", "spreadsheetbench_verified_400.tar.gz"
DATA_DIRNAME = "spreadsheetbench_verified_400"
PREVIEW_ROWS, PREVIEW_CELL, PREVIEW_CAP = 5, 60, 6000
MAX_TURNS = 30  # SkillOpt's SpreadsheetBench setting: "up to 30 turns"
SESSION_TIMEOUT = 1800  # s; a timeout is a retried failure, so it must exceed any honest 30-turn session


# --- preview (spreadsheet_content: SpreadsheetBench's "first 5 rows" setting) -----------------

def preview(path: Path) -> str:
    wb = openpyxl.load_workbook(path, read_only=True, data_only=True)
    out = []
    try:
        for ws in wb.worksheets:
            out.append(f"Sheet: {ws.title}")
            for row in ws.iter_rows(max_row=PREVIEW_ROWS, values_only=True):
                out.append("\t".join("" if v is None else str(v)[:PREVIEW_CELL] for v in row))
    finally:
        wb.close()
    text = "\n".join(out)
    return text if len(text) <= PREVIEW_CAP else text[:PREVIEW_CAP] + "\n…[preview truncated]"


# --- environment ------------------------------------------------------------------------------

def _python_root(venv: Path) -> Path:
    """The directory holding the interpreter installs the venv points at (uv keeps them under ~, so
    the sandbox must re-open them for reads). Not just the resolved install dir: uv links
    `cpython-3.13-…` → `cpython-3.13.13-…`, and every link on the chain must stay readable, or the
    venv's python3 is unusable and `python3` silently falls through to /usr/bin/python3."""
    return Path(os.path.realpath(venv / "bin" / "python")).parents[2]


def _make_venv(venv: Path) -> None:
    subprocess.run(["uv", "venv", "-q", str(venv)], check=True)
    subprocess.run(["uv", "pip", "install", "-q", "--python", str(venv / "bin" / "python"),
                    "openpyxl", "pandas"], check=True)


class SpreadsheetBench:
    name = "spreadsheetbench"
    task_desc = "spreadsheet manipulation tasks by writing and running Python code (openpyxl / pandas) in a bash shell"
    SPLIT_SIZES = {"train": 80, "val": 40, "test": 280}  # Table 6
    probe_commands = ["python3 -c 'import openpyxl, pandas'"]  # the venv python, not /usr/bin/python3

    @staticmethod
    def data_dir(ws: Path) -> Path:
        return ws / ".data" / DATA_DIRNAME

    def _download(self, ws: Path) -> Path:
        from huggingface_hub import hf_hub_download

        tar = hf_hub_download(HF_REPO, TARBALL, repo_type="dataset", cache_dir=ws / ".hf-cache")
        with tarfile.open(tar) as t:  # nosemgrep: trailofbits.python.tarfile-extractall-traversal.tarfile-extractall-traversal -- extractall uses filter="data", which rejects traversal/links/devices
            t.extractall(ws / ".data", filter="data")
        return self.data_dir(ws)

    def init(self, ws: Path, seed: int) -> dict[str, list[dict]]:
        src = self._download(ws)
        tasks = [{"id": str(d["id"]), "instruction": d["instruction"], "instruction_type": d["instruction_type"],
                  "answer_position": d["answer_position"], "answer": d["answer_position"]}
                 for d in json.loads((src / "dataset.json").read_text())]
        splits = make_splits(tasks, self.SPLIT_SIZES, seed)
        _make_venv(ws / ".venv")
        return splits

    def system_prompt(self, skill_section: str) -> str:
        return (PROMPTS / "spreadsheetbench.md").read_text().replace("{skill_section}", skill_section)

    def _file(self, ws: Path, task: dict, kind: str) -> Path:
        """`1_<id>_{init,golden}.xlsx`, or the packaging variants Verified-400 also ships: 5 tasks use
        `initial.xlsx` / `golden.xlsx`, and 42930's golden carries a typo'd id (`1_43930_golden.xlsx`)."""
        d = self.data_dir(ws) / "spreadsheet" / task["id"]
        candidates = [d / f"1_{task['id']}_{kind}.xlsx", d / ("initial.xlsx" if kind == "init" else "golden.xlsx"),
                      *sorted(d.glob(f"*_{kind}.xlsx"))]
        for c in candidates:
            if c.exists():
                return c
        raise FileNotFoundError(f"no {kind} spreadsheet for task {task['id']} in {d}")

    def prepare(self, ws: Path, task: dict, workdir: Path) -> None:
        shutil.copyfile(self._file(ws, task, "init"), workdir / "input.xlsx")  # never the golden file

    def user_prompt(self, task: dict, workdir: Path) -> str:
        src = workdir / "input.xlsx"
        return (f"working_directory: {workdir}\n"
                f"instruction: {task['instruction']}\n"
                f"spreadsheet_path: {src}\n"
                f"instruction_type: {task['instruction_type']}\n"
                f"answer_position: {task['answer_position']}\n"
                f"output_path: {workdir / 'output.xlsx'}\n"
                f"spreadsheet_content:\n{preview(src)}\n")

    def claude_opts(self, ws: Path, workdir: Path) -> dict:
        venv = ws / ".venv"
        sandbox = {"enabled": True, "autoAllowBashIfSandboxed": True, "allowUnsandboxedCommands": False,
                   # the paper's restriction, enforced: nothing under ~ is readable except the task
                   # workdir and the agent's Python; writes stay in cwd; network is off by default.
                   # /Applications too: agents launched LibreOffice to recalc formulas; under the sandbox
                   # it hangs (no profile writes) and opens windows — the paper's Docker has no GUI apps.
                   "filesystem": {"denyRead": ["~/", "/Applications/"],
                                  "allowRead": [str(workdir), str(venv), str(_python_root(venv))]}}
        return {"tools": ["Bash"], "allowed_tools": ["Bash"], "stream": True, "max_turns": MAX_TURNS,
                "timeout": SESSION_TIMEOUT,
                "settings": {"sandbox": sandbox},
                "env": {"PATH": f"{venv / 'bin'}:{os.environ.get('PATH', '')}", "VIRTUAL_ENV": str(venv)}}

    def score(self, ws: Path, task: dict, response: str, workdir: Path) -> tuple[float, str]:
        return grade(self._file(ws, task, "golden"), workdir / "output.xlsx", task["answer_position"])
