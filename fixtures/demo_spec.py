"""Fictional sessions for fixtures/demo-home. Everything here is made up: people, projects, numbers.

One developer ("demo") with ten hobby projects under /Users/demo/work, using five agent clients.
Each session lists messages as (role, text); role "note" is assistant progress (stored as commentary
where the platform has it, otherwise as a tool call that `read` does not show).

In `facts`, the text inside backticks must appear verbatim in the session; build_demo_home.py checks it.
"""

W = "/Users/demo/work/"


def S(platform, sid, cwd, title, start, messages, facts, **extra):
    return dict(platform=platform, id=sid, cwd=W + cwd, title=title, start=start, messages=messages, facts=facts, **extra)


def planting_doc():
    """A deliberately long design answer (> 4000 characters) so `read` truncates it and offers a continuation."""
    # name, indoor weeks before last frost (0 = sow directly), transplant offset in weeks, spacing cm, days to harvest, note
    crops = [
        ("番茄", 6, 1, 50, 70, "发芽需要 25℃ 左右，移栽后搭支架，适合与罗勒间作"), ("辣椒", 8, 2, 40, 80, "发芽慢，育苗最早开始"),
        ("茄子", 8, 2, 50, 75, "怕冷，夜温低于 12℃ 不移栽"), ("黄瓜", 3, 1, 40, 55, "可直播也可穴盘育苗，需要攀爬网"),
        ("西葫芦", 3, 1, 90, 50, "一棵占地约 1 平方米"), ("南瓜", 3, 2, 120, 100, "藤蔓长，放在苗床边缘"),
        ("生菜", 6, -2, 25, 45, "耐寒，终霜前就能移栽"), ("菠菜", 0, -4, 10, 40, "春秋两季直播"),
        ("小白菜", 0, -3, 15, 30, "直播，30 天左右可收"), ("胡萝卜", 0, -2, 5, 75, "只能直播，不耐移栽"),
        ("萝卜", 0, -3, 10, 50, "直播，出苗后及时间苗"), ("豌豆", 0, -6, 8, 60, "最耐寒，可以最早下种"),
        ("四季豆", 0, 1, 15, 55, "怕霜，终霜后直播"), ("毛豆", 0, 2, 20, 85, "地温 15℃ 以上播种"),
        ("玉米", 0, 2, 30, 90, "成片种植利于授粉"), ("罗勒", 6, 2, 25, 60, "怕冷，和番茄间作"),
        ("香菜", 0, -2, 10, 45, "天热容易抽薹"), ("葱", 10, -4, 10, 100, "育苗期长"),
        ("韭菜", 8, -2, 15, 120, "多年生，单独划一块"), ("草莓", 0, -4, 30, 90, "买苗移栽，秋季也可以种"),
        ("向日葵", 0, 1, 45, 80, "直播，注意防鸟"), ("百日草", 6, 1, 30, 70, "花期长，可做切花"),
        ("薄荷", 0, -2, 30, 60, "繁殖快，建议盆栽隔离"), ("土豆", 0, -3, 30, 100, "种薯切块晾一天再种"),
        ("洋葱", 10, -4, 10, 110, "选短日照品种"), ("大蒜", 0, -8, 12, 240, "秋种春收，规则里单独标记"),
        ("芹菜", 10, 1, 25, 100, "苗期长，保持土壤湿润"), ("西兰花", 6, -2, 45, 70, "怕热，春季要早"),
        ("卷心菜", 6, -3, 45, 80, "注意菜青虫"), ("甜菜", 0, -2, 10, 60, "一颗种球会长出多棵苗"),
        ("秋葵", 4, 3, 40, 60, "最怕冷，最晚移栽"), ("苦瓜", 4, 2, 60, 75, "种子先泡水一夜"),
        ("丝瓜", 4, 2, 60, 80, "需要高架"), ("空心菜", 0, 2, 15, 30, "可以多次采收"),
        ("紫苏", 6, 1, 30, 60, "自播能力强"), ("迷迭香", 10, 2, 50, 180, "多年生，耐旱"),
        ("芝麻菜", 0, -3, 10, 35, "长得快，适合补空位"), ("莴笋", 6, -2, 30, 70, "茎粗了就收，避免空心"),
        ("茼蒿", 0, -2, 10, 40, "可以掐尖多次收"), ("樱桃萝卜", 0, -4, 5, 28, "最快的作物之一，适合新手"),
        ("冬瓜", 4, 2, 120, 110, "占地大，最好落地爬"), ("甜瓜", 4, 2, 80, 85, "坐果后控水提高甜度"),
        ("西瓜", 4, 2, 100, 90, "需要充足日照"), ("红薯", 0, 3, 40, 120, "用薯苗扦插"),
        ("花生", 0, 2, 25, 130, "沙质土更好"), ("万寿菊", 6, 1, 30, 60, "种在菜畦边可以驱虫"),
        ("牛至", 8, 1, 30, 90, "多年生香草"), ("百里香", 10, 1, 25, 90, "耐旱，少浇水"),
    ]
    rows = []
    for name, indoor, transplant, spacing, harvest, note in crops:
        start = f"终霜日前 {indoor} 周室内育苗" if indoor else "不育苗"
        move = (f"终霜日后 {transplant} 周移栽或直播" if transplant > 0 else
                f"终霜日前 {-transplant} 周移栽或直播" if transplant < 0 else "终霜日当周直播")
        rows.append(f"- {name}：{start}；{move}。株距 {spacing} 厘米，约 {harvest} 天开始采收。{note}。")
    return "\n".join([
        "种植日历设计稿（v1）",
        "",
        "一、核心思路",
        "种植时间以“终霜日”为锚点倒推：大多数蔬菜的育苗、移栽、直播时间都可以写成“终霜日前/后 N 周”。用户只需要确定所在地区的终霜日，日历就能自动排出全年计划。默认终霜日取 4 月 5 日，适合大部分温带城市；用户可以在设置里手动修改。",
        "",
        "二、气候分区",
        "第一版只做 3 个分区，避免一开始就引入复杂的气象数据：A 区终霜 3 月 20 日，B 区 4 月 5 日，C 区 4 月 25 日。新用户首次打开时按 B 区展示，并提示去设置里选择分区。",
        "",
        "三、作物规则表",
        f"规则以周为单位，“前”表示终霜日之前，“后”表示之后。第一批内置 {len(crops)} 种作物：",
        *rows,
        "",
        "四、计算方式",
        "每种作物有两个时间点：室内育苗开始日（可为空）和移栽/直播日。计算公式是 终霜日 + 偏移周数 × 7 天，结果对齐到所在周的周一。如果同一苗床在同一周有多个任务，日历按作物名排序显示，不做合并。秋季种植第一版不做，只在规则表里预留 autumnOffset 字段；大蒜这类秋种作物先用固定日期表示。",
        "",
        "五、提醒",
        "每个任务提前 3 天提醒一次，当天早上 8 点再提醒一次。提醒只在本地生成，不需要服务器。用户关闭提醒后，日历上的任务仍然保留。连续三次推迟的任务会在列表顶部标黄，提示用户确认是否还要种。",
        "",
        "六、数据模型",
        "Crop { id, name, indoorWeeks, transplantWeeks, spacingCm, daysToHarvest, note }；Zone { id, name, lastFrost }；Task { id, cropId, bedId, kind, date, done }。lastFrost 用 “MM-DD” 字符串保存，跨年计算时再补年份，避免时区换算出错。作物规则表随应用发布，用户自定义作物单独存一张表，升级时不覆盖。",
        "",
        "七、界面",
        "日历视图按周展示，每周一行，行内按苗床分列。任务卡片颜色区分育苗（浅蓝）、移栽（绿色）、直播（棕色）。点开卡片可以标记完成、推迟一周或删除。移动端只显示列表视图，按日期分组。空状态给出“从模板开始”的入口，模板包含阳台、小院子、社区菜园三种。",
        "",
        "八、暂不做的内容",
        "1）根据实时天气调整日期；2）多年轮作建议；3）病虫害提醒；4）社区分享；5）按经纬度自动判断分区。以上都放到第二版之后再评估。",
        "",
        "九、风险",
        "终霜日只是统计意义上的日期，倒春寒年份会偏晚。日历在终霜日前后两周的移栽任务上加一个小提示：“留意天气预报，夜温低于 5℃ 时推迟”。另外，室内育苗依赖补光条件，没有补光灯的用户育苗周数可能要多加一周，设置里提供一个全局偏移开关。",
        "",
        "十、常见问题",
        "问：我在南方，没有霜冻怎么办？答：把终霜日设成 1 月 1 日，规则表里怕冷的作物仍按温度提示处理。问：同一种作物想分批种怎么办？答：在任务卡片上选择“再种一批”，默认间隔 2 周。问：苗床大小怎么填？答：按长和宽填写厘米数，株距用来估算可种棵数。问：规则表里没有我想种的作物？答：在“自定义作物”里填育苗周数、移栽偏移和株距，保存后和内置作物一样参与排期。问：换了城市怎么办？答：在设置里重新选分区，未完成的任务按新终霜日重排，已完成的保持原样。问：能导出吗？答：第一版支持导出 iCalendar 文件，方便导入手机日历。",
        "",
        "十一、验收标准",
        "B 区默认数据下，番茄的室内育苗日应显示为 2 月 22 日所在周，移栽日为 4 月 12 日所在周；把终霜日改成 4 月 25 日后，所有任务整体后移，且已完成的任务不受影响。",
    ])


