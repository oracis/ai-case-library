# campfire 双重编码中间态存档（2026-11-30 那次写盘事故）

2026-11-30 21:0x 做 campfire「$500K 从 MRR 改判 ARR」的回源纠正（`#264`）时，
`backfill_campfire_caliber_20261130.py` 把 `SELECT *` 拿到的 JSON **字符串**
（外加手 `json.dumps` 的 `metrics`）整行回传 `db.upsert_case()`，而后者对
`CASE_JSON_FIELDS` 自己还会 `dumps` 一次 ⇒ 库里 16 个 JSON 字段全变成
「JSON 字符串套 JSON 字符串」，镜像 `data/cases.json` 解一层后留下的是**字符串**而不是对象。

随后 `repair_campfire_metrics_doublejson_20261130.py` 逐字段解回、重写、重导镜像，修好了。

## 这份存档是什么

写盘前脚本会在 `tmp/` 下 `copy2(MIRROR)` 存一份快照。那轮一共留了 5 份，
但内容其实只有 3 种：

| 状态 | 时刻 | 内容 | 现在在哪 |
|---|---|---|---|
| A 前置态 | 21:06:48 | 602 条，`caliber=mrr`、`metrics.mrr=500000`、`updated_at=2026-10-26` | **本目录** + git blob `bee9a61b` |
| **B 中间态** | 21:07:20 / 21:08:10 | 602 条，`caliber=arr`，但 16 个 JSON 字段是**字符串** | **本目录（唯一副本）** |
| C 净态 | 21:08:27 | 602 条，`caliber=arr`、`metrics` 为 ARR 对象、`updated_at=2026-11-30` | **本目录** + git blob `12a914ac`（提交 `ba17b8b`） |

2026-12-04 清理 `tmp/` 时 5 份整目录删除。事后核对：A、C 在 git 里都有逐字节副本，
**B 从未被提交过**（74 个历史 `cases.json` blob 里搜双重编码特征 `"metrics": "{\"` 命中 0），
删掉即不可再生 —— 所以把 B 从 `_backups/`（`.gitignore:174`，那里可能兜住密钥，规则不该为它破例）
搬到 `data/` 下入库，与 `data/juejin_retired_2026-11-02/` 同口径。

A、C 原本只靠 git blob 存着（`#316` 的判断是「一条命令可重取，不必重复存 7.4 MB」）。
2026-12-04 用户改口径：**三态都落到本目录**，理由是 `verify_restore.py` 的 ① 项
才从 SKIP 变成真实比对（现在 6 项全 PASS、0 SKIP），且三份并列放一起才看得出
「只差 campfire 那几个字段」。落盘时逐个用 `git hash-object --path` 校过，
与 blob 全 sha 逐字节相同，入库的仍是原文。

## 文件

- `A_mrr_pre_602.cases.json` —— 前置态全文（602 条，3,698,887 B，`caliber=mrr`）
- `B_doubleencoded_602.cases.json` —— 中间态全文（602 条，3,699,072 B，与 C 只差 `campfire` 那条的 16 个 JSON 字段）
- `C_arr_clean_602.cases.json` —— 净态全文（602 条，3,699,502 B）
- `campfire_B_record.json` —— 只那一条，7 KB，想看细节不必开 3.6 MB
- `verify_restore.py` —— 五项检查（① 因 A/C 落盘展开成两条，实跑 6 行全 PASS、0 SKIP）

## B 是重建的，不是原文

原始文件已删且当年没落 hash，**字节级无法证明与当年一致**。能证的是语义与导出口径一致：

重建规则 = 对 C 的同一对象**再做一次** `json.dumps(obj, ensure_ascii=False)`，非 JSON 字段原样。
因为那次 bug 的路径是确定的，这个变换可逆、且可被复现验证。

## 怎么验

```bash
cd D:/ai-case-library
python -X utf8 data/campfire_snapshot_2026-11-30/verify_restore.py
```

五项检查：

| # | 检查 | 说明 |
|---|---|---|
| ① | A / C 与 git blob 逐条相等 | 本目录有副本；缺失时自动取 git，取不到标 SKIP |
| ② | C 重 dump 与原 blob 逐字节相等 | 证明格式本身可逐字节复现（2,713,976 B） |
| ③ | B == 对 C 再 dumps 一次 | 重建规则 |
| ④ | **用真 `db` 模块重现当年 bug，导出结果 == B** | 关键一条：等于用同一份代码把 bug 重跑一遍 |
| ⑤ | `decode_field(B) == C`（36/36 字段） | 按 repair 脚本的语义反向解码 |

## 想把 A / C 从 git 重新取回

本目录已有副本，只有被误删时才需要重取（会写回同名文件，字节与 blob 完全相同：

```bash
git cat-file -p bee9a61b > data/campfire_snapshot_2026-11-30/A_mrr_pre_602.cases.json
git cat-file -p 12a914ac > data/campfire_snapshot_2026-11-30/C_arr_clean_602.cases.json
```

⚠ 用 Git Bash / cmd 的重定向（原始字节）。PowerShell 的 `>` 会写 UTF-16LE + BOM，
文件变双倍大、`json.load` 直接报错，而 `git check-ignore` 仍是绿的。
