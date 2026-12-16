# 工具 D 收敛方案：`ingest_cases.py`（2026-12-16）

> 本文处理 `CASES_JSON_PLAN.md` 第②组「批量 ingest / 造册」6 个脚本。
> 结论先行：**6 个里 4 个同构、可收敛为一个「批量造新 case」动作级工具；
> 另 2 个动作不同，明确不迁**。硬边界同前：不删不移动任何 oneoff、
> 不碰平台写端点、不写 out/、真值由调用方提供、工具不猜数字不做除法。

## 一、6 个脚本的动作级盘点（逐个只读精读 + 写出口交叉）

| 脚本 | 核心动作 | 写出口 | 是否可收敛 |
|---|---|---|---|
| `ingest_htm_official.py` | 硬编码 8 条完整 case 的 `NEW` → 按 id 去重 → `data.extend(add)` | `atomicio.write_text(cases.json)`（**只写镜像、不写 db**） | ✅ 迁 |
| `ingest_htm_batch2.py` | 3 条同上 | `atomicio.write_json(cases.json)`（只写镜像） | ✅ 迁 |
| `ingest_htm_batch3.py` | 6 条同上 | `atomicio.write_json(cases.json)`（只写镜像） | ✅ 迁 |
| `ingest_htm_trustmrr_gone.py` | 2 条同上（源已下线、降级 partial） | `atomicio.write_text(cases.json)`（只写镜像） | ✅ 迁 |
| `merge_c_tables.py` | 读 tmp 提案 + cases.json 做校验 → **生成/改 Python 源码文件**（分数表/delivery note 段） | 写 `.py` 源码，**不写 cases.json** | ❌ 动作是代码生成，不迁 |
| `gen_case_covers_20261201.py` | 读 cases.json → 产出封面 PNG 到 out/、比对 md5 | 写 `out/*/cover.png`，**不写 cases.json** | ❌ 动作是封面生成，不迁 |

（`htm_backlog_screen.py` 明确「只读整理、不写 cases.json」，属第①组只读，不在本方案内。）

## 二、工具 D 收敛的动作

4 个 ingest 脚本共有的动作是：**把一批「调用方已回读核验的完整 case」造册入库**——
按 id 去重、已存在跳过、一次写入。它与工具 C（改**已有** case 的**字段路径**）是不同动作：
工具 C 要求 case 必须存在、只动指定路径；工具 D 要求 case **不存在**、写入整条。

真值旁证：4 个脚本合计 19 个 case id（`arcads`/`instantly`/…/`gistly`/`research-match`），
如今 `case_library` 与 `cases.json` 两边都在——说明造册后已被同步进真值表；但脚本本身
只写镜像，属于红线 #22 的隐患（镜像先于 db、两边可能脱节）。工具 D 把这一步收口到
「db 真值 + 镜像一起写」的唯一出口。

### 现有出口（继续复用，不重造）

- `db.upsert_case(conn, row)`：写真值表 `case_library`，结构化字段自动 `json.dumps`，
  未知字段告警；
- `db.export_cases_to_json(conn, mirror)`：从 db 全量、按 `field_order` 逐字节重导镜像；
- `case_store._guard_case_name()` / `case_name.assert_clean_name()`：展示名金额硬闸（PRD #183）。

⛔ 不学 4 个脚本的 `atomicio.write_json(cases.json)` 直接写镜像——那会让 db 落后于镜像。

## 三、接口契约

```
python -X utf8 scripts/ingest_cases.py --in <清单.json>           # 默认干跑
python -X utf8 scripts/ingest_cases.py --in <清单.json> --apply    # 才写盘（先备份）
```

输入清单 = JSON 数组，元素是**完整 case dict**（与 cases.json 条目同构），真值由调用方
回读核验（¥→$ 换算、verification 定级等回源/裁定逻辑留在调用方，工具不猜、不做除法）：

```json
[
  {"id":"new-case","name":"New Case","metrics":{"arr":100,"headline":"..."},
   "status":"curated","verification":"partial","evidence":"howtomakemi 页 2026-10-26 回读"}
]
```

