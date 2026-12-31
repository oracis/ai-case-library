#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""删稿留痕巡检（只读）：删完稿跑一遍，确认留痕行齐全、没有活字段还指着已删 id。

背景（2027-01-01）：旧稿删除后按红线 #6 不得重发，台账里要留一行「发过、已删」
的痕迹。留痕写错不会立刻报错，只会在下次发布 / 对账时出事：
  · 旧 id 还挂在 appmsgid / published_appmsgid 上（看着像活引用）；
  · 同标题正稿存在、留痕行却没标 deleted_appmsgid ⇒ 对账按标题精确匹配会把
    正稿 id 写回旧行（2027-01-01 实测的 ext-ep-007-openttd 场景）；
  · db remote_id 仍指向已删 id。
本脚本把检查固化，删稿后直接跑（只读，不写盘）。

检查范围：三本 JSON 台账（wechat_published.json / wechat_standalone.json /
publish_manifest.json）+ data/ledger.db 的 platform_posts。

留痕行 = status/state 为 deleted/removed，或带 deleted_appmsgid / superseded_appmsgid。

四项判据（每条留痕行）：
  1. 留痕字段：有 deleted_appmsgid / superseded_appmsgid；旧式 status=deleted 行
     没有留痕字段 → WARN（历史格式，sync 已跳过，可选清理）；
  2. 活字段不指向已删 id：appmsgid / published_appmsgid / remote_id 不与
     deleted_* 的 id 重叠 → FAIL；
  3. 同标题正稿存在时：wechat_standalone 留痕行必须能被 wechat_standalone_sync
     跳过（is_deleted_keep：deleted_appmsgid 非空 或 status=deleted），否则 → FAIL；
  4. db 一致：同 (platform, case) 行 state=deleted（纯删）或 state=published 且
     remote_id 指向正稿 → OK；db remote_id 仍指向已删 id → FAIL；db 无对应行 → WARN。

用法：
    python -X utf8 scripts/check_deleted_traces.py          # 只读巡检
    python -X utf8 scripts/check_deleted_traces.py --json   # 机器可读

