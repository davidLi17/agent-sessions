# agent-sessions

一条命令只读检索本机四个 AI 编程客户端的历史会话：**DSH（DeepSeek Harness）**、**Codex**、**Claude Code**、**AgY（Antigravity）**。

![agent-sessions 全景架构图](assets/overview-detail.png)

同一件事常常分散在好几个客户端里：上周在 Codex 定了方案，昨天在 Claude Code 改了一半，今天又在 Antigravity 里接着问。`agent-sessions` 让你（或你的 Agent）拿一个会话 ID 就能读，拿一个关键词就能四端一起搜。

- **ID 自动识别平台**：`agent-sessions read 2876e311` 会并发去四个平台找，不用先说它是哪家的。
- **四端并发全量搜索**：结果按最近活跃排序，每条带命中片段和可直接执行的 `read` 命令。
- **对 Agent 友好的报错**：每个错误都有稳定错误码、退出码和一条参数已填好的下一步命令；拼错子命令时直接给回改好的原命令。
- **够快**：四个平台并发查询，DSH 压缩日志多进程并行解压。600 多个 DSH 会话加 600 多个 Codex 会话的规模下，`list` 约 1～2 秒，全量 `search` 约 2～4 秒（[复现方法和实测](#性能复现)）。
- **纯 Python 标准库**：只读、不联网、不写缓存。

> 也是一个 Skill：整个目录放进 `~/.claude/skills/`（或 Codex、Antigravity 的 skills 目录），Agent 就会在“找之前聊过的”“读一下这个会话”这类请求时自动使用。

## 三条命令跑通演示

不用安装，也不读你自己的历史。仓库里带了一套虚构会话库（29 个会话，按四个客户端各自的真实存储格式存放）和一份性能对比脚本，需要 Python 3.10+ 和 `zstd` 命令：演示在 Python 3.14+ 上可以不装 zstd，性能对比要运行的两个旧提交读 DSH 一定要用它。

```bash
git clone https://github.com/davidLi17/agent-sessions && cd agent-sessions
./demo/demo.sh   # 在虚构会话库上演示 list、search、read，以及带提示的报错
./bench/run.sh   # 生成约 1200 个合成会话，对比提速前后的 list / search 耗时
```

- 演示脚本：[demo/demo.sh](demo/demo.sh)。想自己试，把 HOME 指向虚构数据即可：`HOME="$PWD/fixtures/demo-home" python3 scripts/agent_sessions.py search 缓存击穿`。
- 虚构数据和逐条可核对的事实表：[fixtures/demo-home/FACTS.md](fixtures/demo-home/FACTS.md)，生成脚本 [fixtures/build_demo_home.py](fixtures/build_demo_home.py)。
- 性能复现：[bench/](bench/)，本机实测记录在 [bench/results/](bench/results/)。

## 安装

需要 Python 3.10+。支持内置解压的 DSH 和 Codex 后端在 Python 3.14+ 优先使用标准库 `compression.zstd` 读取压缩历史。在 Python 3.10–3.13 或使用旧版后端时，读取压缩历史需要在 PATH 上提供 `zstd` 命令。macOS 可运行 `brew install zstd`，Windows 可运行 `winget install Meta.Zstandard`。

### macOS / Linux

```bash
git clone https://github.com/davidLi17/agent-sessions
./agent-sessions/scripts/agent_sessions.py skill install
agent-sessions doctor
```

`skill install` 会自动检测本机已有的客户端目录（DSH、Codex、Claude Code、Antigravity），把 Skill 软链过去，同时把命令链到 `~/.local/bin/agent-sessions`。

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
agent-sessions skill install -p codex,agy   # 只装到指定客户端（加 --all 为全部四个客户端创建目录）
agent-sessions skill status                 # 查看各客户端与命令入口的安装状态
agent-sessions skill uninstall              # 移除已安装的 Skill 和命令入口
```

从仓库目录运行 `python -B scripts/agent_sessions.py skill uninstall` 可卸载由 `--copy` 或 Windows 权限降级创建的副本。

## 用法

```bash
agent-sessions read <会话ID>                    # 短会话整段；长会话首4条+尾8条+目录
agent-sessions read agy:2876e311 --section 3,7    # 按用户提问跳读，也支持 3-5
agent-sessions export agy:2876e311 --section 3-5 -o handoff.md
agent-sessions read agy:2876e311 --offset 20 --limit 20
agent-sessions search "CDN" --limit 5           # 四个平台一起搜
agent-sessions search "hint" -p agy,codex --since 2026-12-01
agent-sessions search --query=--encode          # 关键词以 - 开头时，用 = 接在 --query 后面
agent-sessions list --workspace ~/code/my-app   # 某个目录下最近的会话
agent-sessions doctor                           # 检查各平台数据目录
```

read / search / list 在终端里输出可读文本，被程序调用时输出 JSON；`--text` / `--json` 可强制指定。export 默认输出干净 Markdown，`-o` 新建 UTF-8 文件。

每次用户提问算一节，助手后续文字回复归入该节；目录给出节号、提问前 60 字、时间、助手回复字数和读取命令。默认读法：归一后的正文消息不超过 12 条、合计不超过 12000 字且来源完整时整段返回；其余返回首 4 条、尾 8 条和完整目录。截断消息给 `next_command` 续读，搜索片段给 `section` 和 `read_section`。结构化输出版本为 `agent-sessions/3`。

### 查看命令帮助

`agent-sessions --help` 输出文本。程序可以用 `agent-sessions --json --help` 或 `agent-sessions --help --json` 读取同一份命令定义。也可以指定层级，例如 `agent-sessions read --json -h` 和 `agent-sessions skill install --help --json`。返回的 `command` 为 `help`，`help` 对象列出命令路径、用法、子命令、位置参数、选项、互斥组和示例。搜索字面值 `--help` 时用 `agent-sessions search --query=--help --json`。

### ID 匹配多个会话时怎么选

`read` 和 `export` 遇到同前缀的多个会话时返回 `SESSION_AMBIGUOUS`（退出码 3）。按 `error.details.candidates` 里的标题、最后活跃时间和工作目录确认目标，再执行该行的 `read`。导出时可先用 `read` 预览相同章节，确认后再执行这一行的 `export`。歧义阶段不会创建文件，导出默认仍为 Markdown。`next_command` 只供浏览命中平台的近期会话。

最多展示 10 条，按活跃时间从新到旧排列。Claude Code 和 DSH 各自超过 10 个不同 ID 时，先按文件修改时间选取 10 个。若列表截断，可补长 ID 或用 `-p` 限定平台。同一平台有多份同 ID 来源且无法区分时，结果会列出来源目录，需先核对来源。

### 报错示例

```text
$ agent-sessions serch CDN --limit 1
✗ argument command: invalid choice: 'serch' (choose from 'doctor', 'list', 'search', 'read', 'export', 'skill')
  Hint: Did you mean `search`? Run `agent-sessions search CDN --limit 1`.
  Next: agent-sessions search CDN --limit 1
```

完整的输出字段、错误码表和退出码见 [SKILL.md](SKILL.md)。

做评测时可以关掉这些提示：设置 `AGENT_SESSIONS_PLAIN_ERRORS=1` 后，报错只保留错误码、错误信息和事实性的 `details`，去掉 `hint`、`next_command`、拼写纠错（`suggestion` 和带改好命令的候选列表 `suggestions`）和歧义候选的 `read`、`export` 命令，退出码不变。用它和默认输出做 A/B，就能量出“报错里写明下一步”对 Agent 有多大帮助。

```text
$ AGENT_SESSIONS_PLAIN_ERRORS=1 agent-sessions serch CDN --limit 1
✗ argument command: invalid choice: 'serch' (choose from 'doctor', 'list', 'search', 'read', 'export', 'skill')
```

## 评测：报错里写明下一步，对 Agent 有多大帮助

用上面这个开关做了两轮 A/B 评测，评测框架、任务集、trace 和报告都在 [agent-harness-eval](https://github.com/davidLi17/agent-harness-eval)。被测 Agent 是 headless 的 Claude Code，只能调用 agent-sessions，数据全部来自 `fixtures/demo-home/`。两轮共 330 次正式运行，越权调用为 0。

- **完成率分不出高下。** Sonnet 和 Haiku 在两个版本上都全部答对，差别都在过程里。
- **建议命令写错了，弱模型会照抄。** next_command 指错目标或丢了参数时，Haiku 照抄了 30%（8/27），Sonnet 22%（6/27）。所以这里的建议命令宁可不给，也不能给错。
- **评测找到并验证了一个缺陷。** 以 `-` 开头的关键词原来怎么写都搜不到（`--query=` 也会在传给后端时被拆开）。修复后，Haiku 做这类题的平均调用从 5.17 次降到 3.50 次，token 少 40%。第一轮评测用的版本打了 tag `eval-round1`。

已知问题：多个关键词不加引号直接写在 `search` 后面时，报错只指向 `--help`，还没有像 `-` 开头的关键词那样直接给出加引号的写法。

## 支持的平台与数据目录

| 平台 | 默认数据目录 |
|-|-|
| DSH（DeepSeek Harness） | `~/.dsh/sessions` |
| Codex | `~/.codex` |
| Claude Code | `~/.claude/projects` |
| AgY（Antigravity 桌面端与 CLI） | `~/.gemini/antigravity`、`~/.gemini/antigravity-cli` |

日期参数和输出时间默认按 Asia/Shanghai。

## 性能复现

`bench/gen_synthetic.py` 按一台真实机器的规模生成合成历史（内容是随机词，不含真实对话）：DSH 600 个会话、解压后约 1.4 GB；Codex 600 个活跃会话加 1560 个归档会话，带分页历史数据库和 rollout 文件，各类存储的比例照搬实测。`bench/run_bench.py` 用 `git archive` 取出提速前后两个提交（`5695d65` → `6acb312`），在同一份数据上各跑 `list` 和 `search`，取中位数输出表格，并核对两版输出的 JSON 是否一致。

```bash
./bench/run.sh                                  # 默认解释器
./bench/run.sh --python python3.12 --save       # 3.14 以下 DSH 改用 zstd 命令解压；--save 把结果写进 bench/results/
```

2026-12-05 在 Apple M5 Pro（18 核）、Python 3.15 上的合成数据实测（3 次取中位数，两版输出一致）：

| 命令（-p dsh,codex） | 提速前 | 提速后 | 加速 |
|-|-|-|-|
| `list --limit 10` | 5.82 秒 | 0.61 秒 | 9.6 倍 |
| `search` 全量 | 12.5 秒 | 2.13 秒 | 5.8 倍 |

各后端的分项耗时和 Python 3.12 的结果见 [bench/results/](bench/results/)。提交信息里记的是当时真实数据上的 list 42 秒 → 1.7 秒、search 45 秒 → 3.6 秒，当时的环境没有留下记录；同一台机器 2026-12-05 在真实数据上各测一次，list 9.5 秒 → 1.3 秒，search 9.6 秒 → 2.3 秒。提速前的版本对机器负载很敏感：同一份合成数据，在机器较忙（load average 约 6）时跑出 list 22.5 秒、search 24.3 秒，提速后仍是 0.87 秒和 2.16 秒。所以加速倍数随负载在约 6～26 倍之间变化（两次的原始表格都在 bench/results/），当时的 42 秒可能也和负载有关，已经无法核实。

## 结构

```text
scripts/agent_sessions.py     分发器：探测平台、统一参数、统一输出和报错
backends/<平台>/sessions.py   各平台的只读解析器（list / read / search）
tests/                        分发器单测（假后端）和虚构会话库的端到端校验（真实后端）
fixtures/demo-home/           虚构会话库：一个假的 HOME，附事实表 FACTS.md
fixtures/build_demo_home.py   从 demo_spec.py 生成虚构会话库，并核对事实表
bench/                        合成数据生成和提速前后的耗时对比
demo/demo.sh                  演示脚本
SKILL.md                      给 Agent 看的使用说明
```

```bash
python3 -B -m unittest discover -s tests -v
```

## License

MIT
