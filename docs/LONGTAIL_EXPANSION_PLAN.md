# 长尾三平台接入可执行清单（开源中国 / 思否 / 51CTO）

> 目标：在**不写新 CDP 逆向**的前提下，把 CSDN 同步助手 Chrome 扩展已支持、但我们现役档期未接入的三个技术社区（开源中国、思否 SegmentFault、51CTO）接进案例库分发链路。
> 依据：`sync.csdn.net` 官网支持平台清单（19 项，含网易号）、`_调研_腾讯云阿里云接入.md` 第一节、`scripts/sync_longtail.py`、`scripts/publish_slot.py`、`scripts/publish_one.py`。
> 分两阶段：**A 草稿通道先跑通并攒够验证样本 → B 达标后升格进主链路**。阶段 A 不动现役十入口，零回归风险。
> **状态（2026-12-25，#399）**：用户裁定按本方案推进阶段 B，已先补单测（`scripts/test_longtail_stage_b.py`）并逐处改单一源并入主排期，现为 13 平台 / 6 条 lane；§2.5 的「每平台 ≥3 篇」仍作为**后续质量观察门槛**，不再阻塞排期登记。三家 CDP 发布由 `scripts/longtail_publish.py` 统一薄封装委托阶段 A 已验证脚本，首次经 `publish_one` 真发时须现场复核 9333 弹窗与回读判据。

---

## 0. 红线与边界（先读）

| 编号 | 约束 |
|---|---|
| #14 | 发布、覆盖先确认；脚本只到草稿，人工点发布 |
| #18 | 发布成功 = **已发表列表按标题命中 + 公开页正文回读**，缺一不可；MCP `success` / 200 / `articleId` 都不算 |
| #30/#31 | 稿件禁「出处：…官方官网（快照日）」行；薄稿（<2000 字）不直接发 |
| #32/#33 | 宗教相关、用户已否决的稿一律不发 |
| #35 | 来源元叙述走 `meta_scrub`，碰见就改掉 |
| #36 | 一次性脚本用稳定语义名，不带日期 |
| #39 | 新期次先在案例库过总闸再同步，禁止绕过 `publish_guard` 直发 |

**不做**：掘金不恢复（11-02 永久停发）；简书 / 微博 / 抖音长文 / 抖音图文 / 小红书长文笔记本轮不做；不改扩展代码、不自建这三家的 CDP 逆向（除非扩展适配器实测失效）。

---

## 1. 前置：拿真实平台 id 与登录态（必做第一步）

思否 id 实测为 `segmentfault`（`scripts/sync_longtail.py:DEFAULT_PLATFORMS` 注释）；**开源中国、51CTO 的 id 不许猜**，用探针从扩展实读：

```bash
python -X utf8 scripts/_oneoff/_probe_csdn_sync.py call list_platforms '{"forceRefresh":true}'
```

从返回里逐项记录 `id` / `authenticated` / `draftSupported` / `imageUpload`。

环境前置（本机已知坑）：
1. Chrome 打开并登录目标三家网页端；扩展 MCP 开关打开；当前标签页停在普通 HTTP/HTTPS 网页。
2. 探针已剥 `HTTP_PROXY` 等环境变量，且 `initialize()` 后睡眠 20s 等扩展 WS 重连（扩展是 WS client，MCP server 每次新起进程都要重连）；报「浏览器扩展未连接」先等 20–30s 重试，不要立刻改 token。
3. 2026-12-24 实测 id（见 §5）：开源中国 `oschina`、思否 `segmentfault`、51CTO `51cto`。

---

## 2. 阶段 A：扩展 MCP 草稿通道（零逆向）

### 2.1 选稿口径

- 源稿：`drafts/wechat/<case>.md`（`sync_longtail.read_draft` 会剥 `> 平台：` 水印行、`split_md` 拆标题正文，并对 `ext-ep-*` 走 `ext_ep_title.title_for` 去期号）。
- 优先投**工程拆解向**厚稿（如 `ext-ep-021-veloren` 这类 Cargo.toml / ECS / 构建链拆解），避免收入快照稿被技术社区判「技术无关 / 营销推广」（参照腾讯云 Chessigma / Codédex 驳回案例）。
- 发前过 `meta_scrub.scan`，标题禁金额、正文禁自家域名。
- 一次只上 1 个平台验证，别三平台同时批量发（防「批量低质」判定）。

### 2.2 建草稿命令

```bash
python -X utf8 scripts/sync_longtail.py \
  --case <case> \
  --platforms segmentfault <oschina_id> <51cto_id> \
  --tags 人工智能 独立开发 开源 \
  --category 人工智能 \
  --cover-mode none
```

