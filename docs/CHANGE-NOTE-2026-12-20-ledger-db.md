# 变更说明：data/ledger.db 入库 + selftest 还原保原字节

| 项目 | 内容 |
|---|---|
| 变更编号 | #367 |
| 提交 | `2f0a6451838c16438739309e64d2e44232a0a4e0`（2026-12-20 17:09 +0800） |
| 变更类型 | 工程 / 数据管理（chore + fix） |
| 影响文件 | 5 个（+110 / −13，另新增二进制 `data/ledger.db` 6,832,128 字节） |
| 一句话摘要 | 把 SQLite 真值台账 `data/ledger.db` 纳入版本控制；同时修掉「跟踪后 selftest 还原会改字节，导致每轮多一条二进制 diff、CI 数据污染闸变红」的问题。 |

## 1. 背景与问题

用户要求把 `data/ledger.db`（6.8MB，WAL 模式 SQLite，台账真值库）提交入库。原 `.gitignore` 明确写了不入库的三条理由，其中一条是 CI：

- `.github/workflows/ci.yml` 的「断言数据未被自测污染」步骤会跑 `git status --porcelain data/`，任何 `data/` 下的变化都判红。
- `selftest.py` 每轮都会备份并还原 `data/`，其中 `ledger.db` 走 SQLite backup API（不是文件复制——2026-11-20 踩过 WAL 回放导致固件「假还原」的坑）。
- 实测：同一逻辑状态，backup API 写回的字节与备份前不同（还原前 sha256 前缀 `a6492185ec8e`，还原后 `ac331429d171`）。
- 结论：直接 `git add -f data/ledger.db` 会让 CI 每轮判红，本地每跑一次 selftest 也会弄脏工作区。

与用户确认后，采取「**先修 selftest，再入库**」方案。

## 2. 变更内容

### 2.1 `selftest.py`（+90 / −7）

核心思路：备份时额外保存一份「备份前原字节」，还原时若**逻辑内容确实回到基线**就用原字节写回；否则保留 backup API 结果，不掩盖真污染。

| 改动 | 说明 |
|---|---|
| 新增 `DB_RAW_NAME = "ledger.db.orig-bytes"` / `DB_ORIG_BYTES` | 旁路文件只存在于 `.selftest_backup/`（已忽略、不进 git），存放备份前主库文件的原始字节 |
| `make_backup()` 先 `PRAGMA wal_checkpoint(TRUNCATE)` | 把 WAL 合并进主库后再取原字节，保证原字节 = 完整逻辑状态（不丢已提交事务），且无未合并 `-wal` |
| `make_backup()` 写入旁路文件 | 备份目录清理旧文件后，把 `DB_ORIG_BYTES` 写到 `.selftest_backup/ledger.db.orig-bytes` |
| 新增 `write_raw_db(dst, raw)` | 先删 `-wal`/`-shm` 再 `atomicio.write_bytes`，带重试 |
| 新增 `finish_db_restore(dst, base)` | `restore_db` 之后调用：只有 `db_stats(dst) == 基线`（selftest 固件清零、总数一致）才写回原字节；不满足则不动（宁可留 diff 也不掩盖污染） |
| `finally` 还原循环 | 跳过 `DB_RAW_NAME`（不把旁路文件当数据搬回 `data/`）；`ledger.db` 还原成功后接 `finish_db_restore(dst, DB_BASELINE)` |
| `rollback_stale_backup()`（崩溃回滚） | 同样跳过 `DB_RAW_NAME`；`ledger.db` 的基线取备份快照 `db_stats(src)`，逻辑一致时同样写回原字节 |

还原流程（新）：

```
备份： live ledger.db → wal_checkpoint(TRUNCATE) → 读原字节(内存+旁路)
        → copytree 备份 data/ → backup API 快照写 BACKUP/ledger.db → DB_BASELINE
自测：  正常跑，会写真库、注入 selftest 固件
还原：  for 备份目录文件（跳过 .running 与 ledger.db.orig-bytes）
          ledger.db → restore_db()（删 WAL + backup API）
                      → finish_db_restore()：逻辑回到基线？→ 是：写回原字节
                                                           → 否：保留 API 结果
          其余文件 → restore_file()
```

### 2.2 `.gitignore`（+7 / −6）

- 删除 `data/ledger.db` 忽略行，改为入库；更新注释说明「12-20 起入库、只入库 checkpoint 后的主库文件」。
- `data/ledger.db-wal`、`data/ledger.db-shm` 仍保持忽略。
- 本地每日备份仍由 `scripts/backup_ledger.py` 落在 `_backups/`（不变）。

