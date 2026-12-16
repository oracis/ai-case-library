# 45 个混合脚本残留段迁移评估（工具 A/B，2026-12-16）

> 承接 `BACKFILL_RID_PLAN.md` 落地顺序第 3 步：「逐脚本人工核对组③的 45 个，
> 标注其中"回填 rid 段"可迁的清单（不改写脚本本身）」。本轮把它扩到 A+B 两个工具，
> 并把口径从关键词命中收紧到**实际 UPDATE 字段 + 写出口 + 判据来源**。
> 结论先行：**能整段迁 A/B 的极少（个位数），大头是不可切的混合原子写**——不改写
> 任何 oneoff、不新建工具、不动真值；本文只是评估对照表。

## 一、口径与名单（可复现）

- 起点不是"45"这个数字本身：`BACKFILL_RID_PLAN.md` 的 45 是关键词自动分组，文档已
  注明「参数化 SQL 上有 21 个未提取字段、每组名单仅供导航」。本轮用更稳的判据重扫
  `scripts/_oneoff/` 全部脚本，得到 **49 个"写真值字段(rid 或 pt) 且有写动作"** 的
  脚本作为评估池（含原 45 混合组 + 4 个边界样本），逐个精读。
- 客观信号三件套：① 每条 `UPDATE platform_posts SET ...` 的**字段集合**；
  ② 写哪个文件（db / publish_manifest / xhs_published / wechat_published / …）；
  ③ 真值判据来源（证据文件 / 线上回读 / 硬编码）。
- 判定"可迁"的充分条件：目标段是**独立一条 SQL / 一次 manifest patch**，只写 A 或 B
  覆盖的字段，且满足工具前置（A：只补空、state=published、无串号；B：只前进、
  published 行、不留草稿 pt）。**rid/pt 与 state/note/title 在同一条 UPDATE 里 ⇒ 不可切**。

## 二、工具 A/B 能吃下什么（边界回顾）

| 工具 | 唯一动作 | 前置 | 落点 |
|---|---|---|---|
| A `backfill_remote_id.py` | 把已核验真 ID 补进**空** `remote_id` | db 行存在、state=published、原值为空、ID 未被占用 | db 单条 UPDATE(只 SET remote_id) + `patch_manifest_one` |
| B `fix_published_at.py` | 把**陈旧 at 打回真时点**（只前进） | db 现值 ≤ 输入、published 行、镜像有该条目 | db 单条 UPDATE(只 SET published_at) + manifest `at` 单条 |

两者都**不碰** state / note / title / draft_id / url / updated_at 的业务语义，
也不做回源、裁定、删重、写 out/ 产物。凡是目标段里掺了这些，就切不干净。

## 三、49 脚本逐项对照（按可迁程度分档）

### A 档：残留段可整段迁 A（3 个）

脚本里"回填 rid"是独立一条 `SET remote_id`、只补空、带 rowcount/零漂移，可直接换成
`backfill_remote_id.py --in <清单> --apply`；脚本其余部分（证据回读、镜像 note）保留。

| 脚本 | 可迁段 | 迁后仍留在脚本的部分 |
|---|---|---|
| `fix_xhs_vectosolve_20261215.py` | `update ... set remote_id=? where ... (remote_id is null or remote_id='')` + rowcount + 零漂移（与工具 A 模板同构） | 线上 time / 镜像 at / published_at 三方一致的证据核对、`xhs_published.json` 镜像 note |
| `fix_xhs_backfill_11_20261216.py` | 9 条 `set remote_id` 补空（工具 A 参照模板本身）；2 条 db 已有同值只补镜像的部分 A 会自动幂等跳过 | 11 条锚点/时间/唯一性裁定、`xhs_published.json` 补 note_id/title/evidence/url/note（**专用镜像不是 publish_manifest，A 不覆盖**） |
| `fix_ledger_round2_20261111.py` | `set remote_id=?` 单字段那段 | `state='published'` 恢复（另一动作，A 不碰）、时点断言 |