- `evidence` 是工具元字段，只打印、不写进 case、不进正文（红线 #30）；
- 可选 `verified_at`/`updated_at` 缺省由 `db.upsert_case` 补 `_now()`。

### 前置校验（干跑也做，任一命中即整批拒绝）

1. 清单非空、每项有 `id`、路径合法；
2. 清单内 `id` 不重复（防后写覆盖前写）；
  3. case 若 **live 存在于 db** ⇒ 幂等跳过（忠于原 oneoff「已存在跳过、新的照写」）；
     db 有**软删行** ⇒ 拒绝（原 oneoff 会把它复活，本工具收紧为人工显式处理）；
  4. live case 若在**当前镜像**已存在 ⇒ 拒绝（db/镜像若脱节先重导，本工具不补建）；
5. 必填核心字段：`name`、`metrics` 非空 dict、`status`、`verification`；
6. `name`/`name_en` 过金额硬闸（PRD #183）；
7. 结构化字段类型对（metrics/replicability/sources 等须为 dict/list，防落库成字符串）；
8. 全同值不存在 ⇒ 整批跳过。

### 写入（仅 --apply）

1. **备份**：db `sqlite3.Connection.backup()` + 镜像带时间戳副本，落源文件同目录，失败退出码 2；
2. 对每条 case 调 `db.upsert_case(conn, row)`（`evidence` 剥掉、结构化字段保留 dict 交给 upsert
   自己 dump）→ `db.export_cases_to_json(conn, mirror)` 正式重导；
3. **零漂移回读**：新 case 字段等于输入（剥 `evidence`；`db.upsert_case` 自动补的
   `updated_at` 放行）、**原有 case 逐字段不变**、
   镜像总数 = 原数 + 新增数、rowid 序追加在末尾；任一漂移 ⇒ 报错退出码 1（备份可回滚）。

### 退出码

`0` 全绿（含全跳过）/ `1` 校验失败或漂移 / `2` 环境问题（备份失败等）。

## 四、隔离测试清单（临时库 + 临时镜像，不碰真台账）

1. 单条新增：db + 镜像同步，原 case 零漂移；
2. 批量新增 3 条：rowid 序追加、总数正确；
3. id 已存在（db live）⇒ 幂等跳过、新的照写；
4. id 已存在（镜像）⇒ 拒绝（脱节）；
5. 软删 id 复用 ⇒ 拒绝（防复活）；
6. 清单内 id 重复 ⇒ 拒绝；
7. 缺必填字段（name/metrics/status/verification）⇒ 拒绝；
8. `name` 带金额 ⇒ 金额闸拒绝；
9. 结构化字段类型错（metrics 传字符串）⇒ 拒绝；
10. `evidence` 不落库、不进镜像；
11. 同值全跳过：rc=0 且零写、无备份；
12. dry-run 零写、无备份；备份存在且为写前原样。

## 五、落地顺序与验证口径

1. 实现 `scripts/ingest_cases.py` + `scripts/test_ingest_cases.py`；
2. 纳入 `ci_offline_suite.SUITE` + 白名单锁 `TOOL_D_ADDED`；
3. 验证：工具测试 + `test_case_store` + `ci_offline_suite.py` 全绿、真值零污染；
   七道 pre-commit 闸全绿；真库只读干跑（用一条已存在的 case id 验证拒绝路径 + 一条假 id
   验证干跑计划）零写盘；
4. CHANGELOG 开新号 → 本地提交（推远端另行确认）。

## 六、存量 4 个脚本的处置（不删不移动）

工具 D 是**新造册的正式入口**。4 个存量 oneoff 不删不移动（历史可追溯），
**2026-12-16 已在 4 个脚本 docstring 顶部加迁移指针**（用户确认后落实）：docstring
第 1 行为确切一行「造新 case 请用 ingest_cases.py」（按用户指定措辞，原先的 3 行详细说明
已精简）。只动 docstring 注释、逻辑零改动（4 文件行尾保持 LF）。另在 4 个写口上方各加
1 行 `store-allow:` 豁免注释——历史 oneoff 保留原 `atomicio.write_*` 写口，改这 4 个文件
会触发 `check_store_bypass --staged` 扫到固有写口，按闸既定口径显式豁免。
