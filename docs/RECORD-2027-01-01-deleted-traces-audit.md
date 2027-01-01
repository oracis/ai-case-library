# 2027-01-01 删稿留痕巡检记录

生成时间：2027-01-01 12:30（GMT+8）
仓库：`D:/ai-case-library`
脚本：`scripts/check_deleted_traces.py`（只读，见 CHANGELOG #424）
关联：红线 #6（已删/否决稿不得重发）、红线 #29（2027-01-01 起只关心新数据，存量旧数据不再清理）

## 一、结论摘要

- 巡检命令：`python -X utf8 scripts/check_deleted_traces.py`，退出码 **0**（无 FAIL），耗时约 1 秒。
- 留痕行 **21 条**：**OK 5 / WARN 16 / FAIL 0**；`ledger.db` 中 `state=deleted` 行 **12 条**。
- 16 条 WARN 全部是旧式 `status=deleted` 行（没有 `deleted_appmsgid` 留痕字段），属历史格式；按红线 #29 边界**不再清理**，不影响防重发（其中 `wechat_standalone` 的 2 条对账时会被 `is_deleted_keep` 跳过）。
- 顺带跑的公众号台账回归闸 `scripts/check_wechat_regress.py`：482 个 .py、3 本台账，✓ 归零，rc=0。
- 本次巡检未改动任何数据文件（只读）。

## 二、巡检判据（脚本内置四项）

对每条留痕行（`status/state` 为 `deleted/removed`，或带 `deleted_appmsgid` / `superseded_appmsgid`）：

| # | 判据 | 级别 |
|---|---|---|
| ① | 留痕字段：有 `deleted_appmsgid` / `superseded_appmsgid`；旧式 `status=deleted` 且无字段 → WARN | WARN |
| ② | 活字段（`appmsgid` / `published_appmsgid` / `remote_id`）不与 `deleted_*` 的 id 重叠 | 重叠 → FAIL |
| ③ | 同标题正稿存在时，`wechat_standalone` 留痕行须能被 `wechat_standalone_sync.is_deleted_keep` 跳过 | 跳不过 → FAIL |
| ④ | db 一致：`remote_id` 仍指向已删 id → FAIL；纯删 `state=deleted` 或正稿 `published` 指正稿 → OK；db 无对应行 → WARN | FAIL / WARN |

检查范围：三本 JSON 台账（`wechat_published.json` / `wechat_standalone.json` / `publish_manifest.json`）+ `data/ledger.db` 的 `platform_posts`。**不覆盖**其他平台单独的台账 JSON。

## 三、OK 5 条（带留痕字段、符合新口径）

| 文件 | 键 | state | deleted_*（已删 id） | 活字段 id |
|---|---|---|---|---|
| wechat_published.json | promptmonitor-io | published | 2247485078 | 2247485090 |
| wechat_published.json | vectosolve | published | 2247485097 | 2247485121 |
| wechat_standalone.json | ext-ep-001-super-mario-bros | deleted | 100001350 | - |
| wechat_standalone.json | ext-ep-002-2048 | deleted | 100001362 | - |
| wechat_standalone.json | ext-ep-007-openttd | published | 2247485179 | - |

说明：前两条 `status=published` 且能防重发（旧 id 已挪进 `superseded_appmsgid`，`appmsgid` 指向正稿）；后三条 `ext-ep-007-openttd` 旧行 `status` 保留 `published` 防重发、旧 id 在 `deleted_appmsgid`，`wechat_standalone_sync` 会跳过它（CHANGELOG #423）。

## 四、WARN 16 条（旧式 `status=deleted` 行，历史格式）

| 文件 | 键 | state | 仍挂的旧 id | 标题（截断） |
|---|---|---|---|---|
| publish_manifest.json | ai-prank-call.xhs | deleted | 6adefddb0000000015004eb5 | 用名人声音打恶作剧电话，毛利 95% |
| publish_manifest.json | autoreels-ai.tencentcloud | deleted | 2779407 | 批量生成短视频的流水线：任务编排、素材幂等与配额回退 |
| publish_manifest.json | chessigma.juejin | deleted | - | juejin.cn/post/7702737817416957967 |
| publish_manifest.json | clawlink.bilibili | deleted | - | ClawLink：MRR $2,219，TrustMRR 实 |
| publish_manifest.json | cod-dex.juejin | deleted | - | juejin.cn/post/7702736770072821795 |
| publish_manifest.json | ep-001-super-mario-bros.zhihu | deleted | - | 游戏厅 #1：Super Mario Bros |
| publish_manifest.json | ext-ep-001-super-mario-bros.toutiao | deleted | 7702394082697527848 | - |
| publish_manifest.json | ext-ep-002-2048.toutiao | deleted | 7702797168431612479 | - |
| publish_manifest.json | ext-ep-004-quake.toutiao | deleted | 7702799110571475475 | - |
| publish_manifest.json | gojiberryai.tencentcloud | deleted | 2777761 | 公开事件信号管道怎么搭：采集调度、实体归一与时间衰减 |
| publish_manifest.json | magicslides-app.toutiao | deleted | 7693146329643500066 | - |
| publish_manifest.json | trustmrr.juejin | deleted | 7702463374432796699 | - |
| publish_manifest.json | wx-100000514.wechat | deleted | 100000514 | 把 AI 建站工具生成的网站，转成 WordPress |
| wechat_published.json | wx-100000514 | deleted | 100000514 | 把 AI 建站工具生成的网站，转成 WordPress |
| wechat_standalone.json | ep-010-cataclysm-dark-days-ahead | deleted | 100001274,2247485252 | CDDA，末日丧尸生存 Roguelike |
| wechat_standalone.json | wx-100000514 | deleted | 100000514,2247485037 | 把 AI 建站工具生成的网站，转成 WordPress |

判读：以上均为历史格式（只有 `status=deleted`、无 `deleted_appmsgid`），按红线 #29 **不再回查、不再清理**；`wechat_standalone` 两条对账时已被 `is_deleted_keep` 跳过，不会触发同标题写回。

## 五、后续口径（新删稿时）

1. 删前回读确认：记下 `case_id`、`appmsgid/remote_id`、标题、是否有正稿及正稿 id。
2. 改留痕：旧 id 挪进 `deleted_appmsgid`，note 记日期 + 回读证据；`status` 保留 `published` 防重发；db 同 case 行同步（纯删 `state=deleted`，有正稿保留 `published` 且 `remote_id` 指正稿）。
3. 跑巡检 `python -X utf8 scripts/check_deleted_traces.py`：新删行应为 `[OK]`，FAIL = 0。
4. 跑 `python -X utf8 scripts/check_wechat_regress.py`：三本台账归零。
5. 提交（CHANGELOG 记 #N），钩子自动推。
