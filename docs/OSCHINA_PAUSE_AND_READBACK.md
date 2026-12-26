# 开源中国暂缓排期与回读确认说明

> 依据：`docs/CHANGELOG.md` #407、提交 `239e20c`、台账 `data/ledger.db`、9333 调试窗口登录态回读（2026-12-26 20:09）。
> 口径：红线 #18（双回读才算成功）、#20（被平台拒如实记阻塞，不删旧建新绕路）、#29（一次变更一个 CHANGELOG 号）。

## 一、结论

1. **开源中国已从自动排期暂缓**：用户 2026-12-26 明确要求，代码单一源落点 `scripts/publish_slot.py:PAUSED_PLATFORMS`，已提交 `239e20c` 并推至远端。
2. **手动通道保留**：平台登记与 `--platform` 选项仍是 13 入口；显式 `--platform oschina` 查询与补发不受影响，过审后可单点恢复。
3. **当前线上状态（20:09 回读）**：文章 `19860537`《osu! 的规则集分层与帧级判定管线》仍显示「未通过：系统检测到您的内容中可能包含违规或敏感信息」，上一轮「已提交人工复审，请耐心等待」回执已消失、「一键提交人工复审>>」按钮恢复可点 —— 即该轮复审**未放行**。按暂缓口径未再重复点击、未改稿重发。
4. **台账口径**：`osu-ruleset-pipeline / oschina` 记 `state=auditing`、`remote_id=19860537`、`published_at=NULL`，**不计入 12-26 真发数**（当日仍为 11 家 / 11 篇新发）。

## 二、为什么暂缓（事实依据）

账号 `AIai87186508`（当前等级「混沌・LV.1」、经验值 120、内容发布量 0、粉丝 0、昵称带 AI）的历次投稿：

| 日期 | 稿件 | 处置 | 结果 |
|---|---|---|---|
| 12-24 | `ext-ep-021-veloren` (`19852185`) | 去游戏词改稿 + 按社区规范重写（4200+ 净字、含代码） | 机审「未通过」；12-25 12:36 人工申诉后**过审公开** |
| 12-24 | `downconvert-sketchup-files` (`19852191`) | 换纯工程稿、零敏感词、粘贴 HTML 重发 | 机审「未通过」；12-25 12:36 人工申诉后**过审公开** |
| 12-25 | `shipfast` | 2459 净字、含幂等代码、零外链，复用智写草稿发布 | 创作列表未出现，进人工复审队列，仍 `auditing` |
| 12-26 | `osu-ruleset-pipeline` (`19860537`) | 3735 净字纯工程母版、从 h2 起、1 代码块、零外链、`oschina_rules_issues` 零命中 | 机审「未通过」；提交人工复审后于 20:09 复查仍未放行 |

判据：不同题材、结构、长度、措辞的 4 篇稿均触发同一句机审提示，与文案无关，属**低等级新号的机审高拦截 / 账号侧风控**。12-24 两篇在私信 `@OSCHINA 编辑部` 申诉后次日过审，说明并非永久封禁，而是「机审几乎必拦、需人工复审放行」；在自动排期里反复撞机审与人工队列无收益，故暂缓自动排期，等人工结果。

按红线 #20，不再改稿重发、不删旧建新绕路。

## 三、代码落点与行为

- `scripts/publish_slot.py`
  - 新增 `PAUSED_PLATFORMS = frozenset({"oschina"})`
  - 新增 `scheduled_platforms(platforms=None)`：不传参时排除暂缓平台；显式传入时按其返回（含暂缓平台，供手动查询/补发）
  - `report()`、`outstanding_no_draft()` 改读该函数
- `scripts/publish_one.py`
  - `plan()` 与 `--all` 的默认 todo 列表改读 `SLOT.scheduled_platforms()`
  - `--platform` 的 `choices` 仍取全量 `SLOT.PLATFORMS`（手动补发不关）
- `scripts/test_paused_platforms.py`（新增，6 项）：钉死自动排期排除、显式查询/手动补发保留、`plan`/`report`/`outstanding_no_draft` 一致
- `docs/CHANGELOG.md` #407：记录补发落账、风控判定与暂缓单一源

实测：`python -X utf8 scripts/publish_slot.py --day 2026-12-26` 输出 12 家（无开源中国）；`python -X utf8 scripts/publish_one.py --all --json --day 2026-12-26` 无 `oschina`。新单测 6 项 + `test_publish_slot` / `test_publish_one` / `test_longtail_stage_b` 共 104 项全绿；pre-commit 七道闸全过（含 B站回归 195 项）。

## 四、回读确认

### 4.1 平台侧（9333 登录态，2026-12-26 20:09）

- 「我的创作 (3)」：`19860537`（osu）、`19852191`（三维模型）、`19852185`（Veloren）；均可见，其中后两篇台账已 `published`
- `https://my.oschina.net/u/9772446/blog/19860537`：标题命中、正文可读、原创标记在，但横幅仍为「未通过」+「一键提交人工复审>>」可点；无「已提交人工复审，请耐心等待」回执
- 19:55 提交复审时的回读为「已提交人工复审，请耐心等待」、`.check-failed-content-btn` 按钮消失；两次回读对比 ⇒ 该轮复审已处理未放行

### 4.2 代码与台账侧

- `ledger_mirror_check.py --check`：全表零差异；`data/ledger.db` 中 `osu-ruleset-pipeline / oschina` 为 `auditing / 19860537 / published_at=NULL`
- 新稿 `drafts/newbatch/oschina/osu-ruleset-pipeline.md` 落盘，3735 净字、`oschina_rules_issues` 零命中、`longtail_publish.preflight` PASS
- 提交 `239e20c` 后，`post-commit` 自动推送并同步 main/data；独立 `git ls-remote origin` 回读：
  - `main` = `239e20cecc4a808df5a997c00e28e2fe50f53677`，本地 = tracking = 远端，`0/0`
  - `data` = `ac031634a2dee6f32c7c6f43b19f9a0e209c873f`，本地 = tracking = 远端，`0/0`
  - 工作区干净；`rewrite_ledger.py --check` OK（11 条无遗漏）

## 五、恢复条件与操作步骤

满足以下任一条件再恢复自动排期：

1. `19860537` 人工复审通过，或用户明确决定放弃该篇/该平台；
2. 账号等级/风控状态改善，且新稿能稳定过机审。

具体步骤（不提前执行）：

1. 9333 登录态打开 `https://my.oschina.net/u/9772446/blog/19860537`，确认驳回横幅消失、公开页标题 + 正文可读；补一次匿名公开页回读（按红线 #18 双回读）。
2. `data/ledger.db` 单行 `auditing → published`，回填 `published_at`（用实际过审时点，不写 `now`、不吃当日档期）与 `url`，再跑 `ledger_mirror_check.py --check`。
3. 从 `scripts/publish_slot.py:PAUSED_PLATFORMS` 摘除 `"oschina"`，补单测断言并更新 `docs/CHANGELOG.md` 对应条目（不新开号，写补记）。
4. 若复审继续驳回，保持暂缓不动；当前 `19860537` 的复审按钮虽恢复可点，但不自动重复提交，避免刷人工队列。
