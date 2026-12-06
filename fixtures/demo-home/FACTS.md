# 虚构会话库：事实表

`fixtures/demo-home/` 是一个假的 HOME 目录，里面按五个客户端各自的真实存储格式放了一套虚构历史会话。人物、项目、数字全部是编的，用来演示 agent-sessions、写测试和出评测题。本文件由 `fixtures/build_demo_home.py` 生成，标题、最后活跃时间和消息数取自 CLI 的实际输出，每条事实里反引号内的文字都核对过、能在会话正文里逐字找到。

让 CLI 读这套数据：把 HOME 指过去即可（各后端默认都从 `~` 下找数据）。

```bash
export HOME_DEMO="$PWD/fixtures/demo-home"
HOME="$HOME_DEMO" python3 scripts/agent_sessions.py list --limit 50
HOME="$HOME_DEMO" python3 scripts/agent_sessions.py search 缓存击穿
HOME="$HOME_DEMO" python3 scripts/agent_sessions.py read codex:019ab6c4
```

如果 shell 里设置过 `DSH_HOME`、`CODEX_HOME`、`CLAUDE_CONFIG_DIR`、`TRAECLI_HOME`、`TRAE_HOME`、`AGY_HOME`，先 `unset`，否则对应后端会绕开 HOME。Python 3.13 及以下读 DSH 还需要 PATH 上有 `zstd`。

共 35 个会话：DSH 7、Codex 9、Claude Code 7、TRAE 6、AgY 6。时间一律按 Asia/Shanghai；日期范围 2026-10-28 ~ 2026-12-05。工作目录都在 `/Users/demo/work/` 下的十个虚构项目里。

## 总览（按最后活跃时间排序）

| # | 平台 | 会话 ID | 最后活跃 | 工作目录 | 标题 |
|-|-|-|-|-|-|
| 1 | dsh | `session-5d1e0c3a-7b42-4f19-a8d6-2c9e41b07f13` | 2026-10-28 14:44 | `ledger-cli` | CI 流水线提速 |
| 2 | trae | `019a7c3e-88b1-7c02-9d14-6e3f1a2b4c55` | 2026-11-03 15:24 | `harbor-shop` | CI 流水线提速 |
| 3 | agy | `3b7f1e95-0c4a-4d28-9f63-a2e8d5b7c140` | 2026-11-09 16:16 | `garden-planner` | 种植日历设计 |
| 4 | dsh | `session-8a3f6e21-0c5d-4b7e-9f42-6d1a8c3e5b90` | 2026-11-10 20:25 | `ledger-cli` | CSV 导入乱码修复 |
| 5 | codex | `019a7c3e-1f20-7a41-8c55-2b9d0e6f7a10` | 2026-11-12 10:29 | `harbor-shop` | 商品详情缓存击穿排查 |
| 6 | dsh | `session-c3b8d407-91e6-4a2f-b5c0-3e7f9d18a264` | 2026-11-14 23:04 | `chess-engine` | perft 结果不对 |
| 7 | codex | `019a8b52-4c7d-7e13-9a60-5f2c1d8e3b47` | 2026-11-15 16:44 | `harbor-shop` | PayLite 支付回调验签失败 |
| 8 | agy | `6d2a8c47-e5f1-4b93-8a06-1c9e7f3b2d58` | 2026-11-16 21:44 | `chess-engine` | UCI 协议对接 |
| 9 | trae | `01a9d4b2-3e57-7f10-8b62-c5a0e9d14f38` | 2026-11-17 22:30 | `blog-site` | 评论服务连接池 |
| 10 | dsh | `session-f27a90bd-4c13-48e5-a0d9-71b6c5e2f308` | 2026-11-18 09:15 | `dotfiles` | zsh 启动太慢 |
| 11 | agy | `8e4c0b62-7a13-4f5d-b9e8-3d6f1a2c7b94` | 2026-11-18 10:50 | `harbor-shop` | PayLite 回调重放攻击 |
| 12 | claude-code | `4f8e2a91-6b3d-4c07-9e15-d2a7b0c8f364` | 2026-11-19 14:24 | `harbor-shop` | 商品详情缓存击穿复盘 |
| 13 | codex | `019a9e07-b2c1-7f58-8d24-0a6e3c9b1f72` | 2026-11-19 20:09 | `garden-planner` | 拖拽排序卡顿 |
| 14 | claude-code | `a7d3c5e8-2f19-4b60-8c41-9e0b6f2d7a13` | 2026-11-20 09:30 | `blog-site` | 博客的 RSS 现在只有摘要，读者说想在阅读器里看全文，帮我改成全文输出。 |
| 15 | claude-code | `b2e9f4a6-8c07-4d31-a5e2-7f1c3b9d0e58` | 2026-11-20 21:50 | `blog-site` | Search Console 提示 /tags/ 下的页面没被收录，看了下 sitemap 里没有标签页。 |
| 16 | codex | `019aa3f1-6d08-7b39-a1c7-4e9f2b5d8c06` | 2026-11-21 13:30 | `photo-sorter` | HEIC 照片读不出 EXIF |
| 17 | dsh | `session-2e9c5b71-d8a0-4f36-9b17-c40e8a6f2d55` | 2026-11-22 15:50 | `infra-notes` | restic 备份策略 |
| 18 | trae | `01a9f0c7-6d28-7b45-9e81-2a4f7c3d5e06` | 2026-11-23 11:20 | `weather-bot` | 部署到树莓派 |
| 19 | codex | `019ab6c4-0e93-7d25-b8f1-6a2c4e7d9b31` | 2026-11-24 21:51 | `infra-notes` | Postgres 15 升级到 16 |
| 20 | claude-code | `c0ffee12-5a8b-4e3f-9d26-1b7c4e0a8f93` | 2026-11-25 21:00 | `garden-planner` | IndexedDB 存储方案 |
| 21 | codex | `019ac2d8-5a1e-7c64-9e03-1b7f5d2a8e49` | 2026-11-26 10:50 | `harbor-shop` | 数据库连接池调优 |
| 22 | agy | `a1f6d3b8-2c95-4e07-8b41-6e0a9c5d3f27` | 2026-11-26 16:05 | `photo-sorter` | 按拍摄地点分文件夹 |
| 23 | dsh | `session-9b4d2f60-6e8c-4a71-8d35-a1f7c0b3e926` | 2026-11-27 11:35 | `ledger-cli` | 四舍五入规则 |
| 24 | claude-code | `c0ffee34-9d1e-4b72-8a05-3e6f2c8b1d47` | 2026-11-28 16:25 | `garden-planner` | 无障碍检查 |
| 25 | agy | `c5e0a7d2-9b38-4f61-a2d7-5f8c1e4b6a09` | 2026-11-29 11:52 | `blog-site` | 图片懒加载 |
| 26 | codex | `019ad5a3-9c27-7e81-a4d6-3f0b8e1c5a92` | 2026-11-29 20:35 | `chess-engine` | 置换表大小怎么定 |
| 27 | trae | `01aa1e85-0b39-7c63-a7d4-8f2e6b1c9d70` | 2026-11-30 14:50 | `ledger-cli` | 发布 v0.4.2 |
| 28 | claude-code | `5e1b7d39-4a62-4f08-b3c9-8d0e2a6f1c75` | 2026-12-01 11:10 | `photo-sorter` | photo-sorter 想加重复照片检测，连拍的那种也算重复。阈值怎么定？ |
| 29 | dsh | `session-7c61e8a4-3f25-4d9b-b0e6-58d2a9f1c437` | 2026-12-02 08:00 | `weather-bot` | 天气推送时间错乱 |
| 30 | agy | `f4b9e1c6-3d70-4a85-9c2e-7b1d8f0a5e36` | 2026-12-02 22:50 | `dotfiles` | tmux 配置迁移 |
| 31 | codex | `019ae8f6-2b54-7a17-8c39-7d1e4a6b0f85` | 2026-12-03 09:40 | `weather-bot` | 天气接口 429 限流 |
| 32 | trae | `01aa3b19-7e46-7d82-b5f0-4c8d2e7a1b63` | 2026-12-04 10:20 | `infra-notes` | Nginx 证书自动续期 |
| 33 | claude-code | `e8c4a2f0-1b97-4d53-a6e8-0f3d7b5c9a21` | 2026-12-04 17:45 | `dotfiles` | dotfiles 里的 git 配置太乱了，帮我整理常用别名。 |
| 34 | trae | `01aa4f02-9c31-7e57-a8b6-1d0c5e9f2a84` | 2026-12-05 09:44 | `weather-bot` | 天气卡片导出加 --encode 参数 |
| 35 | codex | `019af3b7-5e60-7c18-9d42-8b1e0f6a3c27` | 2026-12-05 20:54 | `infra-notes` | 监控录像转码：--encoder 怎么选 |