SESSIONS = [
    # ------------------------------------------------------------------ DSH (7)
    S("dsh", "session-5d1e0c3a-7b42-4f19-a8d6-2c9e41b07f13", "ledger-cli", "CI 流水线提速", "2026-10-28T14:20:00+08:00", [
        ("user", "ledger-cli 的 GitHub Actions 每次都要跑 14 分钟左右，主要卡在 cargo build。能不能压到 8 分钟以内？"),
        ("note", "读取 .github/workflows/ci.yml"),
        ("assistant", "看了 .github/workflows/ci.yml，fmt、clippy、test 三个 job 各自从零编译依赖。建议：1）用 Swatinem/rust-cache 缓存 ~/.cargo 和 target；2）开 sccache，设置 RUSTC_WRAPPER=sccache；3）把 clippy 和 test 合并成一个 job，共享编译产物。"),
        ("user", "先上 rust-cache 和 sccache，job 合并下周再说。"),
        ("assistant", "已改好 ci.yml：加了 Swatinem/rust-cache@v2，设置 SCCACHE_GHA_ENABLED=true 和 RUSTC_WRAPPER=sccache。第一次冷启动 13 分 40 秒，第二次命中缓存后 6 分 05 秒。"),
        ("user", "6 分钟可以。缓存 key 用什么？"),
        ("assistant", "key 用 Cargo.lock 的哈希加 rustc 版本：${{ runner.os }}-cargo-${{ hashFiles('Cargo.lock') }}-rustc-1.83。Cargo.lock 一变就重新建缓存。"),
    ], [
        ("CI 耗时从多少降到多少？", "从约 14 分钟降到 `6 分 05 秒`（命中缓存后）"),
        ("用了哪两种缓存手段？", "`Swatinem/rust-cache@v2` 和 sccache（`RUSTC_WRAPPER=sccache`）"),
        ("用户决定推迟做什么？", "把 clippy 和 test 合并成一个 job（`job 合并下周再说`）"),
    ]),
    S("dsh", "session-8a3f6e21-0c5d-4b7e-9f42-6d1a8c3e5b90", "ledger-cli", "CSV 导入乱码修复", "2026-11-10T20:05:00+08:00", [
        ("user", "用户从网银导出的 CSV 导入 ledger-cli 后中文全是乱码，比如“餐饮”变成一串怪字。"),
        ("assistant", "文件是 GBK 编码，代码里直接按 UTF-8 读。可以用 encoding_rs 解码：先探测 BOM，没有 BOM 时尝试 UTF-8，失败再回退 GBK。"),
        ("user", "自动探测可能误判，我更想让用户显式指定。"),
        ("assistant", "那就加参数 --encoding <utf-8|gbk>，默认 utf-8。用法：ledger import bank.csv --encoding gbk，内部用 encoding_rs::GBK 解码。UTF-8 解码失败时报错并提示可以加 --encoding gbk。"),
        ("user", "好，测试样本放哪？"),
        ("assistant", "放 tests/fixtures/gbk_sample.csv，3 行数据，断言第二行分类为“餐饮”、金额为 -38.50。"),
    ], [
        ("乱码的原因？", "文件是 `GBK 编码`，代码按 UTF-8 读"),
        ("最终方案是自动探测编码吗？", "不是，用户要求显式指定：加参数 `--encoding <utf-8|gbk>`，默认 utf-8"),
        ("测试样本的路径和断言？", "`tests/fixtures/gbk_sample.csv`，第二行金额 `-38.50`"),
    ]),
    S("dsh", "session-c3b8d407-91e6-4a2f-b5c0-3e7f9d18a264", "chess-engine", "perft 结果不对", "2026-11-14T22:40:00+08:00", [
        ("user", "初始局面 perft(5) 应该是 4865609，我的引擎算出 4865351，少了 258。"),
        ("note", "运行 ./engine perft 5 divide"),
        ("assistant", "用 divide 逐个着法和参考值对比，差异都出现在车被吃掉之后的分支里。典型原因是车在原始格被吃掉时没有清除对应的易位权。"),
        ("user", "确实，h8 车被吃之后黑方还能短易位。"),
        ("assistant", "修复：make_move 里用 castling_mask[64] 表，每步执行 rights &= mask[from] & mask[to]，目标格是 a1/h1/a8/h8 时自动清除对应易位权。修复后 perft(5)=4865609，perft(6)=119060324 也对上了。"),
        ("user", "性能呢？"),
        ("assistant", "perft(6) 用时 2.8 秒，约 4250 万节点/秒（单线程，不带哈希）。"),
    ], [
        ("perft(5) 少了多少？", "少了 `258`（`4865351` 对比正确值 `4865609`）"),
        ("根因是什么？", "车在原始格被吃掉时`没有清除对应的易位权`"),
        ("修复后 perft(6) 的耗时？", "`2.8 秒`，约 `4250 万节点/秒`"),
    ]),
    S("dsh", "session-f27a90bd-4c13-48e5-a0d9-71b6c5e2f308", "dotfiles", "zsh 启动太慢", "2026-11-18T08:55:00+08:00", [
        ("user", "新开终端要等一秒多，zsh 启动太慢了。"),
        ("assistant", "用 zmodload zsh/zprof 测了一下，总耗时 1.21 秒，其中 nvm.sh 占 0.86 秒，compinit 占 0.18 秒。"),
        ("user", "nvm 我每天都用，不能删。"),
        ("assistant", "改成懒加载：定义 nvm、node、npm、npx 四个占位函数，第一次调用时才 source nvm.sh。compinit 加 -C 跳过安全检查，每天只重建一次 .zcompdump。"),
        ("user", "改完多快？"),
        ("assistant", "hyperfine 'zsh -i -c exit' 测 10 次，平均 182 毫秒，从 1.21 秒降到 0.18 秒左右。"),
    ], [
        ("最大的耗时项？", "`nvm.sh 占 0.86 秒`（总耗时 1.21 秒）"),
        ("用户不接受什么方案，最后怎么做的？", "不能删 nvm；改成懒加载（`nvm、node、npm、npx 四个占位函数`），compinit 加 `-C`"),
        ("优化后启动时间？", "平均 `182 毫秒`"),
    ]),
    S("dsh", "session-2e9c5b71-d8a0-4f36-9b17-c40e8a6f2d55", "infra-notes", "restic 备份策略", "2026-11-22T15:30:00+08:00", [
        ("user", "家里服务器想用 restic 每天备份到 NAS，保留策略怎么定？"),
        ("assistant", "建议 restic forget --keep-daily 7 --keep-weekly 4 --keep-monthly 6 --prune。仓库放 NAS 的 /volume1/backup/restic，用 sftp 后端。"),
        ("user", "每天几点跑？白天会影响看片。"),
        ("assistant", "用 systemd timer：OnCalendar=*-*-* 03:30:00，RandomizedDelaySec=10m。备份前先 pg_dump 导出数据库到 /srv/dumps。"),
        ("user", "密码放哪？"),
        ("assistant", "放 /root/.config/restic/password，权限 600，用 RESTIC_PASSWORD_FILE 指过去。每月第一个周日跑一次 restic check --read-data-subset=5%。"),
    ], [
        ("保留策略？", "`--keep-daily 7 --keep-weekly 4 --keep-monthly 6`"),
        ("每天几点备份？", "`03:30`（`RandomizedDelaySec=10m`）"),
        ("多久校验一次，怎么校验？", "`每月第一个周日`跑 `restic check --read-data-subset=5%`"),
    ]),
    S("dsh", "session-9b4d2f60-6e8c-4a71-8d35-a1f7c0b3e926", "ledger-cli", "四舍五入规则", "2026-11-27T11:15:00+08:00", [
        ("user", "报表里 2.345 显示成 2.34，用户觉得应该是 2.35。"),
        ("assistant", "rust_decimal 的 round_dp 默认是银行家舍入（MidpointNearestEven），2.345 会变成 2.34。会计软件常用这种方式，能减少累计偏差。"),
        ("user", "我们是个人记账，用户更习惯四舍五入，就改成四舍五入吧。"),
        ("assistant", "改为 round_dp_with_strategy(2, RoundingStrategy::MidpointAwayFromZero)，2.345 → 2.35，-2.345 → -2.35。只在展示层改，内部存储仍保留 4 位小数。"),
        ("user", "加个配置项吧，万一有人要银行家舍入。"),
        ("assistant", "加了 config.toml 的 rounding = \"half-up\"，可选 \"half-even\"，默认 half-up。"),
    ], [
        ("原来的舍入方式？", "银行家舍入（`MidpointNearestEven`）"),
        ("用户的决定？", "改成四舍五入 `MidpointAwayFromZero`，只改展示层，`内部存储仍保留 4 位小数`"),
        ("新增的配置项？", "config.toml 里 `rounding = \"half-up\"`，可选 `\"half-even\"`"),
    ]),
    S("dsh", "session-7c61e8a4-3f25-4d9b-b0e6-58d2a9f1c437", "weather-bot", "天气推送时间错乱", "2026-12-02T07:40:00+08:00", [
        ("user", "设置的是每天早上 7 点推送天气，结果下午 3 点才发。"),
        ("assistant", "服务器时区是 UTC，cron 表达式 0 7 * * * 按 UTC 执行，对应北京时间 15:00。"),
        ("user", "不想改服务器时区，别的服务也在上面。"),
        ("assistant", "APScheduler 的 CronTrigger 显式传 timezone=ZoneInfo(\"Asia/Shanghai\")。推送文案里的日期也改用 datetime.now(ZoneInfo(\"Asia/Shanghai\"))，之前跨日时显示的是前一天。"),
        ("user", "怎么验证？"),
        ("assistant", "加了单测 test_schedule_tz：把时钟固定在 2026-12-01T23:00:00Z，断言下一次触发是 2026-12-02 07:00 +08:00。"),
    ], [
        ("为什么下午 3 点才推送？", "服务器时区是 UTC，`0 7 * * *` 对应`北京时间 15:00`"),
        ("怎么修的，改服务器时区了吗？", "没改；CronTrigger 显式传 `timezone=ZoneInfo(\"Asia/Shanghai\")`"),
        ("新增的单测叫什么？", "`test_schedule_tz`"),
    ]),

    # ------------------------------------------------------------------ Codex (8, one more at the end)
    S("codex", "019a7c3e-1f20-7a41-8c55-2b9d0e6f7a10", "harbor-shop", "商品详情缓存击穿排查", "2026-11-12T10:05:00+08:00", [
        ("user", "harbor-shop 大促预热时商品详情接口 /api/products/:id 突然很慢，数据库 CPU 冲到 95%。"),
        ("note", "我先看下缓存层代码和慢查询日志。"),
        ("assistant", "原因是热门商品的缓存 key 同时过期，大量请求穿透到 PostgreSQL，是典型的缓存击穿。product:detail:{id} 的 TTL 都是固定 300 秒，又是同一批预热写入，所以一起失效。"),
        ("user", "怎么改，先求稳。"),
        ("assistant", "两步：1）重建缓存时加互斥锁 SET lock:product:{id} 1 NX PX 3000，拿不到锁的请求等 50ms 再读缓存；2）TTL 改成 300 秒加 0~60 秒随机抖动，避免同时过期。"),
        ("user", "上线后效果？"),
        ("assistant", "压测 2000 QPS 下数据库 CPU 从 95% 降到 31%，接口 p99 从 2.4 秒降到 180 毫秒。"),
    ], [
        ("重建缓存时加锁的命令？", "`SET lock:product:{id} 1 NX PX 3000`"),
        ("TTL 怎么调整的？", "`300 秒加 0~60 秒随机抖动`"),
        ("上线效果？", "数据库 CPU `从 95% 降到 31%`，p99 `从 2.4 秒降到 180 毫秒`"),
    ], storage="paginated"),
    S("codex", "019a8b52-4c7d-7e13-9a60-5f2c1d8e3b47", "harbor-shop", "PayLite 支付回调验签失败", "2026-11-15T16:20:00+08:00", [
        ("user", "PayLite 的支付回调全部验签失败，订单一直停在待支付。"),
        ("note", "查看 webhook 路由和中间件顺序。"),
        ("assistant", "验签用的是 express.json() 解析后再 JSON.stringify 的字符串，字段顺序和空格都变了，HMAC 对不上。PayLite 要求对原始请求体计算 HMAC-SHA256。"),
        ("user", "怎么拿原始 body？"),
        ("assistant", "给 /webhooks/paylite 单独挂 express.raw({ type: 'application/json' })，放在全局 express.json() 之前；用 req.body（Buffer）和 X-PayLite-Signature 头比对，比较用 crypto.timingSafeEqual。"),
        ("user", "时间戳要校验吗？"),
        ("assistant", "要，X-PayLite-Timestamp 和服务器时间相差超过 300 秒直接拒绝，返回 400。修复后补发的 37 笔回调全部处理成功。"),
    ], [
        ("验签失败的根因？", "用 `express.json() 解析后再 JSON.stringify` 的字符串验签，而不是原始请求体"),
        ("签名放在哪个请求头，怎么比较？", "`X-PayLite-Signature`，用 `crypto.timingSafeEqual` 比较"),
        ("时间戳窗口和补发结果？", "相差超过 `300 秒`拒绝；补发的 `37 笔`回调全部成功"),
    ], storage="paginated"),
    S("codex", "019a9e07-b2c1-7f58-8d24-0a6e3c9b1f72", "garden-planner", "拖拽排序卡顿", "2026-11-19T19:45:00+08:00", [
        ("user", "植物列表 400 多条时拖拽排序非常卡，Chrome 性能面板只有 18 fps。"),
        ("note", "用 React Profiler 录一次拖拽。"),
        ("assistant", "每次 dragOver 都触发整个列表重渲染，PlantCard 没有 memo，而且每次渲染都新建 onRemove 回调。"),
        ("user", "怎么改？"),
        ("assistant", "1）PlantCard 用 React.memo 包一层，回调用 useCallback；2）列表用 react-window 的 FixedSizeList 虚拟化，行高 72px；3）@dnd-kit 的 sensors 加 activationConstraint distance: 5，避免误触发。改完拖拽稳定在 58 fps。"),
        ("user", "虚拟化后拖到可视区域外还能自动滚动吗？"),
        ("assistant", "可以，用 dnd-kit 的 autoScroll，threshold 设 0.2。已在 400 条和 2000 条数据下测过。"),
    ], [
        ("优化前后的帧率？", "`18 fps` → `58 fps`"),
        ("虚拟列表用的组件和行高？", "react-window 的 `FixedSizeList`，行高 `72px`"),
        ("防误触发的设置？", "`activationConstraint distance: 5`"),
    ], storage="paginated"),
    S("codex", "019aa3f1-6d08-7b39-a1c7-4e9f2b5d8c06", "photo-sorter", "HEIC 照片读不出 EXIF", "2026-11-21T13:10:00+08:00", [
        ("user", "手机导出的 HEIC 照片，photo-sorter 读不到拍摄时间，全被归到“未知日期”。"),
        ("assistant", "Pillow 默认不支持 HEIC。装 pillow-heif（固定 0.18.0），启动时调用 register_heif_opener()，之后 Image.open 就能读 HEIC 和 EXIF。"),
        ("user", "有些照片 EXIF 里根本没有 DateTimeOriginal 怎么办？"),
        ("assistant", "回退顺序：DateTimeOriginal → DateTimeDigitized → 文件修改时间 mtime，并在日志里标记 source=mtime。"),
        ("user", "跑一遍我的图库看看。"),
        ("assistant", "共 3,214 张 HEIC，3,198 张读到 DateTimeOriginal，16 张回退到 mtime，“未知日期”目录清零。"),
    ], [
        ("加了什么依赖？", "`pillow-heif`（固定 `0.18.0`），启动时调用 `register_heif_opener()`"),
        ("拍摄时间的回退顺序？", "`DateTimeOriginal → DateTimeDigitized → 文件修改时间 mtime`"),
        ("跑图库的结果？", "共 `3,214 张` HEIC，`16 张回退到 mtime`"),
    ], storage="paginated"),
    S("codex", "019ab6c4-0e93-7d25-b8f1-6a2c4e7d9b31", "infra-notes", "Postgres 15 升级到 16", "2026-11-24T21:00:00+08:00", [
        ("user", "家里服务器的 PostgreSQL 15 想升级到 16，数据大概 38 GB，有什么方案？"),
        ("assistant", "两种：pg_dumpall 导出再导入，38 GB 大约要停机 40 分钟；pg_upgrade --link 硬链接模式，停机只要几分钟。推荐后者。"),
        ("user", "用 pg_upgrade --link。先做什么？"),
        ("assistant", "先做完整备份：restic 快照，再 pg_dumpall 一份到 /srv/dumps/pg15-final.sql。然后安装 postgresql-16，先不要启动。"),
        ("user", "备份好了，16 也装了。"),
        ("assistant", "跑检查：pg_upgrade --check -b /usr/lib/postgresql/15/bin -B /usr/lib/postgresql/16/bin -d /var/lib/postgresql/15/main -D /var/lib/postgresql/16/main --link。"),
        ("user", "check 报错：Your installation references loadable libraries that are missing from the new installation，列出了 pg_trgm。"),
        ("assistant", "新版本缺 contrib 包。安装 postgresql-16-contrib 之后再跑 check 就通过了。"),
        ("user", "通过了，可以正式跑吗？"),
        ("assistant", "停应用 → systemctl stop postgresql@15-main → 去掉 --check 正式执行。实际停机时间 4 分 12 秒，主要花在 pg_upgrade 拷贝系统表。"),
        ("user", "起来了，但有个查询比之前慢很多。"),
        ("assistant", "pg_upgrade 不迁移统计信息，需要执行 vacuumdb --all --analyze-in-stages。跑完后那条查询从 1.9 秒回到 45 毫秒。"),
        ("user", "旧数据目录什么时候删？"),
        ("assistant", "用了 --link，新旧目录共享数据文件，新集群启动后旧集群就不能再用了。观察一周没问题后执行 ./delete_old_cluster.sh。"),
        ("user", "端口呢？"),
        ("assistant", "新集群默认 5433，把 postgresql.conf 的 port 改成 5432 后重启，应用连接串不用动。"),
        ("user", "好，记一下这次的步骤。"),
        ("assistant", "已写到 infra-notes/postgres/upgrade-15-to-16.md，包含备份、检查、正式升级、重建统计信息和清理五步。"),
    ], [
        ("实际停机多久？（在第 9 条消息，默认首尾采样看不到）", "`4 分 12 秒`"),
        ("pg_upgrade --check 报缺哪个库，怎么解决？", "缺 `pg_trgm`；安装 `postgresql-16-contrib`"),
        ("升级后慢查询怎么恢复的？", "`vacuumdb --all --analyze-in-stages`，`从 1.9 秒回到 45 毫秒`"),
        ("步骤记在哪个文件？", "`infra-notes/postgres/upgrade-15-to-16.md`"),
    ], storage="paginated", gap=3),
    S("codex", "019ac2d8-5a1e-7c64-9e03-1b7f5d2a8e49", "harbor-shop", "数据库连接池调优", "2026-11-26T10:30:00+08:00", [
        ("user", "下单接口高峰期 p99 有 820 毫秒，日志里很多 timeout acquiring connection。"),
        ("assistant", "node-postgres 的 Pool max 还是默认 10，高峰 300 QPS 下连接被占满。数据库 max_connections 是 100，还有余量。"),
        ("user", "直接调大？"),
        ("assistant", "建议 max 调到 40，并在前面加 PgBouncer（transaction 模式），这样应用实例从 2 个扩到 4 个也不会打满 max_connections。idleTimeoutMillis 设 10000。"),
        ("user", "先只调 pool，PgBouncer 下个迭代再上。"),
        ("assistant", "已把 max 改成 40、connectionTimeoutMillis 改成 2000。压测 p99 从 820 毫秒降到 140 毫秒，timeout 日志消失。"),
    ], [
        ("连接池 max 怎么调的？", "从默认 `10` 调到 `40`"),
        ("调整后 p99？", "`从 820 毫秒降到 140 毫秒`"),
        ("用户推迟了什么？", "`PgBouncer 下个迭代再上`"),
    ], storage="paginated"),
    S("codex", "019ad5a3-9c27-7e81-a4d6-3f0b8e1c5a92", "chess-engine", "置换表大小怎么定", "2026-11-29T20:15:00+08:00", [
        ("user", "引擎加置换表，默认开多大？"),
        ("assistant", "每个条目 16 bytes（key 8 bytes，着法、分数、深度、类型共 8 bytes），默认 256 MB，约 1677 万条。UCI 里用 option name Hash 让用户改，范围 1~4096 MB。"),
        ("user", "替换策略呢？"),
        ("assistant", "两桶：一个按深度优先替换，一个总是替换。这样深层结果不会被浅层搜索冲掉。"),
        ("user", "测试效果？"),
        ("assistant", "和无置换表版本对战 400 局（10+0.1 秒），加上哈希着法排序后 +40 Elo（误差 ±18）。"),
    ], [
        ("条目大小和默认容量？", "每个条目 `16 bytes`，默认 `256 MB`"),
        ("替换策略？", "两桶：`一个按深度优先替换，一个总是替换`"),
        ("对战测试结果？", "`400 局（10+0.1 秒）`，`+40 Elo`"),
    ], storage="legacy"),
    S("codex", "019ae8f6-2b54-7a17-8c39-7d1e4a6b0f85", "weather-bot", "天气接口 429 限流", "2026-12-03T09:20:00+08:00", [
        ("user", "早上群里同时有人查天气，wxapi 返回一堆 429。"),
        ("assistant", "免费档每分钟 60 次。机器人每次查询都直接打接口，同一个城市被反复请求。"),
        ("user", "怎么改？"),
        ("assistant", "1）按城市缓存 10 分钟；2）本地令牌桶限速 50 次/分钟，留一点余量；3）遇到 429 指数退避，1、2、4…最多 64 秒，并读取 Retry-After 头。"),
        ("user", "上线了，再看看。"),
        ("assistant", "早高峰 7:30~8:30 的接口调用量从 312 次降到 41 次，429 为 0。"),
    ], [
        ("wxapi 免费档的限额？", "`每分钟 60 次`"),
        ("缓存和限速参数？", "按城市`缓存 10 分钟`，令牌桶`限速 50 次/分钟`，退避`最多 64 秒`"),
        ("早高峰调用量变化？", "`从 312 次降到 41 次`"),
    ], storage="legacy"),

    # ------------------------------------------------------------------ Claude Code (7)
    S("claude-code", "4f8e2a91-6b3d-4c07-9e15-d2a7b0c8f364", "harbor-shop", "商品详情缓存击穿复盘", "2026-11-19T14:00:00+08:00", [
        ("user", "上周用互斥锁加随机 TTL 解决了详情页缓存击穿，但锁等待让少数请求还是要 300 多毫秒。有没有更平滑的办法？"),
        ("assistant", "可以改成逻辑过期：缓存值里存 expire_at，物理上不过期。读到逻辑过期的数据先直接返回旧值，同时用锁触发一个后台刷新任务。"),
        ("user", "旧数据能接受多久？"),
        ("note", "查看 ProductService.getDetail"),
        ("assistant", "商品详情允许 2 分钟内的旧数据，逻辑过期时间设 120 秒；库存不放这个缓存，单独走实时接口。"),
        ("user", "改完数据呢？"),
        ("assistant", "上线 3 天，缓存命中率 97.3%，详情接口 p99 稳定在 95 毫秒，没有再出现锁等待的长尾。"),
    ], [
        ("这次换成了什么方案？", "`逻辑过期`：缓存值里存 `expire_at`，返回旧值并后台刷新"),
        ("逻辑过期时间？库存怎么处理？", "`逻辑过期时间设 120 秒`；`库存不放这个缓存，单独走实时接口`"),
        ("上线 3 天的数据？", "命中率 `97.3%`，p99 `95 毫秒`"),
    ], custom_title=True),
    S("claude-code", "a7d3c5e8-2f19-4b60-8c41-9e0b6f2d7a13", "blog-site", "博客的 RSS 现在只有摘要，读者说想在阅读器里看全文，帮我改成全文输出。", "2026-11-20T09:10:00+08:00", [
        ("user", "博客的 RSS 现在只有摘要，读者说想在阅读器里看全文，帮我改成全文输出。"),
        ("assistant", "在 src/pages/rss.xml.js 里用 @astrojs/rss，给每个 item 加 content 字段，放经过 sanitize-html 处理的正文 HTML，输出为 content:encoded。"),
        ("user", "文章太多 RSS 会不会很大？"),
        ("assistant", "只保留最近 20 篇，当前文件约 410 KB。图片路径改成绝对地址 https://blog.example.dev/...，以免阅读器里图片裂开。"),
        ("user", "代码块高亮会丢吗？"),
        ("assistant", "会丢样式，但保留 <pre><code> 结构，阅读器一般有自己的等宽字体，可以接受。"),
    ], [
        ("改了哪个文件，输出什么字段？", "`src/pages/rss.xml.js`，输出 `content:encoded`"),
        ("RSS 保留多少篇、多大？", "`最近 20 篇`，约 `410 KB`"),
        ("图片怎么处理？", "改成`绝对地址`"),
    ]),
    S("claude-code", "b2e9f4a6-8c07-4d31-a5e2-7f1c3b9d0e58", "blog-site", "Search Console 提示 /tags/ 下的页面没被收录，看了下 sitemap 里没有标签页。", "2026-11-20T21:30:00+08:00", [
        ("user", "Search Console 提示 /tags/ 下的页面没被收录，看了下 sitemap 里没有标签页。"),
        ("assistant", "@astrojs/sitemap 的 filter 写成了 page => !page.includes('/tags/')，当初是想排除草稿，结果误伤了标签页。"),
        ("user", "改成只排除草稿。"),
        ("assistant", "filter 改为只排除 /drafts/ 前缀；标签页 changefreq 设 weekly、priority 0.4。重新构建后 sitemap-0.xml 从 86 个 URL 增加到 129 个。"),
        ("user", "草稿目录确定不会进 sitemap？"),
        ("assistant", "确认 /drafts/ 下 7 篇都不在 sitemap 里，构建日志里也加了一行统计。"),
    ], [
        ("标签页为什么不在 sitemap？", "filter 写成了 `!page.includes('/tags/')`，误伤标签页"),
        ("修复后 URL 数量？", "`从 86 个 URL 增加到 129 个`"),
        ("标签页的 changefreq 和 priority？", "`changefreq 设 weekly、priority 0.4`"),
    ]),
    S("claude-code", "c0ffee12-5a8b-4e3f-9d26-1b7c4e0a8f93", "garden-planner", "IndexedDB 存储方案", "2026-11-25T20:40:00+08:00", [
        ("user", "garden-planner 现在把所有数据存 localStorage，快到 5MB 上限了，想换 IndexedDB。"),
        ("assistant", "推荐 Dexie 4。表结构：plants（++id, name, bedId）、beds（++id, name）、tasks（++id, plantId, dueDate）。数据库版本号从 3 开始，给以后迁移留空间。"),
        ("user", "老用户 localStorage 的数据怎么迁？"),
        ("assistant", "首次启动读取 localStorage 的 'gp-state-v2'，写入 Dexie 成功后改名为 'gp-state-v2-migrated' 保留 30 天，不立即删除，方便回滚。"),
        ("user", "测试呢？"),
        ("assistant", "用 fake-indexeddb 跑单测，覆盖了空数据、旧数据 1200 条、迁移中断后重试三种情况。"),
    ], [
        ("用什么库，版本号从几开始？", "`Dexie 4`，`数据库版本号从 3 开始`"),
        ("旧数据迁移后怎么处理？", "`'gp-state-v2'` 改名为 `'gp-state-v2-migrated' 保留 30 天`"),
        ("单测覆盖哪三种情况？", "`空数据、旧数据 1200 条、迁移中断后重试`"),
    ], custom_title=True),
    S("claude-code", "c0ffee34-9d1e-4b72-8a05-3e6f2c8b1d47", "garden-planner", "无障碍检查", "2026-11-28T16:05:00+08:00", [
        ("user", "想给 garden-planner 做一次无障碍检查。"),
        ("assistant", "用 axe DevTools 扫了主要页面，共 23 个问题：拖拽把手没有可访问名称、颜色对比度不足（浅绿文字只有 2.9:1）、表单缺 label。"),
        ("user", "先修严重的。"),
        ("assistant", "拖拽把手加 aria-label=\"拖动排序\"，支持键盘空格拿起、方向键移动；文字颜色改为 #2f6b3a，对比度 4.8:1，达到 4.5:1 标准；表单补 label。复扫剩 2 个，都来自第三方日期选择器。"),
        ("user", "第三方那 2 个先记下来。"),
        ("assistant", "已记到 docs/a11y-todo.md。"),
    ], [
        ("第一次扫出多少问题？", "`共 23 个问题`"),
        ("文字颜色改成什么，对比度多少？", "`#2f6b3a`，`对比度 4.8:1`"),
        ("剩下的问题记在哪？", "剩 2 个（第三方日期选择器），记到 `docs/a11y-todo.md`"),
    ], custom_title=True),
    S("claude-code", "5e1b7d39-4a62-4f08-b3c9-8d0e2a6f1c75", "photo-sorter", "photo-sorter 想加重复照片检测，连拍的那种也算重复。阈值怎么定？", "2026-12-01T10:50:00+08:00", [
        ("user", "photo-sorter 想加重复照片检测，连拍的那种也算重复。阈值怎么定？"),
        ("assistant", "用 imagehash 的 phash，算 64 位感知哈希，比较汉明距离。抽样 500 对人工标注：距离 ≤ 6 时准确率 98%、召回 91%；放到 ≤ 10 召回 97%，但误判明显增多。"),
        ("user", "用 6。"),
        ("assistant", "阈值定为 6。全库 12,480 张照片找到 731 组重复，默认保留分辨率最高的一张，其余移到 _duplicates/ 目录，不直接删除。"),
        ("user", "跑多久？"),
        ("assistant", "8 进程并行，全库 6 分 40 秒。"),
    ], [
        ("用什么算法，阈值多少？", "`phash`，`阈值定为 6`"),
        ("全库结果？", "`12,480 张`照片找到 `731 组重复`"),
        ("重复照片怎么处理，跑了多久？", "移到 `_duplicates/` 目录不删除；`6 分 40 秒`"),
    ]),
    S("claude-code", "e8c4a2f0-1b97-4d53-a6e8-0f3d7b5c9a21", "dotfiles", "dotfiles 里的 git 配置太乱了，帮我整理常用别名。", "2026-12-04T17:25:00+08:00", [
        ("user", "dotfiles 里的 git 配置太乱了，帮我整理常用别名。"),
        ("assistant", "整理到 git/config.aliases，并在 ~/.gitconfig 里用 [include] 引入：st = status -sb，lg = log --graph --oneline --decorate -20，co = switch，undo = reset --soft HEAD~1。"),
        ("user", "diff 想好看一点。"),
        ("assistant", "pager 改用 delta，side-by-side = true，line-numbers = true；merge.conflictstyle 设为 zdiff3。"),
        ("user", "提交信息模板也加上。"),
        ("assistant", "加了 commit.template = ~/.config/git/commit-template.txt，模板分“类型: 摘要 / 原因 / 验证”三段。"),
    ], [
        ("lg 别名的完整命令？", "`log --graph --oneline --decorate -20`"),
        ("undo 别名？", "`reset --soft HEAD~1`"),
        ("冲突样式和提交模板路径？", "`zdiff3`；`~/.config/git/commit-template.txt`"),
    ]),

    # ------------------------------------------------------------------ TRAE (5, one more at the end)
    S("trae", "019a7c3e-88b1-7c02-9d14-6e3f1a2b4c55", "harbor-shop", "CI 流水线提速", "2026-11-03T15:00:00+08:00", [
        ("user", "harbor-shop 的 CI 要 9 分钟，大部分时间在 pnpm install 和 next build。"),
        ("note", "读取 .github/workflows/ci.yml"),
        ("assistant", "三处改动：1）actions/setup-node 开 cache: 'pnpm'，缓存 pnpm store；2）缓存 .next/cache，key 用 pnpm-lock.yaml 哈希加源码哈希；3）lint 和 typecheck 并行。"),
        ("user", "Turborepo 远程缓存要不要上？"),
        ("assistant", "单仓库单应用收益不大，还要额外管理 token，先不上。"),
        ("user", "好，跑一下。"),
        ("assistant", "第二次运行 3 分 50 秒，从 9 分钟降到约 4 分钟。pnpm install 从 2 分 10 秒降到 25 秒。"),
    ], [
        ("CI 从多久降到多久？", "从 9 分钟降到 `3 分 50 秒`"),
        ("pnpm install 的变化？", "`从 2 分 10 秒降到 25 秒`"),
        ("Turborepo 远程缓存上了吗？", "没上：`单仓库单应用收益不大`"),
    ], storage="db"),
    S("trae", "01a9d4b2-3e57-7f10-8b62-c5a0e9d14f38", "blog-site", "评论服务连接池", "2026-11-17T22:10:00+08:00", [
        ("user", "博客评论 API 偶尔 504，日志里有 timeout exceeded when trying to connect。"),
        ("assistant", "评论服务的 pg Pool max 是 10，而且错误分支漏了 client.release()，连接慢慢被耗光。"),
        ("user", "修掉泄漏，顺便调大？"),
        ("assistant", "错误分支改用 try/finally 释放；max 从 10 调到 25，idleTimeoutMillis 30000。数据库是 2 核小机器，不建议再大。"),
        ("user", "验证一下。"),
        ("assistant", "用 autocannon 压 60 秒、200 并发，0 个 504，连接数峰值 22。"),
    ], [
        ("504 的根因？", "错误分支`漏了 client.release()`"),
        ("连接池怎么调？", "`max 从 10 调到 25`，`idleTimeoutMillis 30000`"),
        ("压测结果？", "`0 个 504`，`连接数峰值 22`"),
    ], storage="db"),
    S("trae", "01a9f0c7-6d28-7b45-9e81-2a4f7c3d5e06", "weather-bot", "部署到树莓派", "2026-11-23T11:00:00+08:00", [
        ("user", "weather-bot 想搬到家里的树莓派 4 上跑。"),
        ("assistant", "用 Python 3.12 建 venv 到 /opt/weather-bot/.venv，写 systemd 单元 /etc/systemd/system/weather-bot.service：Restart=on-failure，RestartSec=10，User=bot。"),
        ("user", "日志呢？"),
        ("assistant", "直接走 journald，用 journalctl -u weather-bot -f 查看；SystemMaxUse=200M 限制日志大小。"),
        ("user", "断网重启会不会起不来？"),
        ("assistant", "加了 After=network-online.target 和 Wants=network-online.target。拔网线 5 分钟再插回，服务自动恢复。"),
    ], [
        ("systemd 单元文件和重启策略？", "`/etc/systemd/system/weather-bot.service`，`Restart=on-failure`，`RestartSec=10`"),
        ("日志大小限制？", "`SystemMaxUse=200M`"),
        ("断网问题怎么处理的？", "`After=network-online.target` 和 `Wants=network-online.target`"),
    ], storage="db"),
    S("trae", "01aa1e85-0b39-7c63-a7d4-8f2e6b1c9d70", "ledger-cli", "发布 v0.4.2", "2026-11-30T14:30:00+08:00", [
        ("user", "ledger-cli 准备发 v0.4.2，帮我走一遍发布流程。"),
        ("assistant", "步骤：更新 CHANGELOG.md（新增 --encoding 参数、四舍五入方式可配置）；cargo set-version 0.4.2；打 tag v0.4.2；cargo-dist 构建 macOS arm64、macOS x86_64、Linux x86_64 三个包。"),
        ("user", "Homebrew 那边呢？"),
        ("assistant", "cargo-dist 会自动给 demo/homebrew-tap 提交 formula，SHA256 由 CI 计算。"),
        ("user", "发完了。"),
        ("assistant", "GitHub Release 已生成，3 个产物，brew install demo/tap/ledger-cli 验证通过，版本显示 ledger 0.4.2。"),
    ], [
        ("CHANGELOG 里写了哪两项新功能？", "`新增 --encoding 参数、四舍五入方式可配置`（分别来自 DSH 的两个会话）"),
        ("构建了哪三个包？", "`macOS arm64、macOS x86_64、Linux x86_64`"),
        ("Homebrew 安装命令？", "`brew install demo/tap/ledger-cli`"),
    ], storage="jsonl"),
    S("trae", "01aa3b19-7e46-7d82-b5f0-4c8d2e7a1b63", "infra-notes", "Nginx 证书自动续期", "2026-12-04T10:00:00+08:00", [
        ("user", "上个月证书过期导致家里的服务全挂了，这次想把自动续期弄好。"),
        ("assistant", "certbot 已经有 certbot.timer，每天两次 renew，但续期后 nginx 没有 reload，还在用旧证书。"),
        ("user", "加 reload。"),
        ("assistant", "在 /etc/letsencrypt/renewal/home.example.net.conf 里加 deploy_hook = systemctl reload nginx。certbot renew --dry-run 通过。"),
        ("user", "再加个提醒吧。"),
        ("assistant", "加了每周一 09:00 的检查脚本，证书剩余不足 14 天就发通知。当前证书到期日 2027-02-18。"),
    ], [
        ("上次证书问题的根因？", "续期后 `nginx 没有 reload`"),
        ("加的 hook？", "`deploy_hook = systemctl reload nginx`"),
        ("提醒规则和证书到期日？", "`剩余不足 14 天`发通知；到期日 `2027-02-18`"),
    ], storage="jsonl"),

    # ------------------------------------------------------------------ AgY (6: 4 desktop, 2 CLI)
    S("agy", "3b7f1e95-0c4a-4d28-9f63-a2e8d5b7c140", "garden-planner", "种植日历设计", "2026-11-09T16:00:00+08:00", [
        ("user", "帮我设计 garden-planner 的种植日历功能，按地区霜冻日期推算播种和移栽时间。"),
        ("note", "查看 src/models 下的现有数据结构"),
        ("assistant", planting_doc()),
        ("user", "分区先只做 3 个，用户可以手动改终霜日。"),
        ("assistant", "好。数据模型按设计稿走：Zone { id, name, lastFrost }，用户设置覆盖 lastFrost。日历按周显示，每个任务提前 3 天提醒。"),
    ], [
        ("默认终霜日？", "`默认终霜日取 4 月 5 日`"),
        ("三个分区的终霜日？", "`A 区终霜 3 月 20 日，B 区 4 月 5 日，C 区 4 月 25 日`"),
        ("验收标准里 B 区番茄的移栽日？（在长消息末尾，默认 --max-chars 4000 读不到，要按 next_command 续读）", "`移栽日为 4 月 12 日所在周`"),
        ("番茄的育苗规则和株距？", "`番茄：终霜日前 6 周室内育苗`，`株距 50 厘米`"),
    ], root="antigravity", truncate_step=True),
    S("agy", "6d2a8c47-e5f1-4b93-8a06-1c9e7f3b2d58", "chess-engine", "UCI 协议对接", "2026-11-16T21:20:00+08:00", [
        ("user", "引擎要接 UCI，GUI 用的是 Cute Chess。时间管理怎么做？"),
        ("note", "先看 uci.cpp 里现有的命令解析。"),
        ("assistant", "收到 go wtime/btime/winc/binc 后，本步用时 = 剩余时间 / 30 + 增量 / 2，并且不超过剩余时间的 1/5。有 movestogo 时改用剩余时间 / movestogo。"),
        ("user", "ponder 要支持吗？"),
        ("assistant", "先不支持，option 里不声明 Ponder。isready 必须在初始化置换表之后才回 readyok，否则 Cute Chess 会判超时。"),
        ("user", "测一下。"),
        ("assistant", "和上一个版本对战 200 局，40 步 60 秒的时间控制，0 次超时。"),
    ], [
        ("每步用时公式？", "`剩余时间 / 30 + 增量 / 2`，`不超过剩余时间的 1/5`"),
        ("ponder 支持吗？isready 有什么要求？", "`先不支持`；`isready 必须在初始化置换表之后才回 readyok`"),
        ("测试结果？", "`200 局`，`0 次超时`"),
    ], root="antigravity"),
    S("agy", "8e4c0b62-7a13-4f5d-b9e8-3d6f1a2c7b94", "harbor-shop", "PayLite 回调重放攻击", "2026-11-18T10:30:00+08:00", [
        ("user", "上次修好了 PayLite 回调验签，安全同学提醒还要防重放。"),
        ("assistant", "签名只能证明内容没被改，同一个请求被重复发送仍然能通过。需要：1）时间戳窗口（已有 300 秒）；2）记录事件 ID 防重复。"),
        ("user", "事件 ID 存哪？"),
        ("assistant", "存 Redis：SET paylite:event:{event_id} 1 NX EX 86400，返回 nil 说明处理过，直接回 200，不重复入账。订单入账本身也加了 order_id + payment_id 的唯一约束做幂等。"),
        ("user", "测一下重放。"),
        ("assistant", "用同一个回调重放 50 次，只入账 1 次，其余 49 次返回 200，日志标记 duplicate。"),
    ], [
        ("防重放用的 Redis 命令？", "`SET paylite:event:{event_id} 1 NX EX 86400`（保留 24 小时）"),
        ("入账的幂等约束？", "`order_id + payment_id 的唯一约束`"),
        ("重放测试结果？", "`重放 50 次，只入账 1 次`"),
    ], root="antigravity"),
    S("agy", "a1f6d3b8-2c95-4e07-8b41-6e0a9c5d3f27", "photo-sorter", "按拍摄地点分文件夹", "2026-11-26T15:45:00+08:00", [
        ("user", "想让 photo-sorter 按拍摄城市分文件夹，但不想调在线地图接口。"),
        ("assistant", "用离线逆地理编码：GeoNames 的 cities1000 数据集（人口 1000 以上的城市），用 KD 树找最近的城市，距离超过 50 公里的归到“野外”。"),
        ("user", "文件夹格式？"),
        ("assistant", "{year}/{city}，例如 2026/青岛。没有 GPS 的照片放 {year}/_no_gps。"),
        ("user", "数据集放哪？"),
        ("assistant", "首次运行下载到 ~/.cache/photo-sorter/cities1000.txt。图库 3,214 张里 2,870 张带 GPS。"),
    ], [
        ("用什么数据做离线逆地理编码？", "GeoNames 的 `cities1000` 数据集，`KD 树`找最近城市，`超过 50 公里`归到“野外”"),
        ("文件夹格式？没有 GPS 怎么办？", "`{year}/{city}`；无 GPS 放 `{year}/_no_gps`"),
        ("多少张带 GPS？", "`2,870 张带 GPS`"),
    ], root="antigravity"),
    S("agy", "c5e0a7d2-9b38-4f61-a2d7-5f8c1e4b6a09", "blog-site", "图片懒加载", "2026-11-29T11:40:00+08:00", [
        ("user", "博客首页 Lighthouse 的 LCP 是 3.1 秒，想优化图片加载。"),
        ("assistant", "非首屏图片加 loading=\"lazy\" 和 decoding=\"async\"；首屏大图（hero）不能懒加载，反而要加 fetchpriority=\"high\"；用 Astro 的 <Image> 输出 webp，并写明 width/height 避免布局偏移。"),
        ("user", "改完测一下。"),
        ("assistant", "移动端 Lighthouse：LCP 从 3.1 秒降到 1.4 秒，CLS 从 0.12 降到 0.01，性能分 71 → 96。"),
    ], [
        ("LCP 变化？", "`LCP 从 3.1 秒降到 1.4 秒`"),
        ("首屏大图怎么处理？", "不懒加载，加 `fetchpriority=\"high\"`"),
        ("性能分变化？", "`性能分 71 → 96`"),
    ], root="antigravity-cli"),
    S("agy", "f4b9e1c6-3d70-4a85-9c2e-7b1d8f0a5e36", "dotfiles", "tmux 配置迁移", "2026-12-02T22:30:00+08:00", [
        ("user", "把旧电脑的 tmux 配置迁到 dotfiles，顺便整理一下。"),
        ("assistant", "前缀改为 C-a；用 tpm 管理插件 tmux-resurrect 和 tmux-continuum，continuum 自动保存间隔 15 分钟；开启鼠标模式。"),
        ("user", "复制模式想用 vi 键位。"),
        ("assistant", "setw -g mode-keys vi，v 开始选择，y 复制到系统剪贴板（pbcopy）。"),
        ("user", "状态栏简洁点。"),
        ("assistant", "状态栏只显示会话名、窗口列表和时间，刷新间隔 5 秒。配置文件放 tmux/tmux.conf，用 stow 链接到 ~/.tmux.conf。"),
    ], [
        ("前缀键？", "`前缀改为 C-a`"),
        ("自动保存间隔？", "`continuum 自动保存间隔 15 分钟`"),
        ("复制到剪贴板用什么？状态栏刷新间隔？", "`y 复制到系统剪贴板（pbcopy）`；`刷新间隔 5 秒`"),
    ], root="antigravity-cli"),

    # ------------------------------------------------------------------ added in round 2: keywords that start with "--"
    # Dated 2026-12-05 so earlier session numbers, date-range counts and per-directory counts stay the same.
    S("trae", "01aa4f02-9c31-7e57-a8b6-1d0c5e9f2a84", "weather-bot", "天气卡片导出加 --encode 参数", "2026-12-05T09:20:00+08:00", [
        ("user", "weather-bot 每天推送的天气卡片是 PNG，一张 380 KB，群里有人说用手机流量看着心疼。能不能出 webp？"),
        ("note", "读取 bot/render_card.py"),
        ("assistant", "卡片由 Pillow 画好后固定存成 PNG。给 render_card 命令加 --encode <png|webp|jpeg>，默认改为 webp，质量 85。同一张卡片 webp 是 96 KB，约为 PNG 的四分之一。"),
        ("user", "有的群用的旧版客户端不认 webp 怎么办？"),
        ("assistant", "在 config.yaml 里按群配置：card_format 字段优先于命令行默认值，旧客户端的群设成 png。--encode 显式传入时又优先于 card_format。"),
        ("user", "jpeg 留着干嘛？"),
        ("assistant", "给邮件推送用，有些邮箱预览不显示 webp。jpeg 质量固定 90，透明背景填成白色 #ffffff。单测 test_render_formats 覆盖三种格式，分别断言文件头：webp 以 RIFF 开头，png 以 89 50 4E 47 开头，jpeg 以 FF D8 FF 开头。"),
    ], [
        ("--encode 的可选值、默认值和质量？", "`--encode <png|webp|jpeg>`，`默认改为 webp，质量 85`"),
        ("同一张卡片 PNG 和 webp 各多大？", "PNG `一张 380 KB`，`webp 是 96 KB`"),
        ("按群配置用哪个字段，优先级怎样？", "`card_format 字段优先于命令行默认值`；`--encode 显式传入时又优先于 card_format`"),
    ], storage="db"),
    S("codex", "019af3b7-5e60-7c18-9d42-8b1e0f6a3c27", "infra-notes", "监控录像转码：--encoder 怎么选", "2026-12-05T20:30:00+08:00", [
        ("user", "家里 4 路摄像头每天录 60 GB 左右，NAS 快满了。想每晚把前一天的录像转成 HEVC，用 ffmpeg 写个脚本。"),
        ("assistant", "脚本 nvr-archive 接受 --encoder 参数，直接映射到 ffmpeg 的 -c:v。Mac mini 上可选 hevc_videotoolbox（硬件）和 libx265（软件）。"),
        ("user", "两种差多少？"),
        ("note", "用 1 小时的样例录像各跑一次。"),
        ("assistant", "1 小时样例：hevc_videotoolbox 用时 3 分 10 秒、输出 1.9 GB；libx265 preset medium 用时 41 分钟、输出 1.48 GB，体积小 22%。"),
        ("user", "每晚要转 4 路 24 小时，libx265 跑不完。默认用 hevc_videotoolbox。"),
        ("assistant", "默认 --encoder hevc_videotoolbox，码率上限 2500k；libx265 只留给需要长期存档的片段，手动加 --encoder libx265。转码后先校验时长误差在 1 秒内再删原文件。定时任务每天 01:15 开始。"),
    ], [
        ("默认用哪个 --encoder，码率上限多少？", "`默认 --encoder hevc_videotoolbox，码率上限 2500k`"),
        ("1 小时样例两种方式的耗时和体积？", "`hevc_videotoolbox 用时 3 分 10 秒、输出 1.9 GB`；`libx265 preset medium 用时 41 分钟、输出 1.48 GB`"),
        ("删原文件前做什么检查？定时任务几点开始？", "`校验时长误差在 1 秒内`；`每天 01:15 开始`"),
    ], storage="paginated"),
]

