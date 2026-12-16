#!/usr/bin/env bash
# agent-sessions 演示：在虚构会话库（fixtures/demo-home）上跑 list、search、read，再故意出一次错看提示。
# 只读仓库里的虚构数据，不碰你自己的历史。录屏时可以加停顿：DEMO_PAUSE=2 ./demo/demo.sh
set -uo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
PY="${PYTHON:-$(command -v python3)}"   # 先找好解释器，再改 HOME（pyenv 之类的 shim 依赖原来的 HOME）
CLI="$ROOT/scripts/agent_sessions.py"
PAUSE="${DEMO_PAUSE:-0}"

export HOME="$ROOT/fixtures/demo-home"
unset DSH_HOME CODEX_HOME CLAUDE_CONFIG_DIR AGY_HOME PI_CODING_AGENT_DIR OMP_CODING_AGENT_DIR FREEHAND_HOME AGENT_SESSIONS_BACKENDS AGENT_SESSIONS_PLAIN_ERRORS

if ! command -v zstd >/dev/null && ! "$PY" -c "import compression.zstd" 2>/dev/null; then
  echo "提示：Python 3.13 及以下需要 zstd 命令，否则 DSH 的 7 个会话读不到（macOS: brew install zstd）。" >&2
fi

step() { printf '\n\033[1;33m# %s\033[0m\n' "$1"; }
show() { printf '\033[1;36m$ %s\033[0m\n' "$*"; }
run() {
  show "agent-sessions $*"
  "$PY" -B "$CLI" "$@" --text
  local code=$?
  [ "$code" -ne 0 ] && printf '\033[2m(退出码 %s)\033[0m\n' "$code"
  sleep "$PAUSE"
}

step "1. 四个客户端最近的会话，一条命令列出来"
run list --limit 6

step "2. 一个关键词四端一起搜：同一个缓存问题，Codex 和 Claude Code 各处理过一次"
run search 缓存击穿

step "3. 只给 ID 前缀，自动识别平台；长会话默认读首尾，next 给出续读命令"
run read 019ab6c4 --head 2 --tail 2

step "4. 故意给一个有歧义的前缀：报错带原因、提示和可以直接运行的下一条命令"
run read c0ffee

step "5. 同一个错误的对照版（AGENT_SESSIONS_PLAIN_ERRORS=1）：只剩错误信息，评测时当 A 组"
show "AGENT_SESSIONS_PLAIN_ERRORS=1 agent-sessions read c0ffee"
AGENT_SESSIONS_PLAIN_ERRORS=1 "$PY" -B "$CLI" read c0ffee --text
printf '\033[2m(退出码 %s)\033[0m\n' "$?"