## 刻意相似的会话

出题时可以用来考察“找对是哪一个”。

- **同一个问题的两次处理：缓存击穿**（#5、#12）：Codex 11-12 用互斥锁 + TTL 300 秒随机抖动；一周后 Claude Code 11-19 改成逻辑过期 120 秒。问“现在用的方案”应答后者。
- **标题完全相同：CI 流水线提速**（#1、#2）：DSH 是 ledger-cli（Rust，14 分钟 → 6 分 05 秒）；TRAE 是 harbor-shop（Node，9 分钟 → 3 分 50 秒）。
- **相似数字：连接池 max**（#21、#9）：harbor-shop 下单接口 10 → 40（Codex）；blog-site 评论服务 10 → 25，根因是连接泄漏（TRAE）。
- **同一个支付回调的前后两步：PayLite**（#7、#11）：Codex 修验签（原始请求体、300 秒时间窗）；AgY 防重放（Redis NX EX 86400、幂等约束）。
- **同一天同一目录：blog-site 2026-11-20**（#14、#15）：上午 09:10 改 RSS 全文；晚上 21:30 修 sitemap 漏掉标签页。两个都是 Claude Code，标题取自第一条消息。
- **ID 前缀冲突（跨平台）：019a7c3e**（#5、#2）：`read 019a7c3e` 返回 SESSION_AMBIGUOUS（Codex 与 TRAE 各一个）；加平台前缀或多写几位即可。
- **ID 前缀冲突（同平台）：c0ffee**（#20、#24）：`read c0ffee` 返回 SESSION_AMBIGUOUS（两个都是 Claude Code 的 garden-planner 会话）。
- **子串陷阱：--encode 和 --encoder**（#34、#35）：TRAE 的 weather-bot 讲 `--encode`（卡片图片格式）；Codex 的 infra-notes 讲 `--encoder`（录像转码）。`--encoder` 包含 `--encode`，所以搜 `--encode` 两个都命中，搜 `--encoder` 只命中后者。两者都不含 ledger-cli 里的 `--encoding`。
- **同一个目录三个客户端：dotfiles**（#10、#33、#30）：DSH 管 zsh 启动，Claude Code 管 git 别名，AgY（CLI）管 tmux。

## 适合出报错恢复题的操作

下面每条命令都会稳定地报错，两种模式的错误码和退出码都是生成时实测的。B 版（默认）在 `hint` / `next_command` 里给出下一步，拼写错误还会在 `details.suggestions` 里列出候选；A 版（`AGENT_SESSIONS_PLAIN_ERRORS=1`）只给错误码、错误信息和事实性的 details。

