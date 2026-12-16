#!/usr/bin/env python3
"""Time `list` and `search` before and after the DSH/Codex speed-up commit on the same synthetic HOME.

Each commit's scripts/ and backends/ are extracted with `git archive` into a temp directory, so the
working tree is never touched. Every command runs once to warm the OS cache (that output is also used
to check the two versions print the same JSON), then --repeat timed runs; the table shows the median.

  python3 bench/run_bench.py --home bench/.data/home
  python3 bench/run_bench.py --home bench/.data/home --repeat 5 --python python3.12 --save
"""
from __future__ import annotations

import argparse
import json
import os
import platform
import shutil
import statistics
import subprocess
import sys
import tarfile
import tempfile
import time
from datetime import datetime
from io import BytesIO
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
BEFORE, AFTER = "5695d65", "6acb312"
# Variables that would point a backend somewhere other than the synthetic HOME.
LEAKY_ENV = ("DSH_HOME", "CODEX_HOME", "CLAUDE_CONFIG_DIR", "AGY_HOME",
             "PI_CODING_AGENT_DIR", "OMP_CODING_AGENT_DIR", "FREEHAND_HOME",
             "AGENT_SESSIONS_BACKENDS", "AGENT_SESSIONS_PLAIN_ERRORS")


def extract(commit: str, dest: Path) -> Path:
    if subprocess.run(["git", "-C", str(REPO), "cat-file", "-e", f"{commit}^{{commit}}"], capture_output=True).returncode:
        raise SystemExit(f"commit {commit} not in this clone; benchmarks need full history (git fetch --unshallow)")
    blob = subprocess.run(["git", "-C", str(REPO), "archive", "--format=tar", commit, "scripts", "backends"],
                          check=True, capture_output=True).stdout
    target = dest / commit
    with tarfile.open(fileobj=BytesIO(blob)) as tar:
        tar.extractall(target, filter="data") if sys.version_info >= (3, 12) else tar.extractall(target)
    return target / "scripts" / "agent_sessions.py"


def drop_timings(value):
    if isinstance(value, dict):
        return {k: drop_timings(v) for k, v in value.items() if k != "elapsed_s"}
    if isinstance(value, list):
        return [drop_timings(v) for v in value]
    return value


def run_once(python: str, script: Path, argv: list[str], env: dict) -> tuple[float, dict]:
    t0 = time.perf_counter()
    p = subprocess.run([python, "-B", str(script), *argv, "--json"], capture_output=True, text=True, env=env)
    wall = time.perf_counter() - t0
    try:
        out = json.loads(p.stdout)
    except json.JSONDecodeError:
        raise SystemExit(f"{script} {' '.join(argv)} printed no JSON (exit {p.returncode}):\n{p.stderr[-2000:]}")
    return wall, out


