# oneoff 写类脚本收敛设计（2026-12-16）

## 背景与目标

`scripts/_oneoff/` 有 **479** 个一次性脚本（全部已 git 跟踪、已在远端，无 push 缺口）。其中 **95 个碰真值字段**（`remote_id` 82 / `published_at` 61 / `draft_id` 47 / `UPDATE` 32 / `upsert_post` 12 / `patch_manifest` 8）。它们解决了当时的具体问题，但：

- 每个案例写一个脚本，真值**硬编码进脚本**（如 `wx_published_id_backfill` 里写死 macwall/nutria 的真 ID）；
- dry-run / 备份意识参差（全库 117 个有 dry-run 类开关、78 个有备份，写类里比例更低）；
- 直接 `UPDATE platform_posts` / 整本 `save_manifest_obj` / 手 dump `cases.json`，容易踩红线 #22（真值以 db 为准、禁止整本重洗）、#23（清字段不能靠 upsert）、#24（manifest 单条 patch）。

**目标**：把高频写动作收敛成 3 个参数化正式工具（真值从输入来、不硬编码），统一骨架带 dry-run / 备份 / 单条 patch / 零漂移回读 / 隔离测试。

**不做什么**（硬边界）：
1. **不删、不移动任何 oneoff 脚本** —— 它们是历史操作的可审计记录，删除不可逆且违反红线；本设计只新增正式工具，旧脚本保留原样，逐个标记「已可迁移」。
2. 不整本重写台账、不与发布/晋升并发（红线 #27）。
3. 不碰平台写端点、不联网取数；工具只接受调用方已核验的真值。

## 统一骨架（三个工具共同遵守）

每个正式工具都是「参数化 CLI + 数据驱动输入」：

```
python -X utf8 scripts/<tool>.py --in <清单.json>            # 默认 dry-run：只打印将写什么、校验冲突，不写盘
python -X utf8 scripts/<tool>.py --in <清单.json> --apply     # 才写盘
```

骨架 8 步（参照 `fix_xhs_backfill_11_20261216.py`、`repair_manifest_fields.py` 的成熟形态）：

1. **加载清单**：`--in` 指向 JSON 数组，每项 `{case_id, platform, <目标字段>: <真值>}`。真值由调用方从线上回读/审计得出，工具不猜、不联网。
2. **前置校验**：每个 `(case_id, platform)` 必须在 db 有对应行、state 符合工具前置条件；冲突检测（如 `remote_id` 已被别的 case 占用）→ 命中即整批拒绝，不部分写。
3. **备份**：`--apply` 前备份将写的文件（db 用 `sqlite3.Connection.backup()` 到 `<name>.bak-<时间戳>`；manifest/cases.json 用带时间戳副本）。备份失败 ⇒ 中止。
4. **单条 patch，不整本重洗**：db 用 `UPDATE ... WHERE case_id=? AND platform=?` 只 SET 目标字段；manifest 用 `multiplatform.state.patch_manifest_one()`；cases.json 用 `db.upsert_case()` 单条 + `export_cases_to_json()` 重导镜像。全遵守红线 #22/#23/#24。
5. **rowcount 校验**：每条 UPDATE 断言 `rowcount==1`，否则回滚整批（参照 `fix_xhs_backfill` 第 200 行）。
6. **零漂移回读**：写后回读，断言非目标字段逐字节未变、目标字段等于真值；任一漂移 ⇒ 报告并（能回滚则）回滚。
7. **只前进不回退**（涉及时点时）：`published_at` 取 `max(db现值, 输入值)`（复用本轮 #330 `db._later_ts` 口径），不许时点回拨。
8. **退出码**：0 全绿 / 1 校验失败或漂移 / 2 环境问题（备份失败等）。dry-run 也做 1-2-6 的只读校验，只是不执行 3-5。

## 三个工具设计

### 工具 A：`backfill_remote_id.py` —— remote_id 回填（第一批，最高频 82 脚本）

