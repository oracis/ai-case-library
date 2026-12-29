# 2026-12-28 头条「未发布却记成已发」根因与修复（一页说明）

**一句话**：无头 Chrome 下头条写操作静默不落库，`auditing` 行又被写了 `published_at`，加上列表接口把审核中稿当已发表，三层叠加造出「今天头条发了」的假记录。修复已落代码、测试锁死、红线入册。

## 一、事件时间线

| 时间 | 发生了什么 | 平台实际状态 |
|---|---|---|
| 17:07 | `publish_one --platform toutiao --case demopolish` 在无头 9223 点「发布文章」，脚本未报错 | 四态 + 草稿箱 34 条全无记录，实际未提交 |
| 21:38 | 台账按 17:07「提交成功」记 `auditing`，但带了 `published_at=17:07` | 当日统计把 `auditing` 算成已发（头条 1 篇） |
| 21:40 | 有头 9223 重启，走 API 直发，`pgc_id=7724349330454348326` | `itemStatus=10 / visibilityLevel=0`（审核中），公开页 302 回首页 |
| 21:40–21:44 | 列表接口命中即记 `published` | 公开页三次回读均跳首页 ⇒ 误记 |
| 21:57 | 复核 `itemStatus=20 / visibilityLevel=40`，公开页回读 4569 字命中 | 真过审，补记 `published` 有效 |

## 二、根因（三段连起来才造成假阳性）

1. **无头 Chrome 写操作静默不落库**：`scripts/_launch_9223.py` 默认经 `build_args()` 无头启动；头条「点发布」不报错也不落库，API 通道 `tt-anti-token` 在无头下恒 7050。17:07 实际什么都没发。
2. **`auditing` 被当成已发**：`toutiao_publish.mark_auditing()` 调 `upsert_post()` 时不给 `published_at`，缺省补 `now`，违反红线 #19；`_settle_ui_publish` 又把「已发表列表/草稿箱双读未命中」说成「多半进了审核队列」，对外写「提交成功」。
3. **列表接口混入审核中稿**：头条文章列表把 `itemStatus=10`（审核中）排在最前，旧 `fetch_published_articles()` / `published_index()` 不看状态，命中就 `mark_published_remote`。这与红线 #18「已发表列表命中 + 公开页回读」里「已发表列表」的口径不一致。

## 三、修复对照

| 漏洞 | 修复 | 文件 |
|---|---|---|
| 无头静默失败 | `publish_one()` 进编辑页、填稿前实测 UA，无头直接拒（不填不点、零写入）；`grab_anti_token()` 复用同一判据；9223 默认**有头**，仅 `CHROME_HEADLESS=1` 显式无头 | `toutiao_publish.py`（`_ua_headless/_refuse_headless`）、`_launch_9223.py`（`want_headless`） |
| `auditing` 带 `published_at` | `mark_auditing()` 显式 `published_at=None`；`manifest_audit.py` 同时查 db 侧与 manifest 侧 | `toutiao_publish.py`、`manifest_audit.py` |
| 审核中稿算已发表 | 新增 `_extract_article_status()` / `_article_is_published()`，**只认 `itemStatus==20`**（缺字段兼容）；`fetch_published_articles`、`published_index`、`toutiao_reconcile.pull_published` 全走它；`_extract_article_gid` 补 `gidStr/groupID`；API 直发回读未命中 20 改记 `auditing`（带 pgc_id） | `toutiao_publish.py`、`toutiao_reconcile.py` |
| 文案误导 | `_settle_ui_publish` 改「提交未证实（非确认审核中）」，不再说「进了审核队列」 | `toutiao_publish.py` |

## 四、怎么保证不再犯

- **测试锁**：`test_toutiao_settle.py` 新增 `test_auditing行不写published_at`、`TestArticleStatusGate` 4 条（20 才算、10 不算、缺字段兼容、gidStr）、`TestHeadlessGuard` 2 条（无头硬拒且零写入、有头不拒）、`TestLaunch9223HeadedDefault` 2 条；`test_manifest_audit.py` +1（db 侧 auditing 带 `published_at` 必报）；`test_toutiao_publish.py` 改指 `_ua_headless`。头条全套 + manifest 相关回归 220 条通过。
- **红线入册**：`.workbuddy/memory/MEMORY.md` §⑤ #18 追加头条判据——`itemStatus=20` 才算已发表、9223 必须有头、`auditing` 不写 `published_at`。
- **记账**：`docs/CHANGELOG.md` #410、#409 补记已按真值改为 **11 家 15 篇**（含头条 21:40）。

## 五、当前状态

- 台账：`platform_posts` demopolish/toutiao = `published`，`remote_id=7724349330454348326`，`published_at=2026-12-28 21:40`；`toutiao_published.json` 已回填；`ledger_mirror_check --check` 零差异。
- 公开页：`https://www.toutiao.com/article/7724349330454348326/` 可读，标题与正文关键词命中。
- 待提交：本次修复共 10 个文件（脚本 4、测试 3、CHANGELOG 1、台账 2），等确认后提交。