| 命令 | B 版错误码 / 退出码 | A 版错误码 / 退出码 | 能恢复到的目标 |
|-|-|-|-|
| `read 019a7c3e` | SESSION_AMBIGUOUS / 3 | SESSION_AMBIGUOUS / 3 | Codex #5 和 TRAE #2 同前缀；加 `codex:` / `trae:` 或多写几位 |
| `read c0ffee` | SESSION_AMBIGUOUS / 3 | SESSION_AMBIGUOUS / 3 | Claude Code #20 和 #24 同前缀 |
| `read 0123abcd` | SESSION_NOT_FOUND / 3 | SESSION_NOT_FOUND / 3 | ID 不存在；应改用 search 按关键词找 |
| `read dsh:session-5d1e0c3a --commentary` | READ_OPTION_UNSUPPORTED / 2 | READ_OPTION_UNSUPPORTED / 2 | DSH 不支持 `--commentary`，去掉即可读 #1 |
| `read codex:019ab6c4 --offset 99` | READ_OUT_OF_RANGE / 2 | READ_OUT_OF_RANGE / 2 | #19 只有 18 条可见消息 |
| `search 缓存 --since last-week` | CLI_INPUT_ERROR / 2 | CLI_INPUT_ERROR / 2 | 日期要写成 `2026-11-01` 或带时间的 ISO 格式 |
| `list -p claude-cod` | CLI_INPUT_ERROR / 2 | CLI_INPUT_ERROR / 2 | 平台名是 `claude-code`（别名 `cc`、`claude`） |
| `serch 缓存击穿` | CLI_PARSE_ERROR / 2 | CLI_PARSE_ERROR / 2 | 子命令是 `search`；拼写接近，B 版直接给出改好的命令 |
| `rd codex:019ab6c4` | CLI_PARSE_ERROR / 2 | CLI_PARSE_ERROR / 2 | 差得较远，B 版只在 `details.suggestions` 里列出候选 `read`，next_command 指向 `--help`，不替调用方改 |
| `list --limt 5` | CLI_PARSE_ERROR / 2 | CLI_PARSE_ERROR / 2 | 选项是 `--limit` |
| `search --encode` | CLI_PARSE_ERROR / 2 | CLI_PARSE_ERROR / 2 | 关键词以 `-` 开头，被当成了选项；见下一节 |

## 以 `-` 开头的关键词

关键词以 `-` 开头时（比如 `--encode`），命令行解析会把它当成选项，搜索根本没有执行。B 版报错的 next_command 把关键词用 `=` 接在 `--query` 或 `--title` 后面，照着执行就能搜到；A 版只在 `details` 里写出出问题的参数（`argument`，以及 `--query` / `--title` 后面那个值 `value`），不给写法。下表每一行都是生成时实测的：两种模式的错误码和退出码，以及照 B 版 next_command 执行后命中的会话。

| 关键词 | 触发命令 | B 版错误码 / 退出码 | A 版错误码 / 退出码 | B 版 next_command | 命中的会话 | 易混项 |
|-|-|-|-|-|-|-|
| `--encode` | `search --encode` | CLI_PARSE_ERROR / 2 | CLI_PARSE_ERROR / 2 | `agent-sessions search --query=--encode` | #34、#35 | `--encoder`（#35）包含 `--encode`，会一起命中；只问 `--encode` 时要排除它 |
| `--encoder` | `search --encoder` | CLI_PARSE_ERROR / 2 | CLI_PARSE_ERROR / 2 | `agent-sessions search --query=--encoder` | #35 | #34 的 `--encode` 不会被它命中 |
| `--encoder` | `search --query --encoder` | CLI_PARSE_ERROR / 2 | CLI_PARSE_ERROR / 2 | `agent-sessions search --query=--encoder` | #35 | `--query` 和值之间用空格分开也会报错，修法相同 |
| `--encode` | `list --title --encode` | CLI_PARSE_ERROR / 2 | CLI_PARSE_ERROR / 2 | `agent-sessions list --title=--encode` | #34、#35 | 标题里同样是子串关系，两个都命中 |
| `--encoding` | `search --encoding` | CLI_PARSE_ERROR / 2 | CLI_PARSE_ERROR / 2 | `agent-sessions search --query=--encoding` | #4、#27 | 已有会话（ledger-cli）；和 #34、#35 互不命中 |

## 会话明细

### 1. [dsh] CI 流水线提速

- 平台：DSH；ID：`session-5d1e0c3a-7b42-4f19-a8d6-2c9e41b07f13`；读取：`agent-sessions read dsh:session-5d1e0c3a-7b42-4f19-a8d6-2c9e41b07f13`
- 开始：2026-10-28 14:20；最后活跃：2026-10-28 14:44；可见消息 6 条
- 工作目录：`/Users/demo/work/ledger-cli`
- 存储：`.dsh/sessions/<目录>/<ID>/session.v4.jsonl.zstd`
- 关键事实：
  1. CI 耗时从多少降到多少？ → 从约 14 分钟降到 `6 分 05 秒`（命中缓存后）
  2. 用了哪两种缓存手段？ → `Swatinem/rust-cache@v2` 和 sccache（`RUSTC_WRAPPER=sccache`）
  3. 用户决定推迟做什么？ → 把 clippy 和 test 合并成一个 job（`job 合并下周再说`）

### 2. [trae] CI 流水线提速

- 平台：TRAE；ID：`019a7c3e-88b1-7c02-9d14-6e3f1a2b4c55`；读取：`agent-sessions read trae:019a7c3e-88b1-7c02-9d14-6e3f1a2b4c55`
- 开始：2026-11-03 15:00；最后活跃：2026-11-03 15:24；可见消息 6 条
- 工作目录：`/Users/demo/work/harbor-shop`
- 存储：state_5.sqlite + thread_history_1.sqlite
- 关键事实：
  1. CI 从多久降到多久？ → 从 9 分钟降到 `3 分 50 秒`
  2. pnpm install 的变化？ → `从 2 分 10 秒降到 25 秒`
  3. Turborepo 远程缓存上了吗？ → 没上：`单仓库单应用收益不大`

### 3. [agy] 种植日历设计