- **覆盖动作**：从线上回读拿到真 ID → 补进 db `remote_id`（原值为空）+ manifest 单条 patch（`remote_id`/`draft_id`/`url`）。
- **输入清单**：`[{"case_id":"macwall","platform":"wechat","remote_id":"2247485063","draft_id":"...","url":"..."}]`
- **前置条件**：db 行存在；`state` 为 `published`；`remote_id` 为空或缺失（**不覆盖已有值**）；该 ID 未被其他 case 占用。
- **写入**：db 单条 `UPDATE platform_posts SET remote_id=? WHERE case_id=? AND platform=? AND (remote_id IS NULL OR remote_id='')`；manifest `patch_manifest_one`。
- **不变量**：只补空、不覆盖；已有值不同 ⇒ 报冲突不写（交人工裁定，红线「数字裁定需用户点头」）。
- **参照**：`fix_xhs_backfill_11_20261216.py`（现成的备份+rowcount+零漂移+dry-run 模板）。
- **测试**：隔离临时库 + 临时 manifest，覆盖「补空成功 / 已有值不覆盖 / ID 冲突拒绝 / 备份生成 / 零漂移 / dry-run 不写」。

### 工具 B：`fix_published_at.py` —— published_at 修正（61 脚本）

- **覆盖动作**：按 db 真值恢复被陈旧 JSON `at` 打回的发表时点（本轮 #330 已在写出口 `db.upsert_post` 加 `_later_ts` 挡回拨，本工具补**存量修正**）。
- **输入清单**：`[{"case_id":"verse","platform":"toutiao","published_at":"2026-12-15 09:17"}]`
- **前置条件**：db 行 `state=published`；输入时点合法。
- **写入**：db 单条 UPDATE 只 SET `published_at`（取 `_later_ts(现值,输入值)`，只前进不回退）；manifest 对应条目的 `at`/`published_at` 同步（红线 #24：`published_at` 以 JSON 为准的那条例外，这里显式同步两边）。
- **不变量**：时点只前进不回退；草稿/deleted 行不写 pt（红线 #19）。
- **参照**：`repair_manifest_at_regression.py` + `db._later_ts`。
- **测试**：回拨拒绝、前进放行、草稿行拒绝、零漂移。

### 工具 C：`cases.json` 字段修正（39 脚本）—— 优先评估复用，未必新建

- **现状**：`case_store.save_case()` / `db.upsert_case()` + `db.export_cases_to_json()` 已是正式写出口；多数脚本（如 `backfill_campfire_caliber_20261130.py`）本就该调它们而不是手 dump。
- **方案**：先出「39 脚本 → 现有接口」迁移对照表，逐条判断能否直接改用现有 `case_store`；只有确有新动作模式才新建工具 C。
- **硬边界**：红线 #22——db 是子集、JSON 是超集，**禁止从 db 重建整本写回**（曾把 81 条洗成 1 条）；单条 patch 只动目标 case。

## 95 脚本迁移映射（分组，不删）

| 工具 | 覆盖脚本关键词 | 涉及数量（约） | 处理方式 |
|---|---|---|---|
| A backfill_remote_id | `wx_published_id_backfill` / `fix_xhs_backfill` / `*_backfill_*` / remote_id 回填类 | 82（关键词命中，含交叉） | 标记「已可迁移到 A」，脚本保留 |
| B fix_published_at | `repair_manifest_at_regression` / `published_at` 修正类 | 61 | 标记，脚本保留 |
| C cases.json | `backfill_*_caliber` / 手 dump cases.json 类 | 39 | 先做对照表评估复用 |
| 只读探针（不收敛） | probe/verify/check/audit | ~175 | 无写动作，不纳入本次收敛 |

> 数字为关键词命中数、有交叉（一个脚本可能同时含 remote_id 和 published_at）；精确分组在实现第一批时逐脚本核对。

## 验证口径（每轮都跑）

1. 新工具配套隔离测试（临时库 + 临时 manifest，绝不碰真台账）。
2. `test_ledger` / `test_case_store` / `ci_offline_suite.py` 全绿、零污染。
3. 七道 pre-commit 闸全绿（tmp / eol / write_eol / wechat_regress / gate_scope / store_bypass / bootstrap）。
4. 工具 README/文件头写清用法与红线约束；CLI `--help` 可见 dry-run/apply 语义。

## 实现顺序（待用户确认后执行）

1. **第一批**：工具 A `backfill_remote_id.py` + 隔离测试 → 全量验证 → 提交。
2. **第二批**：工具 B `fix_published_at.py` + 测试 → 验证 → 提交。
3. **第三批**：工具 C 迁移对照表（评估复用，可能不新建）→ 验证 → 提交。
4. 全程不删 any oneoff；每批结束在 CHANGELOG 开新号记录。

"