参数与行为说明：
- `--via` 默认 `mcp`（走扩展）；`DEFAULT_PLATFORMS` 保持 `["aliyun", "tencentcloud", "segmentfault"]` 不动，用 `--platforms` 显式指定本批目标。
- `--cover-mode none`：先不往正文注入 OSS 外链封面（12-19 阿里云 1802095 裂图教训：`case.ydtgo.top` 外链可能抓不到落成 `notfound.png`）；草稿在平台编辑器里手工补专属封面。确认目标平台能抓外链后再考虑改 `body`。
- 未登录平台自动软降级踢出本批并打印提示，不拖死整批；请求的平台全部未登录才硬退。
- 幂等键 `<case>-<date>-<序号>` 写 `data/longtail_sync.json`；任务超时未完成时记「(未完成,用--task复查)」，随后用 `python scripts/sync_longtail.py --task <key>` 复查，**禁止换键重发**。

### 2.3 必补的一处代码：MCP 通道成功后同步登记 `platform_posts`

现状：`sync_longtail._run_via_cdp` 成功后会调 `yun_finalize.ledger_set` 写 SQLite；而 **MCP 通道只写 `data/longtail_sync.json`**，不写 `platform_posts`。`publish_one` 的 `remote` 闸读的是 SQLite，不补会让闸判「没建过」→ 重复建稿。

改动点：`scripts/sync_longtail.py` 末尾 `for pid, info in ok.items()` 循环中，对每个 `info["ok"]` 为真的平台调用 `db.upsert_post(conn, case, pid, {"state": "draft", "draft_id": str(info["draftId"]), "title": title, "url": info.get("url") or "", "note": "via csdn-sync-mcp"})`。

注意：`platform_posts.platform` 是 TEXT 列无枚举约束，无需改表结构；`state='draft'` 时 `upsert_post` 会自动把 `published_at` 置空（`db.py:524`），别手动补 `published_at`。

### 2.4 回读与发表（红线 #18）

1. 扩展 `get_sync_task` 的 `success` 只代表**草稿已存**，到此为止，脚本不得自动发表。
2. 人工在各平台编辑器核对排版、封面、标签、分类后点发布（这一步由用户确认执行）。
3. 发完双回读（缺一不可）：
   - 已发表列表按标题命中；
   - 匿名公开页正文命中（标题 + 首末段 + 关键小节，不能只看 HTTP 200）。
4. 回读实测后把入口 URL / 选择器固化进 `scripts/publish_one.py:VERIFY_HINT` 与 `docs/PLATFORM_NOTES.md`：
   - 开源中国：创作中心文章列表 + 匿名博客公开页
   - 思否：专栏文章列表 + 匿名公开页
   - 51CTO：创作中心文章列表 + 匿名公开页
5. 双回读通过后才 `db.upsert_post(..., {"state": "published", "remote_id": <平台文章 id>, "url": <公开页>, "published_at": <发表时点>})`；`published_at` 只属 published 行，草稿行不带。

### 2.5 阶段 A 验收门槛

- 每平台 ≥3 篇走完「草稿 → 人工发布 → 双回读 → db 登记」全链，零重发、零假绿。
- `python scripts/ledger_mirror_check.py --check` 零漂移。
- 记录三平台审核时长、被拒原因、封面与 `$` 符号（KaTeX）表现到 `docs/PLATFORM_NOTES.md`。

---

## 3. 阶段 B：升格进主链路（阶段 A 全绿后再做）

单一源逐处改，禁止另写平行清单；`publish_one._build_gates()` 在 `EXTRA_GATES` 引用未登记 `TERMINAL` 的平台时会直接抛错，故 **`TERMINAL` 必须先加**。

