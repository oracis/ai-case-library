# 开工简报 · 获取源数据提速（perf/harvest）

> 方法：huashu-flash（闪电.skill）。目标由用户给：**把获取源数据的过程提速 10 倍**。
> 日期：2026-12-19。范围：S0/S1 采集（`scripts/harvest.py`）与素材档案补抓（`scripts/fetch_tm_md.py`）。

## 1. 核心操作与「能用」定义

| 操作 | 命令 | 什么叫「能用」 |
|---|---|---|
| **S1 全源采集**（主） | `python -X utf8 scripts/harvest.py --source all --limit 40`（真实写入；每日 `harvest_sync.py` / CI `harvest.yml` 同参） | 退出码 0；`inbox.json` / `inbox_archive.json` / `last_harvest.json` 按同一去重/过滤口径落盘；**入队条目集合与顺序同串行逐字一致**（黄金对拍），补充请求失败/截断不静默丢源 |
| **S4 素材档案补抓**（次） | `python -X utf8 scripts/fetch_tm_md.py`（新建草稿前抓官方 `.md` 档案到 `tmp/tm_md/`） | 退出码 0；`summary.json` 与 `.md` 缓存/失败清单落盘，完整性判据 `is_complete` 不变 |

> 说明：本机 `data/candidates.json` 为空（0 条），所以 S4 用 `perf/harvest/fixture_tm_md.json` 的 40 个真实 TrustMRR slug 在隔离 OUT 目录里跑同样代码路径做基准（不进台账、不改 `tmp/tm_md`）。

## 2. 确定性代理指标

- **固定 `time.sleep` 预算**（AST 统计）：IH 详情页 `1.5s × (n-1)`、enrich 每条 `0.5s/0.25s`；串行路径全额存在，并发路径为 0。
- **外部请求数**（`http_json` / `_fetch_html` / `_fetch_html_bounded` / `_fetch_text` 计数）：并发后请求总数保持同量级；`enrich_added` 滑动窗口最多多预取 `width-1` 条（已如实记）。
- **观测并发连接数**（`max_active_net`）：串行 5（仅 sitemap .md 池）→ 并发 20–34。
- **保真判据**：黄金对拍（`guard_harvest.py`，假网络）证明 5 个场景串行/并发输出 sha256 一致；真实运行入队条数/来源分布/补富条数与基线一致。

## 3. 不能动的东西（护栏/红线）

- 过滤词、去重口径（`seen_keys` 覆盖 inbox/archive/candidates/cases）、`build_entry` 字段、`source_kind` 归属——一行不改。
- 各源 parser 与收入口径（TrustMRR 的 MRR / 近 30 天 / 累计；IH 自报标注）不动。
- TrustMRR 边界（llms.txt：有界批量、不做全量镜像；`--tm-budget` 默认 100 → 30）；IH 单轮详情页预算 `--ih-budget` 默认 40 → 30（用户 2026-12-19 裁定「IH 也按这个预算调一下」，与 .md 预算对齐换取 S1 稳定 10x）；robots.txt：trustmrr `Allow: /`，IH 无 Crawl-delay（仅 Disallow 列表不变）。
- 请求量不放大：不加轮次、不降 `--limit`、不减少默认档案预算；失败条目照旧可下轮重试（`gone` 仅 404/410）。
- 输出顺序/文案格式、`last_harvest.json` 简报、`--dry-run` 零写盘。

## 4. 目标与回滚

- 目标：**整链 10x**（基线见 `基线.md`）。
- 逃生开关（一键回改动前）：
  - `CASE_LIB_HARVEST_SERIAL=1`：harvest 全部回退串行旧路径（同顺序、同 sleep），`fetch_tm_md` 也回退串行；
  - `CASE_LIB_HARVEST_WORKERS=N`（默认 12，1–16）、`CASE_LIB_TM_WORKERS=N`（默认 10，≤24，16 会触发 TrustMRR 429）、`CASE_LIB_TM_MD_WORKERS=N`（默认 8，1–16）。
- 上线：用户确认后提交并随 post-commit 自动推 origin/main；回滚另有 `git revert`。
