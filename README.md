# agent-sessions

一条命令只读检索本机五个 AI 编程客户端的历史会话：**DSH（DeepSeek Harness）**、**Codex**、**Claude Code**、**TRAE CLI**、**AgY（Antigravity）**。

![agent-sessions 全景架构图](assets/overview.png)

同一件事常常分散在好几个客户端里：上周在 Codex 定了方案，昨天在 Claude Code 改了一半，今天又在 Antigravity 里接着问。`agent-sessions` 让你（或你的 Agent）拿一个会话 ID 就能读，拿一个关键词就能五端一起搜。

- **ID 自动识别平台**：`agent-sessions read 2876e311` 会并发去五个平台找，不用先说它是哪家的。
- **五端并发全量搜索**：结果按最近活跃排序，每条带命中片段和可直接执行的 `read` 命令。
- **对 Agent 友好的报错**：每个错误都有稳定错误码、退出码和一条参数已填好的下一步命令；拼错子命令时直接给回改好的原命令。
- **够快**：五个平台并发查询，DSH 压缩日志多进程并行解压。600 多个 DSH 会话加 600 多个 Codex 会话的规模下，`list` 约 2 秒，全量 `search` 约 4 秒。
- **纯 Python 标准库**：只读、不联网、不写缓存。

> 也是一个 Skill：整个目录放进 `~/.claude/skills/`（或 Codex、Antigravity 的 skills 目录），Agent 就会在“找之前聊过的”“读一下这个会话”这类请求时自动使用。

## 安装

需要 Python 3.10+。支持内置解压的 DSH 和 Codex 后端在 Python 3.14+ 优先使用标准库 `compression.zstd` 读取压缩历史。在 Python 3.10–3.13 或使用旧版后端时，读取压缩历史需要在 PATH 上提供 `zstd` 命令。macOS 可运行 `brew install zstd`，Windows 可运行 `winget install Meta.Zstandard`。

### macOS / Linux

```bash
git clone https://github.com/davidLi17/agent-sessions
./agent-sessions/scripts/agent_sessions.py skill install
agent-sessions doctor
```

`skill install` 会自动检测本机已有的客户端目录（DSH、Codex、Claude Code、TRAE CLI、Antigravity），把 Skill 软链过去，同时把命令链到 `~/.local/bin/agent-sessions`。

### Windows（PowerShell）

```powershell
git clone https://github.com/davidLi17/agent-sessions
Set-Location agent-sessions
python -B scripts/agent_sessions.py skill install
$env:Path = "$env:USERPROFILE\.local\bin;" + $env:Path
agent-sessions doctor
```

Windows 安装器会生成 `~/.local/bin/agent-sessions.cmd`。系统禁止创建目录符号链接时，安装器会自动复制 Skill 并给出提示。上面的 PATH 命令对当前 PowerShell 生效。要永久启用，将 `%USERPROFILE%\.local\bin` 加入 Windows 用户 `Path`，再打开新终端。指定了 `--bin-dir` 时，使用安装提示显示的目录。

### 管理安装

```bash
agent-sessions skill install                # 自动为本机已有的客户端补齐 Skill
agent-sessions skill install -p codex,agy   # 只装到指定客户端（加 --all 为全部五个客户端创建目录）
agent-sessions skill status                 # 查看各客户端与命令入口的安装状态
agent-sessions skill uninstall              # 移除已安装的 Skill 和命令入口
```

从仓库目录运行 `python -B scripts/agent_sessions.py skill uninstall` 可卸载由 `--copy` 或 Windows 权限降级创建的副本。

## 用法

```bash
agent-sessions read <会话ID>                    # 默认读前 4 条和后 8 条
agent-sessions read agy:2876e311 --offset 20 --limit 20
agent-sessions search "CDN" --limit 5           # 五个平台一起搜
agent-sessions search "hint" -p agy,codex --since 2026-12-01
agent-sessions list --workspace ~/code/my-app   # 某个目录下最近的会话
agent-sessions doctor                           # 检查各平台数据目录
```

终端里输出可读文本，被程序调用（stdout 不是 TTY）时输出 JSON；`--text` / `--json` 可强制指定。

报错示例：

```text
$ agent-sessions serch CDN --limit 1
✗ argument command: invalid choice: 'serch' (choose from 'doctor', 'list', 'search', 'read', 'skill')
  Hint: Did you mean `search`? Run `agent-sessions search CDN --limit 1`.
  Next: agent-sessions search CDN --limit 1
```

完整的输出字段、错误码表和退出码见 [SKILL.md](SKILL.md)。

## 支持的平台与数据目录

| 平台 | 默认数据目录 |
|-|-|
| DSH（DeepSeek Harness） | `~/.dsh/sessions` |
| Codex | `~/.codex` |
| Claude Code | `~/.claude/projects` |
| TRAE CLI | `~/.trae/cli` |
| AgY（Antigravity 桌面端与 CLI） | `~/.gemini/antigravity`、`~/.gemini/antigravity-cli` |

日期参数和输出时间默认按 Asia/Shanghai。

## 结构

```text
scripts/agent_sessions.py     分发器：探测平台、统一参数、统一输出和报错
backends/<平台>/sessions.py   各平台的只读解析器（list / read / search）
tests/                        分发器单测（用假后端，不读真实历史）
SKILL.md                      给 Agent 看的使用说明
```

```bash
python3 -B -m unittest discover -s tests -v
```

## License

MIT
