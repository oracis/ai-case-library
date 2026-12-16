# 工具 C 收敛方案：`fix_case_fields.py`（2026-12-16）

> 本文是 `ONEOFF_CONSOLIDATION_DESIGN.md` 中工具 C 的**逐脚本落地方案**。
> 设计文档要求「先评估复用，未必新建」——本方案的结论是：**底层写出口继续复用，
> 但确有新动作模式，需要新建一个动作级工具**。硬边界同前：不删不移动任何 oneoff、
> 不碰平台写端点、真值由调用方提供。

## 一、盘点结果：39 个脚本，三类动作

只读盘点 39 个含 `cases.json` 字面的 oneoff（正则粗分 + 代表脚本精读，交叉）：

| 组 | 数量 | 代表 | 处置 |
|---|---|---|---|
| ① 只读 / 取真值 | 8 | `verify_number_adjudication_20261207.py`（读 cases.json 取真值，写的是 out/ 产物）、`_audit_platforms.py`、`eval_cover_desc.py` | **不收敛**，无 cases.json 写动作 |
| ② 批量 ingest / 整表重建 / 封面生成 | 6 | `ingest_htm_official.py`（一次新增 8 条完整 case）、`ingest_htm_batch2/3`、`merge_c_tables.py`、`gen_case_covers_20261201.py` | **不迁工具 C**：动作是「造新 case / 批量」，不是「改已有 case 的字段」 |
| ③ 单/多 case 字段修正 | 25 | `fix_picoo_metrics_20261208.py`、`patch_autoshorts_claims.py`、`backfill_campfire_caliber_20261130.py`、`patch_batch2_notes.py`、`fix_hn_name_money.py` | **动作级迁移**：只抽「字段修正」这一段，脚本里回源/裁定逻辑保留 |

## 二、为什么需要新工具（现有接口不够在哪）

现有写出口本身是**正确**的，继续复用：
- `db.upsert_case()` 单条写 `case_library`（真值表），带 `field_order` 保键序、未知字段告警；
- `db.export_cases_to_json()` 是**正式镜像生成器**（rowid 序 + 剥内部列 + `None` 不写 + 按 `field_order` 逐字节还原）。
  它从 db 全量导出，但 db 是真值、导出逐字节还原——与红线 #22 禁止的「从 db 的
  **子集视图**重建整本写回」（曾把 81 条洗成 1 条）是两回事，不要混淆。
- `case_store.save_case()` / `save_cases()` 已把上面两步封装成事务，另有展示名金额硬闸。

**缺的是动作级封装**。代表脚本的实证：
- `fix_picoo_metrics_20261208.py`：手写 `atomicio.update_json(CASES, …)` 改 JSON，
  再手写 `UPDATE cases SET …`——写的是**历史归档表 `cases`**，不是真值 `case_library`，
  等于只改了镜像、db 真值没跟上（红线 #22 的活教材）。
- `patch_autoshorts_claims.py` / `patch_batch2_notes.py`：只写 `cases.json`，**完全不碰 db**。
- `fix_hn_name_money.py`：形态最成熟（备份 + 预演 + `CS.save_cases()` + 零漂移自检），
  但整批传全库 cases、真值硬编码进脚本，且没有 CLI 清单入口。

所以工具 C 的新动作是：**按清单把指定 case 的指定字段路径修正为已核验真值，
db 真值表与 JSON 镜像一起写，带干跑 / 备份 / 前置校验 / 零漂移回读**——
`save_case()` 是它调用的底层出口，不是它的替代品。

## 三、接口契约

### CLI

```
python -X utf8 scripts/fix_case_fields.py --in <清单.json>          # 默认干跑
python -X utf8 scripts/fix_case_fields.py --in <清单.json> --apply   # 才写盘（先备份）
```

### 输入清单（真值由调用方回读核验，工具不猜、不联网、不让模型做除法）

```json
[
  {"case_id":"picoo",
   "fields":{"metrics.mrr":111,"verified_at":"2026-12-07","metrics.old_field":null},
   "evidence":"TrustMRR 公开页 2026-12-07 回读"}
]
```

- `fields` 的键是**点号路径**（`metrics.mrr`、`name_en`），支持嵌套 dict；
- 值为 `null` 表示**删除该键**（与 `export_cases_to_json` 的「None 不写」口径一致）；
- `evidence` 只记来源，不进正文（红线 #30）。

### 前置校验（干跑也做，任一命中即整批拒绝）

1. db `case_library` 有该 case 且 `deleted=0`；
2. 路径的**中间段必须是已存在的 dict**（不许凭空建整块）；末段可新增；
3. 删除键时该键必须存在（避免静默 no-op）；
4. 清单内同一 `case_id` 不重复（防后写覆盖前写）；
5. 若改 `name` / `name_en`，过 `case_name.assert_clean_name()` 金额硬闸（PRD #183）；
6. 当前值已等于目标值 ⇒ 幂等跳过，不写盘。

### 写入（仅 --apply）

1. **备份**：db `sqlite3.Connection.backup()` + cases.json 带时间戳副本，落源文件同目录，失败退出码 2；
2. 从 db 读目标行 → `case_store._decode()` 还原逻辑 dict（JSON 字段已 loads、键序按 field_order）
   → 按 `fields` 逐路径改 → 把结构化字段 `json.dumps` 写回行（**保留 `updated_at`/`created_at`/
   `field_order`/`type`/`deleted` 原样**，不制造非目标字段漂移）；
3. `db.upsert_case(conn, row)` 单条写真值表 + `db.export_cases_to_json(conn, mirror)` 正式重导镜像；
4. **零漂移回读**：目标 case 的逻辑 dict 与「改前 + fields」的预期逐字段相等；
   db 其它行、镜像其它 case 逐字段不变，镜像总数不变；任一漂移 ⇒ 报告（备份可回滚），退出码 1。

### 退出码

`0` 全绿 / `1` 校验失败或漂移 / `2` 环境问题（备份失败等）。

## 四、隔离测试清单（临时库 + 临时镜像，不碰真台账）

1. 顶层字段修正：db + 镜像同步，其它字段零漂移；
2. 嵌套字段修正（`metrics.mrr`）：metrics 其它键原样、键序不漂；
3. 删除键（`null`）：db 与镜像都不再出现该键；
4. 新增末段字段：允许，中间段缺失则拒绝；
5. 删除不存在的键 ⇒ 拒绝；
6. case 不存在 / 清单重复 case_id ⇒ 拒绝；
7. `name` 带金额 ⇒ 金额闸拒绝；
8. 同值幂等：返回 0 且不写盘；
9. dry-run 零写、无备份；
10. 备份存在且为写前原样；
11. 其它 case 与镜像条目零漂移；
12. driverrun 校验：结构化字段（metrics）在 db 里是 JSON 字符串，回读后是 dict。

## 五、落地顺序与验证口径

1. 实现 `scripts/fix_case_fields.py` + `scripts/test_fix_case_fields.py`；
2. 纳入 `ci_offline_suite.SUITE` + 白名单回归锁 `TOOL_C_ADDED`；
3. 验证：工具测试 + `test_case_store`（逐字节镜像不变量）+ `ci_offline_suite.py` 全绿、
   真值零污染；七道 pre-commit 闸全绿；真库只读干跑（不写盘）验证错误路径；
4. CHANGELOG 开新号 → 本地提交（推远端另行确认）。
