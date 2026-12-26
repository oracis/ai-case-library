# 两仓游离提交清单（2026-12-26 23:01 复查）

> 口径：`git fsck --no-progress --no-reflogs --unreachable`（不依赖 reflog，仅列当前不可达 commit）。
> 结论：两仓**没有 2026-12-26 当日的游离提交**，不存在漏提交或未入库的当日内容。

## 一、总览

| 仓库 | 分支 / HEAD | 游离提交 | 最新日期 | 12-26 当日新增 |
|---|---|---|---|---:|
| 主仓 `D:/ai-case-library` | `main` `a76e5da` / `data` `ac03163` | **73** | 2026-12-16 | 0 |
| 游戏仓 `D:/open-source-games` | `main` `156fde6` | **0** | — | 0 |

主仓 73 枚按来源互斥分类（合计 73）：

| 分类 | 数量 | 说明 |
|---|---:|---|
| stash 快照 | 45 | `WIP on main` / `index on main` / `On main` / `untracked files on main`，历史 stash drop/clear 留下的快照 |
| rebase 中间提交 | 4 | 以 `@ ` 开头，由旧 rebase 产生 |
| 历史 amend/rebase 残留 | 24 | 早期功能提交被 amend/rebase 替代后的旧对象 |

其中 **11 枚**已登记于 `docs/rewrite-ledger.md`（`rewrite_ledger.py --check` 通过），详见第三节。

按日期分布（全部早于 12-17）：

| 日期 | 数量 | 日期 | 数量 |
|---|---:|---|---:|
| 2026-12-16 | 1 | 2026-11-03 | 2 |
| 2026-12-13 | 4 | 2026-10-26 | 1 |
| 2026-12-09 | 2 | 2026-10-23 | 1 |
| 2026-12-08 | 1 | 2026-10-19 | 8 |
| 2026-12-04 | 9 | 2026-10-17 | 4 |
| 2026-11-30 | 2 | 2026-10-15 | 8 |
| 2026-11-24 | 6 | 2026-10-14 | 2 |
| 2026-11-12 | 1 | 2026-10-10 | 5 |
| 2026-11-11 | 1 | 2026-10-09 | 2 |
| 2026-11-09 | 1 | 2026-09-24 | 1 |
| 2026-11-06 | 1 | 2026-09-21 | 1 |
| 2026-11-04 | 1 | 2026-09-20 | 8 |

## 二、主仓完整清单（73 枚，按日期倒序）