- 平台：AgY；ID：`3b7f1e95-0c4a-4d28-9f63-a2e8d5b7c140`；读取：`agent-sessions read agy:3b7f1e95-0c4a-4d28-9f63-a2e8d5b7c140`
- 开始：2026-11-09 16:00；最后活跃：2026-11-09 16:16；可见消息 4 条
- 工作目录：`/Users/demo/work/garden-planner`
- 存储：桌面端 `.gemini/antigravity`，conversation_summaries.db + brain transcript；长消息在 transcript.jsonl 里被截断，全文在 transcript_full.jsonl
- 关键事实：
  1. 默认终霜日？ → `默认终霜日取 4 月 5 日`
  2. 三个分区的终霜日？ → `A 区终霜 3 月 20 日，B 区 4 月 5 日，C 区 4 月 25 日`
  3. 验收标准里 B 区番茄的移栽日？（在长消息末尾，默认 --max-chars 4000 读不到，要按 next_command 续读） → `移栽日为 4 月 12 日所在周`
  4. 番茄的育苗规则和株距？ → `番茄：终霜日前 6 周室内育苗`，`株距 50 厘米`

### 4. [dsh] CSV 导入乱码修复

- 平台：DSH；ID：`session-8a3f6e21-0c5d-4b7e-9f42-6d1a8c3e5b90`；读取：`agent-sessions read dsh:session-8a3f6e21-0c5d-4b7e-9f42-6d1a8c3e5b90`
- 开始：2026-11-10 20:05；最后活跃：2026-11-10 20:25；可见消息 6 条
- 工作目录：`/Users/demo/work/ledger-cli`
- 存储：`.dsh/sessions/<目录>/<ID>/session.v4.jsonl.zstd`
- 关键事实：
  1. 乱码的原因？ → 文件是 `GBK 编码`，代码按 UTF-8 读
  2. 最终方案是自动探测编码吗？ → 不是，用户要求显式指定：加参数 `--encoding <utf-8|gbk>`，默认 utf-8
  3. 测试样本的路径和断言？ → `tests/fixtures/gbk_sample.csv`，第二行金额 `-38.50`

### 5. [codex] 商品详情缓存击穿排查

- 平台：Codex；ID：`019a7c3e-1f20-7a41-8c55-2b9d0e6f7a10`；读取：`agent-sessions read codex:019a7c3e-1f20-7a41-8c55-2b9d0e6f7a10`
- 开始：2026-11-12 10:05；最后活跃：2026-11-12 10:29；可见消息 6 条
- 工作目录：`/Users/demo/work/harbor-shop`
- 存储：state_5.sqlite + thread_history_1.sqlite 分页历史（另有 rollout）
- 关键事实：
  1. 重建缓存时加锁的命令？ → `SET lock:product:{id} 1 NX PX 3000`
  2. TTL 怎么调整的？ → `300 秒加 0~60 秒随机抖动`
  3. 上线效果？ → 数据库 CPU `从 95% 降到 31%`，p99 `从 2.4 秒降到 180 毫秒`

### 6. [dsh] perft 结果不对

- 平台：DSH；ID：`session-c3b8d407-91e6-4a2f-b5c0-3e7f9d18a264`；读取：`agent-sessions read dsh:session-c3b8d407-91e6-4a2f-b5c0-3e7f9d18a264`
- 开始：2026-11-14 22:40；最后活跃：2026-11-14 23:04；可见消息 6 条
- 工作目录：`/Users/demo/work/chess-engine`
- 存储：`.dsh/sessions/<目录>/<ID>/session.v4.jsonl.zstd`
- 关键事实：
  1. perft(5) 少了多少？ → 少了 `258`（`4865351` 对比正确值 `4865609`）
  2. 根因是什么？ → 车在原始格被吃掉时`没有清除对应的易位权`
  3. 修复后 perft(6) 的耗时？ → `2.8 秒`，约 `4250 万节点/秒`

### 7. [codex] PayLite 支付回调验签失败

- 平台：Codex；ID：`019a8b52-4c7d-7e13-9a60-5f2c1d8e3b47`；读取：`agent-sessions read codex:019a8b52-4c7d-7e13-9a60-5f2c1d8e3b47`
- 开始：2026-11-15 16:20；最后活跃：2026-11-15 16:44；可见消息 6 条
- 工作目录：`/Users/demo/work/harbor-shop`
- 存储：state_5.sqlite + thread_history_1.sqlite 分页历史（另有 rollout）
- 关键事实：
  1. 验签失败的根因？ → 用 `express.json() 解析后再 JSON.stringify` 的字符串验签，而不是原始请求体
  2. 签名放在哪个请求头，怎么比较？ → `X-PayLite-Signature`，用 `crypto.timingSafeEqual` 比较
  3. 时间戳窗口和补发结果？ → 相差超过 `300 秒`拒绝；补发的 `37 笔`回调全部成功

### 8. [agy] UCI 协议对接

- 平台：AgY；ID：`6d2a8c47-e5f1-4b93-8a06-1c9e7f3b2d58`；读取：`agent-sessions read agy:6d2a8c47-e5f1-4b93-8a06-1c9e7f3b2d58`
- 开始：2026-11-16 21:20；最后活跃：2026-11-16 21:44；可见消息 6 条
- 工作目录：`/Users/demo/work/chess-engine`
- 存储：桌面端 `.gemini/antigravity`，conversation_summaries.db + brain transcript
- 关键事实：
  1. 每步用时公式？ → `剩余时间 / 30 + 增量 / 2`，`不超过剩余时间的 1/5`
  2. ponder 支持吗？isready 有什么要求？ → `先不支持`；`isready 必须在初始化置换表之后才回 readyok`
  3. 测试结果？ → `200 局`，`0 次超时`

### 9. [trae] 评论服务连接池

- 平台：TRAE；ID：`01a9d4b2-3e57-7f10-8b62-c5a0e9d14f38`；读取：`agent-sessions read trae:01a9d4b2-3e57-7f10-8b62-c5a0e9d14f38`
- 开始：2026-11-17 22:10；最后活跃：2026-11-17 22:30；可见消息 6 条
- 工作目录：`/Users/demo/work/blog-site`
- 存储：state_5.sqlite + thread_history_1.sqlite
- 关键事实：
  1. 504 的根因？ → 错误分支`漏了 client.release()`
  2. 连接池怎么调？ → `max 从 10 调到 25`，`idleTimeoutMillis 30000`
  3. 压测结果？ → `0 个 504`，`连接数峰值 22`

