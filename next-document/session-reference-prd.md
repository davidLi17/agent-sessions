# 会话目录、按节读取与导出

状态：本轮实现方案。支持 DSH、Codex、Claude Code、Antigravity 四家。沿用此文件名，原来的“只带 ID 的引用”方案取消。

## 要解决什么

Agent 只看长会话的首尾，容易漏掉中间定下的事；从头逐页翻，又要多次发起模型请求。用户还需要把历史带到网页版 ChatGPT、另一台电脑或同事那里，继续讨论。

CLI（Command-Line Interface，终端命令工具）负责识别平台、解析本机格式、解压、过滤工具和思考、生成目录、选节、截断与续读。Agent 只判断读哪几节、提炼哪些事实。一次命令给足目录和相关正文，减少来回调用。

## 一节怎么算

- 每次用户提问开启一节，节号从 1 开始。
- 一节包含这条提问，以及下一次提问之前所有助手文字回复；助手发出的过程说明也保留。
- 工具调用、工具输出和思考记录不算正文，不独立开启节。用户连续提问时，前一节可以没有助手回复。
- 首次用户提问前的助手文字归第 0 节；没有这类内容就没有第 0 节。
- 条数统一按解析、去重后的用户/助手正文消息计算，不用数据库记录数、日志行数或步骤总数替代。图片元信息保留在读取结果中，图片二进制不算字数、不写入 Markdown。
- 字数为 Unicode 字符数，含正文换行；不等于字节数或模型令牌数。

目录逐节给出 `section`（节号）、`preview`（提问前 60 字，空白合并）、`time`（提问时间）、`assistant_chars`（全部助手回复字数）、`start_position` / `end_position`（消息位置，含两端）、`message_count` 和 `read_command`。没有时间时为 null。第 0 节预览写“首次提问前的助手回复”。目录按规则生成，不调用模型。

## 命令

```bash
agent-sessions read codex:11111111-1111-4111-8111-111111111111
agent-sessions read codex:11111111-1111-4111-8111-111111111111 --section 3
agent-sessions read codex:11111111-1111-4111-8111-111111111111 --section 3,7
agent-sessions read codex:11111111-1111-4111-8111-111111111111 --section 3-5
agent-sessions read codex:11111111-1111-4111-8111-111111111111 --section 1,3-5
agent-sessions search "虚构项目" --json
agent-sessions export codex:11111111-1111-4111-8111-111111111111
agent-sessions export codex:11111111-1111-4111-8111-111111111111 --section 3,7 -o handoff.md
```

上述 ID 和项目均为虚构。`read`、`export` 都支持完整 ID、唯一前缀或 `平台:ID`，也支持 `--session`。重复 ID 或歧义沿用 `SESSION_AMBIGUOUS`，找不到沿用 `SESSION_NOT_FOUND`；定位后身份变化返回 `SESSION_IDENTITY_UNCONFIRMED`。

`--section` 支持单节、逗号分隔和闭区间，可组合，重复节去重后按原顺序输出。节号不存在返回 `READ_OUT_OF_RANGE`，格式错误或逆序区间返回 `CLI_INPUT_ERROR`。不能与 `--offset/--limit`、`--head/--tail`、`--ordinal`、`--char-offset` 混用。

原有消息分页和单条定位继续可用。消息 `index` 为原存储序号，可能跳号；新增 `position` 是归一后从 0 开始的位置。`--offset` 用 position，`--ordinal` 用 index，节号从 1 开始，三者不混用。

## read 默认一次返回什么

1. 来源完整、正文消息 ≤12 条且正文总量 ≤12000 字：整段返回，`mode=full`。单条超过默认 4000 字时也完整返回，显式 `--max-chars` 则仍按指定长度截断。
2. 其余会话：开头 4 条、结尾 8 条、完整目录，`mode=sample`。不足 12 条但正文超额时首尾去重，超长正文仍截断。
3. `--section` 返回指定节的所有消息，`mode=section`；显式分页或单条定位为 `mode=page`。
4. 每条默认最多 4000 字。截断时给 `next_char_offset` 与可执行的 `next_command`，直接续读到末尾；四家都支持按字符位置续读。续读只返回剩余片段，不把之前的内容重复算作本次已读。
5. 目录始终随 read 返回。若来源缺失，`partial=true`、`coverage.directory_complete=false`；目录只覆盖当前能取得的消息，不能声称完整。

read/export 默认清理已知系统注入块，保留代码、普通 XML/HTML 及 `kind="forward"` 转发原文；清理后为空的消息使用短标签，节号不变。两者均提供 `--keep-injected` 保留原正文；默认短会话判断、目录字数和续读字符位置按清理后正文计算，续读命令自动保留开关。

完整目录需要扫描当前可读正文。扫描、分节和消息筛选在 CLI 内完成，只有选中的消息正文进入给 Agent 的响应；不写持久索引或缓存。旧格式的读取上限仍沿用后端设置，触及上限时明确标为不完整。

## 结构化输出与文本样例

结构化版本升为 `agent-sessions/3`。read 默认行为与正文范围已改变，用版本标明变化；search/list 原有筛选、排序、分页和字段含义保持不变。search 只为命中片段增加 `section` 和 `read_section`，不能取得节号时为 null 并给 `section_warning`。