# Groups that look alike on purpose; FACTS.md lists them so evaluation tasks can test disambiguation.
CONFUSABLE = [
    ("同一个问题的两次处理：缓存击穿",
     ["019a7c3e-1f20-7a41-8c55-2b9d0e6f7a10", "4f8e2a91-6b3d-4c07-9e15-d2a7b0c8f364"],
     "Codex 11-12 用互斥锁 + TTL 300 秒随机抖动；一周后 Claude Code 11-19 改成逻辑过期 120 秒。问“现在用的方案”应答后者。"),
    ("标题完全相同：CI 流水线提速",
     ["session-5d1e0c3a-7b42-4f19-a8d6-2c9e41b07f13", "019a7c3e-88b1-7c02-9d14-6e3f1a2b4c55"],
     "DSH 是 ledger-cli（Rust，14 分钟 → 6 分 05 秒）；TRAE 是 harbor-shop（Node，9 分钟 → 3 分 50 秒）。"),
    ("相似数字：连接池 max",
     ["019ac2d8-5a1e-7c64-9e03-1b7f5d2a8e49", "01a9d4b2-3e57-7f10-8b62-c5a0e9d14f38"],
     "harbor-shop 下单接口 10 → 40（Codex）；blog-site 评论服务 10 → 25，根因是连接泄漏（TRAE）。"),
    ("同一个支付回调的前后两步：PayLite",
     ["019a8b52-4c7d-7e13-9a60-5f2c1d8e3b47", "8e4c0b62-7a13-4f5d-b9e8-3d6f1a2c7b94"],
     "Codex 修验签（原始请求体、300 秒时间窗）；AgY 防重放（Redis NX EX 86400、幂等约束）。"),
    ("同一天同一目录：blog-site 2026-11-20",
     ["a7d3c5e8-2f19-4b60-8c41-9e0b6f2d7a13", "b2e9f4a6-8c07-4d31-a5e2-7f1c3b9d0e58"],
     "上午 09:10 改 RSS 全文；晚上 21:30 修 sitemap 漏掉标签页。两个都是 Claude Code，标题取自第一条消息。"),
    ("ID 前缀冲突（跨平台）：019a7c3e",
     ["019a7c3e-1f20-7a41-8c55-2b9d0e6f7a10", "019a7c3e-88b1-7c02-9d14-6e3f1a2b4c55"],
     "`read 019a7c3e` 返回 SESSION_AMBIGUOUS（Codex 与 TRAE 各一个）；加平台前缀或多写几位即可。"),
    ("ID 前缀冲突（同平台）：c0ffee",
     ["c0ffee12-5a8b-4e3f-9d26-1b7c4e0a8f93", "c0ffee34-9d1e-4b72-8a05-3e6f2c8b1d47"],
     "`read c0ffee` 返回 SESSION_AMBIGUOUS（两个都是 Claude Code 的 garden-planner 会话）。"),
    ("子串陷阱：--encode 和 --encoder",
     ["01aa4f02-9c31-7e57-a8b6-1d0c5e9f2a84", "019af3b7-5e60-7c18-9d42-8b1e0f6a3c27"],
     "TRAE 的 weather-bot 讲 `--encode`（卡片图片格式）；Codex 的 infra-notes 讲 `--encoder`（录像转码）。`--encoder` 包含 `--encode`，"
     "所以搜 `--encode` 两个都命中，搜 `--encoder` 只命中后者。两者都不含 ledger-cli 里的 `--encoding`。"),
    ("同一个目录三个客户端：dotfiles",
     ["session-f27a90bd-4c13-48e5-a0d9-71b6c5e2f308", "e8c4a2f0-1b97-4d53-a6e8-0f3d7b5c9a21", "f4b9e1c6-3d70-4a85-9c2e-7b1d8f0a5e36"],
     "DSH 管 zsh 启动，Claude Code 管 git 别名，AgY（CLI）管 tmux。"),
]
