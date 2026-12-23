#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""腾讯云台账镜像全量对账与收口（真值唯一来源：`data/ledger.db`）。

## 为什么要有它（2026-12-23，#393 补记）

cod-dex 重发后，围绕「JSON 镜像和 db 不一致」连着补了多轮：先是一条
`tc_state`，再是 10 条同型、5 条反向、29 条缺字段、3 条 `draft_saved`、
2 条字段、7 处连带。每一轮只查被点到的字段，尺子逐轮加长，看起来像
「永远改不完」。本脚本把口径一次定死：**全字段一次扫完、幂等一次修完**，
以后发稿或人工改账后跑一遍 `--check` 即可，不再逐类发现。

## 唯一契约（严格对齐字段）

真值：`platform_posts` 中 `platform='tencentcloud'` 的每一行（按 `case_id`）。

| 镜像 | 字段 | 对应 db 列 |
|---|---|---|
| `data/yun_finalize.json[case]` | `tc_state` | `state` |
| `data/yun_finalize.json[case]` | `tc_article` | `remote_id` |
| `data/yun_finalize.json[case]` | `tc_draft` | `draft_id` |
| `data/publish_manifest.json[case].tencentcloud` | `state` | `state` |
| `data/publish_manifest.json[case].tencentcloud` | `remote_id` | `remote_id` |
| `data/publish_manifest.json[case].tencentcloud` | `draft_id` | `draft_id` |

- 空值与缺失等价（`None` / `""` / 缺键都算 `""`）；`publish_manifest.json`
  只为**已有 `tencentcloud` 子对象**的 case 对齐，不凭空新建条目。
- 仅当**新建 `tc_state`** 时顺带补一次 `tc_state_at = (published_at or updated_at)[:16]`；
  已有 `tc_state_at` 保留历史值（秒级精度、人工时点属留证，不强制改）。
- `yun_finalize.json` 里 `tc_state` 存在但 db 无对应行的 case 键报 `ORPHAN`
  提示，`--apply` 不动；顶层非 case 键 `"tencentcloud"`（11-05 遗留 Quake
  条目）在 `NON_CASE_KEYS` 中直接排除、不报不修。

## 明确不算漂移（避免战场无限扩大）

- `note` / `error` / `tc_note` 里的历史 articleId 叙述（#25 留证）；
- `publish_manifest.published_at` 未回填、`publish_manifest.url` 编辑器地址与
  公开页的历史口径差；
- `yun_finalize.tc_state_at` 既有值、`tc_published_at` 等自由字段；
- `data/campfire_snapshot_*`、`.selftest_backup/` 等快照备份。

## 用法

    python -X utf8 scripts/ledger_mirror_check.py            # 只读对账，默认
    python -X utf8 scripts/ledger_mirror_check.py --json     # 机器可读结果
    python -X utf8 scripts/ledger_mirror_check.py --apply    # 按 db 全量修复
    python -X utf8 scripts/ledger_mirror_check.py --check    # 显式只读