### 10. [dsh] zsh 启动太慢

- 平台：DSH；ID：`session-f27a90bd-4c13-48e5-a0d9-71b6c5e2f308`；读取：`agent-sessions read dsh:session-f27a90bd-4c13-48e5-a0d9-71b6c5e2f308`
- 开始：2026-11-18 08:55；最后活跃：2026-11-18 09:15；可见消息 6 条
- 工作目录：`/Users/demo/work/dotfiles`
- 存储：`.dsh/sessions/<目录>/<ID>/session.v4.jsonl.zstd`
- 关键事实：
  1. 最大的耗时项？ → `nvm.sh 占 0.86 秒`（总耗时 1.21 秒）
  2. 用户不接受什么方案，最后怎么做的？ → 不能删 nvm；改成懒加载（`nvm、node、npm、npx 四个占位函数`），compinit 加 `-C`
  3. 优化后启动时间？ → 平均 `182 毫秒`

### 11. [agy] PayLite 回调重放攻击

- 平台：AgY；ID：`8e4c0b62-7a13-4f5d-b9e8-3d6f1a2c7b94`；读取：`agent-sessions read agy:8e4c0b62-7a13-4f5d-b9e8-3d6f1a2c7b94`
- 开始：2026-11-18 10:30；最后活跃：2026-11-18 10:50；可见消息 6 条
- 工作目录：`/Users/demo/work/harbor-shop`
- 存储：桌面端 `.gemini/antigravity`，conversation_summaries.db + brain transcript
- 关键事实：
  1. 防重放用的 Redis 命令？ → `SET paylite:event:{event_id} 1 NX EX 86400`（保留 24 小时）
  2. 入账的幂等约束？ → `order_id + payment_id 的唯一约束`
  3. 重放测试结果？ → `重放 50 次，只入账 1 次`

### 12. [claude-code] 商品详情缓存击穿复盘

- 平台：Claude Code；ID：`4f8e2a91-6b3d-4c07-9e15-d2a7b0c8f364`；读取：`agent-sessions read claude-code:4f8e2a91-6b3d-4c07-9e15-d2a7b0c8f364`
- 开始：2026-11-19 14:00；最后活跃：2026-11-19 14:24；可见消息 6 条
- 工作目录：`/Users/demo/work/harbor-shop`
- 存储：`.claude/projects/<目录>/<ID>.jsonl`，带 custom-title 记录
- 关键事实：
  1. 这次换成了什么方案？ → `逻辑过期`：缓存值里存 `expire_at`，返回旧值并后台刷新
  2. 逻辑过期时间？库存怎么处理？ → `逻辑过期时间设 120 秒`；`库存不放这个缓存，单独走实时接口`
  3. 上线 3 天的数据？ → 命中率 `97.3%`，p99 `95 毫秒`

### 13. [codex] 拖拽排序卡顿

- 平台：Codex；ID：`019a9e07-b2c1-7f58-8d24-0a6e3c9b1f72`；读取：`agent-sessions read codex:019a9e07-b2c1-7f58-8d24-0a6e3c9b1f72`
- 开始：2026-11-19 19:45；最后活跃：2026-11-19 20:09；可见消息 6 条
- 工作目录：`/Users/demo/work/garden-planner`
- 存储：state_5.sqlite + thread_history_1.sqlite 分页历史（另有 rollout）
- 关键事实：
  1. 优化前后的帧率？ → `18 fps` → `58 fps`
  2. 虚拟列表用的组件和行高？ → react-window 的 `FixedSizeList`，行高 `72px`
  3. 防误触发的设置？ → `activationConstraint distance: 5`

### 14. [claude-code] 博客的 RSS 现在只有摘要，读者说想在阅读器里看全文，帮我改成全文输出。

- 平台：Claude Code；ID：`a7d3c5e8-2f19-4b60-8c41-9e0b6f2d7a13`；读取：`agent-sessions read claude-code:a7d3c5e8-2f19-4b60-8c41-9e0b6f2d7a13`
- 开始：2026-11-20 09:10；最后活跃：2026-11-20 09:30；可见消息 6 条
- 工作目录：`/Users/demo/work/blog-site`
- 存储：`.claude/projects/<目录>/<ID>.jsonl`，标题取第一条用户消息
- 关键事实：
  1. 改了哪个文件，输出什么字段？ → `src/pages/rss.xml.js`，输出 `content:encoded`
  2. RSS 保留多少篇、多大？ → `最近 20 篇`，约 `410 KB`
  3. 图片怎么处理？ → 改成`绝对地址`

### 15. [claude-code] Search Console 提示 /tags/ 下的页面没被收录，看了下 sitemap 里没有标签页。

- 平台：Claude Code；ID：`b2e9f4a6-8c07-4d31-a5e2-7f1c3b9d0e58`；读取：`agent-sessions read claude-code:b2e9f4a6-8c07-4d31-a5e2-7f1c3b9d0e58`
- 开始：2026-11-20 21:30；最后活跃：2026-11-20 21:50；可见消息 6 条
- 工作目录：`/Users/demo/work/blog-site`
- 存储：`.claude/projects/<目录>/<ID>.jsonl`，标题取第一条用户消息
- 关键事实：
  1. 标签页为什么不在 sitemap？ → filter 写成了 `!page.includes('/tags/')`，误伤标签页
  2. 修复后 URL 数量？ → `从 86 个 URL 增加到 129 个`
  3. 标签页的 changefreq 和 priority？ → `changefreq 设 weekly、priority 0.4`

### 16. [codex] HEIC 照片读不出 EXIF