| # | 日期 | sha | 来源分类 | 改写台账 | subject |
|---|---|---|---|---|---|
| 1 | 2026-12-16 | `0b2a848` | 历史 amend/rebase 残留 | 已入账 | data: 补上 P0-2 审计抓到的 4 条 manifest 缺口（#330 从属） |
| 2 | 2026-12-13 | `faad02e` | stash 快照 | — | index on main: 750bf1c #328 12-11 全平台落发（9 真发 + 1 在审）+ CSDN/阿里云状态复核 |
| 3 | 2026-12-13 | `dc9c864` | stash 快照 | — | WIP on main: 750bf1c #328 12-11 全平台落发（9 真发 + 1 在审）+ CSDN/阿里云状态复核 |
| 4 | 2026-12-13 | `d46d327` | stash 快照 | — | index on main: 750bf1c #328 12-11 全平台落发（9 真发 + 1 在审）+ CSDN/阿里云状态复核 |
| 5 | 2026-12-13 | `645a531` | stash 快照 | — | WIP on main: 750bf1c #328 12-11 全平台落发（9 真发 + 1 在审）+ CSDN/阿里云状态复核 |
| 6 | 2026-12-09 | `6a7e1d5` | stash 快照 | — | index on main: cd5bacf docs: 精简 #325 正文与三个追加小节（不占新号） |
| 7 | 2026-12-09 | `07c339c` | stash 快照 | — | WIP on main: cd5bacf docs: 精简 #325 正文与三个追加小节（不占新号） |
| 8 | 2026-12-08 | `aa8fa69` | 历史 amend/rebase 残留 | 已入账 | Bump runbook version to 1.2.6 |
| 9 | 2026-12-04 | `fc7b7af` | 历史 amend/rebase 残留 | 已入账 | campfire 三态入库：A/C 按原名落盘，复验 0 SKIP（#317） |
| 10 | 2026-12-04 | `c7953e8` | 历史 amend/rebase 残留 | 已入账 | CHANGELOG #318：补记 #297 三个真阳性证据中两个已随 tmp 清理删除 |
| 11 | 2026-12-04 | `b876f0d` | 历史 amend/rebase 残留 | 已入账 | campfire 三态入库：A/C 按原名落盘，复验 0 SKIP（#317） |
| 12 | 2026-12-04 | `a8d7baa` | 历史 amend/rebase 残留 | 已入账 | campfire 三态入库：A/C 按原名落盘，复验 0 SKIP（#317） |
| 13 | 2026-12-04 | `a7478be` | 历史 amend/rebase 残留 | 已入账 | campfire 三态入库：A/C 按原名落盘，复验 0 SKIP（#317） |
| 14 | 2026-12-04 | `8667286` | 历史 amend/rebase 残留 | 已入账 | campfire 三态入库：A/C 按原名落盘，复验 0 SKIP（#317） |
| 15 | 2026-12-04 | `7815452` | 历史 amend/rebase 残留 | 已入账 | campfire 三态入库：A/C 按原名落盘，复验 0 SKIP（#317） |
| 16 | 2026-12-04 | `7171b9b` | 历史 amend/rebase 残留 | 已入账 | campfire 三态入库：A/C 按原名落盘，复验 0 SKIP（#317） |
| 17 | 2026-12-04 | `3f5766e` | 历史 amend/rebase 残留 | 已入账 | campfire 三态入库：A/C 按原名落盘，复验 0 SKIP（#317+#318） |
| 18 | 2026-11-30 | `c7c8935` | stash 快照 | — | index on main: 6014b98 fix(ledger): 收尾 #246 两项遗留——公众号 12 条回填真 appmsgid、知乎 2 行状态纠真 |
| 19 | 2026-11-30 | `adf5222` | stash 快照 | — | On main: tmp-verify-baseline |
| 20 | 2026-11-24 | `e40fcd4` | stash 快照 | — | untracked files on main: a3c1d38 chore(tmp): 清空 tmp 遗留（1.33GB）后重置基线 416→0 |
| 21 | 2026-11-24 | `d87afc2` | stash 快照 | — | index on main: a3c1d38 chore(tmp): 清空 tmp 遗留（1.33GB）后重置基线 416→0 |
| 22 | 2026-11-24 | `ce682cd` | stash 快照 | — | index on main: a3c1d38 chore(tmp): 清空 tmp 遗留（1.33GB）后重置基线 416→0 |
| 23 | 2026-11-24 | `c400b6d` | stash 快照 | — | On main: pathguard-wip |
| 24 | 2026-11-24 | `596be13` | stash 快照 | — | On main: pathguard-wip2 |
| 25 | 2026-11-24 | `1dd496a` | stash 快照 | — | untracked files on main: a3c1d38 chore(tmp): 清空 tmp 遗留（1.33GB）后重置基线 416→0 |
| 26 | 2026-11-12 | `d962676` | rebase 中间提交 | — | @ fix(cases): 31 条案例摘要口径混用修复，含 6 条 caliber 字段纠错（PRD #150-151） |
| 27 | 2026-11-11 | `330634f` | rebase 中间提交 | — | @ fix(review): code review 修复五连——钩子误报豁免 + verify_root 收窄 + 阿里云独立列箱（PRD #140） |
| 28 | 2026-11-09 | `c622519` | rebase 中间提交 | — | @ PRD #113：阿里云两行台账指回现存草稿 + 发布包装脚本转正 scripts/ |
| 29 | 2026-11-06 | `4b715ca` | rebase 中间提交 | — | @ fix(bili2): 二号箱 8 条旧稿换技术向标题 + 正文对齐母版；draft 改同标题就地更新 |
| 30 | 2026-11-04 | `d231b16` | 历史 amend/rebase 残留 | — | feat(fit): B 档 121 条并入 DELIVERY/SCORES，两表覆盖 448 中的 426 |
| 31 | 2026-11-03 | `9a22539` | stash 快照 | — | index on main: bc2810b docs(prd): 补 §6.1 第 31 行——triage dead_revenue 闸（当前收入归零不进深核） |
| 32 | 2026-11-03 | `6b0ad2b` | stash 快照 | — | WIP on main: bc2810b docs(prd): 补 §6.1 第 31 行——triage dead_revenue 闸（当前收入归零不进深核） |
| 33 | 2026-10-26 | `07618e5` | 历史 amend/rebase 残留 | — | fix(text): 摘掉案例文本里的 markdown 残留 + 三处测试运行器漏跑 |
| 34 | 2026-10-23 | `019eb50` | 历史 amend/rebase 残留 | — | data(htm): howtomakemi 线索源入库 + 候选池扩到 11 条 |
| 35 | 2026-10-19 | `aacb2e5` | stash 快照 | — | index on main: 477782e feat(publish): 发车前账本体检 + 巡检改触发式，去掉定时对账的设计 |
| 36 | 2026-10-19 | `a4db293` | stash 快照 | — | On main: wip2 |
| 37 | 2026-10-19 | `a2db8ad` | stash 快照 | — | On main: wip3 |
| 38 | 2026-10-19 | `9638df0` | stash 快照 | — | index on main: 477782e feat(publish): 发车前账本体检 + 巡检改触发式，去掉定时对账的设计 |
| 39 | 2026-10-19 | `8ee6c83` | stash 快照 | — | index on main: 477782e feat(publish): 发车前账本体检 + 巡检改触发式，去掉定时对账的设计 |
| 40 | 2026-10-19 | `886ed6b` | stash 快照 | — | On main: wip4 |
| 41 | 2026-10-19 | `73f6a23` | stash 快照 | — | index on main: 477782e feat(publish): 发车前账本体检 + 巡检改触发式，去掉定时对账的设计 |
| 42 | 2026-10-19 | `2f25294` | stash 快照 | — | On main: wip-send |
| 43 | 2026-10-17 | `fc93b7f` | stash 快照 | — | WIP on main: 29cb6f0 fix(xhs): 草稿箱「以前能开现在 0」= bat 把页面丢给默认浏览器 |
| 44 | 2026-10-17 | `a2522fc` | stash 快照 | — | index on main: 4141f95 feat(dedup): 四平台「已发布残留草稿」扫描器 + 6 条删除核验 |
| 45 | 2026-10-17 | `4261ec5` | stash 快照 | — | index on main: 29cb6f0 fix(xhs): 草稿箱「以前能开现在 0」= bat 把页面丢给默认浏览器 |
| 46 | 2026-10-17 | `12973b7` | stash 快照 | — | WIP on main: 4141f95 feat(dedup): 四平台「已发布残留草稿」扫描器 + 6 条删除核验 |
| 47 | 2026-10-15 | `f855796` | stash 快照 | — | index on main: 9f56db3 fix(draft): 货币单位与裸浮点守卫 + 159 条草稿落候选池 |
| 48 | 2026-10-15 | `f81f30d` | stash 快照 | — | WIP on main: 9f56db3 fix(draft): 货币单位与裸浮点守卫 + 159 条草稿落候选池 |
| 49 | 2026-10-15 | `e15768f` | stash 快照 | — | WIP on main: 9fdbf80 chore(xhs): 用草稿箱真实保存时间回填台账 at，三种语义分明 |
| 50 | 2026-10-15 | `d6bb6c4` | stash 快照 | — | index on main: 9f56db3 fix(draft): 货币单位与裸浮点守卫 + 159 条草稿落候选池 |
| 51 | 2026-10-15 | `c81068c` | stash 快照 | — | index on main: 9fdbf80 chore(xhs): 用草稿箱真实保存时间回填台账 at，三种语义分明 |
| 52 | 2026-10-15 | `a9749bb` | stash 快照 | — | WIP on main: 9f56db3 fix(draft): 货币单位与裸浮点守卫 + 159 条草稿落候选池 |
| 53 | 2026-10-15 | `4a36993` | stash 快照 | — | WIP on main: 9fdbf80 chore(xhs): 用草稿箱真实保存时间回填台账 at，三种语义分明 |
| 54 | 2026-10-15 | `2585378` | stash 快照 | — | index on main: 9fdbf80 chore(xhs): 用草稿箱真实保存时间回填台账 at，三种语义分明 |
| 55 | 2026-10-14 | `72247df` | stash 快照 | — | WIP on main: e822389 fix(bili): 清理 B站草稿标题金额 + 就地改标题工具 |
| 56 | 2026-10-14 | `407a25c` | stash 快照 | — | index on main: e822389 fix(bili): 清理 B站草稿标题金额 + 就地改标题工具 |
| 57 | 2026-10-10 | `fa41615` | stash 快照 | — | On main: wip-verify-baseline |
| 58 | 2026-10-10 | `b3c56c8` | stash 快照 | — | index on main: 59c47cc feat(case): 7 条 Stripe 深核候选正式入库 + 三套人工判断补齐 |
| 59 | 2026-10-10 | `6e3a0ce` | stash 快照 | — | untracked files on main: 5f2003a fix(content): 修2 条超长 cover_desc + cometly 标赛道样本并写回官网补证 |
| 60 | 2026-10-10 | `5066e6f` | stash 快照 | — | WIP on main: 59c47cc feat(case): 7 条 Stripe 深核候选正式入库 + 三套人工判断补齐 |
| 61 | 2026-10-10 | `0dd9d98` | stash 快照 | — | index on main: 5f2003a fix(content): 修2 条超长 cover_desc + cometly 标赛道样本并写回官网补证 |
| 62 | 2026-10-09 | `9173a0f` | stash 快照 | — | WIP on main: 6d0730e fix(头条): 恢复真表格 + 修草稿箱「加载更多」从未点开的假阴性 |
| 63 | 2026-10-09 | `2e6949d` | stash 快照 | — | index on main: 6d0730e fix(头条): 恢复真表格 + 修草稿箱「加载更多」从未点开的假阴性 |
| 64 | 2026-09-24 | `daebc80` | 历史 amend/rebase 残留 | — | feat(harvest): 接入 TrustMRR discovery 通道 + HN Algolia 搜索层 + 候选官网回填 |
| 65 | 2026-09-21 | `52addb6` | 历史 amend/rebase 残留 | — | feat(wechat): 公众号自动发布全流程 + 评分行改一体化表 |
| 66 | 2026-09-20 | `d4c7ecb` | 历史 amend/rebase 残留 | — | feat(rules): 档位从两档放宽为三档，采集与补数配套修正 |
| 67 | 2026-09-20 | `b356527` | 历史 amend/rebase 残留 | — | feat(triage): 零成本初筛 + AI 核实按 triage 分排序 |
| 68 | 2026-09-20 | `ac9b50a` | 历史 amend/rebase 残留 | — | data: 发布 5 条案例（25 → 30，premium 8 → 13）+ 修正三处数字 |
| 69 | 2026-09-20 | `8a83cd1` | 历史 amend/rebase 残留 | — | feat(release): 把六步发布链路串成一个顺序流程 |
| 70 | 2026-09-20 | `87429b7` | 历史 amend/rebase 残留 | — | docs: 补初筛与发布链路两节，公众号产物不入库 |
| 71 | 2026-09-20 | `782aaec` | 历史 amend/rebase 残留 | — | fix(deploy): 地域不兜底 + inbox 硬闸门，堵住两处静默错发 |
| 72 | 2026-09-20 | `5d586a4` | 历史 amend/rebase 残留 | — | feat(ui): 首页按三档分块渲染 + 后台配套，统计口径改写 |
| 73 | 2026-09-20 | `2467ff2` | 历史 amend/rebase 残留 | — | feat(publish): 内容包 → 发布闸门 → 三套人工判断补齐 |