退出码：0=零差异；1=有差异（或 apply 后仍有差异）；2=输入/格式守卫失败。
`--apply` 写盘前断言两份 JSON 均为 `indent=2 + LF + 末尾换行` 规范，否则
拒绝写盘，避免一次对账产生整本重排 diff。
"""
import argparse
import json
import os
import sqlite3
import sys

from _bootstrap import DATA  # noqa: E402
import atomicio  # noqa: E402

DB = os.path.join(DATA, "ledger.db")
YUN = os.path.join(DATA, "yun_finalize.json")
MANIFEST = os.path.join(DATA, "publish_manifest.json")
PLATFORM = "tencentcloud"

# (镜像 JSON 字段, db 列名)
YUN_FIELDS = (("tc_state", "state"), ("tc_article", "remote_id"),
              ("tc_draft", "draft_id"))
PM_FIELDS = (("state", "state"), ("remote_id", "remote_id"),
             ("draft_id", "draft_id"))

# 顶层非 case 键：有 tc_state 但不参与 db 对账（仅 ORPHAN 提示）
NON_CASE_KEYS = frozenset({"tencentcloud"})


def _s(v):
    """None / 缺键 与空串等价；其余转字符串。"""
    return "" if v is None else str(v)


def read_truth(db_path=DB):
    """读 db 腾讯云真值，返回 {case_id: {列名: 字符串}}。"""
    con = sqlite3.connect(db_path)
    con.row_factory = sqlite3.Row
    try:
        rows = con.execute(
            "SELECT case_id, state, remote_id, draft_id, "
            "published_at, updated_at FROM platform_posts "
            "WHERE platform = ?", (PLATFORM,)
        ).fetchall()
    finally:
        con.close()
    return {r["case_id"]: {k: _s(r[k]) for k in
                           ("state", "remote_id", "draft_id",
                            "published_at", "updated_at")}
            for r in rows}


def _diff(scope, cid, field, old, new):
    return {"scope": scope, "case": cid, "field": field,
            "old": _s(old), "new": _s(new)}


def scan(yun_obj, pm_obj, truth):
    """返回 (差异列表, 孤儿提示列表)；纯函数，不写盘。"""
    diffs, orphans = [], []
    for cid, row in truth.items():
        # ① yun_finalize.json（只读比对，不修改入参）
        entry = yun_obj.get(cid)
        entry = entry if isinstance(entry, dict) else {}
        is_new_state = "tc_state" not in entry
        for jf, df in YUN_FIELDS:
            old, new = _s(entry.get(jf)), row[df]
            if old != new:
                diffs.append(_diff("yun_finalize", cid, jf, old, new))
        if is_new_state:
            # 新建 tc_state 时补一次状态变更时刻（分位）；已有值保留历史留证
            stamp = (row["published_at"] or row["updated_at"])[:16]
            diffs.append(_diff("yun_finalize", cid, "tc_state_at", "", stamp))
        # ② publish_manifest.json（只为已有子对象对齐，不新建）
        pm_entry = pm_obj.get(cid)
        if isinstance(pm_entry, dict) and isinstance(pm_entry.get(PLATFORM), dict):
            t = pm_entry[PLATFORM]
            for jf, df in PM_FIELDS:
                old, new = _s(t.get(jf)), row[df]
                if old != new:
                    diffs.append(_diff("publish_manifest", cid, jf, old, new))
    # ③ 孤儿提示（不修）
    for cid, entry in yun_obj.items():
        if cid in truth or cid in NON_CASE_KEYS or not isinstance(entry, dict):
            continue
        if entry.get("tc_state"):
            orphans.append({"scope": "yun_finalize", "case": cid,
                            "tc_state": entry["tc_state"],
                            "reason": "db 无对应腾讯云行"})
    return diffs, orphans


def _canon(obj):
    return json.dumps(obj, ensure_ascii=False, indent=2) + "\n"


def _apply_scope(path, obj, scope_diffs, diffs):
    """在内存对象上应用某一镜像的差异；格式不规范则拒绝写盘。"""
    for d in scope_diffs:
        target = obj.setdefault(d["case"], {})
        if d["scope"] == "publish_manifest":
            target = target.setdefault(PLATFORM, {})
        target[d["field"]] = d["new"]
    try:
        with open(path, "r", encoding="utf-8", newline="") as f:
            original = f.read()
    except OSError as exc:
        print("[mirror] 读取失败 %s: %s" % (path, exc), file=sys.stderr)
        return None
    try:
        parsed = json.loads(original)
    except ValueError as exc:
        print("[mirror] JSON 损坏 %s: %s" % (path, exc), file=sys.stderr)
        return None
    # 格式守卫：只接受 indent=2 / LF / 末尾换行的规范文件，防止整本重排
    if _canon(parsed) != original:
        print("[mirror] 格式守卫拒绝 %s：非 indent=2 + LF + 末尾换行规范，"
              "请先人工确认格式再 --apply" % path, file=sys.stderr)
        return None
    text = _canon(obj)
    if text != original:
        atomicio.write_text(path, text, newline="")
        print("[mirror] 已写 %s（%d 处字段）" % (path, len(scope_diffs)))
    return parsed


def run(db_path=DB, yun_path=YUN, pm_path=MANIFEST, apply=False):
    """返回 (退出码, 差异列表, 孤儿提示列表)。"""
    try:
        truth = read_truth(db_path)
        with open(yun_path, "r", encoding="utf-8") as f:
            yun_obj = json.load(f)
        with open(pm_path, "r", encoding="utf-8") as f:
            pm_obj = json.load(f)
    except (OSError, ValueError, sqlite3.Error) as exc:
        print("[mirror] 输入失败: %s" % exc, file=sys.stderr)
        return 2, [], []
    diffs, orphans = scan(yun_obj, pm_obj, truth)
    if diffs and apply:
        for path, obj, scope in ((yun_path, yun_obj, "yun_finalize"),
                                 (pm_path, pm_obj, "publish_manifest")):
            sub = [d for d in diffs if d["scope"] == scope]
            if sub and _apply_scope(path, obj, sub, diffs) is None:
                return 2, diffs, orphans
        # 写盘后重新只读对账，确认幂等
        with open(yun_path, "r", encoding="utf-8") as f:
            y2 = json.load(f)
        with open(pm_path, "r", encoding="utf-8") as f:
            p2 = json.load(f)
        diffs, orphans = scan(y2, p2, truth)
    return (1 if diffs else 0), diffs, orphans


def main(argv=None):
    ap = argparse.ArgumentParser(description="腾讯云台账镜像全量对账 / 收口")
    ap.add_argument("--check", action="store_true", help="只读对账（默认）")
    ap.add_argument("--apply", action="store_true", help="按 db 真值全量修复")
    ap.add_argument("--json", action="store_true", help="输出机器可读 JSON")
    ap.add_argument("--db", default=DB)
    ap.add_argument("--yun", default=YUN)
    ap.add_argument("--manifest", default=MANIFEST)
    args = ap.parse_args(argv)
    rc, diffs, orphans = run(args.db, args.yun, args.manifest, apply=args.apply)
    if args.json:
        print(json.dumps({"ok": rc == 0, "diffs": diffs, "orphans": orphans},
                         ensure_ascii=False, indent=2))
    else:
        print("[mirror] db 腾讯云 %d 行 | 差异 %d | 孤儿提示 %d"
              % (len(read_truth(args.db)), len(diffs), len(orphans)))
        for d in diffs[:50]:
            print("  DIFF %s/%s.%s: %s → %s"
                  % (d["scope"], d["case"], d["field"], d["old"] or "(空)",
                     d["new"] or "(空)"))
        if len(diffs) > 50:
            print("  ... 另有 %d 处" % (len(diffs) - 50))
        for o in orphans:
            print("  ORPHAN %s: tc_state=%s（%s）"
                  % (o["case"], o["tc_state"], o["reason"]))
        if rc == 0:
            print("[mirror] ✓ 全表零差异")
    return rc


if __name__ == "__main__":
    sys.exit(main())