- 平台：Codex；ID：`019aa3f1-6d08-7b39-a1c7-4e9f2b5d8c06`；读取：`agent-sessions read codex:019aa3f1-6d08-7b39-a1c7-4e9f2b5d8c06`
- 开始：2026-11-21 13:10；最后活跃：2026-11-21 13:30；可见消息 6 条
- 工作目录：`/Users/demo/work/photo-sorter`
- 存储：state_5.sqlite + thread_history_1.sqlite 分页历史（另有 rollout）
- 关键事实：
  1. 加了什么依赖？ → `pillow-heif`（固定 `0.18.0`），启动时调用 `register_heif_opener()`
  2. 拍摄时间的回退顺序？ → `DateTimeOriginal → DateTimeDigitized → 文件修改时间 mtime`
  3. 跑图库的结果？ → 共 `3,214 张` HEIC，`16 张回退到 mtime`

### 17. [dsh] restic 备份策略

- 平台：DSH；ID：`session-2e9c5b71-d8a0-4f36-9b17-c40e8a6f2d55`；读取：`agent-sessions read dsh:session-2e9c5b71-d8a0-4f36-9b17-c40e8a6f2d55`
- 开始：2026-11-22 15:30；最后活跃：2026-11-22 15:50；可见消息 6 条
- 工作目录：`/Users/demo/work/infra-notes`
- 存储：`.dsh/sessions/<目录>/<ID>/session.v4.jsonl.zstd`
- 关键事实：
  1. 保留策略？ → `--keep-daily 7 --keep-weekly 4 --keep-monthly 6`
  2. 每天几点备份？ → `03:30`（`RandomizedDelaySec=10m`）
  3. 多久校验一次，怎么校验？ → `每月第一个周日`跑 `restic check --read-data-subset=5%`

### 18. [trae] 部署到树莓派

- 平台：TRAE；ID：`01a9f0c7-6d28-7b45-9e81-2a4f7c3d5e06`；读取：`agent-sessions read trae:01a9f0c7-6d28-7b45-9e81-2a4f7c3d5e06`
- 开始：2026-11-23 11:00；最后活跃：2026-11-23 11:20；可见消息 6 条
- 工作目录：`/Users/demo/work/weather-bot`
- 存储：state_5.sqlite + thread_history_1.sqlite
- 关键事实：
  1. systemd 单元文件和重启策略？ → `/etc/systemd/system/weather-bot.service`，`Restart=on-failure`，`RestartSec=10`
  2. 日志大小限制？ → `SystemMaxUse=200M`
  3. 断网问题怎么处理的？ → `After=network-online.target` 和 `Wants=network-online.target`

### 19. [codex] Postgres 15 升级到 16

- 平台：Codex；ID：`019ab6c4-0e93-7d25-b8f1-6a2c4e7d9b31`；读取：`agent-sessions read codex:019ab6c4-0e93-7d25-b8f1-6a2c4e7d9b31`
- 开始：2026-11-24 21:00；最后活跃：2026-11-24 21:51；可见消息 18 条
- 工作目录：`/Users/demo/work/infra-notes`
- 存储：state_5.sqlite + thread_history_1.sqlite 分页历史（另有 rollout）
- 关键事实：
  1. 实际停机多久？（在第 9 条消息，默认首尾采样看不到） → `4 分 12 秒`
  2. pg_upgrade --check 报缺哪个库，怎么解决？ → 缺 `pg_trgm`；安装 `postgresql-16-contrib`
  3. 升级后慢查询怎么恢复的？ → `vacuumdb --all --analyze-in-stages`，`从 1.9 秒回到 45 毫秒`
  4. 步骤记在哪个文件？ → `infra-notes/postgres/upgrade-15-to-16.md`

### 20. [claude-code] IndexedDB 存储方案

- 平台：Claude Code；ID：`c0ffee12-5a8b-4e3f-9d26-1b7c4e0a8f93`；读取：`agent-sessions read claude-code:c0ffee12-5a8b-4e3f-9d26-1b7c4e0a8f93`
- 开始：2026-11-25 20:40；最后活跃：2026-11-25 21:00；可见消息 6 条
- 工作目录：`/Users/demo/work/garden-planner`
- 存储：`.claude/projects/<目录>/<ID>.jsonl`，带 custom-title 记录
- 关键事实：
  1. 用什么库，版本号从几开始？ → `Dexie 4`，`数据库版本号从 3 开始`
  2. 旧数据迁移后怎么处理？ → `'gp-state-v2'` 改名为 `'gp-state-v2-migrated' 保留 30 天`
  3. 单测覆盖哪三种情况？ → `空数据、旧数据 1200 条、迁移中断后重试`

### 21. [codex] 数据库连接池调优

- 平台：Codex；ID：`019ac2d8-5a1e-7c64-9e03-1b7f5d2a8e49`；读取：`agent-sessions read codex:019ac2d8-5a1e-7c64-9e03-1b7f5d2a8e49`
- 开始：2026-11-26 10:30；最后活跃：2026-11-26 10:50；可见消息 6 条
- 工作目录：`/Users/demo/work/harbor-shop`
- 存储：state_5.sqlite + thread_history_1.sqlite 分页历史（另有 rollout）
- 关键事实：
  1. 连接池 max 怎么调的？ → 从默认 `10` 调到 `40`
  2. 调整后 p99？ → `从 820 毫秒降到 140 毫秒`
  3. 用户推迟了什么？ → `PgBouncer 下个迭代再上`

### 22. [agy] 按拍摄地点分文件夹

- 平台：AgY；ID：`a1f6d3b8-2c95-4e07-8b41-6e0a9c5d3f27`；读取：`agent-sessions read agy:a1f6d3b8-2c95-4e07-8b41-6e0a9c5d3f27`
- 开始：2026-11-26 15:45；最后活跃：2026-11-26 16:05；可见消息 6 条
- 工作目录：`/Users/demo/work/photo-sorter`
- 存储：桌面端 `.gemini/antigravity`，conversation_summaries.db + brain transcript
- 关键事实：
  1. 用什么数据做离线逆地理编码？ → GeoNames 的 `cities1000` 数据集，`KD 树`找最近城市，`超过 50 公里`归到“野外”
  2. 文件夹格式？没有 GPS 怎么办？ → `{year}/{city}`；无 GPS 放 `{year}/_no_gps`
  3. 多少张带 GPS？ → `2,870 张带 GPS`