> 注：`fix_xhs_backfill_11` 的专用镜像段（`xhs_published.json`）A 不写，仍需脚本自己保留——
> 所以它是"db 段可迁、镜像段不可迁"的**部分迁移**，不要误以为整脚本能删。

### B 档：残留段可整段迁 B（2 个）

目标是把"陈旧 at 打回真时点"，只写 published_at(+updated_at) 与 manifest at，且**只前进**。

| 脚本 | 可迁段 | 备注 |
|---|---|---|
| `fix_aliyun_published_at_20261125.py` | 6 条 `set published_at=?, updated_at=...` + 回读断言 | 根因是 `record_publish()` 用 now 覆盖真时点——正是 B 的"陈旧 at 打回真时点"场景；manifest at 单条 patch 亦属 B |
| `fix_ledger_round_20261111.py` | published_at 单字段段（另一段 `state/url/remote_id` 不可切） | 部分迁移 |

**明确不可迁 B**：`fix_wx_orphan_published_at_20261130.py` 的 `published_at` 是**公开页真时点
比台账早**的回拨修正（见脚本 docstring 引 #246）——工具 B 只前进、拒绝回拨，这个动作必须
留在脚本里人工裁定（红线：数字裁定需用户点头）。

### C 档：部分可迁（8 个，只有 manifest 段或只有镜像段；含回拨修正 1 个）

| 脚本 | 可迁的片段 | 不可迁的部分 |
|---|---|---|
| `record_cnblogs_manifest_20261125.py` | manifest 单条写 `remote_id`/`at`/`published_at`（≈A+B 的 manifest 落点） | 无 db 段（纯 manifest），且 rid/at 由命令行传入——要迁需 caller 先补 db |
| `mark_tc_easymix_rejected2_20261125.py` | 无（见下） | `set remote_id=''` 是**清空**（配合改判 draft 让发布槽可复用），A 只补空不清空 → 不可迁 |
| `backfill_bili_lancer_public_url_20261201.py` | 无 | 只 `set url`，A/B 都不覆盖 url |
| `xhs_mirror_sync.py` | 无 | remote_id 只作**读取校验**，实际写的是 `xhs_published.json` 镜像，不写 db 真值 |
| `repair_ledger_field_drop.py` | 无 | remote_id 用于**交叉校验** url 反解，写的是 `csdn_drafts.json`/`wechat_published.json` |
| `sync_aliyun_manifest_20261125.py` / `sync_tc_easymix_manifest_20261125.py` | manifest 段形态接近，但 rid 来自状态同步而非"补空回填" | 主目的是 manifest↔db 状态对齐，非 A 的回填动作 |

### D 档：不可迁（大头，38 个）—— rid/pt 是混合原子写的一部分

典型形态：一条 `UPDATE platform_posts SET note=?, published_at=?, remote_id=?, state=?,
title=?, updated_at=? WHERE ...`，rid 与 pt 与 state/note/title 在同一条 SQL 里。
强行切出"只写 rid"或"只写 pt"会：① 改变 state 流转（如 draft→published 的配套写）；
② 丢掉 note/title 的人工裁定语义（红线 #9/#10/#26）；③ 让一条原子更新变成多次部分写，
反而制造中间不一致态。代表脚本：

`backfill_20261116.py`、`backfill_bili_lancer_20261201.py`、`backfill_wx_nethack_1203.py`、
`backfill_xhs_fastwrite_1203.py`、`fix_history_alerts_20261123.py`、`fix_tc_incident_20261111.py`、
`fix_xhs_chatsell_20261130.py`、`fix_xhs_duplicate_20261125.py`、`fix_xhs_staticrun_20261128.py`、
`promote_wagiff_20261128.py`、`rebind_today_20261125.py`、`rebuild_vectosolve_20261210.py`、
`repair_manifest_at_regression.py`、`wx_published_id_backfill_20261130.py`、`fix_pubrc_leftovers.py`、
`mark_tc_rejected_20261125.py`、`mark_tc_easymix_rejected4_20261126.py`、
`fix_tc_easymix_state_rejected_20261126.py`、`fix_20261112_ledger.py`、
`fix_csdn_trustmrr_deleted.py`、`cleanup_draft_published_at.py`、`fix_zhihu_ledger_status_20261130.py`
等（完整 49 项信号表见附言，按上表口径归类）。