| 文件 | 具体改动 |
|---|---|
| `scripts/publish_slot.py` | `PLATFORMS` 加 3 项；`DAILY_QUOTA` 各给保守值 `1`；`PACK` 加 `("drafts/newbatch/<p>", "md")`；若要吃游戏仓 `content/<slug>/platform/<p>.md`，`MD_FILE_PLATFORMS` 加 3 项 |
| `scripts/gen_case_drafts.py` | `PLATFORMS` 加 3 项（`publish_one --gen` 缺稿自动补稿的入口） |
| `scripts/platform_tone.py` | `TONE` 加 3 份调性规范（工程问题导向、禁金额标题、禁导流），`TEXT_PLATFORMS` 加 3 项 ⇒ `gen_platform_md.BUILDERS`、`retone_drafts`、`tone_issues`、`ensure_tone_comments` 自动覆盖 |
| `scripts/publish_guard.py` | `TECH_PLATFORMS` 加 3 项启用 strict 合规闸；按实测是否把 `$` 吃成公式决定是否加 `KATEX_PLATFORMS` |
| `scripts/publish_one.py` | `TERMINAL` 加 3 项 ⇒ 自动获得全套 `BASE_GATES`；`EXTRA_GATES` 按需加 `katex`；`VERIFY_HINT` 填阶段 A 实测回读判据；`build_cmd` 加分支指向统一薄封装脚本（存草稿 → 核对 → 发表 → 回读 → 记 db） |
| `scripts/cover_verify.py` | `CAP` 加 3 项，按实测填 `live` / `local` / `none`（不许用 `unknown` 蒙混） |
| `scripts/sync_longtail.py` | 已稳定的平台可纳入 `DEFAULT_PLATFORMS`；`--via cdp` 明确不支持它们并保留提示 |
| 游戏仓 `D:/open-source-games` | 若要发游戏厅稿，需按期补 `content/<slug>/platform/<p>.md`；`.githooks/pre-commit` 期号闸与专属封面闸保持 |
| 文档 | `docs/PRD.md` §4.8、`docs/MULTIPLATFORM.md`、`docs/CHANGELOG.md` 同步口径（十入口 → 十三入口），变更按编号顺延记一条 |

阶段 B 验收：`test_publish_one` / `test_publish_guard` / `test_platform_tone` / `test_gen_platform_md` / `test_gen_case_drafts` 全绿；`publish_one --all --gen` 干跑排期正确；行尾与写入源闸通过。

---

## 4. 首轮执行顺序（最小可跑）

1. 跑 §1 探针，拿到三家真实 id 与登录态。
2. 挑 1 篇工程向厚稿（推荐 `ext-ep-021-veloren`）。
3. **先只上开源中国**：`--platforms oschina --cover-mode none` 建草稿 → 人工核对补封面并发布 → 双回读 → db 登记（首轮已于 12-24 完成建草稿，见 §5）。
4. 开源中国通过后，思否、51CTO 各跑 1 篇同样流程。
5. 每平台攒够 3 篇、且 `ledger_mirror_check --check` 零漂移，再启动阶段 B。

---

## 5. 实测记录（2026-12-24，最小步验证）

**探针**：单次 `call list_platforms` 在扩展 WS 重连窗口内报「浏览器扩展未连接」；按 `sync_longtail.wait_ext` 的 8s 间隔轮询，第 2 次即连上（约 8s）。MCP `list_platforms` 实返 17 个平台（官网 19 项含拆分的图文形态），其中与本报告相关的三项：

| 平台 | 真实 id | 登录态 |
|---|---|---|
| 开源中国 | `oschina` | ✅ 已登录 |
| 思否 | `segmentfault` | ❌ 未登录 |
| 51CTO | `51cto` | ❌ 未登录 |

（其余已登录：`juejin` / `cnblogs` / `toutiao` / `bilibili` / `tencentcloud`。）

**最小步（开源中国 1 篇）**：
- 选稿 `drafts/newbatch/tencentcloud/ext-ep-021-veloren.md`（3414 字工程拆解；标题无金额、`meta_scrub.scan` 0 命中、无自家域名）。
- 命令：`python -X utf8 scripts/sync_longtail.py --case ext-ep-021-veloren --file drafts/newbatch/tencentcloud/ext-ep-021-veloren.md --platforms oschina --cover-mode none`
- 结果：幂等键 `ext-ep-021-veloren-2026-12-24-2`，`status=completed`，`draftId=3389009`，草稿页 `https://my.oschina.net/u/9772446/blog/ai-write/draft/3389009`。
- **只到草稿，未发布**；草稿页匿名 GET 是 SPA 壳（HTTP 200 / 3189 字节 / 无标题），不可当回读证据。

**同步落地的代码修复（§2.3）**：
- `scripts/sync_longtail.py` 新增 `remember_mcp_drafts(case, title, ok)`，MCP 通道成功后同步写 `platform_posts`（`state='draft'`、不带 `published_at`），已补登 `oschina` 草稿 id `3389009`。
- `scripts/test_sync_longtail_mcp_db.py` 3 项单测全过（成功登记 / 不覆盖 published / 全失败不写）。
- `python scripts/ledger_mirror_check.py --check` 全表零差异。

**待用户完成**：在浏览器打开上述草稿页，核对排版、补专属封面后人工点发布；发布后提供公开页 URL，再按红线 #18 做双回读并把 `platform_posts` 升为 `published`。思否 / 51CTO 需先在浏览器登录对应网页端。