## 三、改写台账已入账的 11 枚（按台账顺序）

| # | sha | 日期 | subject |
|---|---|---|---|
| 1 | `b79b431` | ? | ? |
| 2 | `0d319f6` | ? | ? |
| 3 | `a0e9a4d` | ? | ? |
| 4 | `f16e669` | ? | ? |
| 5 | `888de0c` | ? | ? |
| 6 | `c445e8f` | ? | ? |
| 7 | `2a9ad6d` | ? | ? |
| 8 | `f9a74a3` | ? | ? |
| 9 | `2f8b433` | ? | ? |
| 10 | `bb34de8` | ? | ? |
| 11 | `e9e1804` | ? | ? |
| 12 | `631796a` | ? | ? |
| 13 | `7abff3f` | ? | ? |
| 14 | `c7953e8` | 2026-12-04 | CHANGELOG #318：补记 #297 三个真阳性证据中两个已随 tmp 清理删除 |
| 15 | `a7478be` | 2026-12-04 | campfire 三态入库：A/C 按原名落盘，复验 0 SKIP（#317） |
| 16 | `3f5766e` | 2026-12-04 | campfire 三态入库：A/C 按原名落盘，复验 0 SKIP（#317+#318） |
| 17 | `a8d7baa` | 2026-12-04 | campfire 三态入库：A/C 按原名落盘，复验 0 SKIP（#317） |
| 18 | `7815452` | 2026-12-04 | campfire 三态入库：A/C 按原名落盘，复验 0 SKIP（#317） |
| 19 | `8667286` | 2026-12-04 | campfire 三态入库：A/C 按原名落盘，复验 0 SKIP（#317） |
| 20 | `b876f0d` | 2026-12-04 | campfire 三态入库：A/C 按原名落盘，复验 0 SKIP（#317） |
| 21 | `fc7b7af` | 2026-12-04 | campfire 三态入库：A/C 按原名落盘，复验 0 SKIP（#317） |
| 22 | `7171b9b` | 2026-12-04 | campfire 三态入库：A/C 按原名落盘，复验 0 SKIP（#317） |
| 23 | `aa8fa69` | 2026-12-08 | Bump runbook version to 1.2.6 |
| 24 | `0b2a848` | 2026-12-16 | data: 补上 P0-2 审计抓到的 4 条 manifest 缺口（#330 从属） |

## 四、游戏仓

`git fsck --no-reflogs --unreachable`：0 枚游离提交；dangling 仅 1 个历史 blob。工作区与 stash 为空。

## 五、核对与处置口径

- 复查命令：
  ```sh
  git fsck --no-progress --no-reflogs --unreachable | awk '/^unreachable commit/{print $3}'
  ```
- 上述游离对象均为历史 amend / rebase / stash 快照残留，**不参与任何分支与远端**，无需清理，也不应据此恢复内容。
- 当日新发与改动的真值以 `main` `a76e5da`（及 `data` `ac03163`）、游戏仓 `156fde6` 和 `data/ledger.db` 为准；两仓 `rev-list --left-right` 均为 `0/0`。
