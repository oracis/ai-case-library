#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""只读审计：db 真值里的「已发 / 待审」记录，在 manifest 快照里有没有对应条目。

为什么需要（2026-12-16）
------------------------
`data/ledger.db`（真值）被 gitignore，`data/publish_manifest.json` 才是进版本库的
镜像。12-16 有两条 auditing（3dplotter/toutiao、blawgy-com/aliyun）只落在 db 里，
manifest 里根本没有，等于换台机器就丢 —— 当天靠人手工补进 manifest 才发现。
本脚本把这件事变成一条可随时跑的只读判据：

  · db 中 `state ∈ {published, auditing, 审核中}` 的每条 (case_id, platform)，
    manifest 必须有同名平台条目；
  · auditing 行**不许**写 `published_at`（红线 #19：它只属 published 行）——
    db 侧或 manifest 侧任一处写了，一并报出来（2026-12-28 起两侧都查）；
  · db 的 published_at 与 manifest 的 published_at 若不一致，报 drift。

口径与边界：
  · **只读，不写盘**：不碰 db、不碰 manifest、不碰任何台账。要补账走
    `multiplatform.state.patch_manifest_one()` 单条 patch（红线 #22/#24）。
  · `--since YYYY-MM-DD`：只审计 db 里 `published_at`/`updated_at` ≥ 该日的行。
    真库存在 ~74 条历史缺口（多为早期只写 db 未镜像的 published），
    全量跑会一片红；`--since` 用来把「今天发的有没有进镜像」单独拎出来看。
    不传则全量，适合一次性清点数据债。
  · wechat 也审（12-16 实测它有 2 条缺口）。manifest 里 wechat 的 remote_id
    口径与 db 不同（真 id 另记 `published_appmsgid`），但**条目本身**必须有。

用法::

    python -X utf8 scripts/manifest_audit.py                 # 全量清点
    python -X utf8 scripts/manifest_audit.py --since 2026-12-16
    python -X utf8 scripts/manifest_audit.py --json tmp/audit.json

退出码：0 = 无缺口 / 1 = 有缺口 / 2 = 环境问题（库或 manifest 读不到）。
"""
import argparse
import json
import os
import sqlite3
import sys

from _bootstrap import DATA, ROOT  # noqa: E402  统一入口样板（P1-1，顶层无 __file__）

DB_PATH = os.environ.get("LEDGER_DB", os.path.join(DATA, "ledger.db"))
MANIFEST = os.path.join(DATA, "publish_manifest.json")
LIVE_STATES = ("published", "auditing", "审核中")


def load_db(db_path=DB_PATH):
    """返回 [(case_id, platform, state, published_at, updated_at)]，只读打开。"""
    if not os.path.isfile(db_path):
        raise FileNotFoundError(db_path)
    uri = "file:%s?mode=ro" % db_path.replace("\\", "/")
    conn = sqlite3.connect(uri, uri=True)
    try:
        return conn.execute(
            "select case_id, platform, state, published_at, updated_at "
            "from platform_posts where state in (?, ?, ?) "
            "order by case_id, platform", LIVE_STATES).fetchall()
    finally:
        conn.close()


def load_manifest(path=MANIFEST):
    if not os.path.isfile(path):
        raise FileNotFoundError(path)
    with open(path, encoding="utf-8") as f:
        d = json.load(f)
    return d if isinstance(d, dict) else {}


def _in_since(row, since):
    if not since:
        return True
    published_at = (row[3] or "")[:10]
    updated_at = (row[4] or "")[:10]
    return (published_at or updated_at) >= since


def audit(db_path=DB_PATH, manifest_path=MANIFEST, since=""):
    """返回报告 dict：missing / pt_on_auditing / pt_drift / checked。"""
    rows = load_db(db_path)
    manifest = load_manifest(manifest_path)
    report = {"checked": 0, "missing": [], "pt_on_auditing": [], "pt_drift": []}
    for case_id, plat, state, published_at, updated_at in rows:
        row = (case_id, plat, state, published_at, updated_at)
        if not _in_since(row, since):
            continue
        report["checked"] += 1
        node = (manifest.get(case_id) or {}).get(plat)
        if not node:
            report["missing"].append({"case_id": case_id, "platform": plat,
                                      "state": state, "at": published_at or updated_at})
            continue
        m_pt = (node.get("published_at") or "").strip()
        if state in ("auditing", "审核中"):
            # 红线 #19：auditing 行不许带 published_at（db 与 manifest 两侧都查）。
            # 2026-12-28 demopolish：toutiao mark_auditing 误写 published_at，db 带
            # 时间戳被按日统计当成「今天已发」；此前这里只看 manifest 侧漏掉了。
            db_pt = (published_at or "").strip()
            if db_pt or m_pt:
                report["pt_on_auditing"].append({
                    "case_id": case_id, "platform": plat,
                    "published_at": m_pt or db_pt,
                    "db_published_at": db_pt,
                    "manifest_published_at": m_pt})
        if (published_at or "").strip() and m_pt and published_at[:16] != m_pt[:16]:
            report["pt_drift"].append({"case_id": case_id, "platform": plat,
                                       "db": published_at, "manifest": m_pt})
    return report


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--since", default="", metavar="YYYY-MM-DD",
                    help="只审计该日及以后的行（按 published_at / updated_at）")
    ap.add_argument("--db", default=DB_PATH)
    ap.add_argument("--manifest", default=MANIFEST)
    ap.add_argument("--json", default="", help="把报告写到指定 JSON 文件")
    a = ap.parse_args()

    try:
        report = audit(a.db, a.manifest, a.since)
    except (OSError, ValueError, sqlite3.Error) as e:
        print("✗ 读不到 db / manifest：%s" % e, file=sys.stderr)
        return 2

    miss = report["missing"]
    print("[manifest_audit] 审计 %d 条 live 记录%s" % (
        report["checked"], ("（since %s）" % a.since) if a.since else ""))
    print("  manifest 缺条目：%d" % len(miss))
    for m in miss[:20]:
        print("    - %s/%s  %s  %s" % (m["case_id"], m["platform"],
                                      m["state"], m["at"]))
    if len(miss) > 20:
        print("    … 还有 %d 条" % (len(miss) - 20))
    print("  auditing 行写了 published_at：%d" % len(report["pt_on_auditing"]))
    for m in report["pt_on_auditing"][:10]:
        print("    - %s/%s = %s" % (m["case_id"], m["platform"], m["published_at"]))
    print("  published_at 不一致：%d" % len(report["pt_drift"]))
    for m in report["pt_drift"][:10]:
        print("    - %s/%s  db=%s  manifest=%s" % (
            m["case_id"], m["platform"], m["db"], m["manifest"]))

    if a.json:
        os.makedirs(os.path.dirname(a.json) or ".", exist_ok=True)
        with open(a.json, "w", encoding="utf-8", newline="") as f:
            json.dump(report, f, ensure_ascii=False, indent=2)
        print("  JSON → %s" % a.json)

    rc = 1 if (miss or report["pt_on_auditing"] or report["pt_drift"]) else 0
    print("  ⇒ %s" % ("有缺口，需补 manifest" if rc else "干净"))
    return rc


if __name__ == "__main__":
    sys.exit(main())