def fmt(seconds: float | None) -> str:
    if seconds is None:
        return "-"
    return f"{seconds:.1f} s" if seconds >= 10 else f"{seconds:.2f} s"


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--home", type=Path, default=REPO / "bench" / ".data" / "home", help="synthetic HOME from gen_synthetic.py")
    ap.add_argument("--before", default=BEFORE)
    ap.add_argument("--after", default=AFTER)
    ap.add_argument("--repeat", type=int, default=3)
    ap.add_argument("--python", default=sys.executable, help="interpreter for both versions (DSH uses in-process zstd on 3.14+)")
    ap.add_argument("--platforms", default="dsh,codex")
    ap.add_argument("--query", default=None, help="search keyword (default: the one planted by gen_synthetic.py)")
    ap.add_argument("--save", action="store_true", help="also write the table to bench/results/<date>-<python>.md")
    a = ap.parse_args()

    if not shutil.which("zstd"):
        raise SystemExit("both benchmarked commits read DSH logs through the zstd command; install it first (brew install zstd)")
    home = a.home.expanduser().resolve()
    marker = home / ".agent-sessions-synthetic"
    if not marker.is_file():
        raise SystemExit(f"{home} has no synthetic data; run: python3 bench/gen_synthetic.py --out {home}")
    data = json.loads(marker.read_text())
    query = a.query or data["keyword"]
    python = shutil.which(a.python) or a.python
    py_version = subprocess.run([python, "-c", "import platform; print(platform.python_version())"],
                                capture_output=True, text=True, check=True).stdout.strip()
    env = {k: v for k, v in os.environ.items() if k not in LEAKY_ENV}
    env.update(HOME=str(home), AGENT_SESSIONS_TIMEOUT="1800")
    commands = {"list": ["list", "--limit", "10", "-p", a.platforms],
                "search": ["search", query, "--limit", "10", "-p", a.platforms]}

    results = {}
    with tempfile.TemporaryDirectory(prefix="agent-sessions-bench-") as tmp:
        scripts = {c: extract(c, Path(tmp)) for c in (a.before, a.after)}
        for name, argv in commands.items():
            outputs = {}
            for commit, script in scripts.items():
                _, outputs[commit] = run_once(python, script, argv, env)  # warm-up, kept for the diff
                walls, per_platform = [], {}
                for i in range(a.repeat):
                    wall, out = run_once(python, script, argv, env)
                    walls.append(wall)
                    for row in out.get("platforms", []):
                        per_platform.setdefault(row["platform"], []).append(row.get("elapsed_s") or 0.0)
                    print(f"  {name:6s} {commit} run {i + 1}/{a.repeat}: {wall:.2f} s", file=sys.stderr)
                results[(name, commit)] = {"wall": statistics.median(walls), "runs": walls,
                                           "platforms": {p: statistics.median(v) for p, v in per_platform.items()},
                                           "partial": out.get("partial_platforms") or []}
            same = drop_timings(outputs[a.before]) == drop_timings(outputs[a.after])
            results[(name, "same_output")] = same

    lines = [f"| 命令（-p {a.platforms}） | 提速前 `{a.before}` | 提速后 `{a.after}` | 加速 | 两版输出一致 |", "|-|-|-|-|-|"]
    for name in commands:
        old, new = results[(name, a.before)], results[(name, a.after)]
        label = "list --limit 10" if name == "list" else f"search {query}"
        lines.append(f"| `{label}` 总耗时 | {fmt(old['wall'])} | {fmt(new['wall'])} | {old['wall'] / new['wall']:.1f}x | "
                     f"{'是' if results[(name, 'same_output')] else '否'} |")
        for p in a.platforms.split(","):
            o, n = old["platforms"].get(p), new["platforms"].get(p)
            speed = f"{o / n:.1f}x" if o and n else "-"
            lines.append(f"| └ {p} 后端 | {fmt(o)} | {fmt(n)} | {speed} | |")
    dsh, codex = data["dsh"], data["codex"]
    shown = home.relative_to(REPO) if home.is_relative_to(REPO) else "<synthetic HOME>"
    notes = [
        f"- 数据：`{shown}`（gen_synthetic.py seed {data['seed']}）。DSH {dsh['sessions']} 个会话（其中子 Agent {dsh['subagent']} 个），"
        f"解压后 {dsh['uncompressed_mb']} MB / zstd {dsh['zstd_mb']} MB；Codex 活跃 {codex['active']} 个、归档 {codex['archived']} 个，"
        f"分页历史 {codex['with_history']} 个（item_json {codex['item_mb']} MB），rollout_path 失效、需按 ID 找回 rollout 的 {codex['stale_rollout_path']} 个，"
        f"什么都没留下的 {codex['missing_everything']} 个。",
        f"- 环境：Python {py_version}，{platform.system()} {platform.machine()}，{os.cpu_count()} 核；每条命令先预热一次，再取 {a.repeat} 次中位数。"
        f"后端耗时取自输出里的 `platforms[].elapsed_s`。",
        f"- search 输出的 `partial_platforms`：提速前 {results[('search', a.before)]['partial']}，提速后 {results[('search', a.after)]['partial']}。"
        f"Codex 那 {codex['missing_everything']} 个会话读不到正文，后端照实报错，比例和真实数据一致。",
    ]
    table = "\n".join(lines + [""] + notes)
    print(table)
    if a.save:
        out_dir = REPO / "bench" / "results"
        out_dir.mkdir(exist_ok=True)
        path = out_dir / f"{datetime.now():%Y-%m-%d}-python{py_version}.md"
        cmd = f"python3 bench/run_bench.py --home <synthetic HOME> --repeat {a.repeat} --python {a.python if a.python != sys.executable else 'python3'}"
        path.write_text(f"# {datetime.now():%Y-%m-%d} 实测\n\n复现：`{cmd}`\n\n{table}\n", encoding="utf-8")
        print(f"\nsaved {path.relative_to(REPO)}", file=sys.stderr)


if __name__ == "__main__":
    main()