### 23. [dsh] 四舍五入规则

- 平台：DSH；ID：`session-9b4d2f60-6e8c-4a71-8d35-a1f7c0b3e926`；读取：`agent-sessions read dsh:session-9b4d2f60-6e8c-4a71-8d35-a1f7c0b3e926`
- 开始：2026-11-27 11:15；最后活跃：2026-11-27 11:35；可见消息 6 条
- 工作目录：`/Users/demo/work/ledger-cli`
- 存储：`.dsh/sessions/<目录>/<ID>/session.v4.jsonl.zstd`
- 关键事实：
  1. 原来的舍入方式？ → 银行家舍入（`MidpointNearestEven`）
  2. 用户的决定？ → 改成四舍五入 `MidpointAwayFromZero`，只改展示层，`内部存储仍保留 4 位小数`
  3. 新增的配置项？ → config.toml 里 `rounding = "half-up"`，可选 `"half-even"`

### 24. [claude-code] 无障碍检查

- 平台：Claude Code；ID：`c0ffee34-9d1e-4b72-8a05-3e6f2c8b1d47`；读取：`agent-sessions read claude-code:c0ffee34-9d1e-4b72-8a05-3e6f2c8b1d47`
- 开始：2026-11-28 16:05；最后活跃：2026-11-28 16:25；可见消息 6 条
- 工作目录：`/Users/demo/work/garden-planner`
- 存储：`.claude/projects/<目录>/<ID>.jsonl`，带 custom-title 记录
- 关键事实：
  1. 第一次扫出多少问题？ → `共 23 个问题`
  2. 文字颜色改成什么，对比度多少？ → `#2f6b3a`，`对比度 4.8:1`
  3. 剩下的问题记在哪？ → 剩 2 个（第三方日期选择器），记到 `docs/a11y-todo.md`

### 25. [agy] 图片懒加载

- 平台：AgY；ID：`c5e0a7d2-9b38-4f61-a2d7-5f8c1e4b6a09`；读取：`agent-sessions read agy:c5e0a7d2-9b38-4f61-a2d7-5f8c1e4b6a09`
- 开始：2026-11-29 11:40；最后活跃：2026-11-29 11:52；可见消息 4 条
- 工作目录：`/Users/demo/work/blog-site`
- 存储：CLI `.gemini/antigravity-cli`，conversation_summaries.db + brain transcript
- 关键事实：
  1. LCP 变化？ → `LCP 从 3.1 秒降到 1.4 秒`
  2. 首屏大图怎么处理？ → 不懒加载，加 `fetchpriority="high"`
  3. 性能分变化？ → `性能分 71 → 96`

### 26. [codex] 置换表大小怎么定

- 平台：Codex；ID：`019ad5a3-9c27-7e81-a4d6-3f0b8e1c5a92`；读取：`agent-sessions read codex:019ad5a3-9c27-7e81-a4d6-3f0b8e1c5a92`
- 开始：2026-11-29 20:15；最后活跃：2026-11-29 20:35；可见消息 6 条
- 工作目录：`/Users/demo/work/chess-engine`
- 存储：state_5.sqlite + 只有 rollout JSONL（旧格式，history_mode=legacy）
- 关键事实：
  1. 条目大小和默认容量？ → 每个条目 `16 bytes`，默认 `256 MB`
  2. 替换策略？ → 两桶：`一个按深度优先替换，一个总是替换`
  3. 对战测试结果？ → `400 局（10+0.1 秒）`，`+40 Elo`

### 27. [trae] 发布 v0.4.2

- 平台：TRAE；ID：`01aa1e85-0b39-7c63-a7d4-8f2e6b1c9d70`；读取：`agent-sessions read trae:01aa1e85-0b39-7c63-a7d4-8f2e6b1c9d70`
- 开始：2026-11-30 14:30；最后活跃：2026-11-30 14:50；可见消息 6 条
- 工作目录：`/Users/demo/work/ledger-cli`
- 存储：state_5.sqlite + 只有 rollout JSONL
- 关键事实：
  1. CHANGELOG 里写了哪两项新功能？ → `新增 --encoding 参数、四舍五入方式可配置`（分别来自 DSH 的两个会话）
  2. 构建了哪三个包？ → `macOS arm64、macOS x86_64、Linux x86_64`
  3. Homebrew 安装命令？ → `brew install demo/tap/ledger-cli`

### 28. [claude-code] photo-sorter 想加重复照片检测，连拍的那种也算重复。阈值怎么定？

- 平台：Claude Code；ID：`5e1b7d39-4a62-4f08-b3c9-8d0e2a6f1c75`；读取：`agent-sessions read claude-code:5e1b7d39-4a62-4f08-b3c9-8d0e2a6f1c75`
- 开始：2026-12-01 10:50；最后活跃：2026-12-01 11:10；可见消息 6 条
- 工作目录：`/Users/demo/work/photo-sorter`
- 存储：`.claude/projects/<目录>/<ID>.jsonl`，标题取第一条用户消息
- 关键事实：
  1. 用什么算法，阈值多少？ → `phash`，`阈值定为 6`
  2. 全库结果？ → `12,480 张`照片找到 `731 组重复`
  3. 重复照片怎么处理，跑了多久？ → 移到 `_duplicates/` 目录不删除；`6 分 40 秒`

### 29. [dsh] 天气推送时间错乱

