# 工具 A 收敛方案：`backfill_remote_id.py`（2026-12-16）

> 本文是 `ONEOFF_CONSOLIDATION_DESIGN.md` 中工具 A 的**逐脚本落地方案**。
> 状态：**方案阶段**，未写实现、未删任何 oneoff 脚本、未碰任何写端点。

## 一、先纠正一个前提：82 个不能整体收敛成一个工具

逐脚本只读盘点 82 个含 `remote_id` 字面（`remote_id` 大小写敏感；另有 `verify_wechat_published.py` 用大写变体，不计入）的脚本后，结论与最初的粗估不同：

**82 个里几乎没有"纯 remote_id 回填"的干净样本。** 它们绝大多数是事故驱动的**混合修复脚本**——`remote_id` 只是顺带写的一个字段，主目的是改 `state` / `note` / `title` / `published_at` / `draft_id`，或做删除去重。字段集合统计（51 个真写脚本）：

| 写字段组合 | 脚本数 |
|---|---|
| 未提取到明确字段（SQL 参数化写法各异） | 21 |
| `note` 单独 | 3 |
| `remote_id` 单独 | 3 |
| `note,published_at,remote_id,title` 等 4-9 字段混合 | 24 |

也就是说：**"把 82 个脚本收敛成工具 A"这个目标本身不成立**——强行套一个工具会丢掉每个脚本里 state/note/title/pt 的修复语义（红线 #9/#10/#26）。

## 二、正确的收敛口径：动作级，不是脚本级

工具 A 只做一件事：**从证据文件把 `remote_id` 回填到 db 空值和 manifest 单条**——即 `fix_xhs_backfill_11_20261216.py` 里那段成熟骨架（备份 → rowcount 校验 → 单条 UPDATE → 零漂移复核）。它是**动作级**工具：一个混合脚本里的"回填 rid"那几行可以被它替代，但脚本里改 state/note 的部分不动。

收益定位诚实化：工具 A 的价值是**让未来新增的 rid 回填不用再写第 83 个一次性脚本**，而不是消灭已有的 82 个。

## 三、82 脚本逐组处置（只读盘点结果，分组不删）

| 组 | 数量 | 处置 |
|---|---|---|
| ① 只读探针/非写脚本 | 20 | **不收敛**。无写动作（probe/diag/verify/list/scan 或只回读打印），保留作审计痕迹 |
| ② 纯 rid 回填（可整体迁移） | 0 | 无干净样本；最接近的 3 个见下 |
| ③ 混合修复含 rid 写入 | 45 | **动作级迁移**：仅"回填 rid"段落可用工具 A，state/note/title/pt 修复保留 |
| ④ 含 rid 读取/状态修复 | 18 | **不迁工具 A**：rid 只作读取判断或本就是状态修复（mark/reject/delete/clean），归工具 B/人工 |

> 自动分组的字段提取在参数化 SQL 上有误判（21 个"未提取字段"），故每组名单仅供导航；实现第一批时逐脚本人工核对为准。分组逻辑与完整名单见本次会话盘点输出。

最接近纯回填、可作工具 A 迁移样本的 3 个：
- `fix_xhs_backfill_11_20261216.py`（参照模板，备份+rowcount+零漂移+dry-run 全齐）
- `fix_ledger_round2_20261111.py`
- `fix_xhs_vectosolve_20261215.py`

## 四、工具 A 接口契约

### CLI

```
python -X utf8 scripts/backfill_remote_id.py --in <清单.json>          # 默认 dry-run：只读校验+打印将写什么
python -X utf8 scripts/backfill_remote_id.py --in <清单.json> --apply   # 才写盘
```

### 输入清单（数据驱动，真值不硬编码进工具）

```json
[
  {"case_id":"viktor","platform":"xhs","remote_id":"6b1a2a3f...","draft_id":"","url":"","evidence":"live:user/posted?tab=0"}
]
```

