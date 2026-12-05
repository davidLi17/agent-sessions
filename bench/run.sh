#!/usr/bin/env bash
# 生成合成数据（已有就复用），再对比提速前后两个提交的 list / search 耗时，输出 Markdown 表格。
# 额外参数原样传给 run_bench.py，例如：./bench/run.sh --repeat 5 --python python3.12 --save
set -euo pipefail
cd "$(dirname "$0")/.."

DATA="${AGENT_SESSIONS_BENCH_HOME:-bench/.data/home}"
if [ ! -f "$DATA/.agent-sessions-synthetic" ]; then
  echo "生成合成数据到 $DATA（DSH、Codex 各 600 个活跃会话，约 1 GB 磁盘）..." >&2
  python3 bench/gen_synthetic.py --out "$DATA" >&2
fi
exec python3 bench/run_bench.py --home "$DATA" "$@"