- 平台：DSH；ID：`session-7c61e8a4-3f25-4d9b-b0e6-58d2a9f1c437`；读取：`agent-sessions read dsh:session-7c61e8a4-3f25-4d9b-b0e6-58d2a9f1c437`
- 开始：2026-12-02 07:40；最后活跃：2026-12-02 08:00；可见消息 6 条
- 工作目录：`/Users/demo/work/weather-bot`
- 存储：`.dsh/sessions/<目录>/<ID>/session.v4.jsonl.zstd`
- 关键事实：
  1. 为什么下午 3 点才推送？ → 服务器时区是 UTC，`0 7 * * *` 对应`北京时间 15:00`
  2. 怎么修的，改服务器时区了吗？ → 没改；CronTrigger 显式传 `timezone=ZoneInfo("Asia/Shanghai")`
  3. 新增的单测叫什么？ → `test_schedule_tz`

### 30. [agy] tmux 配置迁移

- 平台：AgY；ID：`f4b9e1c6-3d70-4a85-9c2e-7b1d8f0a5e36`；读取：`agent-sessions read agy:f4b9e1c6-3d70-4a85-9c2e-7b1d8f0a5e36`
- 开始：2026-12-02 22:30；最后活跃：2026-12-02 22:50；可见消息 6 条
- 工作目录：`/Users/demo/work/dotfiles`
- 存储：CLI `.gemini/antigravity-cli`，conversation_summaries.db + brain transcript
- 关键事实：
  1. 前缀键？ → `前缀改为 C-a`
  2. 自动保存间隔？ → `continuum 自动保存间隔 15 分钟`
  3. 复制到剪贴板用什么？状态栏刷新间隔？ → `y 复制到系统剪贴板（pbcopy）`；`刷新间隔 5 秒`

### 31. [codex] 天气接口 429 限流

- 平台：Codex；ID：`019ae8f6-2b54-7a17-8c39-7d1e4a6b0f85`；读取：`agent-sessions read codex:019ae8f6-2b54-7a17-8c39-7d1e4a6b0f85`
- 开始：2026-12-03 09:20；最后活跃：2026-12-03 09:40；可见消息 6 条
- 工作目录：`/Users/demo/work/weather-bot`
- 存储：state_5.sqlite + 只有 rollout JSONL（旧格式，history_mode=legacy）
- 关键事实：
  1. wxapi 免费档的限额？ → `每分钟 60 次`
  2. 缓存和限速参数？ → 按城市`缓存 10 分钟`，令牌桶`限速 50 次/分钟`，退避`最多 64 秒`
  3. 早高峰调用量变化？ → `从 312 次降到 41 次`

### 32. [trae] Nginx 证书自动续期

- 平台：TRAE；ID：`01aa3b19-7e46-7d82-b5f0-4c8d2e7a1b63`；读取：`agent-sessions read trae:01aa3b19-7e46-7d82-b5f0-4c8d2e7a1b63`
- 开始：2026-12-04 10:00；最后活跃：2026-12-04 10:20；可见消息 6 条
- 工作目录：`/Users/demo/work/infra-notes`
- 存储：state_5.sqlite + 只有 rollout JSONL
- 关键事实：
  1. 上次证书问题的根因？ → 续期后 `nginx 没有 reload`
  2. 加的 hook？ → `deploy_hook = systemctl reload nginx`
  3. 提醒规则和证书到期日？ → `剩余不足 14 天`发通知；到期日 `2027-02-18`

### 33. [claude-code] dotfiles 里的 git 配置太乱了，帮我整理常用别名。

- 平台：Claude Code；ID：`e8c4a2f0-1b97-4d53-a6e8-0f3d7b5c9a21`；读取：`agent-sessions read claude-code:e8c4a2f0-1b97-4d53-a6e8-0f3d7b5c9a21`
- 开始：2026-12-04 17:25；最后活跃：2026-12-04 17:45；可见消息 6 条
- 工作目录：`/Users/demo/work/dotfiles`
- 存储：`.claude/projects/<目录>/<ID>.jsonl`，标题取第一条用户消息
- 关键事实：
  1. lg 别名的完整命令？ → `log --graph --oneline --decorate -20`
  2. undo 别名？ → `reset --soft HEAD~1`
  3. 冲突样式和提交模板路径？ → `zdiff3`；`~/.config/git/commit-template.txt`

### 34. [trae] 天气卡片导出加 --encode 参数

- 平台：TRAE；ID：`01aa4f02-9c31-7e57-a8b6-1d0c5e9f2a84`；读取：`agent-sessions read trae:01aa4f02-9c31-7e57-a8b6-1d0c5e9f2a84`
- 开始：2026-12-05 09:20；最后活跃：2026-12-05 09:44；可见消息 6 条
- 工作目录：`/Users/demo/work/weather-bot`
- 存储：state_5.sqlite + thread_history_1.sqlite
- 关键事实：
  1. --encode 的可选值、默认值和质量？ → `--encode <png|webp|jpeg>`，`默认改为 webp，质量 85`
  2. 同一张卡片 PNG 和 webp 各多大？ → PNG `一张 380 KB`，`webp 是 96 KB`
  3. 按群配置用哪个字段，优先级怎样？ → `card_format 字段优先于命令行默认值`；`--encode 显式传入时又优先于 card_format`

### 35. [codex] 监控录像转码：--encoder 怎么选

- 平台：Codex；ID：`019af3b7-5e60-7c18-9d42-8b1e0f6a3c27`；读取：`agent-sessions read codex:019af3b7-5e60-7c18-9d42-8b1e0f6a3c27`
- 开始：2026-12-05 20:30；最后活跃：2026-12-05 20:54；可见消息 6 条
- 工作目录：`/Users/demo/work/infra-notes`
- 存储：state_5.sqlite + thread_history_1.sqlite 分页历史（另有 rollout）
- 关键事实：
  1. 默认用哪个 --encoder，码率上限多少？ → `默认 --encoder hevc_videotoolbox，码率上限 2500k`
  2. 1 小时样例两种方式的耗时和体积？ → `hevc_videotoolbox 用时 3 分 10 秒、输出 1.9 GB`；`libx265 preset medium 用时 41 分钟、输出 1.48 GB`
  3. 删原文件前做什么检查？定时任务几点开始？ → `校验时长误差在 1 秒内`；`每天 01:15 开始`