退出码：0 = 无 FAIL（WARN 只提示）；1 = 有 FAIL；2 = 读盘/解析失败。
"""
import argparse
import json
import os
import sqlite3

from _bootstrap import DATA  # noqa: F401  (幂等把 SCRIPTS/ROOT 放进 sys.path)
import wechat_standalone_sync as WSS  # is_deleted_keep 单一源

LEDGERS = ("wechat_published.json", "wechat_standalone.json",
           "publish_manifest.json")
DEL_ID_KEYS = ("deleted_appmsgid", "superseded_appmsgid")
LIVE_ID_KEYS = ("appmsgid", "published_appmsgid", "remote_id")
DEL_STATES = ("deleted", "removed")
PUBLISHED_STATES = ("published", "auditing", "publish", "sent", "success",
                    "audited")


def _state(rec):
    return str(rec.get("status") or rec.get("state") or "").strip().lower()


def _ids(rec, keys):
    return [str(rec[k]) for k in keys if rec.get(k) not in (None, "")]


def _norm_case(cid):
    """与 publish_guard.norm_id 同规则：ext-ep-001-x → ep-001-x。"""
    cid = str(cid or "").strip()
    return cid[4:] if cid.startswith("ext-") else cid


def _norm_title(t):
    """与 wechat_sync.norm_title 同规则：去空白（含全角空格）后转小写。"""
    if not t:
        return ""
    return "".join(ch for ch in str(t) if not ch.isspace()
                   and ch != "　").lower()


def _is_trace(rec):
    """留痕行：status/state 为 deleted/removed，或带 deleted_* id 字段。"""
    if _state(rec) in DEL_STATES:
        return True
    return any(rec.get(k) for k in DEL_ID_KEYS)


def _load_rows(data_dir):
    """载入三本台账，返回 (rows, errors)。

    rows 每项：{file, path, platform, case_id, rec}。
    wechat 两本顶层是 dict[key]=rec；manifest 是 dict[case][platform]=rec。
    """
    rows, errors = [], []
    for fn in ("wechat_published.json", "wechat_standalone.json"):
        p = os.path.join(data_dir, fn)
        try:
            with open(p, encoding="utf-8") as f:
                d = json.load(f)
        except (OSError, ValueError) as e:
            errors.append("%s 读不了：%s" % (fn, e))
            continue
        if isinstance(d, dict):
            for cid, rec in d.items():
                if isinstance(rec, dict):
                    rows.append({"file": fn, "path": str(cid), "platform": "wechat",
                                 "case_id": str(cid), "rec": rec})
    p = os.path.join(data_dir, "publish_manifest.json")
    try:
        with open(p, encoding="utf-8") as f:
            d = json.load(f)
    except (OSError, ValueError) as e:
        errors.append("publish_manifest.json 读不了：%s" % e)
        d = {}
    if isinstance(d, dict):
        for cid, per in d.items():
            if not isinstance(per, dict):
                continue
            for plat, rec in per.items():
                if isinstance(rec, dict):
                    rows.append({"file": "publish_manifest.json",
                                 "path": "%s.%s" % (cid, plat),
                                 "platform": str(plat), "case_id": str(cid),
                                 "rec": rec})
    return rows, errors


def _load_db(db_path):
    """只读载入 ledger.db 的 platform_posts；返回 (rows, error)。"""
    if not db_path or not os.path.isfile(db_path):
        return [], "db 不存在：%s" % db_path
    try:
        uri = "file:%s?mode=ro" % db_path.replace("\\", "/")
        con = sqlite3.connect(uri, uri=True)
        try:
            rows = [{"platform": str(r[0] or ""), "case_id": str(r[1] or ""),
                     "remote_id": str(r[2] or ""),
                     "state": str(r[3] or "").strip().lower(),
                     "title": r[4] or ""}
                    for r in con.execute(
                        "SELECT platform, case_id, remote_id, state, title "
                        "FROM platform_posts")]
        finally:
            con.close()
    except sqlite3.Error as e:
        return [], "db 读不了：%s" % e
    return rows, ""


def _match_db(db_rows, platform, case_id):
    """同 (platform, case) 的 db 行；先精确匹配，再按归一化 id 唯一命中兜底。"""
    exact = [r for r in db_rows
             if r["platform"] == platform and r["case_id"] == case_id]
    if exact:
        return exact[0]
    n = _norm_case(case_id)
    cands = [r for r in db_rows
             if r["platform"] == platform and _norm_case(r["case_id"]) == n]
    return cands[0] if len(cands) == 1 else None


def scan(data_dir=None, db_path=None):
    """只读扫描，返回 (findings, summary)。findings 按 FAIL→WARN→OK 排序。"""
    data_dir = data_dir or DATA
    rows, errors = _load_rows(data_dir)
    db_rows, db_err = _load_db(db_path or os.path.join(data_dir, "ledger.db"))
    if db_err:
        errors.append(db_err)
    traces = [r for r in rows if _is_trace(r["rec"])]

    # 同 (platform, 归一化标题) 的 published 活行（用于判同标题正稿撞车）
    pub_by_key = {}
    for r in rows:
        if _state(r["rec"]) in PUBLISHED_STATES:
            nt = _norm_title(r["rec"].get("title"))
            if nt:
                pub_by_key.setdefault((r["platform"], nt), []).append(r)

    findings = []
    for r in traces:
        rec = r["rec"]
        st = _state(rec)
        del_ids = _ids(rec, DEL_ID_KEYS)
        live_ids = _ids(rec, LIVE_ID_KEYS)
        overlap = sorted(set(del_ids) & set(live_ids))
        reasons = []
        level = "OK"

        def _flag(lv, msg):
            nonlocal level
            reasons.append(msg)
            if lv == "FAIL" or (lv == "WARN" and level == "OK"):
                level = lv

        # ① 留痕字段 + ② 活字段指向已删 id
        if overlap:
            _flag("FAIL", "已删 id 仍挂在活字段：%s" % ",".join(overlap))
        elif st in DEL_STATES and not del_ids:
            tail = ("（sync 已跳过，历史格式可选清理）"
                    if r["file"] == "wechat_standalone.json"
                    else "（历史格式可选清理）")
            if live_ids:
                _flag("WARN", "旧式删除行：无 deleted_appmsgid 留痕字段，且仍挂旧 id %s%s"
                      % (",".join(live_ids), tail))
            else:
                _flag("WARN", "旧式删除行：无 deleted_appmsgid 留痕字段%s" % tail)
        elif st in DEL_STATES and live_ids:
            _flag("WARN", "status=deleted 行仍挂旧 id（%s）" % ",".join(live_ids))

        # ③ 同标题正稿撞车（仅 wechat_standalone 会被 sync 按标题对账）
        nt = _norm_title(rec.get("title"))
        if nt:
            others = [o for o in pub_by_key.get((r["platform"], nt), [])
                      if not (o["file"] == r["file"] and o["path"] == r["path"])]
            if (others and r["file"] == "wechat_standalone.json"
                    and not WSS.is_deleted_keep(rec)):
                _flag("FAIL", "同标题正稿存在（%s）但本行不会被 sync 跳过："
                              "缺 deleted_appmsgid 且 status!=deleted"
                      % ",".join(sorted({o["path"] for o in others})[:2]))

        # ④ db 一致
        dbr = _match_db(db_rows, r["platform"], r["case_id"])
        if dbr is None:
            _flag("WARN", "db 无对应行（%s/%s）" % (r["platform"], r["case_id"]))
        else:
            dst, rid = dbr["state"], dbr["remote_id"]
            if rid and rid in set(del_ids):
                _flag("FAIL", "db remote_id=%s 仍指向已删 id" % rid)
            elif dst in DEL_STATES:
                pass                                    # 纯删留痕
            elif dst in PUBLISHED_STATES:
                if not rid:
                    _flag("WARN", "db state=%s 但 remote_id 为空" % dst)
            else:
                _flag("WARN", "db state=%s 与留痕行不一致（非 deleted/published）"
                      % (dst or "?"))

        findings.append({
            "file": r["file"], "path": r["path"], "platform": r["platform"],
            "case_id": r["case_id"], "state": st,
            "deleted_ids": del_ids, "live_ids": live_ids,
            "level": level, "reasons": reasons,
            "title": (rec.get("title") or "")[:40],
        })

    order = {"FAIL": 0, "WARN": 1, "OK": 2}
    findings.sort(key=lambda x: (order[x["level"]], x["file"], x["path"]))
    summary = {
        "traces": len(findings),
        "ok": sum(1 for x in findings if x["level"] == "OK"),
        "warn": sum(1 for x in findings if x["level"] == "WARN"),
        "fail": sum(1 for x in findings if x["level"] == "FAIL"),
        "db_deleted_rows": sum(1 for r in db_rows if r["state"] in DEL_STATES),
        "errors": errors,
    }
    return findings, summary


def main(argv=None):
    ap = argparse.ArgumentParser(description="删稿留痕巡检（只读）")
    ap.add_argument("--json", action="store_true", help="机器可读输出")
    a = ap.parse_args(argv)
    findings, summary = scan()
    if a.json:
        print(json.dumps({"summary": summary, "findings": findings},
                         ensure_ascii=False, indent=1))
    else:
        print("[删稿留痕巡检] 只读：留痕行 %d 条（OK %d / WARN %d / FAIL %d）"
              "｜db deleted 行 %d"
              % (summary["traces"], summary["ok"], summary["warn"],
                 summary["fail"], summary["db_deleted_rows"]))
        for x in findings:
            tag = {"OK": "OK  ", "WARN": "WARN", "FAIL": "FAIL"}[x["level"]]
            extra = ("｜" + "；".join(x["reasons"])) if x["reasons"] else ""
            print("  [%s] %-22s %-42s state=%-9s deleted=%s%s"
                  % (tag, x["file"], x["path"], x["state"] or "-",
                     ",".join(x["deleted_ids"]) or "-", extra))
        for e in summary["errors"]:
            print("  [ERROR] %s" % e)
        if summary["errors"]:
            print("\n结论：读盘失败 %d 项，先修路径/文件。" % len(summary["errors"]))
        elif summary["fail"]:
            print("\n结论：FAIL %d 项 —— 留痕有缺口，按上面逐条修"
                  "（红线 #6：删稿不重发、留痕要完整）。" % summary["fail"])
        else:
            print("\n结论：无 FAIL（WARN 为历史格式提示，不影响防重发）。")
    if summary["errors"]:
        return 2
    return 1 if summary["fail"] else 0


if __name__ == "__main__":
    raise SystemExit(main())
