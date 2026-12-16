# 工具 B 收敛方案：`fix_published_at.py`（2026-12-16）

> 本文是 `ONEOFF_CONSOLIDATION_DESIGN.md` 中工具 B 的**逐脚本落地方案**。
> 状态：实现阶段（与工具 A 同批）。硬边界同前：**不删、不移动任何 oneoff，不碰平台写端点，真值由调用方提供**。

## 一、先纠正一个前提：61 个脚本里几乎没有「纯时点前进修正」

只读盘点 61 个含 `published_at` 字面的 oneoff（正则粗分，有交叉）：

| 动作特征 | 数量 | 说明 |
|---|---|---|
| 写 db（`UPDATE … published_at` / `set published_at=` 等） | 13 | 多数同时改 state/note/remote_id |
| 写 manifest（`patch_manifest_one` / `save_manifest_obj` / 直接改 `at`） | 19 | 与上一组交叉 |
| 只读探针/校验（probe/verify/sim） | 4 | 无写动作 |
| 其余（顺带读取或文本级插入，正则未识别） | 29 | 如 `apply_published_at_batch_20261112.py` 按行插字段 |

**结论：和工具 A 一样，必须按动作收敛，不能按脚本收敛。** 工具 B 只做一件事：
把**被陈旧建稿 `at` 打回的真实发表时点**按输入的已核验真值**向前恢复**，db 单条 UPDATE + manifest 单条 patch。

## 二、两类动作明确不归工具 B（否则会踩红线）

1. **公开页真时点比台账早的回拨修正**——`fix_wx_orphan_published_at_20261130.py`
   里 `upvoty 13:52→13:48`、`ep-002-2048 23:00→22:56` 是**人工开公开页读到的真值**，
   属「数字裁定需用户点头」（红线 #10）。工具 B 的设计不变量是**只前进不回退**
   （复用 #330 `db._later_ts` 口径，挡的正是陈旧 JSON 打回真时点），
   遇到输入早于 db 现值 ⇒ **整批拒绝 + 报冲突**，交人工单独裁定，不在工具里开后门。
2. **非 published 行的 pt 清理**——`cleanup_draft_published_at.py` 清草稿行的
   `published_at`（82 行），动作是「清空并迁进 note」，不是「前进恢复」，
   且红线 #19 规定 pt 只属 published 行 ⇒ 工具 B 对 draft/deleted **拒绝**，
   不代做清理。

`repair_manifest_at_regression.py` 的「state 未变、at 回退 → 还原 HEAD 值」是工具 B
最接近的样本，但它同时做 `shipfast/csdn` 的 state/rid 恢复，混在一起的部分不迁。

## 三、接口契约

### CLI

```
python -X utf8 scripts/fix_published_at.py --in <清单.json>          # 默认干跑：只读校验+打印写入计划
python -X utf8 scripts/fix_published_at.py --in <清单.json> --apply   # 才写盘（先备份）
```

### 输入清单（JSON 数组；真值由调用方从公开页/审计回读核验，工具不猜、不联网）

```json
[
  {"case_id":"verse","platform":"toutiao","published_at":"2026-12-15 09:17",
   "evidence":"公开页回读：2026-12-15 09:17"}
]
```

### 前置校验（干跑也做，命中即整批拒绝，不部分写）

1. `case_id + platform` 在 db 有行且 `state=published`；
2. `published_at` 是合法 `YYYY-MM-DD HH:MM[:SS]`（真日历日）；
3. **回拨拒绝**：输入时点早于 db 现值 ⇒ 冲突，交人工裁定；
4. manifest 必须有该 `(case_id, platform)` 条目——缺条目是另一类数据债
   （`manifest_audit.py` 已覆盖），本工具不借机新建条目；
5. 清单内同一 `(case_id, platform)` 重复 ⇒ 拒绝。

### 写入（仅 --apply）

1. **备份**：db `sqlite3.Connection.backup()` + manifest 带时间戳副本，落源文件同目录，失败即退出码 2；
2. **db 单条 UPDATE**：只 SET `published_at`，`WHERE case_id=? AND platform=? AND state=?
   AND published_at < ?`（空值视作最早），`rowcount==1` 断言；db 已有同值则跳过 UPDATE；
3. **manifest 单条 patch**（`patch_manifest_one`）：`published_at` 同步为新真值；
   `at` 走 `state._later_at(旧 at, 新真值)`——只前进、保留原备注、不回退更晚的状态时点；
4. **零漂移回读**：db 目标字段 == 真值、非目标字段与全库其它行逐字段未变；
   manifest 目标条目只有 `at`/`published_at` 可变、其它条目逐字节未变。
   任一漂移 ⇒ 报告（备份可回滚），退出码 1。

### 退出码

`0` 全绿 / `1` 校验失败或漂移 / `2` 环境问题（备份失败等）。

## 四、隔离测试清单（临时库 + 临时 manifest，不碰真台账）

1. 前进成功：db pt 与 manifest `at`/`published_at` 同步为真值，非目标字段零漂移；
2. 回拨拒绝：db 现值晚于输入 ⇒ 整批拒绝、磁盘零变化；
3. 草稿/deleted 行拒绝；
4. 非法时点（格式/日历日）拒绝；
5. db 行不存在 / manifest 条目缺失拒绝；
6. 同值幂等：db 已有同值且不缺 manifest 字段 ⇒ 不写 db、不写 manifest；
7. dry-run 零写（db 字节 + manifest 对象都不变）；
8. 备份生成且为写前原样；
9. rowcount=0 失败回滚（mock cursor）；
10. 清单内重复定位拒绝；
11. manifest `at` 带备注且更晚时只前进、不丢备注；
12. 其它行/其它 case 零漂移。

## 五、落地顺序与验证口径

1. 实现 `scripts/fix_published_at.py` + `scripts/test_fix_published_at.py`；
2. 纳入 `ci_offline_suite.SUITE` + 白名单回归锁；
3. 验证：工具测试 + `test_ledger` + `ci_offline_suite.py` 全绿、真值零污染；
   七道 pre-commit 闸全绿；真库只读干跑（不写盘）验证错误路径；
4. CHANGELOG 开新号 → 本地提交（推远端另行确认）。
