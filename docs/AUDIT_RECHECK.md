# 审核态复核判据规则（发布流程自动步骤）

> 适用：台账 `platform_posts.state='auditing'` 的稿件如何裁定「真过审了没」。
> 代码：`scripts/audit_pending_recheck.py`；接入点：`publish_one.py` 的 `main()`（真发前跑一次）。
> 背景与决策链见 `docs/CHANGELOG.md` #374（机制建立）/ #375（B站二号纳入）。

## 1. 为什么要有判据

两朵云「已提交」与「已公开」是两态：投稿返回成功 ≠ 公开页可见。台账里挂 `auditing` 的行，有的是真在审，有的**早就过审公开了**只是没人回读——后者一直挂着，既让台账失真，也让 `publish_slot` 的已发统计对不上。

复核只在**发布时**跑（用户 12-21 明确否决了定时任务）：每次真发前扫一遍全库 auditing，过审的推进 published，其余保持。默认只读，`--apply` 才写；复核失败只告警、不挡发布。

## 2. 判据总表

| 平台 | 判据通道 | 命中口径 | 无证据/失败 | 证据强度 |
|---|---|---|---|---|
| 阿里云 / 腾讯云 | `yun_state.judge()` 匿名公开页 | 200 + 标题命中 + 无审核横幅 | 保持 auditing | 强（与发布时同一套） |
| 头条 | 登录态已发列表 | 标题唯一命中 | 保持 auditing | 中（依赖 9223 CDP 登录态） |
| **B站二号** | **匿名空间文章列表** | **标题唯一命中** | **保持 auditing** | **强（免签公开，不依赖登录态）** |
| B站一号 / 公众号 / 小红书 / 博客园 / 知乎 / CSDN | 无匿名判据 | — | 归「需人工」，不硬推 | — |

四种动作：`promote`（唯一命中→推进）/ `wait`（未命中→仍审核）/ `manual`（多候选或无判据→人工）/ `fail`（写盘或回读失败→告警）。

## 3. B站二号判据（重点）

### 3.1 接口（实测 2026-12-21，41 篇全拿到）

```
GET https://api.bilibili.com/x/space/article?mid=409825959&pn=1&ps=30&sort=publish_time
Header: User-Agent: Mozilla/5.0 ...
Header: Referer: https://space.bilibili.com/409825959
→ {"code":0,"data":{"articles":[{id,title,summary,words,image_urls,publish_time},...]}}
```

- 这是**空间公开数据，免签**，不需要 CDP 登录态 ⇒ 比头条稳、比创作中心 upload-manage 稳（后者改版后重定向到首页抓不到）。
- 与 `bili_draft_api.SPACE_ARTICLE` 同一接口；mid 常量在 `audit_pending_recheck.BILI_MIDS`，与 `publish_one.VERIFY_HINT` 同源。
- 翻页上限 5 页 × 30 = 150 篇，够覆盖。

### 3.2 🚨 只按标题判，绝不按 aid

**B站 aid 会重分配**：草稿 aid 发布后变成另一串数字。典型案例：`viktor` 台账 `remote_id=350233`（草稿 aid），发布后已失效；`upvoty` 也是 `378653 → 53920577`。

所以：
- 判据**只认标题唯一命中**（`title_match`，与头条同口径），拿旧 aid 去列表里找必然落空 ⇒ 误报「没发出去」。
- 命中后**把 `remote_id` 换成列表里的线上真 id**，旧草稿 aid 作废。

### 3.3 四种分支

| 情况 | 动作 | 说明 |
|---|---|---|
| 标题唯一命中 | `promote` | 推进 published，remote_id 换线上真 id |
| 同标题候选 ≥2 | `manual` | 不猜，交人工（防重复稿认错） |
| 列表未命中标题 | `wait` | 仍审核，不推进、**不重发** |
| 台账无标题 | `wait` | 空串会命中全部，故意不猜 |

### 3.4 命中后的写入（红线，踩过坑）

`bilibili2` 不在 `ledger._SPEC`（那里只有 bilibili 一号），账本只在 `db.platform_posts` ⇒ **走 db 单行 UPDATE，绝不碰 JSON**（红线 #22 子集视图不喂写盘）：