```json
{
  "schema_version": "agent-sessions/3",
  "command": "read",
  "mode": "sample",
  "session": {"messages": 24},
  "total_chars": 18000,
  "short_session": false,
  "directory": [
    {"section": 3, "preview": "虚构项目采用哪个方案？", "time": null,
     "assistant_chars": 900, "start_position": 6, "end_position": 8,
     "message_count": 3,
     "read_command": "agent-sessions read codex:11111111-1111-4111-8111-111111111111 --section 3 --json"}
  ],
  "coverage": {
    "source_complete": true,
    "directory_complete": true,
    "read_positions": [0,1,2,3,16,17,18,19,20,21,22,23],
    "unread_ranges": [{"start":4,"end":15}],
    "truncated_messages": []
  },
  "complete": false,
  "partial": false
}
```

样例节选省略其余目录行和正文。实际 `directory` 返回全部可用目录行；`messages` 每条含 `index`、`position`、`section`、`role`、`time`、`text`、`char_offset`、`original_chars`、`truncated`、`next_char_offset`，尚有剩余文字时含 `next_command`。`coverage.truncated_messages` 列出本次未读完或从中间开始读的正文及字符位置。

`complete` 只表示本响应是否返回完整会话。`read_positions` 与 `unread_ranges` 只描述本次响应，CLI 不记住上次读到哪里。`status=partial` 表示来源不完整，常规截断或跳读本身不代表来源损坏。

文本目录形如：

```text
目录:
  第 3 节 | 虚构项目采用哪个方案？ | 未知时间 | 助手 900 字
    agent-sessions read codex:11111111-1111-4111-8111-111111111111 --section 3
```

## 导出

export 默认 stdout 为干净 Markdown，终端和重定向都一样；仅含“第几节”“用户”“助手”标题及正文。所有选中正文一次导出，不按 4000 字截断。`--section` 与 read 用同一规则。

`-o/--output` 新建 UTF-8 文件，不覆盖同名文件。写入失败返回 `EXPORT_WRITE_FAILED`。来源不完整时返回 `EXPORT_INCOMPLETE`，不写文件。`--json` 返回导出结果，含 `platform`、`session_id`、`sections`、`returned`、`body_chars`；stdout 导出另含 `markdown`，文件导出另含 `output_path`。

导出不是自动摘要。会话太长时，Agent 先看目录、读相关节，再写“目标、定下的事、进展、没解决的问题、出自第几节”。摘要区分用户原话、助手当时结论、现在核实过的事实；步骤只写进 SKILL.md，不增加摘要代码。

## 格式核查与阈值依据

2026-12-08 的本机只读调查实际读取 222 份会话：DSH 60、Codex 60、Claude Code 42、Antigravity 60。221 份未报告缺失或解析警告，160 份非空且不超过 12 条，其中 9 份正文超过 12000 字；151 份同时满足两个条件，通过者正文最大 11583 字。只看条数会漏掉长正文，因此保留双阈值。调查在一个 Python 进程内耗时约 1.551 秒，不包含每次 CLI 启动；本轮正文范围增加了助手过程文字，实际判短以本次归一后的消息重新计算，不直接复用旧统计。

| 来源 | 真实存储与归一方式 | 消息数/体量/续读 |
|-|-|-|
| DSH | 压缩 session.v4.jsonl.zstd；提取 user/message 与 assistant/message 的 text，按消息标识去重 | 完整解析后计算条数与字符数；本轮补 --char-offset |
| Codex | threads、thread_items 数据库及 session_index.jsonl；旧版兼容 rollout JSONL/压缩 JSONL，去掉成对重复表达 | 不用日志行数；提取用户与助手文字，包含 commentary；存储 ordinal 可能跳号，按字符续读 |
| Claude Code | JSONL 的 user/assistant 记录，提取 message.content 文本块 | 不计 thinking/tool_use/tool_result 块；解析后计量，消息位置定位后按字符续读 |
| Antigravity | conversation_summaries.db 与 brain transcript.jsonl/full.jsonl | step_count 不是消息数；按 step_index 从 full 补全截断正文，缺全文标记不完整；按字符续读 |

源码依据：`backends/dsh/sessions.py` 的 parse_session/selected_message；`backends/codex/sessions.py` 的 Store.messages/legacy_messages/clip；`backends/claude-code/sessions.py` 的 visible/metadata/bounded；`backends/agy/sessions.py` 的 Store.messages/load_full_overrides/clip。统一分节见 `scripts/conversation.py`，读取、搜索跳转和导出见 `scripts/agent_sessions.py`。

## 本轮验收与不做的事

四家用符合实际格式的虚构数据验证：长短默认读法、单节/多节/区间、稀疏存储序号、截断续读至末尾、搜索跳节、stdout/文件导出、节号越界、找不到会话、来源不完整、写入失败和历史文件不变。再跑 test_agent_sessions.py 与 test_cross_platform_backends.py，不扩大测试范围。

仅支持以上四家；安装目标、示例数据、文档和测试保持一致。合并后按原布局更新四份本机 skill，并从安装副本验证四家真实长会话的 read、按节 read、export。公开证据只保留结构和计数。

这次不做只带 ID 的引用文本、剪贴板、按话题自动分章、模型摘要代码、新的自动脱敏、跨机器传输。会话查询只读、不联网、不写缓存；只有显式导出文件和 skill 安装会写入用户指定的目标。