其中几类**语义上就不属于 A/B**：
- `cleanup_draft_published_at.py`：清草稿行的 pt（红线 #19 pt 只属 published 行）——是清理，不是 B 的时点修正；
- `fix_xhs_duplicate` / `cleanup_title_batch` / `rebind_today`：含删重/改判/重绑的業務决定；
- `aliyun_audit_backfill` / `wx_published_id_backfill`：真值来自审计/线上回读，主体是证据核对，rid 只是顺带写。

## 四、汇总

| 档 | 数量 | 含义 |
|---|---|---|
| A 整段可迁 | 3（其中 1 个仅 db 段、镜像段留脚本） | rid 补空段→工具 A |
| B 整段可迁 | 2（其中 1 个部分） | 陈旧 at 打回真时点→工具 B；回拨修正明确排除 |
| 部分可迁（manifest/镜像段） | 8 | 只有落点片段吻合，主语义仍在脚本 |
| 不可迁（混合原子写 / 语义不同） | 36 | rid/pt 与 state/note/title 同 SQL，或清空/删除/回拨/只读校验 |

**核心判断**：「把 45 个混合脚本迁进 A/B」这个目标不成立——可整段迁的只有 **5 个**
（且 2 个是部分、镜像段仍留脚本），与工具 A 方案里「82 个里几乎没有纯回填样本」的
结论一致。工具 A/B 的价值是**让未来第 83 个 rid 回填 / 第 62 个 pt 修正不用再写一次性
脚本**，而不是消灭存量。

## 五、可执行建议（均需用户确认后才动）

1. **不改存量脚本**（2026-12-16 用户确认后已落实）：5 个可迁样本保留原逻辑，只在脚本
   docstring 顶部加一行迁移指针——A 组 3 个（`fix_xhs_vectosolve`/`fix_xhs_backfill_11`/
   `fix_ledger_round2`）为「回填 remote_id 请用 scripts/backfill_remote_id.py」，B 组 2 个
   （`fix_aliyun_published_at`/`fix_ledger_round`）为「修正 published_at 请用
   scripts/fix_published_at.py」。只动 docstring、逻辑零改动。
2. **未来新增走工具**：rid 补空、陈旧 at 修正两类新需求强制走 A/B，不再写新 oneoff。
3. **可选补强工具 B**：若要把 `fix_wx_orphan` 那类"公开页真时点回拨"也纳入，需要新增
   一个独立的"回拨裁定工具"（带用户确认闸），**不是**放宽 B 的只前进口径（红线：
   数字裁定需用户点头）。
4. **本轮范围**：只落盘本评估文档 + CHANGELOG 一条；不改工具、不动真值、不删不移动
   任何 oneoff、不碰平台写端点。是否按建议改 docstring 指针 / 补回拨工具，另行确认。

## 附：49 脚本完整信号表（逐项可核对）