1. `state='auditing' → 'published'`，`WHERE ... AND state='auditing'`（幂等，`rowcount != 1` 报警）；
2. `remote_id` 换成线上真 id；
3. `published_at` = 该行 `updated_at`（**提交时点，绝不写 now**）——`publish_slot._rows_yun` 把 published_at 计入当日档期，历史稿写 now 会吃掉当天额度；
4. `note` 只追加不覆盖（审计链），记清旧 aid → 新 id；
5. 写完从 db 双回读 `state` + `published_at` + `remote_id`，漂移即报 `fail`。

### 3.5 当前案例：viktor

`viktor`（`bilibili2`, aid=350233，《Viktor：住进 Slack 的 AI 同事》）：公开列表 41 篇里**没有**该标题（只有无关的「Roster for Slack」）⇒ 判 `wait`（仍审核）。符合真实现状——草稿被消费但没真正发出去。note 里记着「别重发」，所以不推进也不重发。将来若真发出去，下次发布流程会自动命中并推进。

### 3.6 命令

```bash
# 只读干跑（默认，不写盘）
python -X utf8 scripts/audit_pending_recheck.py
python -X utf8 scripts/audit_pending_recheck.py --platform bilibili2

# 机器可读报告（Windows 下别用 /tmp，Python 不认——用仓库内相对路径）
python -X utf8 scripts/audit_pending_recheck.py --platform bilibili2 --json out/audit_bili.json

# 真推进（一般不用手跑，发布流程自动做）
python -X utf8 scripts/audit_pending_recheck.py --apply

# 发布流程里临时关闭复核
python -X utf8 scripts/publish_one.py --platform xxx --no-recheck-audit
```

退出码：0 = 无失败；1 = 有写盘失败或回读不一致。

## 4. 三条通用红线（所有平台都适用）

1. **时间戳沿用提交时点，不写 now**——历史过审稿写 now 会吃掉当日档期。
2. **note 只追加不覆盖**——一行从 auditing 走到 published 的每段都留。
3. **没取到证据不算证据**——风控插页 / 列表拉取失败 / 网络失败，一律 `wait` 或 `manual`，绝不据「没取到」推进。

另：`--parallel` 子进程靠 env 哨兵 `CASE_LIB_AUDIT_RECHECK_DONE` 去重，一次发布只复核一次；干跑与 `--day` 预演只报告不写。

## 5. 复用指引：以后加平台判据改哪几处

以新增平台 `NEWPLAT` 为例，所有改动都在 `scripts/audit_pending_recheck.py`：

1. 常量区加 `NEWPLAT = ("newplat",)`（如需要账号 id，加 `NEWPLAT_IDS`）；
2. 仿 `bili_published()` 写判据函数（匿名优先；必须失败抛错，由调用方兜）；
3. `plan()` 加分支：唯一命中 `promote` / 多候选 `manual` / 未命中 `wait`，`base` 里带 `via`、`remote_id`、`today`；
4. `apply_actions()` 加 `via` 分支：优先走 `ledger.mark()`；不在 `ledger._SPEC` 的平台才直接写 db（照 §3.4 五步）；
5. `run_once()` 加拉列表 + 失败告警（参照 `bili_pubs` / `bili_err`）；
6. `verify()` 已通用核对 `state` + `published_at` + `remote_id`，新平台无需改；
7. `scripts/test_audit_pending_recheck.py` 补判据分类 / 写入 / 回读三类测试（注入 `judge`/`pubs`/`bili_pubs`，全程不联网）；
8. `publish_one.VERIFY_HINT` 补该平台回读提示，`test_publish_one` 的集合断言会钉死它。

文档更新：本文件 §2 判据总表 + §5 复用指引，`docs/CHANGELOG.md` 新编号。

## 6. 相关文件

- `scripts/audit_pending_recheck.py` — 复核引擎（判据 / 计划 / 写入 / 回读）
- `scripts/test_audit_pending_recheck.py` — 单测（20 项，不联网）
- `scripts/publish_one.py` — 接入点、`VERIFY_HINT`、`--no-recheck-audit`
- `scripts/yun_state.py` — 两朵云匿名页判据
- `scripts/toutiao_reconcile.py` — 头条已发列表
- `scripts/bili_draft_api.py` — B站空间文章接口定义
