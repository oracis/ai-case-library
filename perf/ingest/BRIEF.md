# 性能冲刺简报：入库链路（AI 预核 S3 + 起草 S4）

## 你的职责

负责「把候选入库成正式案例」这条链路的机器耗时：先测基线，再按 huashu-flash 爬山，每一步用测量证明，赢下来的用棘轮锁住。
用户目标：**入库提速 10 倍**。主攻阶段体检（`pipeline_status.py`）里耗时最长的两段：
**S3 AI 预核**（`verify_cookie.py` / `ai_verify.py`，逐条抓原文 + LLM 判读）
与 **S4 正文起草**（`draft_case_text.py`，逐条 LLM 起草）。S2 晋升与 S6 promote 已并发/本地主导，本轮不改其判据。

## 系统里「入库」是什么

`case-library-ingest-runbook` 的 S0–S7：采集 inbox → 晋升候选池 → AI 预核（S3）→ 素材补抓 + 起草（S4）→ 人工裁定 → `apply_draft_text` → `promote_ready`（S6，走后台 `/api/candidates/<id>/promote` 唯一入口）→ 回读留痕。

## 核心操作与「能用」的定义

| 操作 | 入口 | 起点 | 终点（真的能用） | 判定表达式 |
|---|---|---|---|---|
| S3 一批 AI 预核（5 条） | `run_verify_batch.py --batch N --size 5` → `verify_cookie.py --id ...` | 进程启动 | 每条都走到 LLM 判读并写回草稿（`added=N / removed=0 / changed=0`） | 草稿 `caliber`/`verification`/`sources`/`note` 有值、`human_read` 全空、`published_at` 空 |
| 单条预核（函数级） | `ai_verify.verify_one(cand, admin)` | 调用开始 | 返回 `ok=True` 的 out（有 verdict / score / source_count） | `out.get("ok") is True and out.get("verdict")` |
| S4 起草 5 条 | `draft_case_text.py --ids <5> --only-missing` | 进程启动 | 暂存区新增 5 条 `_problems`/`_needs_human` 合规的草稿 | `len(stage) +5`，逐条 `_slug`/`one_liner` 非空，守卫结果与基线一致 |

说明：S3 真实写盘走 5053 后台与 `data/verifications.json`，基准脚本用 **FakeAdmin（不写盘）** 在函数级计时，覆盖真实网络抓取 + 真实 LLM（主/备端点与线上同一配置）；S4 真实 LLM 起草只写 `tmp/` 之外不落盘（基准直接调 `draft_one`，不调 `main()`）。

## 不能动的东西

- **事实裁定归代码/模型边界**：`map_ai_to_draft` 的映射规则、`verify_rules` 闸门、`content_gate` 判据不动；AI 结论不代勾 `human_read`、不因抓官网调高 `verification`。
- **素材顺序与内容**：`collect_pages` 的已知地址优先、来源 URL 原文文本、`max_pages=5`、域名黑名单、官方 `.md` 优先——结果与串行版逐字一致（只许并行，不许改选择逻辑）。
- **守卫**：`draft_case_text.validate` / `scrub_wording` / `extract_numbers` / `facts_card` 的判据不动；`_problems`/`_needs_human` 逐条与基线相同。
- **既有单测**：`test_ai_verify` / `test_draft_case_text` / `test_triage` / `test_verify_rules` / `test_fetch_tm_md` 全绿。
- **人工闸**：入库写盘（S2/S3/S6）、`human_read`、`--publish` 不在本轮自动执行范围。

## 目标

- 主指标①：S3 预核 5 条一批墙钟，从基线（约 300–435s）降到 **≤ 35s（约 10x）**。
- 主指标②：S4 起草 5 条墙钟，从基线（约 100–200s）降到 **≤ 20s（约 10x）**。
- 测量口径：`perf/ingest/bench_ingest.py`（真实网络 + 真实 LLM，固定 5 条候选），同机同时段 A/B 交替配对（≥3 轮，报 p50/p75）。
- 确定性代理：单条 `collect_pages` 内抓取/搜索的并发度；**最终页面列表/顺序与串行逐字一致、抓取次数不增、LLM 调用次数不增**（并行预取只可能在首查询已填满名额时多出并行搜索调用，不增加关键路径耗时）。

## 上线与回滚

- 谁批准上线：用户；代码改动需用户确认后才提交/推送（红线 #14）。
- 回滚办法：`CASE_LIB_INGEST_WORKERS=1`（预核/起草退回串行旧行为）；`CASE_LIB_FETCH_WORKERS=1`（页面抓取退回串行）；或 revert 对应 commit。
- 护栏：`perf/ingest/guard_ingest.py`（确定性黄金对拍 + 相关单测 + 棘轮上限）；棘轮写 `perf/ingest/ceilings.json`。