- `case_id` + `platform` 定位唯一行；`remote_id` 是调用方已从线上回读核验的真值；
- `draft_id`/`url` 可选，只补空不覆盖；`evidence` 记来源字符串（不进正文，红线 #30）。

### 前置校验（dry-run 也做，命中即整批拒绝）

1. db 行存在、`state=published`；
2. `remote_id` 为空或缺失——**不覆盖已有值**（已有值不同 ⇒ 报冲突，交人工裁定）；
3. 该 `remote_id` 未被其他 `(case_id,platform)` 占用（串号检测）；
4. 证据文件里该 ID 唯一命中（若清单带证据路径）。

### 写入（仅 --apply）

1. **备份**：db 用 `sqlite3.Connection.backup()`、manifest 用带时间戳副本，失败即中止；
2. **单条 patch**：db `UPDATE platform_posts SET remote_id=? WHERE case_id=? AND platform=? AND (remote_id IS NULL OR remote_id='')`；manifest 用 `patch_manifest_one(cid, plat, {...})`（红线 #22/#24，禁整本重洗）；
3. **rowcount 校验**：每条断言 `rowcount==1`，否则整批回滚；
4. **零漂移回读**：非目标字段逐字段比对未变、`remote_id` 等于真值、db 其它行不变、manifest 总数不变、行尾合规。

### 退出码

`0` 全绿 / `1` 校验失败或漂移 / `2` 环境问题（备份失败等）。

### 与现有工具的关系（复用 vs 新增）

| 现成能力 | 复用方式 |
|---|---|
| `db.upsert_post` | 不用它写 rid（它是 upsert 全字段、会碰 state）；工具 A 走自己的单字段 UPDATE |
| `db._later_ts`（#330） | 本工具不碰时点，无需复用；工具 B 才用 |
| `patch_manifest_one` | **直接复用**做 manifest 单条 patch |
| `atomicio` / `sc.backup` | **直接复用**参照模板的原子写与备份 |
| `repair_manifest_fields.py` | 不复用：它是整本 db→manifest 合并，口径不同（红线 #22 忌整本） |

## 五、隔离测试清单（临时库 + 临时 manifest，不碰真台账）

1. 补空成功：db 与 manifest 的 rid 都写入、其它字段零漂移；
2. 已有值不覆盖：db rid 非空时拒绝、不写；
3. ID 串号冲突：同一 rid 被别处占用 ⇒ 整批拒绝；
4. state 前置：草稿/deleted 行拒绝；
5. 备份生成：`--apply` 后 db/manifest 备份存在且为写前原样；
6. dry-run 不写：缺省跑完磁盘零变化；
7. rowcount 失败回滚：mock `rowcount=0` ⇒ 抛出且未落盘；
8. 行尾/总数：manifest 写后 LF、无末尾换行、总数不变。

## 六、验证口径（落地时每轮都跑）

- `python -X utf8 -m unittest scripts.test_backfill_remote_id` 全绿；
- `test_ledger` / `case_store --check` / `ci_offline_suite.py` 全绿、真值零污染；
- 七道 pre-commit 闸全绿；
- 拿 `fix_xhs_backfill_11` 的 11 条作**只读回放**（dry-run 模式喂清单，断言输出与模板一致的写入计划，不真写）。

## 七、落地顺序（待确认后执行）

1. 实现 `scripts/backfill_remote_id.py` + `scripts/test_backfill_remote_id.py`；
2. 纳入 `ci_offline_suite.py` SUITE + 白名单回归锁；
3. 逐脚本人工核对组③的 45 个，标注其中"回填 rid 段"可迁的清单（不改写脚本本身）；
4. 全量验证 → CHANGELOG 开新号 → 提交（推不推另行确认）。

**硬边界重申**：全程不删、不移动任何 oneoff 脚本；不碰平台写端点；工具只接受调用方已核验的真值。