### 2.3 `.gitattributes`（+1）

- 二进制段新增 `*.db binary`，避免任何文本换行转换影响数据库文件。

### 2.4 入库数据快照（`data/ledger.db`）

- 大小 6,832,128 字节；WAL 模式，`PRAGMA integrity_check = ok`，提交时已 checkpoint、无 `-wal`。
- 表行数：`case_library` 615 ／ `cases` 545 ／ `platform_posts` 682 ／ `verifications` 187。
- 远端 Git blob：`c6e2737f179d878e9874f08764742f9df48a6b4a`（6832128 bytes）。

### 2.5 `docs/CHANGELOG.md`（+12）

- 追加 `#367` 条目（第 2324 行），记录背景、改动、验收与注意事项。

## 3. 行为变化

| 场景 | 变更前 | 变更后 |
|---|---|---|
| `data/ledger.db` 版本控制 | 被忽略，不入库 | 入库，可跨机器拿到完整快照、可回滚 |
| selftest 跑完后的 `ledger.db` 字节 | 逻辑相同但字节与跑前不同 | 逻辑回到基线时**逐字节一致**，工作区无 diff |
| selftest 后逻辑未回到基线（异常） | 只有硬自检报错 | 硬自检仍报错，且**不会**用原字节掩盖问题（保留 API 还原结果） |
| CI「数据未被自测污染」 | 跟踪后会每轮判红 | 保持绿 |
| `.gitattributes` 对 `.db` 文件 | 按文本自动处理 | 明确标记为 binary |

## 4. 验收记录

- **完整 selftest 实跑**（2 分 58 秒）：还原后 `sha256(data/ledger.db)` = `a6492185ec8ead59a43feef5073a3d99a806229cbd637285d69417fa7fc82470`，与跑前**逐字节一致**；`git status` 无 `data/` 脏 diff；`.selftest_backup/ledger.db.orig-bytes` 已生成；`data/secrets.json` 完好（`ai_model=Sage-A1.5-1124`、真 key 在位）。
- **selftest 结果**：121 通过 / 1 失败。失败项为 `[10]` 假 key 任务等待 150 秒仍 `state=running`（联网异步任务等待超时，与本次改动无关；还原步骤已成功）。
- **提交前七道闸**：全过（第 2 道行尾检查 4 个文本文件通过、1 个二进制跳过；第 5 道 B站回归因改动文件不在依赖闭包跳过）。
- **远端回读**：`post-commit` 自动推送 `origin/main`；`git ls-remote` / `fetch` 均为 `2f0a645`；远端 `CHANGELOG.md` 含 `#367`；`rewrite_ledger.py --check` OK；工作区 clean。

## 5. 风险与注意事项

1. **WAL 与提交**：后续每次提交 `data/ledger.db` 前要确认没有未合并的 `-wal`（刚写过库先做 `wal_checkpoint(TRUNCATE)` 或确保写库连接都已正常关闭 checkpoint），否则提交的可能是旧页。
2. **仓库体积**：`ledger.db` 为二进制大文件（约 6.8MB），每次修改提交都会新增一个 blob（git 会压缩/去重，但历史体积会随发布次数增长）。若后续过于频繁可改为定期快照而不每次发布都提交。
3. **异常路径仍会留 diff**：selftest 若真的把逻辑改坏（固件未清、条数不符），`finish_db_restore` 不写回，`data/ledger.db` 会显示为已修改——这是有意的（防止污染被字节还原掩盖）。
4. **回滚方法**：整体回退用 `git revert 2f0a645`；如只想恢复「不入库」：恢复 `.gitignore` 里的 `data/ledger.db` 行并执行 `git rm --cached data/ledger.db`（`selftest.py` 的保字节改动可保留，无害）。

## 6. 涉及文件清单

| 文件 | 增 / 删 | 说明 |
|---|---|---|
| `selftest.py` | +90 / −7 | 备份原字节、逻辑回到基线时写回原字节、两处还原循环跳过旁路文件 |
| `.gitignore` | +7 / −6 | 解除 `ledger.db` 忽略、更新注释 |
| `.gitattributes` | +1 / −0 | 新增 `*.db binary` |
| `data/ledger.db` | 新增（6,832,128 B） | 台账真值库快照 |
| `docs/CHANGELOG.md` | +12 / −0 | 追加 `#367` |