| 脚本 | SET 字段 | 写文件 | 分档 | 理由 |
|---|---|---|---|---|
| `aliyun_3cases_fix.py` | note | aliyun_3cases_evidence_v2.json,ali | D | 混合原子写或语义不属于 A/B |
| `aliyun_audit_backfill.py` | note | ledger.db,ledger_backup_aliyun_aud | D | 混合原子写或语义不属于 A/B |
| `backfill_20261116.py` | draft_id,note,published_at,remote_id,s | bili_published.json,ledger.db,wech | D | 混合原子写或语义不属于 A/B |
| `backfill_bili2_cooldock_20261204.py` | attempt,draft_id,note,published_at,rem | publish_manifest.json | D | 混合原子写或语义不属于 A/B |
| `backfill_bili_lancer_20261201.py` | draft_id,note,published_at,remote_id,s | bili_published.json,ledger.db,publ | D | 混合原子写或语义不属于 A/B |
| `backfill_bili_lancer_public_url_20261201.py` | url | ledger.db,publish_manifest.json | C | 仅片段可迁/语义不同 |
| `backfill_csdn_trustmrr_20261120.py` | note,remote_id,title,url | publish_manifest.json | D | 混合原子写或语义不属于 A/B |
| `backfill_title_cover_20261130.py` | (见脚本/参数化) | wechat_published.json | D | 混合原子写或语义不属于 A/B |
| `backfill_wx_freedoom_20261128.py` | (见脚本/参数化) | backup_ledger_%s.db,backup_wx_publ | D | 混合原子写或语义不属于 A/B |
| `backfill_wx_nethack_1203.py` | note,published_at,remote_id,state,titl | ledger.db,ledger_backup_wx_nethack | D | 混合原子写或语义不属于 A/B |
| `backfill_wx_orphans_20261130.py` | (见脚本/参数化) | ledger.db,publish_manifest.json,we | D | 混合原子写或语义不属于 A/B |
| `backfill_xhs_fastwrite_1203.py` | published_at,state,title,updated_at | ledger.db,ledger_backup_xhs_fastwr | D | 混合原子写或语义不属于 A/B |
| `cleanup_draft_published_at.py` | note,published_at | ledger.db | D | 混合原子写或语义不属于 A/B |
| `cleanup_title_batch.py` | note,title,updated_at | ledger_backup_title_cleanup_202611 | D | 混合原子写或语义不属于 A/B |
| `fix_20261112_ledger.py` | note,published_at,state,updated_at | ledger.db,publish_manifest.json | D | 混合原子写或语义不属于 A/B |
| `fix_aliyun_published_at_20261125.py` | published_at,updated_at | (无文件写) | B | 陈旧 at 段可迁 B |
| `fix_csdn_trustmrr_deleted.py` | note,published_at,state,updated_at | publish_manifest.json | D | 混合原子写或语义不属于 A/B |
| `fix_health_two_tc_20261214.py` | (见脚本/参数化) | publish_manifest.json | D | 混合原子写或语义不属于 A/B |
| `fix_history_alerts_20261123.py` | note,published_at,remote_id,state,titl | toutiao_published.json,xhs_publish | D | 混合原子写或语义不属于 A/B |
| `fix_ledger_round2_20261111.py` | remote_id,state | ledger.db,ledger_backup_round2_%s. | A | rid 补空段可迁 A |
| `fix_ledger_round_20261111.py` | note,published_at,remote_id,state,url, | ledger.db | B | 陈旧 at 段可迁 B |
| `fix_prd_214.py` | (见脚本/参数化) | (无文件写) | D | 混合原子写或语义不属于 A/B |
| `fix_pubrc_leftovers.py` | draft_id,note,remote_id,state,updated_ | publish_manifest.json | D | 混合原子写或语义不属于 A/B |
| `fix_tc_dup_ledger_20261214.py` | note,state | ledger.db,publish_manifest.json | D | 混合原子写或语义不属于 A/B |
| `fix_tc_easymix_state_rejected_20261126.py` | note,remote_id,state,updated_at | ledger.db,ledger_backup_easymix_20 | D | 混合原子写或语义不属于 A/B |
| `fix_tc_incident_20261111.py` | note,published_at,remote_id,state,upda | ledger.db | D | 混合原子写或语义不属于 A/B |
| `fix_tc_sleek_draft_20261130.py` | draft_id,note | ledger.db,ledger_backup_tc_sleek_% | D | 混合原子写或语义不属于 A/B |
| `fix_wechat_ledger_betting_tips_20261125.py` | (见脚本/参数化) | wechat_published.json | D | 混合原子写或语义不属于 A/B |
| `fix_wx_orphan_published_at_20261130.py` | published_at,updated_at | ledger.db,publish_manifest.json,we | C | 仅片段可迁/语义不同 |
| `fix_xhs_backfill_11_20261216.py` | remote_id | ledger.db,ledger_backfill11_bak_%s | A | rid 补空段可迁 A |
| `fix_xhs_chatsell_20261130.py` | note,published_at,remote_id,state,titl | ledger.db,ledger_backup_xhsfix_%s. | D | 混合原子写或语义不属于 A/B |
| `fix_xhs_duplicate_20261125.py` | published_at,remote_id,state,title,upd | xhs_published.json | D | 混合原子写或语义不属于 A/B |
| `fix_xhs_staticrun_20261128.py` | note,published_at,remote_id,state,titl | ledger.db,xhs_published.json | D | 混合原子写或语义不属于 A/B |
| `fix_xhs_vectosolve_20261215.py` | remote_id | ledger.db,ledger_vectosolve_bak_%s | A | rid 补空段可迁 A |
| `fix_zhihu_ledger_status_20261130.py` | (见脚本/参数化) | ledger.db | D | 混合原子写或语义不属于 A/B |
| `mark_tc_easymix_rejected2_20261125.py` | remote_id | (无文件写) | C | 仅片段可迁/语义不同 |
| `mark_tc_easymix_rejected4_20261126.py` | draft_id,note,remote_id,state,updated_ | ledger.db,ledger_backup_easymix_re | D | 混合原子写或语义不属于 A/B |
| `mark_tc_rejected_20261125.py` | note,published_at,remote_id,state,upda | (无文件写) | D | 混合原子写或语义不属于 A/B |
| `promote_wagiff_20261128.py` | draft_id,note,published_at,remote_id,s | bili_published.json,ledger.db | D | 混合原子写或语义不属于 A/B |
| `rebind_today_20261125.py` | draft_id,note,published_at,remote_id,s | ledger.db,publish_manifest.json | D | 混合原子写或语义不属于 A/B |
| `rebuild_vectosolve_20261210.py` | note,published_at,remote_id,state,titl | ledger.db,wechat_published.json | D | 混合原子写或语义不属于 A/B |
| `record_cnblogs_manifest_20261125.py` | (见脚本/参数化) | publish_manifest.json | C | 仅片段可迁/语义不同 |
| `repair_ledger_field_drop.py` | (见脚本/参数化) | csdn_drafts.json,ledger.db,wechat_ | C | 仅片段可迁/语义不同 |
| `repair_manifest_at_regression.py` | note,published_at,remote_id,state,upda | ledger.db,publish_manifest.json | D | 混合原子写或语义不属于 A/B |
| `sync_aliyun_manifest_20261125.py` | (见脚本/参数化) | publish_manifest.json | C | 仅片段可迁/语义不同 |
| `sync_tc_easymix_manifest_20261125.py` | (见脚本/参数化) | publish_manifest.json | C | 仅片段可迁/语义不同 |
| `verify_xhs_fastwrite_public_1203.py` | remote_id,updated_at,url | ledger.db,xhs_published.json | D | 混合原子写或语义不属于 A/B |
| `wx_published_id_backfill_20261130.py` | draft_id,note,remote_id,url | ledger.db,publish_manifest.json,we | D | 混合原子写或语义不属于 A/B |
| `xhs_mirror_sync.py` | (见脚本/参数化) | ledger.db,xhs_published.json,xhs_p | C | 仅片段可迁/语义不同 |

## 附：可复现的扫描口径

```python
# 池：含 remote_id 或 published_at 字面，且有 UPDATE/upsert/write_json 写动作的 _oneoff 脚本
# 信号：每条 UPDATE platform_posts SET 的字段集；写文件；判据来源(证据文件/硬编码)
# 可迁判据：目标段是独立 SET(remote_id) 或 SET(published_at,updated_at)，
#          且 rid/pt 不与 state/note/title/draft_id 在同一条 UPDATE
```
